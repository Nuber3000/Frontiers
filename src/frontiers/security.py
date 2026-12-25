"""Bounded HTTP input, signed sessions and source-based admission control."""
import asyncio
from collections import Counter, deque
import hashlib
import hmac
import ipaddress
import json
import math
import secrets
import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from frontiers.rooms import RoomError

SESSION_TTL = 604800
DEV_KEY = secrets.token_bytes(32)


class SessionSigner:
    def __init__(self, key: bytes):
        if len(key) < 32:
            raise ValueError("Session signing key must contain at least 32 bytes")
        self.key = key

    def issue(self, nonce=None):
        nonce = nonce or secrets.token_urlsafe(32)
        payload = f"{int(time.time()) + SESSION_TTL}.{nonce}"
        signature = hmac.new(self.key, payload.encode(), hashlib.sha256).hexdigest()
        return f"{payload}.{signature}"

    def verify(self, token):
        if not isinstance(token, str) or not 80 <= len(token) <= 200:
            return None
        try:
            expiry, nonce, signature = token.split(".")
            if len(nonce) != 43 or not all(c.isascii() and (c.isalnum() or c in "-_") for c in nonce):
                return None
            if not time.time() < int(expiry) <= time.time() + SESSION_TTL + 60:
                return None
            expected = hmac.new(self.key, f"{expiry}.{nonce}".encode(), hashlib.sha256).hexdigest()
            return nonce if hmac.compare_digest(expected.encode(), signature.encode()) else None
        except (ValueError, UnicodeError):
            return None


class SecurityError(RoomError):
    def __init__(self, message, retry_after=1, challenge=None):
        super().__init__(message, 403 if challenge else 429)
        self.retry_after = max(1, math.ceil(retry_after))
        self.challenge = challenge


class SourceResolver:
    def __init__(self, trusted="127.0.0.1/32,::1/128"):
        self.trusted = [ipaddress.ip_network(item.strip()) for item in trusted.split(",") if item.strip()]

    def resolve(self, scope):
        headers = {k.lower(): v for k,v in scope.get("headers", [])}
        peer = (scope.get("client") or ("unknown",0))[0]
        try:
            address = ipaddress.ip_address(peer)
            trusted = any(address in network for network in self.trusted)
        except ValueError:
            address, trusted = None, False
        secure = scope.get("scheme") in ("https", "wss")
        if trusted:
            # Caddy must overwrite both headers. Never inspect arbitrary X-Forwarded-For.
            try:
                address = ipaddress.ip_address(headers.get(b"x-frontiers-client-ip", b"").decode("ascii"))
                secure = headers.get(b"x-frontiers-proto") == b"https"
            except (ValueError, UnicodeError):
                pass
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        source = str(ipaddress.ip_network(f"{address}/64", strict=False)) if isinstance(address, ipaddress.IPv6Address) else str(address or peer)
        return source, secure


class AbuseGuard:
    def __init__(self, site_key="", secret="", hostname="", limits=None):
        if bool(site_key) != bool(secret):
            raise ValueError("Both Turnstile keys must be configured together")
        self.site_key, self.secret, self.hostname = site_key, secret, hostname
        self.limits = limits or {"create": (3,10), "search": (3,6), "verify": (5,10), "entry": (60,120), "poll": (120,1200)}
        self.buckets = {}
        self.pending = {}
        self.grants = {}
        self.counts = Counter()
        self.cleaned_at = -float("inf")
        self.verify_slots = asyncio.Semaphore(8)

    def cleanup(self):
        now = time.monotonic()
        if now-self.cleaned_at < 10:
            return
        self.cleaned_at = now
        for key, value in tuple(self.buckets.items()):
            if now-value[2] > 300:
                del self.buckets[key]
        for mapping in (self.pending, self.grants):
            for key, value in tuple(mapping.items()):
                if value[0] <= now:
                    del mapping[key]

    def _bucket(self, source, operation):
        now = time.monotonic()
        key = source, operation
        if key not in self.buckets:
            self.cleanup()
            if len(self.buckets) >= 16384:
                raise SecurityError("Слишком много запросов. Повторите попытку позже.", 60)
            self.buckets[key] = [float(self.limits[operation][0]), deque(), now]
        bucket = self.buckets[key]
        burst, per_minute = self.limits[operation]
        bucket[0] = min(burst, bucket[0] + max(0, now-bucket[2])*per_minute/60)
        bucket[2] = now
        while bucket[1] and bucket[1][0] <= now-60:
            bucket[1].popleft()
        return bucket

    def check(self, source, operation, session="", crowded=False):
        bucket = self._bucket(source, operation)
        burst, per_minute = self.limits[operation]
        now = time.monotonic()
        if len(bucket[1]) >= per_minute:
            self.counts[operation] += 1
            raise SecurityError("Слишком много запросов. Повторите попытку позже.", 60-(now-bucket[1][0]))
        grant_key = (source, session, operation)
        grant = self.grants.get(grant_key)
        allowed = grant and grant[0] > now and grant[1] > 0
        if (bucket[0] < 1 or crowded) and not allowed:
            self.counts[operation] += 1
            if self.site_key and session and operation in ("create", "search"):
                self.cleanup()
                key = (source, session, operation)
                old = next((nonce for nonce, value in self.pending.items() if value[1] == key), None)
                if old is None:
                    if len(self.pending) >= 512:
                        raise SecurityError("Слишком много запросов. Повторите попытку позже.", 60)
                    old = secrets.token_urlsafe(24)
                    self.pending[old] = (now+300, key)
                raise SecurityError("Подтвердите, что вы не робот.", challenge={"code":"challenge_required", "site_key": self.site_key, "challenge":old, "action":operation})
            raise SecurityError("Слишком много запросов. Повторите попытку позже.", 60 if crowded else (1-bucket[0])*60/per_minute)
        if allowed:
            grant[1] -= 1
        else:
            bucket[0] -= 1
        bucket[1].append(now)

    def _siteverify(self, token):
        body = json.dumps({"secret": self.secret, "response": token}).encode()
        request = Request("https://challenges.cloudflare.com/turnstile/v0/siteverify", data=body, headers={"Content-Type":"application/json"})
        with urlopen(request, timeout=4) as response:
            return json.loads(response.read(8192))

    async def verify(self, source, session, nonce, token):
        self.check(source, "verify")
        challenge = self.pending.pop(nonce, None)  # One attempt per nonce, including concurrent requests.
        if not challenge or challenge[0] <= time.monotonic() or challenge[1][:2] != (source, session):
            raise RoomError("Проверка устарела. Повторите действие.", 403)
        operation = challenge[1][2]
        try:
            async with asyncio.timeout(6):
                async with self.verify_slots:
                    result = await asyncio.to_thread(self._siteverify, token)
        except Exception:
            self.counts["verification_failed"] += 1
            raise RoomError("Сервис проверки недоступен. Повторите попытку позже.", 503) from None
        if not (isinstance(result, dict) and result.get("success") is True and result.get("hostname") == self.hostname
                and result.get("action") == operation and result.get("cdata") == nonce):
            self.counts["verification_failed"] += 1
            raise RoomError("Проверка не пройдена. Повторите действие.", 403)
        if len(self.grants) >= 4096 and challenge[1] not in self.grants:
            raise RoomError("Слишком много запросов. Повторите попытку позже.", 503)
        self.grants[challenge[1]] = [time.monotonic()+300, 3]
        self.counts["verified"] += 1


class InputPolicy:
    """ASGI middleware: limit bytes and total upload time before JSON parsing."""
    def __init__(self, app, resolver, guard, origin, hsts=False, max_bytes=65536, read_seconds=10, load_token="", internal_key=""):
        if max_bytes <= 0 or read_seconds <= 0 or not math.isfinite(read_seconds):
            raise ValueError("Invalid request limits")
        self.app, self.resolver, self.guard = app, resolver, guard
        self.origin, self.hsts = urlparse(origin), hsts
        self.load_token = load_token.encode()
        self.internal_key = ("Bearer " + internal_key).encode() if internal_key else b""
        self.max_bytes, self.read_seconds = max_bytes, read_seconds
        self.readers = Counter()
        self.total_readers = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        load_headers = {k.lower():v for k,v in scope.get("headers",[])}
        scope.setdefault("state", {})["load_test"] = bool(self.load_token and hmac.compare_digest(self.load_token,load_headers.get(b"x-frontiers-load-token",b"")))
        source, secure = self.resolver.resolve(scope)
        scope.setdefault("state", {})["source"] = source
        scope["state"]["secure_transport"] = secure
        if scope["type"] == "websocket":
            return await self.app(scope, receive, send)
        headers = {k.lower():v for k,v in scope.get("headers",[])}
        async def secured_send(message):
            if message["type"] == "http.response.start" and self.hsts and secure and headers.get(b"host",b"").decode("latin1") == self.origin.netloc:
                message["headers"] = list(message.get("headers", []))+[(b"strict-transport-security", b"max-age=31536000")]
            await send(message)
        async def reject(status, text, retry=None):
            response_headers=[(b"content-type",b"application/json"),(b"cache-control",b"no-store"),(b"x-content-type-options",b"nosniff")]
            if retry:
                response_headers.append((b"retry-after",str(retry).encode()))
            await secured_send({"type":"http.response.start","status":status,"headers":response_headers})
            await secured_send({"type":"http.response.body","body":json.dumps({"detail":text}).encode()})
        path = scope.get("path", "")
        internal = path == "/api/serverless/rpc" and self.internal_key and hmac.compare_digest(self.internal_key, headers.get(b"authorization", b""))
        if path.startswith("/api/") and not scope["state"]["load_test"] and not internal:
            try:
                self.guard.check(source, "poll" if scope["method"] == "GET" else "entry")
            except SecurityError as error:
                return await reject(429, str(error), error.retry_after)
        try:
            length = int(headers.get(b"content-length", b"0"))
            if length < 0:
                raise ValueError()
        except ValueError:
            return await reject(400, "Неверная длина запроса.")
        if length > self.max_bytes:
            self.guard.counts["body_too_large"] += 1
            return await reject(413, "Запрос слишком большой.")
        if b"content-encoding" in headers and headers[b"content-encoding"] != b"identity":
            return await reject(415, "Сжатие тела запроса не поддерживается.")
        if scope["method"] in ("GET","HEAD","OPTIONS") and not length and b"transfer-encoding" not in headers:
            return await self.app(scope, receive, secured_send)
        if self.total_readers >= 64 or self.readers[source] >= 4:
            self.guard.counts["uploads_limited"] += 1
            return await reject(429, "Слишком много запросов. Повторите попытку позже.", 5)
        self.total_readers += 1
        self.readers[source] += 1
        body = bytearray()
        try:
            async with asyncio.timeout(self.read_seconds):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body.extend(message.get("body",b""))
                    if len(body) > self.max_bytes:
                        self.guard.counts["body_too_large"] += 1
                        return await reject(413, "Запрос слишком большой.")
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            self.guard.counts["body_timeout"] += 1
            return await reject(408, "Время чтения запроса истекло.")
        finally:
            self.total_readers -= 1
            self.readers[source] -= 1
            if not self.readers[source]:
                del self.readers[source]
        delivered = False
        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type":"http.request","body":bytes(body),"more_body":False}
            return await receive()
        await self.app(scope, replay, secured_send)

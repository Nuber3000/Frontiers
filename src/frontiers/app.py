"""HTTP и WebSocket API. Каждая команда обрабатывается под блокировкой комнаты."""

import asyncio
from collections import deque
from contextlib import asynccontextmanager, suppress
import hashlib
import json
import logging
import mimetypes
import os
from pathlib import Path
import secrets
import sqlite3
import time
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from frontiers.social import install_social, can_join
from frontiers.accounts import Accounts, install_accounts, label
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from frontiers.catalog import STARTER_DECK, catalog_view
from frontiers.offline_package import ENGINE_FILES, package
from frontiers.engine import RuleError, StaleState
from frontiers.matchmaking import Matchmaking
from frontiers.security import SessionSigner, DEV_KEY, AbuseGuard, SecurityError, SourceResolver, InputPolicy
from frontiers.telegram import TelegramAuth, PLATFORM_COOKIE, SESSION_TTL
from frontiers.telegram_backend import TelegramBackend
from frontiers.serverless import Coordinator, install_serverless
from frontiers.rooms import RoomError, RoomStore
from frontiers.public_pages import PAGES, page_path, render_page, verification_values


COOKIE = "frontiers_session"
STATIC = Path(__file__).with_name("static")
LOCAL_ENGINE_FILES = ENGINE_FILES
logger = logging.getLogger("frontiers")


class NameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="Игрок", min_length=1, max_length=32)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("Введите имя без управляющих символов.")
        return label(value,32)


class TelegramBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    init_data: str = Field(default="", max_length=16384)
    cloud_proof: str = Field(default="", max_length=64)


class ChallengeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge: str = Field(min_length=1, max_length=64)
    token: str = Field(min_length=1, max_length=2048)


class ReadyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    leader: str = Field(default="sun", max_length=32)
    deck: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=lambda: list(STARTER_DECK), min_length=22, max_length=60)
    ready: bool = True


class ActionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["mulligan", "play", "choose", "leader", "pass", "concede"]
    version: int = Field(ge=0, strict=True)
    card_id: str | None = Field(default=None, max_length=64)
    row: Literal["melee", "ranged", "siege"] | None = None
    target_id: str | None = Field(default=None, max_length=64)
    card_ids: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=4)
    starter: int | None = Field(default=None, ge=0, le=1, strict=True)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def same_origin(origin: str | None, host: str | None) -> bool:
    if not origin:
        return True  # Небраузерные клиенты не обязаны передавать Origin.
    parsed = urlparse(origin)
    return parsed.scheme in {"http", "https"} and parsed.netloc == host


def create_app(store: RoomStore | None = None, secure_cookies: bool | None = None,
               abuse: AbuseGuard | None = None, account_path: str | None = None) -> FastAPI:
    # Slim containers may lack /etc/mime.types; keep audio serving consistent.
    mimetypes.add_type("audio/ogg", ".ogg")
    mimetypes.add_type("application/manifest+json", ".webmanifest")
    room_store = store if store is not None else RoomStore(
        max_rooms=int(os.getenv("FRONTIERS_MAX_ROOMS", "128")),
        waiting_ttl=float(os.getenv("FRONTIERS_WAITING_ROOM_TTL", "900")),
        disconnected_ttl=float(os.getenv("FRONTIERS_DISCONNECTED_ROOM_TTL", "120")))
    service_url = os.getenv("FRONTIERS_TELEGRAM_SERVICE_URL", "").strip()
    cloud = Coordinator()
    telegram_backend = TelegramBackend(service_url) if service_url else None
    matchmaking = Matchmaking(room_store, platform_wait=float(os.getenv("FRONTIERS_PLATFORM_WAIT_SECONDS", "10")), telegram_worker="serverless" if cloud.enabled else bool(telegram_backend))
    telegram = TelegramAuth(os.getenv("FRONTIERS_TELEGRAM_BOT_TOKEN", "").strip(), cloud.key if cloud.enabled else "")
    cookie_secure = (os.getenv("FRONTIERS_SECURE_COOKIES", "0").lower() in {"1", "true", "yes"}
                     if secure_cookies is None else secure_cookies)
    metrics_token = os.getenv("FRONTIERS_METRICS_TOKEN", "").strip()
    public_origin = os.getenv("FRONTIERS_PUBLIC_ORIGIN", "https://frontiersgame.top").rstrip("/")
    parsed_origin = urlparse(public_origin)
    if parsed_origin.scheme not in {"http", "https"} or not parsed_origin.netloc or parsed_origin.path or parsed_origin.query or parsed_origin.fragment:
        raise ValueError("FRONTIERS_PUBLIC_ORIGIN must be an HTTP(S) origin without a path")
    load_token = os.getenv("FRONTIERS_LOAD_TEST_TOKEN", "") if os.getenv("FRONTIERS_LOAD_TEST_MODE", "0") == "1" else ""
    if os.getenv("FRONTIERS_LOAD_TEST_MODE", "0") == "1" and (len(load_token) < 32 or parsed_origin.hostname not in {"localhost", "127.0.0.1", "::1"} or cookie_secure or os.getenv("FRONTIERS_REQUIRE_SESSION_SECRET", "0") == "1"):
        raise ValueError("Load mode requires a private 32+ character token, loopback origin and non-production settings")
    signing_key = os.getenv("FRONTIERS_SESSION_SECRET", "")
    if not signing_key and os.getenv("FRONTIERS_REQUIRE_SESSION_SECRET", "0") == "1":
        raise ValueError("Set FRONTIERS_SESSION_SECRET to a private random value of at least 32 characters")
    sessions = SessionSigner(signing_key.encode() if signing_key else DEV_KEY)
    cookie_name = "__Host-frontiers_session" if cookie_secure else COOKIE
    platform_cookie = "__Host-frontiers_telegram" if cookie_secure else PLATFORM_COOKIE
    resolver = SourceResolver(os.getenv("FRONTIERS_TRUSTED_PROXIES", "127.0.0.1/32,::1/128"))
    guard = abuse if abuse is not None else AbuseGuard(
        site_key=os.getenv("FRONTIERS_TURNSTILE_SITE_KEY", ""),
        secret=os.getenv("FRONTIERS_TURNSTILE_SECRET_KEY", ""), hostname=parsed_origin.hostname)
    data_dir=os.getenv("FRONTIERS_DATA_DIR", "")
    if os.getenv("FRONTIERS_REQUIRE_SESSION_SECRET", "0")=="1" and not data_dir and account_path is None:
        raise ValueError("Production accounts require FRONTIERS_DATA_DIR on a persistent volume")
    database_path = account_path or (str(Path(data_dir) / "accounts.sqlite3") if data_dir else ":memory:")
    accounts = Accounts(database_path)
    room_store.on_finished=accounts.result
    google_verification, yandex_verification = verification_values(
        public_origin, os.getenv("FRONTIERS_GOOGLE_SITE_VERIFICATION", ""),
        os.getenv("FRONTIERS_YANDEX_VERIFICATION", ""))

    @asynccontextmanager
    async def lifespan(application):
        async def clean_rooms():
            while True:
                await asyncio.sleep(10)
                await room_store.cleanup()
                matchmaking.cleanup()
                guard.cleanup()
        task = asyncio.create_task(clean_rooms())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Frontiers", version="0.1.0", lifespan=lifespan)
    if cloud.key:
        app.add_middleware(CORSMiddleware,allow_origins=[cloud.origin],allow_credentials=True,
                           allow_methods=["GET","POST","DELETE"],allow_headers=["Content-Type","X-Frontiers-Client"])
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.state.rooms = room_store
    app.state.sessions = sessions
    app.state.cookie_name = cookie_name
    app.state.abuse = guard
    app.state.accounts = accounts

    @app.middleware("http")
    async def request_policy(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("origin") != (cloud.origin or "__disabled__") and not same_origin(
                request.headers.get("origin"), request.headers.get("host")):
            return JSONResponse({"detail": "Запрос с другого сайта запрещён."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        scripts = "'self' 'wasm-unsafe-eval'" if request.url.path == "/static/local-bot-worker.js" else "'self'"
        mini_app = telegram.enabled and request.url.path == "/telegram"
        if mini_app:
            scripts += " https://telegram.org"
        if guard.site_key:
            scripts += " https://challenges.cloudflare.com"
        ancestors = "https://web.telegram.org https://webk.telegram.org https://webz.telegram.org" if mini_app else "'none'"
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; script-src {scripts}; style-src 'self'; "
            "img-src 'self' data:; base-uri 'none'; "
            f"frame-ancestors {ancestors}; form-action 'self'; "
            + ("frame-src https://challenges.cloudflare.com; connect-src 'self' https://challenges.cloudflare.com;" if guard.site_key else "connect-src 'self';"))
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith(("/api/rooms", "/api/matchmaking", "/api/stats", "/api/leaderboard", "/api/telegram", "/api/security", "/api/session", "/api/account", "/api/shared-decks")) else "no-cache"
        if request.url.path.startswith(("/api/", "/ws/")) or request.url.path in {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json", "/healthz", "/metrics"} or "room" in request.query_params:
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        if request.url.path == "/telegram":
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
            response.headers["Cache-Control"] = "no-store"
        if "room" in request.query_params:
            response.headers["Cache-Control"] = "no-store"
        if response.status_code in {200, 206, 304} and request.url.path.startswith("/static/pyodide-0.29.3/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    @app.exception_handler(sqlite3.Error)
    async def storage_error(request, error):
        logger.error("Persistent storage operation failed", exc_info=True)
        return JSONResponse({"detail": "Хранилище временно недоступно. Повторите позже."}, status_code=503)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request,error):
        # Never echo rejected passwords, auth tokens or arbitrary payloads.
        return JSONResponse({"detail":"Проверьте формат и длину введённых данных."},status_code=422)

    @app.exception_handler(RoomError)
    async def room_error(request, error):
        headers = {"Retry-After": str(error.retry_after)} if isinstance(error, SecurityError) else {}
        detail = error.challenge if isinstance(error, SecurityError) and error.challenge else str(error)
        response = JSONResponse({"detail": detail}, status_code=error.status, headers=headers)
        token = getattr(request.state, "session_token", None)
        if token:
            set_session_cookie(request, response, token)
        return response

    @app.exception_handler(StaleState)
    async def stale_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(RuleError)
    async def rule_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=400)

    def set_session_cookie(request, response, token):
        nonce = sessions.verify(token)
        identity = digest(nonce)
        response.set_cookie(cookie_name, token, httponly=True, secure=cookie_secure,
                            samesite="none" if cookie_secure and (
                                request.url.path in {"/api/telegram/session", "/api/serverless/launch"} or
                                telegram.platform(identity, request.cookies.get(platform_cookie, "")) == "telegram"
                            ) else "strict", max_age=SESSION_TTL, path="/")
        if cookie_secure and COOKIE in request.cookies:
            response.delete_cookie(COOKIE, path="/")

    def session(request, response: Response | None = None) -> str:
        token = request.cookies.get(cookie_name, "")
        nonce = sessions.verify(token)
        if nonce is None:
            if response is None:
                raise RoomError("Сессия не найдена. Откройте приглашение и войдите в комнату.", 403)
            token = sessions.issue()
            nonce = sessions.verify(token)
        if response is not None:
            token = sessions.issue(nonce)
            request.state.session_token = token
            set_session_cookie(request, response, token)
        return digest(nonce)

    def admit(request, identity, operation):
        if request.state.load_test:
            return
        source = request.state.source
        crowded = sum(room.source == source and (room.game is None or room.game.phase == "finished")
                      for room in room_store.rooms.values()) >= 5
        if operation == "search":
            crowded = crowded or sum(search.source == source and search.room is None
                                     for search in matchmaking.searches.values()) >= 5
        guard.check(source, operation, identity, crowded=crowded)

    def membership(request, code):
        room = room_store.get(code)
        return room, room.member(session(request))

    account_user = install_accounts(app, accounts, guard, cookie_secure, session, matchmaking, cloud if cloud.enabled else telegram_backend)
    install_serverless(app, cloud, room_store, session, ActionBody, guard)

    install_social(app, accounts, room_store, account_user, session, admit)

    async def account_id(request):
        user = await run_in_threadpool(account_user, request)
        return user["id"] if user else None

    @app.get("/api/session", include_in_schema=False)
    async def bootstrap_session(request: Request, response: Response):
        session(request, response)
        return {"status": "ok"}

    @app.post("/api/security/verify", include_in_schema=False)
    async def verify_challenge(body: ChallengeBody, request: Request):
        await guard.verify(request.state.source, session(request), body.challenge, body.token)
        return {"status": "ok"}

    @app.post("/api/telegram/session")
    async def telegram_session(body: TelegramBody, request: Request, response: Response):
        identity = session(request, response)
        user = cloud.consume(body.cloud_proof, identity) if cloud.enabled else telegram.validate(body.init_data)
        response.set_cookie(platform_cookie, telegram.issue(identity, user["id"]),
                            httponly=True, secure=cookie_secure,
                            samesite="none" if cookie_secure else "strict", max_age=SESSION_TTL, path="/")
        return {"platform": "telegram", "name": user["name"], "backend": "serverless" if cloud.enabled else "primary"}

    @app.get("/api/load-test", include_in_schema=False)
    async def load_test_status(request: Request):
        if not request.state.load_test:
            raise HTTPException(status_code=404)
        return {"enabled": True}

    @app.get("/healthz")
    async def health():
        return {"status": "ok", "version": "0.1.0"}

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request):
        if not metrics_token:
            raise HTTPException(status_code=404)
        authorization = request.headers.get("authorization", "")
        if not secrets.compare_digest(authorization.encode(), f"Bearer {metrics_token}".encode()):
            raise HTTPException(status_code=401, headers={"WWW-Authenticate": "Bearer"})

        active_rooms = room_store.online_count
        return Response(
            "# HELP frontiers_active_rooms Online rooms with at least one connected player.\n"
            "# TYPE frontiers_active_rooms gauge\n"
            f"frontiers_active_rooms {active_rooms}\n"
            f"frontiers_waiting_rooms {sum(room.game is None for room in room_store.rooms.values())}\n"
            f"frontiers_waiting_rooms_expired_total {room_store.expired_waiting}\n"
            f"frontiers_serverless_moves_total {cloud.moves}\n"
            + "".join(f'frontiers_security_events_total{{event="{key}"}} {value}\n' for key,value in sorted(guard.counts.items())),
            media_type="text/plain; version=0.0.4",
        )

    @app.get("/api/stats")
    async def public_stats():
        return {"online_rooms": room_store.online_count}

    @app.get("/api/leaderboard")
    def leaderboard():
        return {"players": accounts.leaderboard()}

    @app.get("/api/catalog")
    async def catalog():
        return catalog_view()

    @app.get('/api/offline-package', include_in_schema=False)
    def offline_package():
        return package(public_origin,google_verification,yandex_verification,str(cookie_secure)+":"+str(bool(guard.site_key)))

    @app.get('/service-worker.js', include_in_schema=False)
    def service_worker():
        manifest=package(public_origin,google_verification,yandex_verification,str(cookie_secure)+":"+str(bool(guard.site_key)))
        source=(STATIC/'offline-worker.js').read_text(encoding='utf-8')
        return Response(source.replace('__FRONTIERS_PACKAGE__',json.dumps(manifest,separators=(',',':'))),media_type='application/javascript',headers={'Cache-Control':'no-cache','Service-Worker-Allowed':'/'})

    @app.get("/api/local-engine", include_in_schema=False)
    async def local_engine():
        return {name: STATIC.with_name(name).read_text(encoding="utf-8") for name in LOCAL_ENGINE_FILES}

    @app.post("/api/rooms", status_code=201)
    async def create_room(body: NameBody, request: Request, response: Response):
        await room_store.cleanup()
        identity = session(request, response)
        admit(request, identity, "create")
        room = room_store.create(identity, body.name, source=request.state.source, account_id=await account_id(request))
        return room.view(0)

    @app.post("/api/matchmaking")
    async def start_search(body: NameBody, request: Request, response: Response):
        await room_store.cleanup()
        identity = session(request, response)
        platform = (telegram.platform(identity, request.cookies.get(platform_cookie, ""))
                    if request.headers.get("x-frontiers-client") == "telegram" else "web")
        return matchmaking.start(identity, body.name, platform=platform, source=request.state.source,
                                 telegram_id=telegram.user_id(identity, request.cookies.get(platform_cookie, "")) if platform == "telegram" else None,
                                 account_id=await account_id(request), admit=lambda: admit(request, identity, "search"))

    @app.get("/api/matchmaking")
    async def search_status(request: Request):
        return matchmaking.status(session(request))

    @app.post("/api/matchmaking/cancel")
    async def cancel_search(request: Request):
        return matchmaking.cancel(session(request))

    @app.post("/api/rooms/{code}/join")
    async def join_room(code: str, body: NameBody, request: Request, response: Response):
        uid = await account_id(request)
        room = room_store.get(code)
        async with room.lock:
            room_store.get(code)
            if room.duel and len(room.seats) == 1:
                if not await run_in_threadpool(can_join, accounts, room, uid):
                    raise RoomError("Приглашение недоступно.", 403)
            side = room.join(session(request, response), body.name, account_id=uid)
            return await room.broadcast(side)

    @app.get("/api/rooms/{code}")
    async def room_state(code: str, request: Request):
        room, side = membership(request, code)
        return room.view(side)

    @app.post("/api/rooms/{code}/ready")
    async def ready(code: str, body: ReadyBody, request: Request):
        room, side = membership(request, code)
        async with room.lock:
            room_store.get(code)
            try:
                room.set_ready(side, body.leader, body.deck, body.ready)
            except ValueError as error:
                if isinstance(error, RoomError):
                    raise
                raise RoomError(str(error)) from None
            return await room.broadcast(side)

    async def apply_action(room, side, body):
        if room.backend == "serverless":
            room.backend = "primary"
        action = body.model_dump(exclude={"version"}, exclude_none=True)
        if room.backend == "telegram":
            room.check_action(side)
            try:
                candidate = await telegram_backend.play(room.game, side, action, body.version)
            except RoomError:
                # The worker is stateless. Only this room owner can commit a move.
                logger.warning("Telegram game worker unavailable, continuing locally")
                room.backend = "primary"
                candidate = room.game.act(side, action, body.version)
            room.with_peaks(candidate)
        else:
            candidate = room.prepare(side, action, body.version)
        if candidate.phase == "finished" and room.on_finished:
            await run_in_threadpool(room.on_finished, room, candidate)
        room.commit(candidate)

    @app.post("/api/rooms/{code}/actions")
    async def action(code: str, body: ActionBody, request: Request):
        room, side = membership(request, code)
        async with room.lock:
            room_store.get(code)
            await apply_action(room, side, body)
            return await room.broadcast(side)

    @app.websocket("/ws/rooms/{code}")
    async def websocket_room(socket: WebSocket, code: str):
        if socket.headers.get("origin") != (cloud.origin or "__disabled__") and not same_origin(socket.headers.get("origin"), socket.headers.get("host")):
            await socket.close(code=1008)
            return
        try:
            room, side = membership(socket, code)
        except RoomError:
            await socket.close(code=1008)
            return
        async with room.lock:
            if room_store.rooms.get(room.code) is not room:
                await socket.close(code=1008)
                return
            if len(room.connections[side]) >= 3:
                await socket.close(code=1008)
                return
            await socket.accept()
            room.connect(side, socket)
            matchmaking.arrived(room.seats[side].session, room)
            await room.broadcast()
        times = deque()
        try:
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                now = time.monotonic()
                while times and times[0] < now - 10:
                    times.popleft()
                times.append(now)
                text = message.get("text")
                if len(times) > 180 or not isinstance(text, str) or len(text) > 16384:
                    await socket.close(code=1008)
                    break
                try:
                    data = json.loads(text)
                    if data == {"type": "ping"}:
                        room.touched = now
                        room.send(side, socket, {"type": "pong"})
                        continue
                    body = ActionBody.model_validate(data)
                    async with room.lock:
                        await apply_action(room, side, body)
                        await room.broadcast()
                except (json.JSONDecodeError, ValidationError):
                    room.send(side, socket, {"type": "error", "message": "Неверный формат команды."})
                except (RuleError, RoomError) as error:
                    room.send(side, socket, {"type": "error", "message": str(error), "state": room.view(side)})
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("Ошибка соединения комнаты %s", code)
        finally:
            async with room.lock:
                room.disconnect(side, socket)
                await room.broadcast()

    @app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def robots():
        # Do not disallow noindex URLs: crawlers must fetch their indexing headers.
        return Response(f"User-agent: *\nAllow: /\nSitemap: {public_origin}/sitemap.xml\n", media_type="text/plain")

    @app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
    async def sitemap():
        from xml.sax.saxutils import escape
        urls = "".join(f"<url><loc>{escape(public_origin + page_path(lang, page))}</loc></url>"
                       for lang in ("ru", "en") for page in PAGES)
        return Response('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + urls + '</urlset>', media_type="application/xml")

    @app.api_route("/static/index.html", methods=["GET", "HEAD"], include_in_schema=False)
    async def legacy_index(request: Request):
        return RedirectResponse("/" + ("?" + request.url.query if request.url.query else ""), status_code=301)

    def public_page(language, page=""):
        return HTMLResponse(render_page(language, page, public_origin, google_verification, yandex_verification),
                            headers={"Content-Language": language})

    @app.api_route("/telegram", methods=["GET", "HEAD"], include_in_schema=False)
    async def telegram_page():
        if not telegram.enabled:
            raise HTTPException(status_code=404)
        html = render_page("en", "", public_origin, google_verification, yandex_verification)
        html = html.replace('<script src="/static/i18n.js"',
                            '<script src="https://telegram.org/js/telegram-web-app.js?65" defer></script>\n'
                            '<script src="/static/telegram.js" defer></script>\n'
                            '<script src="/static/i18n.js"')
        return HTMLResponse(html)

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def index():
        # x-default: useful English HTML even without JS; the browser selects a localized URL.
        return public_page("en")

    def page_handler(language, page):
        async def handler():
            return public_page(language, page)
        return handler

    for language in ("ru", "en"):
        for page in PAGES:
            app.add_api_route(page_path(language, page), page_handler(language, page),
                              methods=["GET", "HEAD"], include_in_schema=False)

    app.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")
    app.add_middleware(InputPolicy, resolver=resolver, guard=guard, origin=public_origin, load_token=load_token, internal_key=cloud.key,
                       hsts=cookie_secure and parsed_origin.scheme == "https",
                       max_bytes=int(os.getenv("FRONTIERS_MAX_REQUEST_BYTES", "65536")),
                       read_seconds=float(os.getenv("FRONTIERS_REQUEST_READ_SECONDS", "10")))
    return app


app = create_app()

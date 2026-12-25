"""Run one private Telegram bot and game worker, without access to the account DB."""

import asyncio
import hmac
import logging
import os
import re
import secrets
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from http.client import HTTPException
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from frontiers.engine import RuleError
from frontiers.security import AbuseGuard, InputPolicy, SourceResolver
from frontiers.telegram_backend import (
    MAX_PACKET,
    dump_game,
    load_game,
    post_json,
    transport_key,
)

log = logging.getLogger(__name__)
TTL = 300


class Verification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    browser: str = Field(pattern=r"^[a-f0-9]{64}$")
    username: str = Field(pattern=r"^[a-z0-9_]{3,24}$")
    code: str | None = Field(default=None, pattern=r"^[0-9]{8}$")


@dataclass
class Challenge:
    browser: str
    username: str
    expires: float
    attempts: int = 5
    user_id: int | None = None
    code: str = ""


class Bot:
    def __init__(self, token, origin):
        self.token = token
        self.origin = origin
        self.username = ""
        self.pending = {}
        self.last_poll = 0

    async def api(self, method, **body):
        result = await asyncio.to_thread(
            post_json,
            urlsplit("https://api.telegram.org"),
            f"/bot{self.token}/{method}",
            body,
            timeout=30 if method == "getUpdates" else 8,
        )
        if not result.get("ok"):
            raise OSError("Bot API unavailable")
        return result["result"]

    def verify(self, request):
        now = time.monotonic()
        for key, item in list(self.pending.items()):
            if now >= item.expires:
                del self.pending[key]
        active = next(
            (
                key
                for key, item in self.pending.items()
                if item.browser == request.browser
            ),
            None,
        )
        if request.code is None:
            if (
                not self.username
                or now - self.last_poll > 60
                or len(self.pending) >= 2048
            ):
                return {"unavailable": True}
            if active:
                del self.pending[active]
            key = secrets.token_urlsafe(24)
            self.pending[key] = Challenge(request.browser, request.username, now + TTL)
            return {"bot": self.username, "start": key}
        if not active:
            return {"verified": False}
        item = self.pending[active]
        if item.username != request.username or not item.user_id:
            return {"verified": False}
        item.attempts -= 1
        if not hmac.compare_digest(item.code, request.code):
            if not item.attempts:
                del self.pending[active]
            return {"verified": False}
        del self.pending[active]
        return {"verified": True, "telegram_id": item.user_id}

    def reply(self, message):
        chat, sender = message.get("chat", {}), message.get("from", {})
        uid = sender.get("id")
        if (
            chat.get("type") != "private"
            or sender.get("is_bot")
            or type(uid) is not int
            or not 0 < uid < 2**53
            or chat.get("id") != uid
        ):
            return None
        command, _, key = message.get("text", "").strip().partition(" ")
        if command not in ("/start", "/start@" + self.username, "/play"):
            return None
        english = not sender.get("language_code", "").startswith("ru")
        if not key or command == "/play":
            return {
                "chat_id": uid,
                "text": "Frontiers",
                "reply_markup": {
                    "inline_keyboard": [
                        [
                            {
                                "text": "Play" if english else "Играть",
                                "web_app": {"url": self.origin + "/telegram"},
                            }
                        ]
                    ]
                },
            }
        item = self.pending.get(key)
        if (
            not item
            or time.monotonic() >= item.expires
            or item.user_id not in (None, uid)
        ):
            text = (
                "Request unavailable. Start again in Frontiers."
                if english
                else "Запрос недоступен. Начните регистрацию заново в Frontiers."
            )
        else:
            if not item.user_id:
                item.user_id = uid
                item.code = f"{secrets.randbelow(100_000_000):08d}"
            text = (
                f"Frontiers · {item.username}\nRegistration code: {item.code}\nEnter it only in your registration form. Never share it."
                if english
                else f"Frontiers · {item.username}\nКод регистрации: {item.code}\nВведите его только в своей форме регистрации. Никому не сообщайте код."
            )
        return {"chat_id": uid, "text": text, "protect_content": True}

    async def poll(self):
        offset = 0
        while True:
            try:
                if not self.username:
                    me = await self.api("getMe")
                    self.username = me["username"]
                updates = await self.api(
                    "getUpdates",
                    offset=offset,
                    allowed_updates=["message"],
                    timeout=20 if self.last_poll else 0,
                    limit=20,
                )
                self.last_poll = time.monotonic()
                for update in updates:
                    offset = update["update_id"] + 1
                    reply = self.reply(update.get("message", {}))
                    if reply:
                        try:
                            await self.api("sendMessage", **reply)
                        except (OSError, HTTPException, ValueError):
                            log.warning("Telegram delivery failed")
            except (OSError, HTTPException, ValueError, KeyError):
                log.warning(
                    "Telegram polling unavailable; check token and webhook settings"
                )
                await asyncio.sleep(5)


def create_service():
    key = transport_key()
    token = os.environ.get("FRONTIERS_TELEGRAM_BOT_TOKEN", "").strip()
    origin = os.getenv("FRONTIERS_PUBLIC_ORIGIN", "https://frontiersgame.top").rstrip(
        "/"
    )
    if not re.fullmatch(r"[0-9]+:[\w-]+", token) or not re.fullmatch(
        r"https://[A-Za-z0-9.-]+", origin
    ):
        raise ValueError("Configure Telegram token and public HTTPS origin")
    bot = Bot(token, origin)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(bot.poll())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.bot = bot
    app.add_middleware(
        InputPolicy,
        resolver=SourceResolver(),
        guard=AbuseGuard(),
        origin=origin,
        max_bytes=MAX_PACKET,
    )

    @app.middleware("http")
    async def private(request: Request, call_next):
        if request.url.path != "/healthz" and not hmac.compare_digest(
            request.headers.get("authorization", "").encode(),
            ("Bearer " + key).encode(),
        ):
            return JSONResponse({}, 403)
        return await call_next(request)

    @app.get("/healthz")
    async def health():
        ready = bool(bot.username and time.monotonic() - bot.last_poll <= 60)
        return JSONResponse({"ready": ready}, 200 if ready else 503)

    @app.post("/v1/verify")
    async def verify(body: Verification):
        return bot.verify(body)

    @app.post("/v1/play")
    def play(body: dict):
        try:
            game = load_game(body["game"])
            candidate = game.act(body["side"], body["action"], body["version"])
            return {"game": dump_game(candidate)}
        except RuleError as error:
            return {"error": str(error)}
        except (ValueError, KeyError, TypeError, IndexError, OverflowError):
            return JSONResponse({}, 422)

    return app

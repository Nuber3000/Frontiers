"""Telegram-authenticated cloud calls. Private snapshots never pass through the client."""

import asyncio
import hmac
import os
import re
import secrets
import time
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Request, Response
from pydantic import BaseModel, ConfigDict, Field

from frontiers.rooms import RoomError
from frontiers.serverless_rules import REVISION
from frontiers.telegram_backend import TelegramBackend, dump_game, load_game, post_json
from frontiers.telegram_service import Bot, Verification


class Packet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["status", "bot", "session", "export", "commit"]
    user_id: int = Field(default=1, gt=0, lt=2**53, strict=True)
    name: str = Field(default="Игрок", max_length=32)
    text: str = Field(default="", max_length=128)
    code: str = Field(default="", max_length=8)
    challenge: str = Field(default="", max_length=64)
    revision: str = Field(default="", max_length=64)
    action: dict = Field(default_factory=dict)
    receipt: str = Field(default="", max_length=64)
    game: dict = Field(default_factory=dict)


class Coordinator(TelegramBackend):
    def __init__(self):
        self.key = os.getenv("FRONTIERS_SERVERLESS_KEY", "")
        if self.key and not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", self.key):
            raise ValueError("Invalid FRONTIERS_SERVERLESS_KEY")
        self.enabled = bool(
            self.key and os.getenv("FRONTIERS_SERVERLESS_ENABLED", "0") == "1"
        )
        self.origin = os.getenv("FRONTIERS_SERVERLESS_ORIGIN", "")
        if self.key and not re.fullmatch(
            r"https://app[0-9]+\.tgcloud\.ai", self.origin
        ):
            raise ValueError("Configure the exact FRONTIERS_SERVERLESS_ORIGIN")
        self.bot = Bot(
            "", os.getenv("FRONTIERS_PUBLIC_ORIGIN", "https://frontiersgame.top")
        )
        self.bot.username = "frontiers_game"
        self.launches = {}
        self.moves = 0

    async def call(self, operation, payload):
        if not self.enabled or operation != "verify":
            raise RoomError("Сервис Telegram недоступен. Повторите позже.", 503)
        self.bot.last_poll = time.monotonic()
        return self.bot.verify(Verification.model_validate(payload))

    def cleanup(self):
        now = time.monotonic()
        self.launches = {k: v for k, v in self.launches.items() if v["expires"] > now}

    def launch(self, identity):
        self.cleanup()
        if len(self.launches) >= 2048:
            raise RoomError("Повторите позже.", 503)
        nonce = secrets.token_urlsafe(32)
        self.launches[nonce] = {"identity": identity, "expires": time.monotonic() + 120}
        return nonce

    def consume(self, proof, identity):
        self.cleanup()
        grant = self.launches.get(proof)
        if not grant or grant["identity"] != identity or "user" not in grant:
            raise RoomError(
                "Не удалось подтвердить вход из Telegram. Откройте игру заново через бота.",
                401,
            )
        del self.launches[proof]
        return grant["user"]


def install_serverless(app, cloud, rooms, session, ActionBody, guard):
    async def proxy(name, body, request):
        authorization = request.headers.get("authorization", "")
        if (
            not cloud.enabled
            or not authorization.startswith("TMA ")
            or len(authorization) > 22000
        ):
            raise RoomError("Откройте игру через бота Telegram.", 401)
        try:
            return await asyncio.to_thread(
                post_json,
                urlsplit(cloud.origin),
                "/api/" + name,
                body,
                headers={"Authorization": authorization},
                timeout=12,
            )
        except (OSError, ValueError):
            raise RoomError(
                "Сервис Telegram недоступен. Повторите позже.", 503
            ) from None

    @app.post("/api/session")
    async def proxy_session(body: dict, request: Request):
        return await proxy("session", body, request)

    @app.post("/api/play")
    async def proxy_play(body: dict, request: Request):
        return await proxy("play", body, request)

    @app.get("/api/serverless/config")
    def config():
        return {"enabled": cloud.enabled}

    @app.get("/api/serverless/launch")
    def launch(request: Request, response: Response):
        if not cloud.enabled:
            raise RoomError("Вход через Telegram пока не настроен.", 503)
        return {"challenge": cloud.launch(session(request, response))}

    @app.post("/api/serverless/rpc")
    async def rpc(body: Packet, request: Request):
        if not cloud.key or not hmac.compare_digest(
            request.headers.get("authorization", "").encode(),
            ("Bearer " + cloud.key).encode(),
        ):
            raise RoomError("Доступ запрещён.", 403)
        if body.operation == "status":
            return {
                "revision": REVISION,
                "enabled": cloud.enabled,
                "origin": cloud.origin,
                "moves": cloud.moves,
            }
        if not cloud.enabled:
            raise RoomError("Вход через Telegram пока не настроен.", 503)
        if body.operation == "bot":
            guard.check("tg:" + str(body.user_id), "entry")
            message = {
                "text": body.text,
                "chat": {"type": "private", "id": body.user_id},
                "from": {"id": body.user_id, "language_code": body.name},
            }
            return {"reply": cloud.bot.reply(message)}
        if body.operation == "session":
            cloud.cleanup()
            grant = cloud.launches.get(body.challenge)
            if not grant or "user" in grant:
                raise RoomError("Запрос устарел. Откройте игру заново.", 409)
            grant["user"] = {"id": body.user_id, "name": body.name}
            return {"proof": body.challenge}
        if body.revision != REVISION:
            raise RoomError("Версия игры изменилась. Откройте игру заново.", 409)
        room = rooms.get(body.code)
        async with room.lock:
            rooms.get(body.code)
            side = next(
                (
                    i
                    for i, seat in enumerate(room.seats)
                    if seat.telegram_id == body.user_id
                ),
                None,
            )
            if side is None or room.backend != "serverless" or not room.game:
                raise RoomError("Матч недоступен.", 403)
            if body.operation == "export":
                action = ActionBody.model_validate(body.action)
                if action.version != room.game.version:
                    raise RoomError(
                        "Состояние обновилось. Повторите ход после обновления поля.",
                        409,
                    )
                room.check_action(side)
                receipt = secrets.token_urlsafe(32)
                room.serverless_pending = {
                    "receipt": receipt,
                    "side": side,
                    "version": room.game.version,
                    "expires": time.monotonic() + 20,
                }
                return {
                    "receipt": receipt,
                    "game": dump_game(room.game),
                    "side": side,
                    "action": action.model_dump(exclude={"version"}, exclude_none=True),
                    "version": action.version,
                    "ids": [secrets.token_hex(16) for _ in range(64)],
                }
            previous = getattr(room, "serverless_committed", None)
            if previous and previous == body.receipt:
                return room.view(side)
            pending = getattr(room, "serverless_pending", None)
            if (
                not pending
                or pending["receipt"] != body.receipt
                or pending["side"] != side
                or pending["version"] != room.game.version
                or pending["expires"] < time.monotonic()
            ):
                raise RoomError(
                    "Состояние обновилось. Повторите ход после обновления поля.", 409
                )
            try:
                candidate = load_game(body.game)
                if (
                    candidate.match_id != room.game.match_id
                    or candidate.version != room.game.version + 1
                    or len(candidate.players) != 2
                    or candidate.phase not in {"mulligan", "playing", "finished"}
                    or [(p.name, p.leader) for p in candidate.players]
                    != [(p.name, p.leader) for p in room.game.players]
                ):
                    raise ValueError()
            except (ValueError, TypeError, KeyError):
                raise RoomError("Некорректный ответ игрового сервера.", 503) from None
            room.with_peaks(candidate)
            if candidate.phase == "finished" and room.on_finished:
                await asyncio.to_thread(room.on_finished, room, candidate)
            room.commit(candidate)
            cloud.moves += 1
            room.serverless_committed = body.receipt
            room.serverless_pending = None
            return await room.broadcast(side)

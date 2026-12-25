"""Private RPC between the room owner and the Telegram game service."""

import asyncio
import json
import os
import random
import re
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import urlsplit

from pydantic import TypeAdapter

from frontiers.engine import Game, RuleError, StaleState
from frontiers.rooms import RoomError

MAX_PACKET = 1024 * 1024


@dataclass
class Snapshot(Game):
    """JSON only. The RNG state and both hands must never reach a browser."""

    rng: tuple[int, tuple[int, ...], float | None]


snapshot = TypeAdapter(Snapshot)


def dump_game(game):
    return snapshot.dump_python(
        Snapshot(**{**vars(game), "rng": game.rng.getstate()}), mode="json"
    )


def load_game(data):
    state = snapshot.validate_python(data)
    rng = random.Random()
    rng.setstate(state.rng)
    return Game(**{**vars(state), "rng": rng})


def transport_key():
    key = os.getenv("FRONTIERS_TELEGRAM_SERVICE_KEY", "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", key):
        raise ValueError("Set a private random FRONTIERS_TELEGRAM_SERVICE_KEY")
    return key


def post_json(origin, path, body, *, headers=None, timeout=4):
    # No redirects or environment proxies. Never log the Bot API request path.
    connection = HTTPSConnection if origin.scheme == "https" else HTTPConnection
    client = connection(origin.hostname, origin.port, timeout=timeout)
    try:
        payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
        if len(payload) > MAX_PACKET:
            raise ValueError("Request too large")
        client.request(
            "POST",
            path,
            payload,
            {"Content-Type": "application/json", **(headers or {})},
        )
        response = client.getresponse()
        data = response.read(MAX_PACKET + 1)
        if response.status != 200 or len(data) > MAX_PACKET:
            raise OSError("Service unavailable")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise HTTPException("Invalid response")
        return result
    finally:
        client.close()


class TelegramBackend:
    def __init__(self, url):
        self.origin = urlsplit(url)
        if (
            not self.origin.hostname
            or self.origin.username is not None
            or self.origin.path not in ("", "/")
            or self.origin.query
            or self.origin.fragment
            or not (
                self.origin.scheme == "https"
                or (
                    self.origin.scheme == "http"
                    and self.origin.hostname in {"127.0.0.1", "::1", "telegram-service"}
                )
            )
        ):
            raise ValueError("Use HTTPS or the private Telegram service network")
        self.key = transport_key()

    async def call(self, operation, payload):
        try:
            async with asyncio.timeout(5):
                return await asyncio.to_thread(
                    post_json,
                    self.origin,
                    "/v1/" + operation,
                    payload,
                    headers={"Authorization": "Bearer " + self.key},
                )
        except (OSError, HTTPException, ValueError):
            raise RoomError(
                "Сервис Telegram недоступен. Повторите позже.", 503
            ) from None

    async def verify(self, browser, username, code):
        result = await self.call(
            "verify", {"browser": browser, "username": username.lower(), "code": code}
        )
        if code is None:
            bot, start = result.get("bot", ""), result.get("start", "")
            if re.fullmatch(r"[a-zA-Z0-9_]{5,32}", bot) and re.fullmatch(
                r"[a-zA-Z0-9_-]{32}", start
            ):
                return {"telegram_url": f"https://t.me/{bot}?start={start}"}
        elif result.get("verified") is False:
            raise RoomError(
                "Код неверный или устарел. Проверьте код или запросите новый.", 400
            )
        elif result.get("verified") is True:
            uid = result.get("telegram_id")
            if type(uid) is int and 0 < uid < 2**53:
                return uid
        raise RoomError("Сервис Telegram недоступен. Повторите позже.", 503)

    async def play(self, game, side, action, version):
        if game.version != version:
            raise StaleState(
                "Состояние обновилось. Повторите ход после обновления поля."
            )
        result = await self.call(
            "play",
            {
                "game": dump_game(game),
                "side": side,
                "action": action,
                "version": version,
            },
        )
        if "error" in result:
            raise RuleError(result["error"])
        try:
            candidate = load_game(result["game"])
            if (
                candidate.match_id != game.match_id
                or candidate.version != version + 1
                or len(candidate.players) != 2
                or candidate.phase not in {"mulligan", "playing", "finished"}
                or any(
                    (a.name, a.leader) != (b.name, b.leader)
                    for a, b in zip(game.players, candidate.players)
                )
            ):
                raise ValueError("Mismatched reply")
            return candidate
        except (ValueError, KeyError, TypeError, OverflowError):
            raise RoomError("Некорректный ответ игрового сервера.", 503) from None

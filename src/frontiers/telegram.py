"""Validate Telegram launch data and bind platform identity to an opaque game session."""

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from frontiers.rooms import RoomError

PLATFORM_COOKIE = "frontiers_telegram"
SESSION_TTL = 604800


class TelegramAuth:
    def __init__(self, bot_token: str, proof_key: str = ""):
        self.enabled = bool(bot_token or proof_key)
        self.bot_enabled = bool(bot_token)
        self.key = hmac.digest(b"WebAppData", bot_token.encode(), "sha256")
        self.session_key = hmac.digest((proof_key or bot_token).encode(), b"FrontiersTelegramSession/v1", "sha256")

    def validate(self, init_data: str) -> dict:
        if not self.bot_enabled:
            raise RoomError("Вход через Telegram пока не настроен.", 503)
        try:
            pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True,
                              encoding="utf-8", errors="strict", max_num_fields=32)
            fields = dict(pairs)
            if len(fields) != len(pairs):
                raise ValueError("Duplicate fields")
            signature = fields.pop("hash")
            data = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
            expected = hmac.new(self.key, data.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected.encode(), signature.encode()):
                raise ValueError("Invalid signature")
            age = time.time() - int(fields["auth_date"])
            if not -60 <= age <= 3600:
                raise ValueError("Expired launch")
            user = json.loads(fields["user"])
            if not isinstance(user, dict) or type(user.get("id")) is not int or not 0 < user["id"] < 2**53:
                raise ValueError("Invalid user")
            name = " ".join(str(user.get(key, "")) for key in ("first_name", "last_name"))
            name = "".join(char for char in name if ord(char) >= 32).strip()[:32] or "Игрок"
            return {"id": user["id"], "name": name}
        except (ValueError, KeyError, TypeError, UnicodeError, RecursionError):
            raise RoomError("Не удалось подтвердить вход из Telegram. Откройте игру заново через бота.", 401) from None

    def issue(self, session: str, user_id: int) -> str:
        payload = f"{int(time.time()) + SESSION_TTL}.{user_id}"
        signature = hmac.new(self.session_key, f"{session}:{payload}".encode(), hashlib.sha256).hexdigest()
        return f"{payload}.{signature}"

    def user_id(self, session: str, proof: str) -> int | None:
        if self.enabled and len(proof) <= 128:
            try:
                expiry, user, signature = proof.split(".")
                expected = hmac.new(self.session_key, f"{session}:{expiry}.{user}".encode(), hashlib.sha256).hexdigest()
                if int(expiry) > time.time() and hmac.compare_digest(expected.encode(), signature.encode()):
                    user_id = int(user)
                    if 0 < user_id < 2**53:
                        return user_id
            except (ValueError, UnicodeError):
                pass
        return None

    def platform(self, session: str, proof: str) -> str:
        return "telegram" if self.user_id(session, proof) is not None else "web"

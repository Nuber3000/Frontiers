"""Persistent accounts, owned decks and authoritative Elo results."""

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Path as PathParameter
from fastapi import Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from frontiers.catalog import CATALOG, FACTIONS, LEADERS, faction_allows_card
from frontiers.rooms import RoomError


def label(value, maximum=40):
    value = unicodedata.normalize("NFC", value).strip()
    if (
        not value
        or len(value) > maximum
        or any(unicodedata.category(c).startswith("C") or c in "<>\\" for c in value)
    ):
        raise ValueError("Введите текст без HTML и управляющих символов.")
    return value


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=24, pattern=r"^[A-Za-z0-9_]+$")
    password: str = Field(min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def valid_unicode(cls, value):
        # Preserve password characters exactly, but reject lone surrogate codepoints.
        value.encode("utf-8")
        return value


class Registration(Credentials):
    # New passwords follow the current policy; existing hashes remain usable.
    password: str = Field(min_length=8, max_length=20)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=8, max_length=20)

    @field_validator("current_password", "new_password")
    @classmethod
    def valid_unicode(cls, value):
        value.encode("utf-8")
        return value


class DeckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=40)
    faction: str = Field(max_length=24)
    leader: str = Field(max_length=32)
    cards: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        max_length=60
    )

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        return label(value)

    def checked(self):
        if (
            self.faction not in FACTIONS
            or not FACTIONS[self.faction].get("playable")
            or self.leader not in LEADERS
            or LEADERS[self.leader]["faction"] != self.faction
        ):
            raise RoomError("Неизвестная фракция или лидер.")
        counts = Counter(self.cards)
        for key, count in counts.items():
            card = CATALOG.get(key)
            if (
                not card
                or not card.collectible
                or card.faction not in ("neutral", self.faction)
                or not faction_allows_card(self.faction, card)
                or count
                > FACTIONS[self.faction].get("card_limits", {}).get(key, card.copies)
            ):
                raise RoomError("Колода содержит недоступные карты.")
        # Saved drafts may be incomplete; ready() still checks the full playable deck.
        return self.model_dump()


def deck_revision(payload):
    value = [payload["name"], payload["faction"], payload["leader"], payload["cards"]]
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


class SyncOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(pattern=r"^[0-9a-f]{32}$")
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    type: Literal["put", "delete"]
    base: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None
    deck: DeckBody | None = None


class DeckSyncBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner: str = Field(pattern=r"^[0-9a-f]{32}$")
    operations: list[SyncOperation] = Field(max_length=10)


def password_hash(password, salt):
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=131072,
        r=8,
        p=1,
        dklen=64,
        maxmem=256 * 1024 * 1024,
    )


class Accounts:
    def __init__(self, path=":memory:"):
        if path != ":memory:":
            folder = Path(path).parent
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=2)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.db:
            if self.db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                raise RuntimeError("Unsupported accounts database version")
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,username TEXT UNIQUE NOT NULL,salt BLOB NOT NULL,password BLOB NOT NULL,rating INTEGER NOT NULL DEFAULT 1000,games INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS decks(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS shares(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),digest TEXT NOT NULL,payload TEXT NOT NULL,UNIQUE(user_id,digest));
                CREATE TABLE IF NOT EXISTS results(match_id TEXT PRIMARY KEY,first_id TEXT NOT NULL,second_id TEXT NOT NULL,winner INTEGER);
                CREATE TABLE IF NOT EXISTS rating_changes(match_id TEXT PRIMARY KEY REFERENCES results(match_id),first_before INTEGER NOT NULL,second_before INTEGER NOT NULL,delta INTEGER NOT NULL,recorded_at INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS result_first ON results(first_id);
                CREATE INDEX IF NOT EXISTS result_second ON results(second_id);
                CREATE INDEX IF NOT EXISTS deck_owner ON decks(user_id);
                CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires);
            """)
            self.db.execute("PRAGMA user_version=1")
        if path != ":memory:":
            os.chmod(path, 0o600)

    def user(self, token):
        if not token or len(token) > 128:
            return None
        with self.lock:
            row = self.db.execute(
                "SELECT u.id,u.username,u.rating,u.games FROM users u JOIN sessions s ON s.user_id=u.id WHERE s.token=? AND s.expires>?",
                (hashlib.sha256(token.encode()).hexdigest(), int(time.time())),
            ).fetchone()
        return dict(row) if row else None

    def authenticate(self, username, password, register=False):
        username = username.lower()
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM users WHERE username=?", (username,)
            ).fetchone()
        salt = (
            secrets.token_bytes(16)
            if register
            else (row["salt"] if row else b"\0" * 16)
        )
        computed = password_hash(password, salt)
        if register:
            try:
                with self.lock, self.db:
                    uid = secrets.token_hex(16)
                    self.db.execute(
                        "INSERT INTO users(id,username,salt,password) VALUES(?,?,?,?)",
                        (uid, username, salt, computed),
                    )
            except sqlite3.IntegrityError:
                raise RoomError("Этот логин уже занят.", 409) from None
        else:
            if (
                not hmac.compare_digest(
                    computed, row["password"] if row else b"\0" * 64
                )
                or row is None
            ):
                raise RoomError("Неверный логин или пароль.", 401)
            uid = row["id"]
        token = secrets.token_urlsafe(32)
        with self.lock, self.db:
            self.db.execute(
                "DELETE FROM sessions WHERE expires<=?", (int(time.time()),)
            )
            # Bound persistent login sessions per account.
            self.db.execute(
                "DELETE FROM sessions WHERE token IN (SELECT token FROM sessions WHERE user_id=? ORDER BY expires DESC LIMIT -1 OFFSET 9)",
                (uid,),
            )
            self.db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (
                    hashlib.sha256(token.encode()).hexdigest(),
                    uid,
                    int(time.time()) + 604800,
                ),
            )
        return token, self.user(token)

    def logout(self, token):
        with self.lock, self.db:
            self.db.execute(
                "DELETE FROM sessions WHERE token=?",
                (hashlib.sha256(token.encode()).hexdigest(),),
            )

    def change_password(self, uid, current_password, new_password):
        with self.lock:
            row = self.db.execute(
                "SELECT salt,password FROM users WHERE id=?", (uid,)
            ).fetchone()
        if not row or not hmac.compare_digest(
            password_hash(current_password, row["salt"]), row["password"]
        ):
            raise RoomError("Неверный логин или пароль.", 401)
        salt = secrets.token_bytes(16)
        computed = password_hash(new_password, salt)
        with self.lock, self.db:
            # Compare-and-swap prevents concurrent password changes using an old password.
            if (
                self.db.execute(
                    "UPDATE users SET salt=?,password=? WHERE id=? AND password=?",
                    (salt, computed, uid, row["password"]),
                ).rowcount
                != 1
            ):
                raise RoomError("Пароль уже изменён. Войдите снова.", 409)
            self.db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))

    def decks(self, uid):
        with self.lock:
            return [
                {
                    "id": r["id"],
                    **json.loads(r["payload"]),
                    "revision": deck_revision(json.loads(r["payload"])),
                }
                for r in self.db.execute(
                    "SELECT id,payload FROM decks WHERE user_id=? ORDER BY rowid DESC",
                    (uid,),
                )
            ]

    def save(self, uid, payload, deck_id=None):
        with self.lock, self.db:
            if deck_id:
                if (
                    self.db.execute(
                        "UPDATE decks SET payload=? WHERE id=? AND user_id=?",
                        (json.dumps(payload, ensure_ascii=False), deck_id, uid),
                    ).rowcount
                    != 1
                ):
                    raise RoomError("Колода не найдена.", 404)
            else:
                if (
                    self.db.execute(
                        "SELECT count(*) FROM decks WHERE user_id=?", (uid,)
                    ).fetchone()[0]
                    >= 50
                ):
                    raise RoomError("Можно сохранить до 50 колод.")
                deck_id = secrets.token_hex(16)
                self.db.execute(
                    "INSERT INTO decks VALUES(?,?,?)",
                    (deck_id, uid, json.dumps(payload, ensure_ascii=False)),
                )
        return {"id": deck_id, **payload, "revision": deck_revision(payload)}

    def sync(self, uid, operations):
        # IDs make creation retries idempotent; revisions prevent stale overwrites.
        results = []
        with self.lock, self.db:
            for operation in operations:
                payload = operation.deck.checked() if operation.deck else None
                if operation.type == "put" and payload is None:
                    raise RoomError("Не указан состав колоды.")
                row = self.db.execute(
                    "SELECT user_id,payload FROM decks WHERE id=?", (operation.id,)
                ).fetchone()
                if row and row["user_id"] != uid:
                    raise RoomError("Колода не найдена.", 404)
                current = json.loads(row["payload"]) if row else None
                revision = deck_revision(current) if current else None
                result = {"nonce": operation.nonce, "id": operation.id}
                if (
                    operation.type == "put"
                    and current
                    and revision == deck_revision(payload)
                ):
                    result.update(
                        status="saved",
                        deck={"id": operation.id, **current, "revision": revision},
                    )
                elif operation.type == "delete" and not current:
                    result.update(status="deleted")
                elif operation.base != revision:
                    result.update(
                        status="conflict",
                        server={"id": operation.id, **current, "revision": revision}
                        if current
                        else None,
                    )
                elif operation.type == "delete":
                    self.db.execute(
                        "DELETE FROM decks WHERE id=? AND user_id=?",
                        (operation.id, uid),
                    )
                    result.update(status="deleted")
                else:
                    if (
                        not current
                        and self.db.execute(
                            "SELECT count(*) FROM decks WHERE user_id=?", (uid,)
                        ).fetchone()[0]
                        >= 50
                    ):
                        raise RoomError("Можно сохранить до 50 колод.")
                    self.db.execute(
                        "INSERT INTO decks(id,user_id,payload) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                        (operation.id, uid, json.dumps(payload, ensure_ascii=False)),
                    )
                    result.update(
                        status="saved",
                        deck={
                            "id": operation.id,
                            **payload,
                            "revision": deck_revision(payload),
                        },
                    )
                results.append(result)
            return {"account_id": uid, "results": results, "decks": self.decks(uid)}

    def share(self, uid, deck_id):
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT payload FROM decks WHERE id=? AND user_id=?", (deck_id, uid)
            ).fetchone()
            if not row:
                raise RoomError("Колода не найдена.", 404)
            digest = hashlib.sha256(row["payload"].encode()).hexdigest()
            old = self.db.execute(
                "SELECT id FROM shares WHERE user_id=? AND digest=?", (uid, digest)
            ).fetchone()
            if old:
                return old["id"]
            if (
                self.db.execute(
                    "SELECT count(*) FROM shares WHERE user_id=?", (uid,)
                ).fetchone()[0]
                >= 500
            ):
                raise RoomError("Достигнут лимит опубликованных колод.")
            code = secrets.token_urlsafe(18)
            self.db.execute(
                "INSERT INTO shares VALUES(?,?,?,?)",
                (code, uid, digest, row["payload"]),
            )
            return code

    def rating_history(self, uid):
        # Return only this authenticated player's side, never account IDs or opponents' ratings.
        with self.lock:
            rows = self.db.execute(
                """SELECT r.match_id,0 AS side,c.first_before AS before,c.delta AS delta,c.recorded_at
                   FROM results r JOIN rating_changes c USING(match_id) WHERE r.first_id=?
                   UNION ALL
                   SELECT r.match_id,1 AS side,c.second_before AS before,-c.delta AS delta,c.recorded_at
                   FROM results r JOIN rating_changes c USING(match_id) WHERE r.second_id=?
                   ORDER BY recorded_at DESC,match_id DESC LIMIT 100""",
                (uid, uid),
            ).fetchall()
        return [
            {
                "id": f"{row['match_id']}:{row['side']}",
                "before": row["before"],
                "after": row["before"] + row["delta"],
                "delta": row["delta"],
            }
            for row in rows
        ]

    def result(self, room, game):
        try:
            self._result(room, game)
        except sqlite3.Error:
            raise RoomError(
                "Не удалось сохранить результат. Повторите действие.", 503
            ) from None

    def _result(self, room, game):
        ids = [seat.account_id for seat in room.seats]
        if not room.ranked or not all(ids) or ids[0] == ids[1]:
            return
        with self.lock, self.db:
            if self.db.execute(
                "SELECT 1 FROM results WHERE match_id=?", (game.match_id,)
            ).fetchone():
                return
            rows = [
                self.db.execute(
                    "SELECT rating FROM users WHERE id=?", (uid,)
                ).fetchone()
                for uid in ids
            ]
            if not all(rows):
                raise RoomError("Не удалось сохранить результат.", 503)
            ratings = [row[0] for row in rows]
            expected = 1 / (
                1 + 10 ** max(-300, min(300, (ratings[1] - ratings[0]) / 400))
            )
            actual = 0.5 if game.winner is None else int(game.winner == 0)
            delta = round(24 * (actual - expected))
            self.db.execute(
                "INSERT INTO results VALUES(?,?,?,?)",
                (game.match_id, *ids, game.winner),
            )
            self.db.execute(
                "INSERT INTO rating_changes VALUES(?,?,?,?,?)",
                (game.match_id, *ratings, delta, time.time_ns()),
            )
            for uid, change in zip(ids, (delta, -delta)):
                self.db.execute(
                    "UPDATE users SET rating=rating+?,games=games+1 WHERE id=?",
                    (change, uid),
                )


def install_accounts(app, store, guard, secure, game_session, queue):
    cookie = "__Host-frontiers_account" if secure else "frontiers_account"
    slots = asyncio.Semaphore(2)
    guard.limits["auth"] = (3, 10)

    async def hash_work(function, *args):
        # Reject excess work instead of queueing unbounded memory-heavy hashes.
        # Cancellation must not free a slot while its worker is still hashing.
        if slots.locked():
            raise RoomError("Сервис входа занят. Повторите позже.", 503)
        await slots.acquire()
        task = asyncio.create_task(asyncio.to_thread(function, *args))

        def completed(result):
            slots.release()
            if not result.cancelled():
                result.exception()

        task.add_done_callback(completed)
        return await asyncio.shield(task)

    def current(request, required=False):
        user = store.user(request.cookies.get(cookie, ""))
        if required and user is None:
            raise RoomError("Войдите в аккаунт.", 401)
        return user

    @app.get("/api/account")
    async def account(request: Request):
        return {"user": current(request)}

    @app.get("/api/account/rating-history")
    async def rating_history(request: Request):
        return {"results": store.rating_history(current(request, True)["id"])}

    async def authenticate(body, request, response, register):
        guard.check(request.state.source, "auth")
        try:
            async with asyncio.timeout(10):
                token, user = await hash_work(
                    store.authenticate, body.username, body.password, register
                )
        except TimeoutError:
            raise RoomError("Сервис входа занят. Повторите позже.", 503) from None
        store.logout(request.cookies.get(cookie, ""))
        response.set_cookie(
            cookie,
            token,
            secure=secure,
            httponly=True,
            samesite="none"
            if secure and request.headers.get("x-frontiers-client") == "telegram"
            else "strict",
            max_age=604800,
            path="/",
        )
        queue.cancel(game_session(request, response))
        return {"user": user}

    @app.post("/api/account/register", status_code=201)
    async def register(body: Registration, request: Request, response: Response):
        return await authenticate(body, request, response, True)

    @app.post("/api/account/login")
    async def login(body: Credentials, request: Request, response: Response):
        return await authenticate(body, request, response, False)

    @app.post("/api/account/logout")
    async def logout(request: Request, response: Response):
        store.logout(request.cookies.get(cookie, ""))
        response.delete_cookie(
            cookie, path="/", secure=secure, httponly=True, samesite="strict"
        )
        queue.cancel(game_session(request, response))
        return {"status": "ok"}

    @app.post("/api/account/password")
    async def change_password(
        body: PasswordChange, request: Request, response: Response
    ):
        uid = current(request, True)["id"]
        guard.check(request.state.source, "auth")
        await hash_work(
            store.change_password, uid, body.current_password, body.new_password
        )
        response.delete_cookie(
            cookie, path="/", secure=secure, httponly=True, samesite="strict"
        )
        return {"status": "ok"}

    @app.post("/api/account/deck-sync")
    async def deck_sync(body: DeckSyncBody, request: Request):
        uid = current(request, True)["id"]
        if body.owner != uid:
            raise RoomError("Аккаунт изменился. Войдите снова для синхронизации.", 409)
        return store.sync(uid, body.operations)

    @app.get("/api/account/decks")
    async def decks(request: Request):
        return {"decks": store.decks(current(request, True)["id"])}

    @app.post("/api/account/decks", status_code=201)
    async def save(body: DeckBody, request: Request):
        return store.save(current(request, True)["id"], body.checked())

    @app.post("/api/account/decks/{deck_id}")
    async def update(
        deck_id: Annotated[
            str, PathParameter(pattern=r"^[0-9a-f]{32}$", max_length=32)
        ],
        body: DeckBody,
        request: Request,
    ):
        return store.save(current(request, True)["id"], body.checked(), deck_id)

    @app.post("/api/account/decks/{deck_id}/delete")
    async def delete(
        deck_id: Annotated[
            str, PathParameter(pattern=r"^[0-9a-f]{32}$", max_length=32)
        ],
        request: Request,
    ):
        with store.lock, store.db:
            if (
                store.db.execute(
                    "DELETE FROM decks WHERE id=? AND user_id=?",
                    (deck_id, current(request, True)["id"]),
                ).rowcount
                != 1
            ):
                raise RoomError("Колода не найдена.", 404)
        return {"status": "ok"}

    @app.post("/api/account/decks/{deck_id}/share")
    async def share(
        deck_id: Annotated[
            str, PathParameter(pattern=r"^[0-9a-f]{32}$", max_length=32)
        ],
        request: Request,
    ):
        return {"code": store.share(current(request, True)["id"], deck_id)}

    @app.get("/api/shared-decks/{code}")
    async def shared(code: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{24}", code):
            raise RoomError("Колода не найдена.", 404)
        with store.lock:
            row = store.db.execute(
                "SELECT payload FROM shares WHERE id=?", (code,)
            ).fetchone()
        if not row:
            raise RoomError("Колода не найдена.", 404)
        return DeckBody.model_validate_json(row["payload"]).checked()

    return current

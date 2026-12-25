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


class AccountName(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=24, pattern=r"^[A-Za-z0-9_]+$")


class Credentials(AccountName):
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
    telegram_code: str | None = Field(default=None, pattern=r"^[0-9]{8}$")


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


class MatchHistoryPlayer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=32)
    faction: str = Field(max_length=24)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        return label(value, 32)

    @field_validator("faction")
    @classmethod
    def known_faction(cls, value):
        if not FACTIONS.get(value, {}).get("playable"):
            raise ValueError("Неизвестная фракция.")
        return value


class MatchHistoryRound(BaseModel):
    model_config = ConfigDict(extra="forbid")
    round: int = Field(strict=True, ge=1, le=3)
    scores: list[Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]] = Field(
        min_length=2, max_length=2
    )


class MatchHistoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[0-9a-f]{32}:[01]$", max_length=34)
    finishedAt: int = Field(strict=True, ge=0, le=8_640_000_000_000_000)
    outcome: Literal["victory", "defeat", "draw"]
    players: list[MatchHistoryPlayer] = Field(min_length=2, max_length=2)
    rounds: list[MatchHistoryRound] = Field(max_length=3)
    ranked: Literal[False] | None = None


class MatchHistorySync(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner: str = Field(pattern=r"^[0-9a-f]{32}$")
    entries: list[MatchHistoryEntry] = Field(min_length=1, max_length=10)


def match_outcome(winner, side):
    return "draw" if winner is None else "victory" if winner == side else "defeat"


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


FACTION_GOAL = 100
ACHIEVEMENTS = [
    ("games", 1),
    ("wins", 1),
    ("games", 10),
    ("wins", 5),
    *(("strength", goal) for goal in range(100, 501, 100)),
]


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
                CREATE TABLE IF NOT EXISTS telegram_accounts(user_id TEXT PRIMARY KEY REFERENCES users(id),telegram_id INTEGER UNIQUE NOT NULL);
                CREATE TABLE IF NOT EXISTS friends(user_id TEXT NOT NULL REFERENCES users(id),friend_id TEXT NOT NULL REFERENCES users(id),PRIMARY KEY(user_id,friend_id),CHECK(user_id<>friend_id));
                CREATE TABLE IF NOT EXISTS friendships(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT NOT NULL REFERENCES users(id),
                    recipient TEXT NOT NULL REFERENCES users(id),
                    accepted INTEGER NOT NULL DEFAULT 0,
                    CHECK(sender<>recipient), UNIQUE(sender,recipient));
                CREATE INDEX IF NOT EXISTS friendship_recipient ON friendships(recipient);
                CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS decks(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS shares(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),digest TEXT NOT NULL,payload TEXT NOT NULL,UNIQUE(user_id,digest));
                CREATE TABLE IF NOT EXISTS results(match_id TEXT PRIMARY KEY,first_id TEXT NOT NULL,second_id TEXT NOT NULL,winner INTEGER);
                CREATE TABLE IF NOT EXISTS rating_changes(match_id TEXT PRIMARY KEY REFERENCES results(match_id),first_before INTEGER NOT NULL,second_before INTEGER NOT NULL,delta INTEGER NOT NULL,recorded_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS match_history(user_id TEXT NOT NULL REFERENCES users(id),id TEXT NOT NULL,finished_at INTEGER NOT NULL,summary TEXT NOT NULL,verified INTEGER NOT NULL,PRIMARY KEY(user_id,id));
                CREATE INDEX IF NOT EXISTS match_history_order ON match_history(user_id,finished_at DESC,id DESC);
                CREATE INDEX IF NOT EXISTS leaderboard_rank ON users(rating DESC,username) WHERE games>0;
                CREATE INDEX IF NOT EXISTS result_first ON results(first_id);
                CREATE INDEX IF NOT EXISTS result_second ON results(second_id);
                CREATE INDEX IF NOT EXISTS deck_owner ON decks(user_id);
                CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires);
                CREATE INDEX IF NOT EXISTS session_user_expiry ON sessions(user_id,expires DESC);
            """)
            # Previously only final scores were saved. Never trust client imports.
            if not self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='player_records'"
            ).fetchone():
                self.db.execute("BEGIN")
                self.db.execute("""CREATE TABLE player_records(
                    user_id TEXT PRIMARY KEY REFERENCES users(id),
                    wins INTEGER NOT NULL DEFAULT 0, strength INTEGER NOT NULL DEFAULT 0)""")
                self.db.execute("""INSERT INTO player_records(user_id,wins)
                    SELECT CASE winner WHEN 0 THEN first_id ELSE second_id END AS uid, count(*)
                    FROM results WHERE winner IN (0,1) GROUP BY uid""")
                self.db.execute("""INSERT INTO player_records(user_id,strength)
                    SELECT h.user_id,max(json_extract(r.value,'$.scores[0]'))
                    FROM match_history h,json_each(h.summary,'$.rounds') r
                    WHERE h.verified=1 GROUP BY h.user_id
                    ON CONFLICT(user_id) DO UPDATE SET strength=excluded.strength""")
            if not self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='faction_stats'"
            ).fetchone():
                if not self.db.in_transaction:
                    self.db.execute("BEGIN")
                # A verified summary always lists the account's own side first.
                # Ranked totals are already permanent in users and player_records.
                self.db.execute("""CREATE TABLE faction_stats(
                    user_id TEXT NOT NULL REFERENCES users(id), faction TEXT NOT NULL,
                    games INTEGER NOT NULL, casual_games INTEGER NOT NULL, casual_wins INTEGER NOT NULL,
                    PRIMARY KEY(user_id, faction))""")
                self.db.execute("""CREATE TABLE credited_matches(
                    match_id TEXT PRIMARY KEY) WITHOUT ROWID""")
                self.db.execute("""INSERT INTO credited_matches
                    SELECT DISTINCT substr(id,1,length(id)-2) FROM match_history WHERE verified=1""")
                self.db.execute("""INSERT INTO faction_stats
                    SELECT h.user_id,json_extract(h.summary,'$.players[0].faction'),count(*),
                           sum(r.match_id IS NULL),
                           sum(r.match_id IS NULL AND json_extract(h.summary,'$.outcome')='victory')
                    FROM match_history h LEFT JOIN results r ON r.match_id=substr(h.id,1,length(h.id)-2)
                    WHERE h.verified=1 GROUP BY 1,2""")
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

    def authenticate(self, username, password, register=False, telegram_id=None):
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
                    if (
                        telegram_id is not None
                        and not self.db.execute(
                            "INSERT INTO telegram_accounts VALUES(?,?) ON CONFLICT(telegram_id) DO NOTHING",
                            (uid, telegram_id),
                        ).rowcount
                    ):
                        raise RoomError("Этот Telegram уже привязан к аккаунту.", 409)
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

    def achievements(self, uid):
        # Column names come only from the fixed achievement catalogue.
        totals = ", ".join(f"sum({metric} >= ?)" for metric, _ in ACHIEVEMENTS)
        with self.lock:
            player = self.db.execute(
                """SELECT games,coalesce(wins,0) wins,coalesce(strength,0) strength
                   FROM users LEFT JOIN player_records ON user_id=id WHERE id=?""",
                (uid,),
            ).fetchone()
            population, *counts = self.db.execute(
                f"SELECT count(*), {totals} FROM users LEFT JOIN player_records ON user_id=id",
                [goal for _, goal in ACHIEVEMENTS],
            ).fetchone()
            played = dict(
                self.db.execute(
                    "SELECT faction,games FROM faction_stats WHERE user_id=?", (uid,)
                )
            )
            unlocked = dict(
                self.db.execute(
                    "SELECT faction,count(*) FROM faction_stats WHERE games>=? GROUP BY faction",
                    (FACTION_GOAL,),
                )
            )
        items = [
            {
                "metric": metric,
                "goal": goal,
                "progress": player[metric],
                "percent": round(100 * (count or 0) / population, 2),
            }
            for (metric, goal), count in zip(ACHIEVEMENTS, counts)
        ]
        for key, faction in FACTIONS.items():
            if faction.get("playable"):
                items.append(
                    {
                        "metric": "faction",
                        "faction": key,
                        "goal": FACTION_GOAL,
                        "progress": played.get(key, 0),
                        "percent": round(100 * unlocked.get(key, 0) / population, 2),
                    }
                )
        return {**dict(player), "achievements": items}

    def friend_profile(self, uid, username):
        with self.lock:
            peer = self.db.execute(
                """SELECT u.id,u.username,u.rating FROM users u
                   JOIN friendships f ON (f.sender=? AND f.recipient=u.id)
                                      OR (f.recipient=? AND f.sender=u.id)
                   WHERE u.username=? AND f.accepted=1""",
                (uid, uid, username.lower()),
            ).fetchone()
            if not peer:
                raise RoomError("Профиль доступен только друзьям.", 404)
            return self._profile(peer)

    def leaderboard_profile(self, username):
        with self.lock:
            for peer in self._leaders():
                if peer["username"] == username.lower():
                    return self._profile(peer)
            raise RoomError("Игрок больше не в таблице лидеров.", 404)

    def _profile(self, peer):
        stats = self.achievements(peer["id"])
        casual_games, casual_wins = self.db.execute(
            """SELECT coalesce(sum(casual_games),0),coalesce(sum(casual_wins),0)
               FROM faction_stats WHERE user_id=?""",
            (peer["id"],),
        ).fetchone()
        games = stats["games"] + casual_games
        wins = stats["wins"] + casual_wins
        earned = [
            {
                key: item[key]
                for key in ("metric", "goal", "faction", "percent")
                if key in item
            }
            for item in stats["achievements"]
            if item["progress"] >= item["goal"]
        ]
        return {
            "username": peer["username"],
            "rating": peer["rating"],
            "games": games,
            "win_rate": round(100 * wins / games, 2) if games else None,
            "achievements": earned,
        }

    def _leaders(self):
        return self.db.execute(
            """SELECT id,username,rating FROM users WHERE games>0
               ORDER BY rating DESC,username ASC LIMIT 10"""
        ).fetchall()

    def leaderboard(self):
        with self.lock:
            return [
                {"name": row["username"], "rating": row["rating"]}
                for row in self._leaders()
            ]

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

    def match_history(self, uid):
        with self.lock:
            rows = self.db.execute(
                """SELECT h.summary,r.winner,r.match_id AS rated_id,
                          CASE WHEN r.first_id=h.user_id THEN c.first_before ELSE c.second_before END AS before,
                          CASE WHEN r.first_id=h.user_id THEN c.delta ELSE -c.delta END AS delta
                   FROM match_history h
                   LEFT JOIN results r ON r.match_id=substr(h.id,1,32)
                       AND ((r.first_id=h.user_id AND substr(h.id,-1)='0')
                         OR (r.second_id=h.user_id AND substr(h.id,-1)='1'))
                   LEFT JOIN rating_changes c ON c.match_id=r.match_id
                   WHERE h.user_id=? ORDER BY h.finished_at DESC,h.id DESC LIMIT 100""",
                (uid,),
            ).fetchall()
        items = []
        for row in rows:
            item = json.loads(row["summary"])
            if row["rated_id"]:
                item["ranked"] = True
                item["outcome"] = match_outcome(row["winner"], int(item["id"][-1]))
            if row["delta"] is not None:
                item["rating"] = {
                    "before": row["before"],
                    "after": row["before"] + row["delta"],
                    "delta": row["delta"],
                }
            items.append(item)
        return items

    def _save_history(self, uid, item, verified):
        self.db.execute(
            """INSERT INTO match_history(user_id,id,finished_at,summary,verified) VALUES(?,?,?,?,?)
               ON CONFLICT(user_id,id) DO UPDATE SET finished_at=excluded.finished_at,
                   summary=excluded.summary,verified=excluded.verified
               WHERE excluded.verified=1 AND match_history.verified=0""",
            (
                uid,
                item["id"],
                item["finishedAt"],
                json.dumps(item, ensure_ascii=False),
                verified,
            ),
        )

    def _trim_history(self, uid):
        self.db.execute(
            """DELETE FROM match_history WHERE user_id=? AND id IN (
                   SELECT id FROM match_history WHERE user_id=?
                   ORDER BY finished_at DESC,id DESC LIMIT -1 OFFSET 100)""",
            (uid, uid),
        )

    def import_history(self, uid, entries):
        # Local games and older browser entries are personal notes, never a source of Elo.
        with self.lock, self.db:
            for entry in entries:
                match_id, side = entry.id.split(":")
                rated = self.db.execute(
                    "SELECT first_id,second_id FROM results WHERE match_id=?",
                    (match_id,),
                ).fetchone()
                if rated and rated[int(side)] != uid:
                    continue
                self._save_history(uid, entry.model_dump(), False)
            self._trim_history(uid)
        return self.match_history(uid)

    def result(self, room, game):
        try:
            with self.lock, self.db:
                ids = [seat.account_id for seat in room.seats]
                if not any(ids):
                    return
                # A retry cannot award credit twice, even after history is trimmed.
                if not self.db.execute(
                    "INSERT INTO credited_matches(match_id) VALUES(?) ON CONFLICT DO NOTHING",
                    (game.match_id,),
                ).rowcount:
                    return
                ranked = room.ranked and all(ids) and ids[0] != ids[1]
                if ranked:
                    self._record_rating(ids, game)
                finished_at = time.time_ns() // 1_000_000
                for side, uid in enumerate(ids):
                    if not uid:
                        continue
                    peak = max(
                        [
                            game.peak_scores[side],
                            *(r["scores"][side] for r in game.history),
                        ]
                    )
                    self.db.execute(
                        """INSERT INTO player_records(user_id,strength) VALUES(?,?)
                           ON CONFLICT(user_id) DO UPDATE SET strength=max(strength,excluded.strength)""",
                        (uid, peak),
                    )
                    self.db.execute(
                        """INSERT INTO faction_stats(user_id,faction,games,casual_games,casual_wins)
                           VALUES(?,?,1,?,?) ON CONFLICT(user_id,faction) DO UPDATE SET
                           games=games+1,casual_games=casual_games+excluded.casual_games,
                           casual_wins=casual_wins+excluded.casual_wins""",
                        (
                            uid,
                            LEADERS[game.players[side].leader]["faction"],
                            not ranked,
                            not ranked and game.winner == side,
                        ),
                    )
                    order = (side, 1 - side)
                    self._save_history(
                        uid,
                        {
                            "id": f"{game.match_id}:{side}",
                            "finishedAt": finished_at,
                            "ranked": room.ranked,
                            "outcome": match_outcome(game.winner, side),
                            "players": [
                                {
                                    "name": game.players[i].name,
                                    "faction": LEADERS[game.players[i].leader][
                                        "faction"
                                    ],
                                }
                                for i in order
                            ],
                            "rounds": [
                                {
                                    "round": round["round"],
                                    "scores": [round["scores"][i] for i in order],
                                }
                                for round in game.history
                            ],
                        },
                        True,
                    )
                    self._trim_history(uid)
        except sqlite3.Error:
            raise RoomError(
                "Не удалось сохранить результат. Повторите действие.", 503
            ) from None

    def _record_rating(self, ids, game):
        if self.db.execute(
            "SELECT 1 FROM results WHERE match_id=?", (game.match_id,)
        ).fetchone():
            return
        rows = [
            self.db.execute("SELECT rating FROM users WHERE id=?", (uid,)).fetchone()
            for uid in ids
        ]
        if not all(rows):
            raise RoomError("Не удалось сохранить результат.", 503)
        ratings = [row[0] for row in rows]
        expected = 1 / (1 + 10 ** max(-300, min(300, (ratings[1] - ratings[0]) / 400)))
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
        if game.winner is not None:
            self.db.execute(
                """INSERT INTO player_records(user_id,wins) VALUES(?,1)
                   ON CONFLICT(user_id) DO UPDATE SET wins=wins+1""",
                (ids[game.winner],),
            )
        for uid, change in zip(ids, (delta, -delta)):
            self.db.execute(
                "UPDATE users SET rating=rating+?,games=games+1 WHERE id=?",
                (change, uid),
            )


def install_accounts(
    app, store, guard, secure, game_session, queue, telegram_backend=None
):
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
    def account(request: Request):
        data = {"user": current(request)}
        if telegram_backend:
            data["telegram_required"] = True
        return data

    @app.get("/api/account/profile")
    def own_profile(request: Request):
        with store.lock:
            return store._profile(current(request, True))

    @app.get("/api/account/achievements")
    def achievements(request: Request):
        user = current(request, True)
        return store.achievements(user["id"])

    @app.get("/api/account/rating-history")
    def rating_history(request: Request):
        return {"results": store.rating_history(current(request, True)["id"])}

    @app.get("/api/account/match-history")
    def match_history(request: Request):
        uid = current(request, True)["id"]
        return {"account_id": uid, "results": store.match_history(uid)}

    @app.post("/api/account/match-history")
    def import_match_history(body: MatchHistorySync, request: Request):
        uid = current(request, True)["id"]
        if body.owner != uid:
            raise RoomError("Аккаунт изменился. Войдите снова для синхронизации.", 409)
        return {"account_id": uid, "results": store.import_history(uid, body.entries)}

    async def authenticate(body, request, response, register):
        guard.check(request.state.source, "auth")
        telegram_id = None
        if register and telegram_backend:
            with store.lock:
                if store.db.execute(
                    "SELECT 1 FROM users WHERE username=?", (body.username.lower(),)
                ).fetchone():
                    raise RoomError("Этот логин уже занят.", 409)
            identity = game_session(
                request, response if body.telegram_code is None else None
            )
            browser = hashlib.sha256(("registration:" + identity).encode()).hexdigest()
            proof = await telegram_backend.verify(
                browser, body.username, body.telegram_code
            )
            if body.telegram_code is None:
                response.status_code = 202
                return proof
            telegram_id = proof
        elif register and body.telegram_code is not None:
            raise RoomError("Сервис Telegram недоступен. Повторите позже.", 503)
        try:
            async with asyncio.timeout(10):
                token, user = await hash_work(
                    store.authenticate,
                    body.username,
                    body.password,
                    register,
                    telegram_id,
                )
        except TimeoutError:
            raise RoomError("Сервис входа занят. Повторите позже.", 503) from None
        await asyncio.to_thread(store.logout, request.cookies.get(cookie, ""))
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
        await asyncio.to_thread(store.logout, request.cookies.get(cookie, ""))
        response.delete_cookie(
            cookie, path="/", secure=secure, httponly=True, samesite="strict"
        )
        queue.cancel(game_session(request, response))
        return {"status": "ok"}

    @app.post("/api/account/password")
    async def change_password(
        body: PasswordChange, request: Request, response: Response
    ):
        uid = (await asyncio.to_thread(current, request, True))["id"]
        guard.check(request.state.source, "auth")
        await hash_work(
            store.change_password, uid, body.current_password, body.new_password
        )
        response.delete_cookie(
            cookie, path="/", secure=secure, httponly=True, samesite="strict"
        )
        return {"status": "ok"}

    @app.post("/api/account/deck-sync")
    def deck_sync(body: DeckSyncBody, request: Request):
        uid = current(request, True)["id"]
        if body.owner != uid:
            raise RoomError("Аккаунт изменился. Войдите снова для синхронизации.", 409)
        return store.sync(uid, body.operations)

    @app.get("/api/account/decks")
    def decks(request: Request):
        return {"decks": store.decks(current(request, True)["id"])}

    @app.post("/api/account/decks", status_code=201)
    def save(body: DeckBody, request: Request):
        return store.save(current(request, True)["id"], body.checked())

    @app.post("/api/account/decks/{deck_id}")
    def update(
        deck_id: Annotated[
            str, PathParameter(pattern=r"^[0-9a-f]{32}$", max_length=32)
        ],
        body: DeckBody,
        request: Request,
    ):
        return store.save(current(request, True)["id"], body.checked(), deck_id)

    @app.post("/api/account/decks/{deck_id}/delete")
    def delete(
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
    def share(
        deck_id: Annotated[
            str, PathParameter(pattern=r"^[0-9a-f]{32}$", max_length=32)
        ],
        request: Request,
    ):
        return {"code": store.share(current(request, True)["id"], deck_id)}

    @app.get("/api/shared-decks/{code}")
    def shared(code: str):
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

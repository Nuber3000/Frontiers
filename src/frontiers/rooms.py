"""Комнаты живут в памяти одного процесса; доступ к месту задаёт сессия браузера."""

import asyncio
from collections import deque
from dataclasses import dataclass, field
import hmac
import logging
import secrets
import time

from frontiers.catalog import LEADERS, STARTER_DECK, validate_deck
from frontiers.engine import Game

logger = logging.getLogger("frontiers.rooms")


class RoomError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class Duel:
    link: int
    recipient: str
    sender: str
    expires: float
    declined: bool = False

    def pending(self):
        return not self.declined and time.monotonic() < self.expires


@dataclass
class Seat:
    session: str
    name: str
    leader: str = "sun"
    deck: list[str] = field(default_factory=lambda: list(STARTER_DECK))
    ready: bool = False
    account_id: str | None = None
    telegram_id: int | None = None


@dataclass
class Room:
    code: str
    seats: list[Seat]
    game: Game | None = None
    revision: int = 0
    source: str = ""
    ranked: bool = False
    backend: str = "primary"
    duel: Duel | None = field(default=None, repr=False)
    on_finished: object = field(default=None, repr=False)
    waiting_since: float = field(default_factory=lambda: time.monotonic())
    waiting_ttl: float = 0
    touched: float = field(default_factory=time.monotonic)
    disconnected_at: float | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    outboxes: dict = field(default_factory=dict, repr=False)
    connections: dict = field(default_factory=lambda: {0: set(), 1: set()})
    action_times: dict = field(default_factory=lambda: {0: deque(), 1: deque()})

    @property
    def waiting_expired(self):
        return (self.waiting_ttl > 0 and (self.game is None or self.game.phase == "finished")
                and time.monotonic() - self.waiting_since >= self.waiting_ttl)

    def ensure_alive(self):
        if self.waiting_expired:
            raise RoomError("Время ожидания комнаты истекло. Создайте новую комнату.", 404)

    def member(self, session: str) -> int:
        self.ensure_alive()
        for index, seat in enumerate(self.seats):
            if hmac.compare_digest(seat.session, session):
                return index
        raise RoomError("Это место принадлежит другой сессии браузера. Войдите по приглашению.", 403)

    def changed(self) -> None:
        self.revision += 1
        self.touched = time.monotonic()

    @property
    def online(self) -> bool:
        return any(self.connections.values())

    def connect(self, side: int, socket) -> None:
        self.connections[side].add(socket)
        self.disconnected_at = None
        self.touched = time.monotonic()

    def disconnect(self, side: int, socket) -> None:
        if socket not in self.connections[side]:
            return
        self.connections[side].discard(socket)
        writer = self.outboxes.pop(socket, None)
        if writer and writer[1] is not asyncio.current_task():
            writer[1].cancel()
        if not self.online:
            self.disconnected_at = time.monotonic()

    def join(self, session: str, name: str, *, account_id: str | None = None) -> int:
        self.ensure_alive()
        for index, seat in enumerate(self.seats):
            if hmac.compare_digest(seat.session, session):
                return index
        if account_id and any(seat.account_id==account_id for seat in self.seats):
            raise RoomError("Нельзя занять оба места одним аккаунтом.",409)
        if len(self.seats) == 2:
            raise RoomError("В комнате уже два игрока.", 409)
        self.seats.append(Seat(session, name, account_id=account_id))
        self.changed()
        return 1

    def set_ready(self, side: int, leader: str, deck: list[str], ready: bool) -> None:
        self.ensure_alive()
        if self.game and self.game.phase != "finished":
            raise RoomError("Во время матча нельзя менять колоду.", 409)
        validate_deck(deck, leader)
        seat = self.seats[side]
        seat.leader, seat.deck, seat.ready = leader, list(deck), ready
        if len(self.seats) == 2 and all(seat.ready for seat in self.seats):
            self.game = Game.create([seat.name for seat in self.seats],
                                    [seat.deck for seat in self.seats],
                                    [seat.leader for seat in self.seats])
            for seat in self.seats:
                seat.ready = False
        self.changed()

    def apply(self, side: int, action: dict, version: int) -> None:
        candidate = self.prepare(side, action, version)
        if candidate.phase == "finished" and self.on_finished:
            self.on_finished(self, candidate)
        self.commit(candidate)

    def prepare(self, side: int, action: dict, version: int) -> Game:
        self.check_action(side)
        return self.with_peaks(self.game.act(side, action, version))

    def check_action(self, side: int) -> None:
        self.ensure_alive()
        if not self.game:
            raise RoomError("Сначала оба игрока должны подтвердить готовность.", 409)
        now = time.monotonic()
        times = self.action_times[side]
        while times and times[0] < now - 10:
            times.popleft()
        if len(times) >= 180:
            raise RoomError("Слишком много команд. Подождите несколько секунд.", 429)
        times.append(now)

    def with_peaks(self, candidate: Game) -> Game:
        # Keep peaks even when weather or executions later reduce the score.
        if self.on_finished:
            candidate.peak_scores = tuple(
                max(previous, candidate.total(index))
                for index, previous in enumerate(candidate.peak_scores)
            )
        return candidate

    def commit(self, candidate: Game) -> None:
        self.game = candidate
        if self.game.phase == "finished":
            self.waiting_since = time.monotonic()
        self.changed()

    def view(self, side: int) -> dict:
        duel = self.duel if len(self.seats) == 1 else None
        invitation = None
        if duel:
            invitation = "waiting" if duel.pending() else "expired"
            if duel.declined:
                invitation = "declined"
        return {
            "duel": invitation,
            "code": self.code, "me": side, "revision": self.revision, "ranked": self.ranked, "backend": self.backend,
            "duel_seconds": max(0, duel.expires - time.monotonic()) if duel else None,
            "waiting_seconds": max(0, int(self.waiting_ttl - (time.monotonic() - self.waiting_since)))
                               if self.waiting_ttl and (self.game is None or self.game.phase == "finished") else None,
            "seats": [{"name": seat.name, "leader": seat.leader, "faction": LEADERS[seat.leader]["faction"], "ready": seat.ready,
                       "online": bool(self.connections[index])}
                      for index, seat in enumerate(self.seats)],
            "my_deck": list(self.seats[side].deck),
            "my_leader": self.seats[side].leader,
            "game": self.game.view(side) if self.game else None,
        }

    def send(self, side, socket, message):
        if socket not in self.connections[side]:
            return
        if socket not in self.outboxes:
            pending = deque([message])
            self.outboxes[socket] = pending, asyncio.create_task(self._flush(side, socket, pending))
            return
        pending, _ = self.outboxes[socket]
        # Bound memory for stalled tabs. Reconnect gives them a fresh snapshot.
        if len(pending) >= 16:
            pending.clear()
            pending.append(None)
        elif pending[0] is not None:
            pending.append(message)

    async def _flush(self, side, socket, pending):
        try:
            while pending:
                message = pending[0]
                if message is None:
                    break
                await asyncio.wait_for(socket.send_json(message), 3)
                if pending[0] is not None:
                    pending.popleft()
            else:
                return
        except Exception:
            logger.debug("WebSocket send failed", exc_info=True)
        finally:
            self.outboxes.pop(socket, None)
        self.disconnect(side, socket)
        try:
            await asyncio.wait_for(socket.close(code=1011), 2)
        except Exception:
            pass

    async def broadcast(self, reply_side=None):
        # Snapshot under the room lock. Each socket drains its own FIFO outside it.
        reply = None
        for side, sockets in self.connections.items():
            if not sockets and side != reply_side:
                continue
            state = self.view(side)
            if side == reply_side:
                reply = state
            for socket in sockets:
                self.send(side, socket, {"type": "state", "state": state})
        return reply


class RoomStore:
    def __init__(self, max_rooms: int = 128, waiting_ttl: float = 900,
                 match_ttl: float = 86400, disconnected_ttl: float = 120):
        self.rooms: dict[str, Room] = {}
        if max_rooms < 1 or waiting_ttl <= 0 or match_ttl <= 0 or disconnected_ttl <= 0:
            raise ValueError("Лимиты комнат и время хранения должны быть положительными.")
        self.max_rooms = max_rooms
        self.waiting_ttl = waiting_ttl
        self.match_ttl = match_ttl
        self.disconnected_ttl = disconnected_ttl
        self.expired_waiting = 0
        self.on_finished = None

    @property
    def online_count(self) -> int:
        return sum(room.online for room in self.rooms.values())

    def can_host(self, session: str) -> bool:
        return sum(room.seats[0].session == session for room in self.rooms.values()) < 8

    def create(self, session: str, name: str, *, source: str = "", account_id: str | None = None) -> Room:
        if len(self.rooms) >= self.max_rooms:
            raise RoomError("Сервер заполнен. Попробуйте создать комнату позже.", 503)
        if not self.can_host(session):
            raise RoomError("Вы уже создали несколько комнат. Используйте существующее приглашение.", 429)
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        while True:
            code = "".join(secrets.choice(alphabet) for _ in range(8))
            if code not in self.rooms:
                break
        room = Room(code, [Seat(session, name, account_id=account_id)], source=source, waiting_ttl=self.waiting_ttl, on_finished=self.on_finished)
        self.rooms[code] = room
        return room

    def get(self, code: str) -> Room:
        room = self.rooms.get(code.strip().upper())
        if room is None:
            raise RoomError("Комната не найдена или уже удалена. Создайте новое приглашение.", 404)
        room.ensure_alive()
        return room

    async def cleanup(self) -> int:
        now = time.monotonic()
        removed = 0
        closing = []
        for code, room in tuple(self.rooms.items()):
            # A slow broadcast in one room must not delay cleanup or creation elsewhere.
            if room.lock.locked():
                continue
            async with room.lock:
                if room.waiting_expired:
                    self.rooms.pop(code, None)
                    self.expired_waiting += 1
                    removed += 1
                    closing.extend(socket for sockets in room.connections.values() for socket in sockets)
                    continue
                if room.online:
                    continue
                ttl = min(self.disconnected_ttl,
                          self.match_ttl if room.game and room.game.phase != "finished" else self.waiting_ttl)
                last_activity = max(room.touched, room.disconnected_at
                                    if room.disconnected_at is not None else room.touched)
                if now - last_activity <= ttl:
                    continue
                self.rooms.pop(code, None)
                removed += 1
        if closing:
            async def close_expired(socket):
                try:
                    await asyncio.wait_for(socket.close(code=1008, reason="Waiting room expired"), 2)
                except Exception:
                    pass
            await asyncio.gather(*(close_expired(socket) for socket in closing))
        if removed:
            logger.info("Удалено неактивных комнат: %s; осталось: %s", removed, len(self.rooms))
        return removed

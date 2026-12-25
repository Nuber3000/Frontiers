"""FIFO matchmaking for the same server process that owns the rooms."""

from dataclasses import dataclass
import time
import math

from frontiers.rooms import Room, RoomError, RoomStore


@dataclass
class Search:
    name: str
    expires_at: float
    room: Room | None = None
    platform: str = "web"
    started_at: float = 0
    source: str = ""
    account_id: str | None = None
    telegram_id: int | None = None


class Matchmaking:
    WAITING_TTL = 20
    MATCHED_TTL = 60
    MAX_SEARCHES = 256

    def __init__(self, rooms: RoomStore, platform_wait: float = 10, *, telegram_worker=False):
        if not math.isfinite(platform_wait) or platform_wait < 0:
            raise ValueError("Platform wait must be finite and nonnegative")
        self.platform_wait = platform_wait
        self.telegram_worker = telegram_worker
        self.rooms = rooms
        self.searches: dict[str, Search] = {}

    def cleanup(self) -> None:
        now = time.monotonic()
        for session, search in tuple(self.searches.items()):
            if search.expires_at <= now or (
                search.room is not None and (self.rooms.rooms.get(search.room.code) is not search.room or search.room.waiting_expired)
            ):
                del self.searches[session]

    def start(self, session: str, name: str, *, platform: str = "web", source: str = "", account_id: str | None = None, telegram_id: int | None = None, admit=None) -> dict:
        if platform not in {"web", "telegram"}:
            raise ValueError("Unknown platform")
        self.cleanup()
        if account_id and any(other.account_id==account_id and key!=session for key,other in self.searches.items()):
            raise RoomError("Поиск этого аккаунта уже открыт в другой вкладке.",409)
        if session not in self.searches:
            if admit is not None:
                admit()
            if len(self.searches) >= self.MAX_SEARCHES:
                raise RoomError("Очередь поиска заполнена. Попробуйте позже.", 503)
            now = time.monotonic()
            self.searches[session] = Search(name, now + self.WAITING_TTL, platform=platform, started_at=now, source=source, account_id=account_id, telegram_id=telegram_id)
        return self._status(session)

    def status(self, session: str) -> dict:
        self.cleanup()
        return self._status(session)

    def _status(self, session: str) -> dict:
        search = self.searches.get(session)
        if search and search.room is None:
            search.expires_at = time.monotonic() + self.WAITING_TTL
            self._pair()
        return self._result(session)

    def cancel(self, session: str) -> dict:
        self.cleanup()
        search = self.searches.get(session)
        if search and search.room is None:
            del self.searches[session]
        return self._result(session)

    def arrived(self, session: str, room: Room) -> None:
        search = self.searches.get(session)
        if search and search.room is room:
            del self.searches[session]

    def _result(self, session: str) -> dict:
        search = self.searches.get(session)
        if search is None:
            return {"status": "idle"}
        if search.room is None:
            return {"status": "waiting", "platform": search.platform,
                    "scope": "all" if time.monotonic() - search.started_at >= self.platform_wait else "platform"}
        return {"status": "matched", "backend": search.room.backend, "room": search.room.view(search.room.member(session))}

    def _pair(self) -> None:
        # Called synchronously without awaits in the one owning event loop:
        # choosing a pair and assigning its room is one indivisible operation.
        waiting = [(session, search) for session, search in self.searches.items() if search.room is None]
        now = time.monotonic()
        while len(waiting) >= 2 and len(self.rooms.rooms) < self.rooms.max_rooms:
            pair = self._first_pair(waiting, now)
            if pair is None:
                return
            host_index, guest_index = pair
            host, first = waiting[host_index]
            guest, second = waiting[guest_index]
            room = self.rooms.create(host, first.name, source=first.source, account_id=first.account_id)
            room.join(guest, second.name, account_id=second.account_id)
            if self.telegram_worker and first.platform == second.platform == "telegram":
                room.backend = self.telegram_worker if isinstance(self.telegram_worker, str) else "telegram"
                room.seats[0].telegram_id = first.telegram_id
                room.seats[1].telegram_id = second.telegram_id
            room.ranked=bool(first.account_id and second.account_id and first.account_id!=second.account_id)
            first.room = second.room = room
            first.expires_at = second.expires_at = now + self.MATCHED_TTL
            waiting = [item for index, item in enumerate(waiting) if index not in pair]

    def _first_pair(self, waiting, now):
        # FIFO within each priority. Keep the first cross-platform fallback.
        fallback = None
        available = {}

        def can_host(session):
            if session not in available:
                available[session] = self.rooms.can_host(session)
            return available[session]

        for i, (a, first) in enumerate(waiting):
            for j in range(i + 1, len(waiting)):
                b, second = waiting[j]
                if first.account_id and first.account_id == second.account_id:
                    continue
                if first.telegram_id and first.telegram_id == second.telegram_id:
                    continue
                same = first.platform == second.platform
                if not same and (fallback or now - max(first.started_at, second.started_at) < self.platform_wait):
                    continue
                if can_host(a):
                    pair = i, j
                elif can_host(b):
                    pair = j, i
                else:
                    continue
                if same:
                    return pair
                fallback = pair
        return fallback

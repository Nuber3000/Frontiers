"""Private contacts, explicit friendships and account-bound friendly rooms."""

import asyncio
import time
from typing import Annotated, Literal

from fastapi import Path, Request, Response

from frontiers.accounts import AccountName
from frontiers.rooms import Duel, RoomError

ONLINE_SECONDS = 45
INVITE_SECONDS = 120
ProfileName = Annotated[
    str, Path(min_length=3, max_length=24, pattern=r"^[A-Za-z0-9_]+$")
]


def links(db, uid):
    return db.execute(
        """SELECT f.id, u.id AS peer, u.username, f.accepted, f.sender
           FROM friendships f JOIN users u ON u.id=CASE WHEN f.sender=? THEN f.recipient ELSE f.sender END
           WHERE f.sender=? OR f.recipient=? ORDER BY u.username""",
        (uid, uid, uid),
    ).fetchall()


def change(store, uid, username, action):
    with store.lock, store.db:
        db = store.db
        peer = db.execute(
            "SELECT id FROM users WHERE username=?", (username.lower(),)
        ).fetchone()
        if not peer or peer[0] == uid:
            raise RoomError("Укажите имя другого аккаунта.", 404)
        other = peer[0]
        pair = (uid, other, other, uid)
        link = db.execute(
            """SELECT * FROM friendships WHERE (sender=? AND recipient=?)
               OR (sender=? AND recipient=?)""",
            pair,
        ).fetchone()
        if action == "request":
            if link:
                if link["sender"] == uid and not link["accepted"]:
                    return
                raise RoomError("Проверьте список друзей и входящие заявки.", 409)
            for person in (uid, other):
                if (
                    db.execute(
                        "SELECT count(*) FROM friendships WHERE sender=? OR recipient=?",
                        (person, person),
                    ).fetchone()[0]
                    >= 100
                ):
                    raise RoomError("Достигнут лимит друзей и заявок.", 409)
            db.execute(
                "INSERT INTO friendships(sender,recipient) VALUES(?,?)", (uid, other)
            )
        elif action == "accept":
            if not link or link["recipient"] != uid or link["accepted"]:
                raise RoomError("Заявка на дружбу не найдена.", 404)
            db.execute("UPDATE friendships SET accepted=1 WHERE id=?", (link["id"],))
        elif action == "remove" and link:
            db.execute("DELETE FROM friendships WHERE id=?", (link["id"],))
        # The old one-way list stays private until its owner chooses to send a request.
        db.execute("DELETE FROM friends WHERE user_id=? AND friend_id=?", (uid, other))


def contacts(store, uid):
    with store.lock:
        rows = links(store.db, uid)
        saved = store.db.execute(
            """SELECT u.username FROM friends f JOIN users u ON u.id=f.friend_id
               WHERE f.user_id=? ORDER BY u.username""",
            (uid,),
        ).fetchall()
    active = {r["username"] for r in rows}
    return rows, [r[0] for r in saved if r[0] not in active]


def install_social(app, store, rooms, current, session, admit):
    # Rooms and short-lived presence belong to the same server process.
    seen = {}
    next_cleanup = 0

    async def account(request):
        return await asyncio.to_thread(current, request, True)

    async def snapshot(user):
        nonlocal next_cleanup
        uid = user["id"]
        rows, saved = await asyncio.to_thread(contacts, store, uid)
        now = time.monotonic()
        if now >= next_cleanup:
            for peer, deadline in list(seen.items()):
                if deadline <= now:
                    del seen[peer]
            next_cleanup = now + ONLINE_SECONDS
        seen[uid] = now + ONLINE_SECONDS
        data = {
            "friends": [],
            "incoming": [],
            "outgoing": [],
            "saved": saved,
            "invites": [],
        }
        accepted = set()
        for row in rows:
            if row["accepted"]:
                accepted.add(row["id"])
                data["friends"].append(
                    {"name": row["username"], "online": seen.get(row["peer"], 0) > now}
                )
            else:
                data["outgoing" if row["sender"] == uid else "incoming"].append(
                    row["username"]
                )
        for room in rooms.rooms.values():
            duel = room.duel
            if (
                duel
                and duel.recipient == uid
                and duel.link in accepted
                and duel.pending()
                and len(room.seats) == 1
                and room.online
                and not room.waiting_expired
            ):
                data["invites"].append({"name": duel.sender, "code": room.code})
        return data

    @app.get("/api/account/friends")
    async def friends(request: Request):
        return await snapshot(await account(request))

    @app.get("/api/account/friends/{username}/profile")
    def profile(request: Request, username: ProfileName):
        return store.friend_profile(current(request, True)["id"], username)

    @app.get("/api/leaderboard/{username}/profile")
    def leaderboard_profile(username: ProfileName):
        return store.leaderboard_profile(username)

    @app.post("/api/account/friends")
    async def send(body: AccountName, request: Request):
        user = await account(request)
        await asyncio.to_thread(change, store, user["id"], body.username, "request")
        return await snapshot(user)

    @app.post("/api/account/friends/{action}")
    async def respond(
        action: Literal["accept", "remove"], body: AccountName, request: Request
    ):
        user = await account(request)
        await asyncio.to_thread(change, store, user["id"], body.username, action)
        return await snapshot(user)

    @app.post("/api/account/duels", status_code=201)
    async def invite(body: AccountName, request: Request, response: Response):
        user = await account(request)
        rows, _ = await asyncio.to_thread(contacts, store, user["id"])
        link = next(
            (
                r
                for r in rows
                if r["accepted"] and r["username"] == body.username.lower()
            ),
            None,
        )
        if not link:
            raise RoomError("Приглашать можно только друзей.", 403)
        if seen.get(link["peer"], 0) <= time.monotonic():
            raise RoomError("Друг сейчас не в сети.", 409)
        await rooms.cleanup()
        identity = session(request, response)
        admit(request, identity, "create")
        if any(
            r.duel
            and r.duel.link == link["id"]
            and r.duel.pending()
            and len(r.seats) == 1
            and r.online
            for r in rooms.rooms.values()
        ):
            raise RoomError("Приглашение на дуэль уже отправлено.", 409)
        room = rooms.create(
            identity,
            user["username"],
            source=request.state.source,
            account_id=user["id"],
        )
        room.duel = Duel(
            link["id"],
            link["peer"],
            user["username"],
            time.monotonic() + INVITE_SECONDS,
        )
        return room.view(0)

    @app.post("/api/account/duels/{code}/decline")
    async def decline(code: str, body: AccountName, request: Request):
        user = await account(request)
        room = rooms.get(code)
        async with room.lock:
            if (
                not room.duel
                or room.duel.recipient != user["id"]
                or room.duel.sender != body.username.lower()
                or not room.duel.pending()
                or len(room.seats) != 1
            ):
                raise RoomError("Приглашение недоступно.", 403)
            room.duel.declined = True
            room.changed()
            await room.broadcast()
        return await snapshot(user)


def can_join(store, room, uid):
    duel = room.duel
    if not uid or uid != duel.recipient or not duel.pending() or not room.online:
        return False
    with store.lock:
        return bool(
            store.db.execute(
                "SELECT 1 FROM friendships WHERE id=? AND accepted=1", (duel.link,)
            ).fetchone()
        )

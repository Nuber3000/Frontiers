"""Persistence, authorization, input boundaries and authoritative rating."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from frontiers.accounts import Accounts, password_hash
from frontiers.app import create_app
from frontiers.catalog import STARTER_DECK
from frontiers.engine import Game
from frontiers.matchmaking import Matchmaking
from frontiers.rooms import RoomError, RoomStore

PASSWORD = "safe '\\<🌍> pass!"
DECK = {
    "name": "O'Brien",
    "leader": "sun",
    "faction": "burgundy",
    "cards": list(STARTER_DECK),
}


def completed_game(match_id, winner):
    game = Game.create(
        ["First", "Second"], [STARTER_DECK, STARTER_DECK], ["sun", "sun"]
    )
    game.match_id, game.winner, game.phase = match_id, winner, "finished"
    return game


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temporary.name) / "accounts.sqlite3")
        self.app = create_app(account_path=self.path)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.app.state.accounts.db.close()
        self.temporary.cleanup()

    def register(self, client, name):
        response = client.post(
            "/api/account/register", json={"username": name, "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["user"]

    def test_friend_requests_consent_duel_and_removal(self):
        path = "/api/account/friends"
        duels = "/api/account/duels"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.app.state.abuse.limits["create"] = (10, 10)
        owner = self.register(self.client, "owner")
        with (
            TestClient(self.app, client=("198.51.100.9", 1)) as friend,
            TestClient(self.app) as guest,
        ):
            peer = self.register(friend, "friend")
            sender = {"username": "owner"}
            target = {"username": "Friend"}
            store = self.app.state.accounts
            with store.lock, store.db:
                store.db.execute(
                    "INSERT INTO friends VALUES (?,?)", (owner["id"], peer["id"])
                )
            self.assertEqual(self.client.get(path).json()["saved"], ["friend"])
            self.assertEqual(friend.get(path).json()["incoming"], [])
            self.assertEqual(self.client.post(path, json=sender).status_code, 404)
            self.assertEqual(
                self.client.post(path, json={"username": "<img>"}).status_code, 422
            )
            for _ in range(2):
                response = self.client.post(path, json=target).json()
                self.assertEqual(response["outgoing"], ["friend"])
                self.assertEqual(response["friends"], [])
            self.assertEqual(friend.get(path).json()["incoming"], ["owner"])
            self.assertEqual(
                self.client.post(path + "/accept", json=target).status_code, 404
            )
            self.assertEqual(self.client.post(duels, json=target).status_code, 403)
            self.assertEqual(
                friend.post(path + "/remove", json=sender).json()["incoming"], []
            )
            self.assertEqual(self.client.get(path).json()["outgoing"], [])
            self.client.post(path, json=target)
            data = friend.post(path + "/accept", json=sender).json()
            self.assertEqual(data["friends"], [{"name": "owner", "online": True}])
            self.assertEqual(
                self.client.get(path).json()["friends"],
                [{"name": "friend", "online": True}],
            )
            with patch("frontiers.social.time") as clock:
                clock.monotonic.return_value = 10**12
                self.assertFalse(self.client.get(path).json()["friends"][0]["online"])
                self.assertEqual(self.client.post(duels, json=target).status_code, 409)
            friend.get(path)
            for action in ("decline", "expire", "play", "unfriend"):
                response = self.client.post(duels, json=target)
                self.assertEqual(response.status_code, 201, response.text)
                code = response.json()["code"]
                join = f"/api/rooms/{code}/join"
                with self.client.websocket_connect(f"/ws/rooms/{code}") as ws:
                    ws.receive_json()
                    self.assertEqual(
                        friend.get(path).json()["invites"],
                        [{"name": "owner", "code": code}],
                    )
                    self.assertEqual(
                        guest.post(join, json={"name": "intruder"}).status_code, 403
                    )
                    if action == "decline":
                        self.assertEqual(
                            friend.post(f"{duels}/{code}/decline", json=sender).json()[
                                "invites"
                            ],
                            [],
                        )
                        self.assertEqual(
                            self.app.state.rooms.get(code).view(0)["duel"], "declined"
                        )
                    elif action == "expire":
                        self.app.state.rooms.get(code).duel.expires = 0
                    elif action == "unfriend":
                        friend.post(path + "/remove", json=sender)
                        self.assertEqual(self.client.get(path).json()["friends"], [])
                    joined = friend.post(join, json={"name": "friend"})
                    if action == "play":
                        self.assertEqual(joined.status_code, 200)
                        self.assertFalse(joined.json()["ranked"])
                        self.assertEqual(joined.json()["me"], 1)
                    else:
                        self.assertEqual(joined.status_code, 403)
                    self.assertEqual(friend.get(path).json()["invites"], [])

    def test_strength_peak_survives_execution_then_concession(self):
        from test_engine import fixture, put

        uid = self.register(self.client, "peak")["id"]
        room = self.app.state.rooms.create("owner", "Peak", account_id=uid)
        room.join("peer", "Other")
        room.game = fixture(["knight"], ["scorch"])
        for _ in range(19):
            put(room.game, 0, "knight")
        card = room.game.players[0].hand[0]
        room.apply(0, {"type": "play", "card_id": card.id, "row": "melee"}, 0)
        self.assertEqual(room.game.total(0), 100)
        scorch = room.game.players[1].hand[0]
        room.apply(1, {"type": "play", "card_id": scorch.id}, 1)
        self.assertEqual(room.game.total(0), 0)
        room.apply(0, {"type": "concede"}, 2)
        self.assertEqual(self.app.state.accounts.achievements(uid)["strength"], 100)

    def test_achievement_peaks_percentages_and_legacy_history(self):
        path = "/api/account/achievements"
        self.assertEqual(self.client.get(path).status_code, 401)
        uid = self.register(self.client, "scores")["id"]
        store = self.app.state.accounts
        peer = store.authenticate("other", PASSWORD, True)[1]["id"]
        room = SimpleNamespace(
            ranked=True, seats=[SimpleNamespace(account_id=i) for i in (uid, peer)]
        )
        game = completed_game("c" * 32, 0)
        game.history = [
            {"round": 1, "scores": [200, 99]},
            {"round": 2, "scores": [101, 20]},
        ]
        game.peak_scores = (400, 99)
        store.result(room, game)
        store.result(room, game)
        stats = self.client.get(path).json()
        self.assertEqual(
            (stats["games"], stats["wins"], stats["strength"]), (1, 1, 400)
        )
        self.assertEqual(len(stats["achievements"]), 14)
        self.assertEqual(
            [a["percent"] for a in stats["achievements"] if a["metric"] != "faction"],
            [100, 50, 0, 0, 50, 50, 50, 50, 0],
        )
        room.ranked = False
        game = completed_game("d" * 32, 1)
        game.history = [{"round": 1, "scores": [500, 100]}]
        store.result(room, game)
        self.assertEqual(store.achievements(peer)["wins"], 0)
        self.assertEqual(store.achievements(peer)["achievements"][4]["percent"], 100)
        self.assertEqual(store.achievements(uid)["achievements"][8]["percent"], 50)
        with store.lock, store.db:
            store.db.execute("DROP TABLE player_records")
            store.db.execute("DROP TABLE faction_stats")
            store.db.execute("DROP TABLE credited_matches")
            store.db.execute(
                "UPDATE match_history SET verified=0 WHERE id=?", ("d" * 32 + ":0",)
            )
        upgraded = Accounts(self.path)
        try:
            self.assertEqual(upgraded.achievements(uid)["strength"], 200)
            self.assertEqual(upgraded.achievements(uid)["wins"], 1)
            self.assertEqual(upgraded.achievements(peer)["strength"], 100)
            # Ignore imports and count the ranked match only once.
            self.assertEqual(
                [
                    tuple(row)
                    for row in upgraded.db.execute(
                        "SELECT games,casual_games,casual_wins FROM faction_stats ORDER BY games"
                    )
                ],
                [(1, 0, 0), (2, 1, 1)],
            )
        finally:
            upgraded.db.close()

    def test_friend_profile_requires_consent_and_only_shows_earned_achievements(self):
        path = "/api/account/friends"
        profile = path + "/Other/profile"
        self.assertEqual(self.client.get(profile).status_code, 401)
        owner = self.register(self.client, "viewer")
        with TestClient(self.app, client=("198.51.100.8", 1)) as friend:
            peer = self.register(friend, "other")
            self.assertEqual(self.client.get(profile).status_code, 404)
            self.client.post(path, json={"username": "other"})
            self.assertEqual(self.client.get(profile).status_code, 404)
            friend.post(path + "/accept", json={"username": "viewer"})
            self.assertEqual(
                self.client.get(profile).json(),
                {
                    "username": "other",
                    "games": 0,
                    "win_rate": None,
                    "rating": 1000,
                    "achievements": [],
                },
            )
            room = SimpleNamespace(
                ranked=True,
                seats=[SimpleNamespace(account_id=i["id"]) for i in (owner, peer)],
            )
            store = self.app.state.accounts
            store.result(room, completed_game("1" * 32, 1))
            room.ranked = False
            store.result(room, completed_game("2" * 32, None))
            store.result(room, completed_game("3" * 32, 1))
            response = self.client.get(profile)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(
                response.json(),
                {
                    "username": "other",
                    "games": 3,
                    "win_rate": 66.67,
                    "rating": 1012,
                    "achievements": [
                        {"metric": "games", "goal": 1, "percent": 100},
                        {"metric": "wins", "goal": 1, "percent": 50},
                    ],
                },
            )
            friend.post(path + "/remove", json={"username": "viewer"})
            self.assertEqual(self.client.get(profile).status_code, 404)

    def test_faction_milestones_survive_trimming_and_retries(self):
        uid = self.register(self.client, "factions")["id"]
        store = self.app.state.accounts
        room = SimpleNamespace(
            ranked=False,
            seats=[SimpleNamespace(account_id=None), SimpleNamespace(account_id=uid)],
        )
        game = completed_game("0" * 32, 1)

        def milestones(db):
            return {
                a["faction"]: (a["progress"], a["percent"])
                for a in db.achievements(uid)["achievements"]
                if a["metric"] == "faction"
            }

        leaders = {
            "burgundy": "sun",
            "skone": "skone_resilience",
            "shiron": "shiron_hand",
            "ellifarn": "ellifarn_trade",
            "udul": "udul_rite",
        }
        self.assertEqual(set(milestones(store)), set(leaders))
        for index, (faction, leader) in enumerate(leaders.items()):
            game.players[1].leader = leader
            for number in range(100):
                if number == 99:
                    self.assertEqual(milestones(store)[faction], (99, 0))
                game.match_id = f"{index * 100 + number:032x}"
                store.result(room, game)
            self.assertEqual(milestones(store)[faction], (100, 100))
        self.assertEqual(len(store.match_history(uid)), 100)
        reopened = Accounts(self.path)
        try:
            reopened.result(room, completed_game("0" * 32, 1))
            self.assertEqual(milestones(reopened), dict.fromkeys(leaders, (100, 100)))
        finally:
            reopened.db.close()

    def test_public_leaderboard_returns_ten_ranked_players_in_order(self):
        store = self.app.state.accounts
        self.assertEqual(self.client.get("/api/leaderboard").json(), {"players": []})
        players = [
            (f"{i:032x}", f"player_{i:02}", b"salt", b"hash", 1100 - i, 1)
            for i in range(12)
        ]
        # Tied scores must have a stable order even if accounts were added in reverse.
        players.extend(
            [
                ("a" * 32, "alpha", b"salt", b"hash", 1200, 1),
                ("b" * 32, "beta", b"salt", b"hash", 1200, 1),
                ("c" * 32, "unranked", b"salt", b"hash", 1500, 0),
            ]
        )
        with store.lock, store.db:
            store.db.executemany(
                "INSERT INTO users VALUES(?,?,?,?,?,?)", reversed(players)
            )

        response = self.client.get("/api/leaderboard")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "players": [
                    {"name": "alpha", "rating": 1200},
                    {"name": "beta", "rating": 1200},
                    *({"name": f"player_{i:02}", "rating": 1100 - i} for i in range(8)),
                ]
            },
        )

        profile = self.client.get("/api/leaderboard/Player_07/profile")
        self.assertEqual(profile.headers["cache-control"], "no-store")
        self.assertEqual(
            profile.json(),
            {
                "username": "player_07",
                "rating": 1093,
                "games": 1,
                "win_rate": 0,
                "achievements": [{"metric": "games", "goal": 1, "percent": 93.33}],
            },
        )
        for name in ("player_08", "unranked", "unknown"):
            self.assertEqual(
                self.client.get(f"/api/leaderboard/{name}/profile").status_code, 404
            )
        self.assertEqual(
            self.client.get("/api/leaderboard/a-b/profile").status_code, 422
        )
        self.assertEqual(
            self.client.post(
                "/api/account/friends", json={"username": "alpha"}
            ).status_code,
            401,
        )
        with store.lock, store.db:
            store.db.execute("UPDATE users SET rating=1300 WHERE username='player_08'")
        self.assertEqual(
            self.client.get("/api/leaderboard/player_07/profile").status_code, 404
        )
        self.assertEqual(
            self.client.get("/api/leaderboard/player_08/profile").status_code, 200
        )

    def test_persistence_hashes_login_logout_and_cookie(self):
        user = self.register(self.client, "Keeper")
        response = self.client.post("/api/account/decks", json=DECK)
        self.assertEqual(response.status_code, 201, response.text)
        row = self.app.state.accounts.db.execute(
            "SELECT salt,password FROM users"
        ).fetchone()
        self.assertNotEqual(row["password"], PASSWORD.encode())
        self.assertEqual(row["password"], password_hash(PASSWORD, row["salt"]))
        cookie = self.client.cookies.get("frontiers_account")
        self.assertNotEqual(
            self.app.state.accounts.db.execute("SELECT token FROM sessions").fetchone()[
                0
            ],
            cookie,
        )
        reopened = Accounts(self.path)
        self.assertEqual(reopened.user(cookie)["id"], user["id"])
        self.assertEqual(reopened.decks(user["id"])[0]["name"], DECK["name"])
        reopened.db.close()
        self.assertEqual(self.client.post("/api/account/logout").status_code, 200)
        self.assertIsNone(self.app.state.accounts.user(cookie))
        self.assertEqual(self.client.get("/api/account/decks").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/account/login", json={"username": "KEEPER", "password": PASSWORD}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get("/api/account/decks").json()["decks"][0]["name"],
            DECK["name"],
        )

    def test_new_password_boundaries(self):
        self.app.state.abuse.limits["auth"] = (30, 30)
        for size in (7, 21):
            password = "x" * size
            response = self.client.post(
                "/api/account/register",
                json={"username": "boundary", "password": password},
            )
            self.assertEqual(response.status_code, 422)
            self.assertNotIn(password, response.text)
        for size in (8, 20):
            password = "x" * size
            name = "boundary_" + str(size)
            response = self.client.post(
                "/api/account/register", json={"username": name, "password": password}
            )
            self.assertEqual(response.status_code, 201, response.text)
            self.client.post("/api/account/logout")
            self.assertEqual(
                self.client.post(
                    "/api/account/login", json={"username": name, "password": password}
                ).status_code,
                200,
            )

    def test_legacy_password_login_and_new_password_policy(self):
        self.app.state.abuse.limits["auth"] = (30, 30)
        legacy = "an existing password longer than twenty characters"
        self.app.state.accounts.authenticate("legacy", legacy, True)
        response = self.client.post(
            "/api/account/login", json={"username": "legacy", "password": legacy}
        )
        self.assertEqual(response.status_code, 200)
        for size in (7, 21):
            response = self.client.post(
                "/api/account/password",
                json={"current_password": legacy, "new_password": "n" * size},
            )
            self.assertEqual(response.status_code, 422)
        response = self.client.post(
            "/api/account/password",
            json={"current_password": legacy, "new_password": "Newpass8"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.post(
                "/api/account/login",
                json={"username": "legacy", "password": "Newpass8"},
            ).status_code,
            200,
        )

    def test_owner_checks_and_immutable_share(self):
        self.register(self.client, "author")
        saved = self.client.post("/api/account/decks", json=DECK).json()
        code = self.client.post("/api/account/decks/" + saved["id"] + "/share").json()[
            "code"
        ]
        self.assertEqual(
            self.client.post("/api/account/decks/" + saved["id"] + "/share").json()[
                "code"
            ],
            code,
        )
        self.client.post(
            "/api/account/decks/" + saved["id"], json={**DECK, "name": "Changed"}
        )
        with TestClient(self.app, client=("198.51.100.8", 1000)) as other:
            self.register(other, "reader")
            for operation in ("", "/share", "/delete"):
                response = other.post(
                    "/api/account/decks/" + saved["id"] + operation,
                    json=DECK if not operation else {},
                )
                self.assertEqual(response.status_code, 404, response.text)
            public = other.get("/api/shared-decks/" + code)
            self.assertEqual(public.json(), DECK)
            self.assertEqual(public.headers["cache-control"], "no-store")
            self.assertEqual(
                other.post("/api/account/decks", json=public.json()).status_code, 201
            )
        self.assertEqual(self.client.get("/api/shared-decks/invalid").status_code, 404)

    def test_rejects_injection_identifiers_html_and_hides_password_in_errors(self):
        for username in ("x' OR 1=1--", "<script>", "a" * 25):
            response = self.client.post(
                "/api/account/register",
                json={"username": username, "password": PASSWORD},
            )
            self.assertEqual(response.status_code, 422)
            self.assertNotIn(PASSWORD, response.text)
        self.register(self.client, "clean")
        for value in ("<img src=x onerror=alert(1)>", "bad\x00name", "x" * 41):
            self.assertEqual(
                self.client.post(
                    "/api/account/decks", json={**DECK, "name": value}
                ).status_code,
                422,
            )
        self.assertEqual(
            self.client.post(
                "/api/account/decks", json={**DECK, "cards": ["not-a-card"]}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/account/decks", json={**DECK, "user_id": "someone"}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/account/password",
                json={"current_password": PASSWORD, "new_password": "short"},
            ).status_code,
            422,
        )

    def test_http_matchmaking_binds_accounts_and_rejects_rating_input(self):
        a = self.register(self.client, "http_first")
        with TestClient(self.app, client=("198.51.100.9", 1)) as second:
            self.register(second, "http_second")
            self.assertEqual(
                self.client.post(
                    "/api/rooms", json={"name": "A", "rating": 9999}
                ).status_code,
                422,
            )
            self.assertEqual(
                self.client.post("/api/matchmaking", json={"name": "A"}).json()[
                    "status"
                ],
                "waiting",
            )
            room = second.post("/api/matchmaking", json={"name": "B"}).json()["room"]
            self.assertTrue(room["ranked"])
            code = room["code"]
            self.assertNotIn(a["id"], str(room))
            self.client.post(
                "/api/rooms/" + code + "/ready",
                json={"leader": "sun", "deck": STARTER_DECK},
            )
            ready = second.post(
                "/api/rooms/" + code + "/ready",
                json={"leader": "sun", "deck": STARTER_DECK},
            ).json()
            result = self.client.post(
                "/api/rooms/" + code + "/actions",
                json={"type": "concede", "version": ready["game"]["version"]},
            )
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(
                self.client.get("/api/account").json()["user"]["rating"], 988
            )
            self.assertEqual(second.get("/api/account").json()["user"]["rating"], 1012)

    def test_rating_history_is_private_persistent_and_exact(self):
        first = self.register(self.client, "history_first")
        store = self.app.state.accounts
        second = store.authenticate("history_second", PASSWORD, True)[1]
        room = SimpleNamespace(
            ranked=True,
            seats=[
                SimpleNamespace(account_id=first["id"]),
                SimpleNamespace(account_id=second["id"]),
            ],
        )
        game = completed_game("exact-test", 0)
        with store.lock, store.db:
            store.db.execute("UPDATE users SET rating=1200 WHERE id=?", (first["id"],))
        store.result(room, game)
        store.result(room, game)
        self.assertEqual(
            self.client.get("/api/account/rating-history").json(),
            {
                "results": [
                    {"id": "exact-test:0", "before": 1200, "after": 1206, "delta": 6}
                ]
            },
        )
        self.assertEqual(
            store.rating_history(second["id"]),
            [{"id": "exact-test:1", "before": 1000, "after": 994, "delta": -6}],
        )
        reopened = Accounts(self.path)
        self.assertEqual(
            reopened.rating_history(first["id"]), store.rating_history(first["id"])
        )
        reopened.db.close()
        self.assertEqual(store.rating_history("unrelated"), [])
        self.client.post("/api/account/logout")
        self.assertEqual(
            self.client.get("/api/account/rating-history").status_code, 401
        )
        self.assertEqual(
            self.client.post(
                "/api/account/rating-history", json={"delta": 9999}
            ).status_code,
            405,
        )

    def test_rating_extension_preserves_legacy_results_and_rolls_back(self):
        store = self.app.state.accounts
        first = store.authenticate("old_first", PASSWORD, True)[1]
        second = store.authenticate("old_second", PASSWORD, True)[1]
        ids = [first["id"], second["id"]]
        with store.lock, store.db:
            store.db.execute("DROP TABLE rating_changes")
            store.db.execute("INSERT INTO results VALUES(?,?,?,?)", ("legacy", *ids, 0))
        upgraded = Accounts(self.path)
        self.assertEqual(upgraded.rating_history(ids[0]), [])
        self.assertEqual(
            upgraded.db.execute("SELECT count(*) FROM results").fetchone()[0], 1
        )
        room = SimpleNamespace(
            ranked=True, seats=[SimpleNamespace(account_id=uid) for uid in ids]
        )
        with upgraded.db:
            upgraded.db.execute(
                "CREATE TRIGGER fail_rating BEFORE INSERT ON rating_changes BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"
            )
        with self.assertRaises(RoomError):
            upgraded.result(room, completed_game("rollback", 0))
        self.assertEqual(
            upgraded.db.execute("SELECT count(*) FROM results").fetchone()[0], 1
        )
        self.assertEqual(
            [row[0] for row in upgraded.db.execute("SELECT rating FROM users")],
            [1000, 1000],
        )
        with upgraded.db:
            upgraded.db.execute("DROP TRIGGER fail_rating")
        upgraded.result(room, completed_game("draw", None))
        self.assertEqual(upgraded.rating_history(ids[0])[0]["delta"], 0)
        self.assertEqual(len(upgraded.match_history(ids[0])), 1)
        self.assertEqual(upgraded.rating_history(ids[1])[0]["delta"], 0)
        upgraded.db.close()

    def test_history_records_both_sides_and_import_cannot_change_rating(self):
        uid = self.register(self.client, "history_owner")["id"]
        store = self.app.state.accounts
        other = store.authenticate("history_peer", PASSWORD, True)[1]["id"]
        room = SimpleNamespace(
            ranked=True,
            seats=[SimpleNamespace(account_id=account) for account in (uid, other)],
        )
        game = completed_game("1" * 32, 0)
        game.history = [{"round": 1, "scores": [24, 8]}]
        store.result(room, game)
        store.result(room, game)
        endpoint = "/api/account/match-history"
        response = self.client.get(endpoint).json()
        result = response["results"][0]
        self.assertEqual(response["account_id"], uid)
        self.assertEqual(result["rating"], {"before": 1000, "after": 1012, "delta": 12})
        self.assertEqual(result["rounds"], [{"round": 1, "scores": [24, 8]}])
        other_item = store.match_history(other)[0]
        self.assertEqual(other_item["outcome"], "defeat")
        self.assertEqual(other_item["rounds"], [{"round": 1, "scores": [8, 24]}])
        self.assertEqual(other_item["rating"]["delta"], -12)
        edit = {key: value for key, value in result.items() if key != "rating"}
        edit.update(outcome="defeat", ranked=None)
        self.assertEqual(
            self.client.post(endpoint, json={"owner": uid, "entries": [edit]}).json()[
                "results"
            ],
            [result],
        )
        edit["id"] = "1" * 32 + ":1"
        self.assertEqual(
            self.client.post(endpoint, json={"owner": uid, "entries": [edit]}).json()[
                "results"
            ],
            [result],
        )
        edit.update(id="2" * 32 + ":0", ranked=False)
        self.assertEqual(
            self.client.post(
                endpoint, json={"owner": other, "entries": [edit]}
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                endpoint,
                json={"owner": uid, "entries": [{**edit, "rating": {"delta": 999}}]},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                endpoint,
                json={
                    "owner": uid,
                    "entries": [
                        {
                            **edit,
                            "players": [
                                {"name": "<img>", "faction": "burgundy"},
                                edit["players"][1],
                            ],
                        }
                    ],
                },
            ).status_code,
            422,
        )
        for _ in range(2):
            merged = self.client.post(
                endpoint, json={"owner": uid, "entries": [edit]}
            ).json()["results"]
            self.assertEqual(
                {item["id"] for item in merged}, {result["id"], edit["id"]}
            )
        copy = next(item for item in merged if item["id"] == edit["id"])
        self.assertNotIn("rating", copy)
        self.assertEqual(self.client.get("/api/account").json()["user"]["rating"], 1012)
        self.assertEqual(store.match_history(other), [other_item])
        self.client.post("/api/account/logout")
        self.assertEqual(self.client.get(endpoint).status_code, 401)

    def test_new_history_survives_restart_for_unranked_game_with_guest(self):
        uid = self.register(self.client, "history_friend")["id"]
        store = self.app.state.accounts
        room = SimpleNamespace(
            ranked=False,
            seats=[SimpleNamespace(account_id=uid), SimpleNamespace(account_id=None)],
        )
        game = completed_game("3" * 32, 0)
        store.result(room, game)
        reopened = Accounts(self.path)
        try:
            item = reopened.match_history(uid)[0]
            self.assertEqual(item["id"], game.match_id + ":0")
            self.assertEqual(item["outcome"], "victory")
            self.assertFalse(item["ranked"])
            self.assertNotIn("rating", item)
            self.assertEqual(reopened.rating_history(uid), [])
        finally:
            reopened.db.close()

    def test_sql_looking_name_is_stored_as_literal_data(self):
        self.register(self.client, "literal")
        name = "x'; DROP TABLE users;--"
        response = self.client.post("/api/account/decks", json={**DECK, "name": name})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["name"], name)
        self.assertEqual(
            self.app.state.accounts.db.execute("SELECT count(*) FROM users").fetchone()[
                0
            ],
            1,
        )

    def test_wrong_password_and_malformed_unicode_do_not_create_sessions(self):
        self.register(self.client, "password_test")
        before = self.app.state.accounts.db.execute(
            "SELECT count(*) FROM sessions"
        ).fetchone()[0]
        response = self.client.post(
            "/api/account/login",
            json={"username": "password_test", "password": PASSWORD + " wrong"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(PASSWORD, response.text)
        response = self.client.post(
            "/api/account/login",
            content='{"username":"password_test","password":"long_password_\\ud800"}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            self.app.state.accounts.db.execute(
                "SELECT count(*) FROM sessions"
            ).fetchone()[0],
            before,
        )

    def test_failed_result_does_not_advance_game_and_can_be_retried(self):
        store = self.app.state.accounts
        a = store.authenticate("first", PASSWORD, True)[1]
        b = store.authenticate("second", PASSWORD, True)[1]
        rooms = RoomStore()
        rooms.on_finished = store.result
        room = rooms.create("a", "A", account_id=a["id"])
        room.join("b", "B", account_id=b["id"])
        room.ranked = True
        room.set_ready(0, "sun", STARTER_DECK, True)
        room.set_ready(1, "sun", STARTER_DECK, True)
        version = room.game.version
        with store.db:
            store.db.execute(
                "CREATE TRIGGER fail_result BEFORE INSERT ON results BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"
            )
        with self.assertRaises(RoomError) as failure:
            room.apply(0, {"type": "concede"}, version)
        self.assertEqual(failure.exception.status, 503)
        self.assertEqual(room.game.version, version)
        self.assertNotEqual(room.game.phase, "finished")
        self.assertEqual(
            store.db.execute("SELECT count(*) FROM results").fetchone()[0], 0
        )
        with store.db:
            store.db.execute("DROP TRIGGER fail_result")
        room.apply(0, {"type": "concede"}, version)
        self.assertEqual(
            store.db.execute("SELECT count(*) FROM results").fetchone()[0], 1
        )

    def test_password_change_revokes_all_sessions(self):
        user = self.register(self.client, "change_me")
        old = self.client.cookies.get("frontiers_account")
        response = self.client.post(
            "/api/account/password",
            json={"current_password": PASSWORD, "new_password": PASSWORD + " new"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(self.app.state.accounts.user(old))
        self.assertEqual(
            self.client.post(
                "/api/account/login",
                json={"username": "change_me", "password": PASSWORD + " new"},
            ).json()["user"]["id"],
            user["id"],
        )

    def test_csrf_and_secure_cookie(self):
        response = self.client.post(
            "/api/account/register",
            json={"username": "cross", "password": PASSWORD},
            headers={"Origin": "https://attacker.example"},
        )
        self.assertEqual(response.status_code, 403)
        secure = create_app(secure_cookies=True)
        with TestClient(secure, base_url="https://testserver") as client:
            response = client.post(
                "/api/account/register",
                json={"username": "secure", "password": PASSWORD},
            )
            cookie = next(
                c
                for c in response.headers.get_list("set-cookie")
                if c.startswith("__Host-frontiers_account=")
            )
            self.assertIn("Secure", cookie)
            self.assertIn("HttpOnly", cookie)
            self.assertIn("Path=/", cookie)
            self.assertNotIn("Domain=", cookie)
        secure.state.accounts.db.close()

    def test_ranked_result_is_server_only_and_recorded_once(self):
        store = self.app.state.accounts
        first = store.authenticate("first", PASSWORD, True)[1]
        second = store.authenticate("second", PASSWORD, True)[1]
        rooms = RoomStore()
        rooms.on_finished = store.result
        queue = Matchmaking(rooms)
        queue.start("a", "A", account_id=first["id"])
        with self.assertRaises(RoomError):
            queue.start("b", "B", account_id=first["id"])
        matched = queue.start("b", "B", account_id=second["id"])
        room = rooms.get(matched["room"]["code"])
        self.assertTrue(room.ranked)
        room.set_ready(0, "sun", STARTER_DECK, True)
        room.set_ready(1, "sun", STARTER_DECK, True)
        room.apply(0, {"type": "concede"}, room.game.version)
        store.result(room, room.game)
        rows = list(
            store.db.execute("SELECT rating,games FROM users ORDER BY username")
        )
        self.assertEqual([(r[0], r[1]) for r in rows], [(988, 1), (1012, 1)])
        friendly = rooms.create("c", "C", account_id=first["id"])
        friendly.join("d", "D", account_id=second["id"])
        store.result(friendly, completed_game("unranked", 0))
        self.assertEqual(
            store.db.execute("SELECT count(*) FROM results").fetchone()[0], 1
        )
        with self.assertRaises(RoomError):
            rooms.create("x", "X", account_id=first["id"]).join(
                "y", "Y", account_id=first["id"]
            )


class PasswordWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancellation_does_not_allow_extra_memory_heavy_hashes(self):
        import asyncio
        import threading

        import httpx

        app = create_app()
        app.state.abuse.limits["auth"] = (100, 100)
        release = threading.Event()
        lock = threading.Lock()
        entered = 0

        def slow_auth(*args):
            nonlocal entered
            with lock:
                entered += 1
            if not release.wait(5):
                raise RuntimeError("Worker test timed out")
            return "t" * 43, {
                "id": "test",
                "username": "test",
                "rating": 1000,
                "games": 0,
            }

        app.state.accounts.authenticate = slow_auth
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:

            async def login():
                return await client.post(
                    "/api/account/login",
                    json={"username": "test", "password": PASSWORD},
                )

            tasks = [asyncio.create_task(login()) for _ in range(2)]
            try:
                async with asyncio.timeout(3):
                    while entered < 2:
                        await asyncio.sleep(0.01)
                self.assertEqual((await login()).status_code, 503)
                tasks[0].cancel()
                await asyncio.gather(tasks[0], return_exceptions=True)
                self.assertEqual((await login()).status_code, 503)
                self.assertEqual(entered, 2)
            finally:
                release.set()
                await asyncio.gather(*tasks, return_exceptions=True)
                await asyncio.sleep(0.05)
                app.state.accounts.db.close()


class LoadModeTests(unittest.TestCase):
    def test_load_mode_cannot_be_enabled_on_production(self):
        with (
            patch.dict(
                "os.environ",
                {
                    "FRONTIERS_LOAD_TEST_MODE": "1",
                    "FRONTIERS_LOAD_TEST_TOKEN": "x" * 40,
                    "FRONTIERS_PUBLIC_ORIGIN": "https://frontiersgame.top",
                },
            ),
            self.assertRaises(ValueError),
        ):
            create_app()

    def test_only_authenticated_load_requests_bypass_admission(self):
        with patch.dict(
            "os.environ",
            {
                "FRONTIERS_LOAD_TEST_MODE": "1",
                "FRONTIERS_LOAD_TEST_TOKEN": "x" * 40,
                "FRONTIERS_PUBLIC_ORIGIN": "http://127.0.0.1:9000",
            },
        ):
            app = create_app()
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/load-test").status_code, 404)
            self.assertEqual(
                client.get(
                    "/api/load-test", headers={"X-Frontiers-Load-Token": "bad"}
                ).status_code,
                404,
            )
            headers = {"X-Frontiers-Load-Token": "x" * 40}
            self.assertEqual(
                client.get("/api/load-test", headers=headers).status_code, 200
            )
            self.assertTrue(
                all(
                    client.post(
                        "/api/rooms", json={"name": "Load"}, headers=headers
                    ).status_code
                    == 201
                    for _ in range(6)
                )
            )
        with TestClient(app, client=("198.51.100.7", 1)) as normal:
            statuses = [
                normal.post("/api/rooms", json={"name": "Normal"}).status_code
                for _ in range(4)
            ]
            self.assertEqual(statuses, [201, 201, 201, 429])
        app.state.accounts.db.close()


if __name__ == "__main__":
    unittest.main()

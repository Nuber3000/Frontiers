"""Verify the private service without talking to real Telegram accounts."""

import os
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from test_telegram import TOKEN, launch

from frontiers.app import create_app
from frontiers.catalog import STARTER_DECK
from frontiers.engine import Game
from frontiers.telegram_backend import dump_game, load_game
from frontiers.telegram_service import create_service

ENV = {
    "FRONTIERS_TELEGRAM_BOT_TOKEN": TOKEN,
    "FRONTIERS_TELEGRAM_SERVICE_URL": "http://telegram-service:8010",
    "FRONTIERS_TELEGRAM_SERVICE_KEY": "test-key-" * 5,
    "FRONTIERS_PLATFORM_WAIT_SECONDS": "0",
}
REGISTER = "/api/account/register"
TG = {"X-Frontiers-Client": "telegram"}
CREDS = {"username": "alex", "password": "test_pass_123"}


def message(key, uid=123):
    return {
        "text": "/start " + key,
        "chat": {"type": "private", "id": uid},
        "from": {"id": uid, "language_code": "ru"},
    }


class TelegramServiceTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, ENV):
            self.service = create_service()
            self.app = create_app()
        self.addCleanup(self.app.state.accounts.db.close)
        self.app.state.abuse.limits["auth"] = (50, 50)
        self.bot = self.service.state.bot
        self.bot.username = "test_frontiers_bot"
        self.bot.last_poll = time.monotonic()
        # No lifespan on the bot fixture: send updates only to the local handler.
        self.worker = TestClient(self.service)
        self.addCleanup(self.worker.close)
        self.first = self.enterContext(TestClient(self.app))
        self.second = self.enterContext(
            TestClient(self.app, client=("198.51.100.8", 1))
        )

        def rpc(origin, path, body, *, headers):
            reply = self.worker.post(path, json=body, headers=headers)
            self.assertEqual(reply.status_code, 200)
            return reply.json()

        self.rpc = self.enterContext(
            patch("frontiers.telegram_backend.post_json", side_effect=rpc)
        )

    def start(self, client, credentials=CREDS):
        reply = client.post(REGISTER, json=credentials)
        self.assertEqual(reply.status_code, 202, reply.text)
        self.assertEqual(set(reply.json()), {"telegram_url"})
        self.assertIsNone(client.get("/api/account").json()["user"])
        key = reply.json()["telegram_url"].split("?start=")[1]
        self.assertNotIn("password", self.rpc.call_args.args[2])
        return key

    def test_account_requires_dm_code_only_once_and_private_profile(self):
        self.assertEqual(self.first.get("/api/account/profile").status_code, 401)
        self.assertTrue(self.first.get("/api/account").json()["telegram_required"])
        key = self.start(self.first)
        self.assertIsNone(
            self.bot.reply({**message(key), "chat": {"type": "group", "id": 123}})
        )
        self.assertEqual(
            self.first.post(
                REGISTER, json={**CREDS, "telegram_code": "abcd"}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.first.post(
                REGISTER, json={**CREDS, "telegram_code": "00000000"}
            ).status_code,
            400,
        )
        text = self.bot.reply(message(key))["text"]
        code = self.bot.pending[key].code
        self.assertIn(code, text)
        self.assertNotIn(code, self.bot.reply(message(key, 999))["text"])
        self.assertIn(
            "web_app",
            self.bot.reply(message(""))["reply_markup"]["inline_keyboard"][0][0],
        )
        body = {**CREDS, "telegram_code": code}
        self.second.get("/api/session")
        self.assertEqual(self.second.post(REGISTER, json=body).status_code, 400)
        self.assertEqual(
            self.first.post(REGISTER, json={**body, "username": "other"}).status_code,
            400,
        )
        self.assertEqual(self.first.post(REGISTER, json=body).status_code, 201)
        self.assertNotIn(key, self.bot.pending)
        profile = self.first.get("/api/account/profile")
        self.assertEqual(
            profile.json(),
            {
                "username": "alex",
                "games": 0,
                "rating": 1000,
                "win_rate": None,
                "achievements": [],
            },
        )
        self.assertEqual(profile.headers["cache-control"], "no-store")
        self.assertNotIn("telegram_id", self.first.get("/api/account").json()["user"])
        self.assertEqual(self.second.get("/api/account/profile").status_code, 401)
        other = {**CREDS, "username": "other"}
        self.assertEqual(
            self.first.post(
                REGISTER, json={**other, "telegram_code": code}
            ).status_code,
            400,
        )
        key = self.start(self.second, other)
        self.bot.reply(message(key))
        self.assertEqual(
            self.second.post(
                REGISTER, json={**other, "telegram_code": self.bot.pending[key].code}
            ).status_code,
            409,
        )
        self.assertEqual(
            self.app.state.accounts.db.execute("SELECT COUNT(*) FROM users").fetchone()[
                0
            ],
            1,
        )
        self.assertEqual(
            self.second.post("/api/account/login", json=CREDS).status_code, 200
        )

    def test_reissue_expiry_attempts_and_failure_closed(self):
        old = self.start(self.first)
        key = self.start(self.first)
        self.assertNotIn(old, self.bot.pending)
        self.bot.reply(message(key))
        code = self.bot.pending[key].code
        wrong = "11111111" if code == "00000000" else "00000000"
        for attempt in range(5):
            self.assertEqual(
                self.first.post(
                    REGISTER, json={**CREDS, "telegram_code": wrong}
                ).status_code,
                400,
            )
        self.assertNotIn(key, self.bot.pending)
        key = self.start(self.first)
        self.bot.reply(message(key))
        self.bot.pending[key].expires = time.monotonic() - 1
        self.assertEqual(
            self.first.post(
                REGISTER, json={**CREDS, "telegram_code": self.bot.pending[key].code}
            ).status_code,
            400,
        )
        self.rpc.side_effect = OSError()
        self.assertEqual(self.first.post(REGISTER, json=CREDS).status_code, 503)
        self.assertEqual(
            self.app.state.accounts.db.execute("SELECT COUNT(*) FROM users").fetchone()[
                0
            ],
            0,
        )
        self.assertEqual(self.worker.post("/v1/play", json={}).status_code, 403)
        self.assertEqual(self.worker.post("/v1/verify", json={}).status_code, 403)

    def pair(self, mixed=False):
        for index, client in enumerate((self.first, self.second)):
            self.app.state.accounts.authenticate(
                "user" + str(index), CREDS["password"], True
            )
            client.post(
                "/api/account/login", json={**CREDS, "username": "user" + str(index)}
            )
            if index == 0 or not mixed:
                self.assertEqual(
                    client.post(
                        "/api/telegram/session", json={"init_data": launch(100 + index)}
                    ).status_code,
                    200,
                )
            result = client.post(
                "/api/matchmaking", json={"name": "Test" + str(index)}, headers=TG
            ).json()
        self.assertEqual(result["backend"], "primary" if mixed else "telegram")
        self.assertTrue(result["room"]["ranked"])
        path = "/api/rooms/" + result["room"]["code"]
        for client in (self.first, self.second):
            self.assertEqual(client.post(path + "/ready", json={}).status_code, 200)
        return path

    def test_telegram_game_uses_worker_and_saves_result_once(self):
        path = self.pair()
        for version, client in enumerate((self.first, self.second)):
            action = {"type": "mulligan", "version": version}
            self.assertEqual(
                client.post(path + "/actions", json=action).status_code, 200
            )
            self.assertEqual(
                client.post(path + "/actions", json=action).status_code, 409
            )
        self.assertEqual(self.rpc.call_count, 2)
        self.assertEqual(self.rpc.call_args.args[1], "/v1/play")
        state = self.first.get(path).json()["game"]
        self.assertEqual(state["phase"], "playing")
        self.assertNotIn("rng", state)
        self.assertNotIn("hand", state["players"][1])
        turn = state["turn"]
        actor = (self.first, self.second)[turn]
        move = next(
            move
            for move in actor.get(path).json()["game"]["moves"]
            if move["type"] == "play"
        )
        self.assertEqual(
            actor.post(path + "/actions", json={**move, "version": 2}).status_code, 200
        )
        self.assertEqual(
            self.first.post(
                path + "/actions", json={"type": "concede", "version": 3}
            ).status_code,
            200,
        )
        self.assertEqual(self.rpc.call_count, 4)
        own = self.second.get("/api/account/profile").json()
        self.assertEqual((own["games"], own["rating"], own["win_rate"]), (1, 1012, 100))
        self.assertEqual(self.first.get("/api/account/profile").json()["rating"], 988)

    def test_unavailable_worker_continues_existing_game(self):
        path = self.pair()
        before = self.first.get(path).json()["game"]
        self.rpc.side_effect = TimeoutError()
        result = self.first.post(
            path + "/actions", json={"type": "mulligan", "version": 0}
        ).json()["game"]
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["match_id"], before["match_id"])
        self.assertEqual(result["players"][0]["hand"], before["players"][0]["hand"])
        self.assertEqual(
            self.second.post(
                path + "/actions", json={"type": "mulligan", "version": 1}
            ).status_code,
            200,
        )
        self.assertEqual(self.rpc.call_count, 1)

    def test_cross_platform_stays_on_primary(self):
        path = self.pair(mixed=True)
        self.assertEqual(
            self.first.post(
                path + "/actions", json={"type": "mulligan", "version": 0}
            ).status_code,
            200,
        )
        self.rpc.assert_not_called()

    def test_random_state_roundtrip(self):
        game = Game.create(["A", "B"], [STARTER_DECK] * 2, ["sun"] * 2, seed=5)
        restored = load_game(dump_game(game))
        self.assertEqual(restored.rng.getstate(), game.rng.getstate())
        self.assertEqual(restored.players, game.players)

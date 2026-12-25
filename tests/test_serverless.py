"""Cloud identity, private game exchange, retries and rating persistence."""

import os
import re
import unittest
from unittest.mock import patch

from check_serverless_engine import worker
from fastapi.testclient import TestClient

from frontiers.app import create_app
from frontiers.serverless_rules import REVISION
from frontiers.telegram_backend import dump_game, load_game

KEY = "test-serverless-key-" * 3
ENV = {
    "FRONTIERS_SERVERLESS_KEY": KEY,
    "FRONTIERS_SERVERLESS_ENABLED": "1",
    "FRONTIERS_SERVERLESS_ORIGIN": "https://app123.tgcloud.ai",
    "FRONTIERS_PLATFORM_WAIT_SECONDS": "0",
    "FRONTIERS_TELEGRAM_BOT_TOKEN": "",
    "FRONTIERS_TELEGRAM_SERVICE_URL": "",
}
PATH = "/api/serverless/rpc"
HEADERS = {"Authorization": "Bearer " + KEY}


class ServerlessTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, ENV):
            self.app = create_app()
        self.addCleanup(self.app.state.accounts.db.close)
        self.client = self.enterContext(TestClient(self.app))
        self.peer = self.enterContext(TestClient(self.app, client=("198.51.100.8", 1)))

    def rpc(self, op, **kwargs):
        return self.client.post(PATH, json={"operation": op, **kwargs}, headers=HEADERS)

    def launch(self, client, uid):
        challenge = client.get("/api/serverless/launch").json()["challenge"]
        result = self.rpc("session", challenge=challenge, user_id=uid, name="Test")
        self.assertEqual(result.status_code, 200, result.text)
        proof = result.json()["proof"]
        self.assertEqual(
            client.post(
                "/api/telegram/session", json={"cloud_proof": proof}
            ).status_code,
            200,
        )

    def pair(self):
        for i, client in enumerate((self.client, self.peer)):
            user = self.app.state.accounts.authenticate(
                "user" + str(i), "test_pass123", True
            )[1]
            self.assertTrue(user)
            self.assertEqual(
                client.post(
                    "/api/account/login",
                    json={"username": user["username"], "password": "test_pass123"},
                ).status_code,
                200,
            )
            self.launch(client, 40 + i)
            state = client.post(
                "/api/matchmaking",
                json={"name": str(i)},
                headers={"X-Frontiers-Client": "telegram"},
            ).json()
        self.assertEqual(state["backend"], "serverless")
        code = state["room"]["code"]
        path = "/api/rooms/" + code
        for client in (self.client, self.peer):
            self.assertEqual(client.post(path + "/ready", json={}).status_code, 200)
        return code

    def export(self, code, side, action):
        result = self.rpc(
            "export", code=code, user_id=40 + side, revision=REVISION, action=action
        )
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def commit(self, code, side, packet, game):
        return self.rpc(
            "commit",
            code=code,
            user_id=40 + side,
            revision=REVISION,
            receipt=packet["receipt"],
            game=game,
        )

    def test_cloud_identity_requires_same_browser_and_single_use(self):
        self.assertEqual(
            self.client.post(PATH, json={"operation": "status"}).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                PATH,
                json={"operation": "status"},
                headers={"Authorization": "Bearer wrong"},
            ).status_code,
            403,
        )
        self.assertEqual(self.rpc("status").json()["revision"], REVISION)
        challenge = self.client.get("/api/serverless/launch").json()["challenge"]
        proof = self.rpc("session", challenge=challenge, user_id=42).json()["proof"]
        self.assertEqual(
            self.peer.post(
                "/api/telegram/session", json={"cloud_proof": proof}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                "/api/telegram/session", json={"cloud_proof": proof}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/telegram/session", json={"cloud_proof": proof}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                "/api/telegram/session", json={"init_data": "forged"}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                PATH, json={"operation": "status", "user_id": True}, headers=HEADERS
            ).status_code,
            422,
        )

    def test_serverless_bot_registration_and_browser_binding(self):
        credentials = {"username": "newuser", "password": "test_pass123"}
        response = self.client.post("/api/account/register", json=credentials)
        self.assertEqual(response.status_code, 202)
        key = response.json()["telegram_url"].split("=")[1]
        reply = self.rpc("bot", user_id=44, text="/start " + key).json()["reply"]
        code = re.search(r"\b\d{8}\b", reply["text"])[0]
        self.peer.get("/api/session")
        self.assertEqual(
            self.peer.post(
                "/api/account/register", json={**credentials, "telegram_code": code}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/account/register", json={**credentials, "telegram_code": code}
            ).status_code,
            201,
        )
        self.assertEqual(
            self.app.state.accounts.db.execute(
                "SELECT telegram_id FROM telegram_accounts"
            ).fetchone()[0],
            44,
        )

    def test_js_worker_version_retries_and_rating(self):
        code = self.pair()
        self.assertEqual(
            self.rpc(
                "export",
                code=code,
                user_id=999,
                revision=REVISION,
                action={"type": "concede", "version": 0},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.rpc(
                "export",
                code=code,
                user_id=40,
                revision="wrong",
                action={"type": "concede", "version": 0},
            ).status_code,
            409,
        )
        with worker() as execute:
            for version, side in enumerate((0, 1, 0)):
                action = {
                    "type": "mulligan" if version < 2 else "concede",
                    "version": version,
                }
                packet = self.export(code, side, action)
                game = execute(
                    load_game(packet["game"]), side, packet["action"], packet["ids"]
                )
                result = self.commit(code, side, packet, game)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertNotIn("rng", result.json()["game"])
                self.assertNotIn("hand", result.json()["game"]["players"][1 - side])
                self.assertEqual(self.commit(code, side, packet, game).status_code, 200)
                self.assertEqual(
                    self.rpc(
                        "export",
                        code=code,
                        user_id=40 + side,
                        revision=REVISION,
                        action=action,
                    ).status_code,
                    409,
                )
        self.assertEqual(self.client.get("/api/account/profile").json()["rating"], 988)
        self.assertEqual(self.peer.get("/api/account/profile").json()["rating"], 1012)

    def test_lost_cloud_job_cannot_overwrite_local_fallback(self):
        code = self.pair()
        packet = self.export(code, 0, {"type": "concede", "version": 0})
        game = load_game(packet["game"]).act(0, {"type": "concede"}, 0)
        self.assertEqual(
            self.client.post(
                "/api/rooms/" + code + "/actions",
                json={"type": "mulligan", "version": 0},
            ).status_code,
            200,
        )
        self.assertEqual(self.commit(code, 0, packet, dump_game(game)).status_code, 403)

    def test_cors_is_limited_to_cloud_origin(self):
        response = self.client.options(
            "/api/account/register",
            headers={
                "Origin": ENV["FRONTIERS_SERVERLESS_ORIGIN"],
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type,X-Frontiers-Client",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["access-control-allow-origin"],
            ENV["FRONTIERS_SERVERLESS_ORIGIN"],
        )
        self.assertEqual(
            self.client.post(
                "/api/account/logout", headers={"Origin": "https://other.invalid"}
            ).status_code,
            403,
        )

    def test_same_telegram_identity_cannot_play_itself(self):
        for client in (self.client, self.peer):
            self.launch(client, 42)
            response = client.post(
                "/api/matchmaking",
                json={"name": "Test"},
                headers={"X-Frontiers-Client": "telegram"},
            )
            self.assertEqual(response.json()["status"], "waiting")

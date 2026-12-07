import hashlib
import hmac
import json
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from fastapi.testclient import TestClient
from frontiers.app import create_app
from frontiers.rooms import RoomError, RoomStore
from frontiers.telegram import TelegramAuth, PLATFORM_COOKIE
from frontiers.matchmaking import Matchmaking

TOKEN = "123456:test-only-not-a-real-token"


def launch(user=42, timestamp=None):
    fields = {"auth_date": str(int(time.time()) if timestamp is None else timestamp),
              "query_id": "test-query", "user": json.dumps({"id": user, "first_name": "Игрок", "last_name": "Telegram"}, ensure_ascii=False),
              "signature": "test-ed25519-field"}
    key = hmac.digest(b"WebAppData", TOKEN.encode(), "sha256")
    fields["hash"] = hmac.new(key, "\n".join(f"{k}={v}" for k,v in sorted(fields.items())).encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


class TelegramTests(unittest.TestCase):
    def test_signature_freshness_and_duplicate_fields(self):
        auth = TelegramAuth(TOKEN)
        self.assertEqual(auth.validate(launch())["id"], 42)
        for invalid in (launch()+"&user=x", launch().replace("test-query", "forged"),
                        launch(timestamp=int(time.time())-3601), launch(timestamp=int(time.time())+61),
                        launch(user=True), launch(user=-1), "hash=ю", "x", ""):
            with self.subTest(data=invalid), self.assertRaises(RoomError):
                auth.validate(invalid)

    def test_platform_proof_is_bound_to_session_and_expires(self):
        auth = TelegramAuth(TOKEN)
        proof = auth.issue("session-one", 42)
        self.assertEqual(auth.platform("session-one", proof), "telegram")
        self.assertEqual(auth.platform("session-two", proof), "web")
        self.assertEqual(auth.platform("session-one", proof+"0"), "web")
        self.assertEqual(TelegramAuth("").platform("session-one", proof), "web")
        with patch("frontiers.telegram.time.time", return_value=time.time()+604801):
            self.assertEqual(auth.platform("session-one", proof), "web")

    def test_feature_disabled_and_csp_stays_restricted_on_website(self):
        with patch.dict("os.environ", {"FRONTIERS_TELEGRAM_BOT_TOKEN": ""}), TestClient(create_app()) as client:
            self.assertEqual(client.get("/telegram").status_code, 404)
            self.assertEqual(client.post("/api/telegram/session", json={"init_data": launch()}).status_code, 503)
        with patch.dict("os.environ", {"FRONTIERS_TELEGRAM_BOT_TOKEN": TOKEN}), TestClient(create_app()) as client:
            page = client.get("/telegram")
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.headers["cache-control"], "no-store")
            self.assertIn("noindex", page.headers["x-robots-tag"])
            self.assertIn("https://web.telegram.org", page.headers["content-security-policy"])
            self.assertIn("https://telegram.org", page.headers["content-security-policy"])
            self.assertNotIn(TOKEN, page.text)
            self.assertIn("/static/telegram.js", page.text)
            home = client.get("/")
            self.assertIn("frame-ancestors 'none'", home.headers["content-security-policy"])
            self.assertNotIn("/static/telegram.js", home.text)

    def test_verified_http_platform_and_session_binding(self):
        with patch.dict("os.environ", {"FRONTIERS_TELEGRAM_BOT_TOKEN": TOKEN}):
            app = create_app(RoomStore(), secure_cookies=False)
        with TestClient(app) as telegram, TestClient(app) as web:
            invalid = web.post("/api/telegram/session", json={"init_data": "hash=bad"})
            self.assertEqual(invalid.status_code, 401)
            self.assertNotIn(PLATFORM_COOKIE, invalid.cookies)
            self.assertEqual(telegram.post("/api/telegram/session", json={"init_data": launch()},
                                          headers={"Origin": "https://evil.example"}).status_code, 403)
            response = telegram.post("/api/telegram/session", json={"init_data": launch()})
            self.assertEqual(response.json()["name"], "Игрок Telegram")
            self.assertIn("HttpOnly", response.headers["set-cookie"])
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(telegram.post("/api/matchmaking", json={"name": "T"}, headers={"X-Frontiers-Client": "telegram"}).json()["platform"], "telegram")
            # A copied proof without its session and a forged client platform cannot gain Telegram priority.
            web.cookies.set(PLATFORM_COOKIE, telegram.cookies.get(PLATFORM_COOKIE))
            self.assertEqual(web.post("/api/matchmaking", json={"name": "W", "platform": "telegram"}).status_code, 422)
            self.assertEqual(web.post("/api/matchmaking", json={"name": "W"}, headers={"X-Frontiers-Client": "telegram"}).json()["platform"], "web")
            self.assertFalse(app.state.rooms.rooms)
            telegram.post("/api/matchmaking/cancel")
            web.post("/api/matchmaking/cancel")
            self.assertEqual(telegram.post("/api/matchmaking", json={"name": "Website tab"}).json()["platform"], "web")

    def test_secure_mini_app_cookies(self):
        with patch.dict("os.environ", {"FRONTIERS_TELEGRAM_BOT_TOKEN": TOKEN}), TestClient(create_app(secure_cookies=True), base_url="https://testserver") as client:
            response = client.post("/api/telegram/session", json={"init_data": launch()})
            for cookie in response.headers.get_list("set-cookie"):
                self.assertIn("HttpOnly", cookie)
                self.assertIn("SameSite=none", cookie)
                self.assertIn("Secure", cookie)
            self.assertEqual(client.post("/api/matchmaking", json={"name": "T"}, headers={"X-Frontiers-Client": "telegram"}).json()["platform"], "telegram")


class PlatformMatchmakingTests(unittest.TestCase):
    def test_both_players_expand_without_resetting_wait_on_retries(self):
        with patch("frontiers.matchmaking.time.monotonic", return_value=100) as clock:
            queue = Matchmaking(RoomStore())
            queue.start("web", "W")
            clock.return_value = 105
            queue.start("tg", "T", platform="telegram")
            clock.return_value = 110
            self.assertEqual(queue.start("web", "W")["scope"], "all")
            self.assertEqual(queue.status("tg")["scope"], "platform")
            self.assertFalse(queue.rooms.rooms)
            clock.return_value = 115
            result = queue.status("tg")
            self.assertEqual(result["status"], "matched")
            self.assertEqual(result["backend"], "primary")
            self.assertEqual(queue.status("web")["room"]["code"], result["room"]["code"])
            self.assertEqual(queue.cancel("tg")["status"], "matched")
            self.assertEqual(len(queue.rooms.rooms), 1)

    def test_same_platform_priority_when_both_choices_are_available(self):
        with patch("frontiers.matchmaking.time.monotonic", return_value=100) as clock:
            rooms = RoomStore(max_rooms=1)
            occupied = rooms.create("occupied", "Occupied")
            queue = Matchmaking(rooms)
            queue.start("web-oldest", "W")
            queue.start("tg-first", "T1", platform="telegram")
            queue.start("tg-second", "T2", platform="telegram")
            clock.return_value = 111
            del rooms.rooms[occupied.code]
            self.assertEqual(queue.status("web-oldest")["status"], "waiting")
            result = queue.status("tg-first")
            self.assertEqual([seat["name"] for seat in result["room"]["seats"]], ["T1", "T2"])
            self.assertEqual(queue.status("tg-second")["room"]["code"], result["room"]["code"])

    def test_same_platform_matches_immediately_and_cancel_does_not_pair(self):
        queue = Matchmaking(RoomStore())
        queue.start("a", "A", platform="telegram")
        self.assertEqual(queue.start("b", "B", platform="telegram")["status"], "matched")
        queue.start("c", "C", platform="telegram")
        queue.cancel("c")
        self.assertEqual(queue.start("d", "D", platform="telegram")["status"], "waiting")
        self.assertEqual(len(queue.rooms.rooms), 1)

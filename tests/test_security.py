"""Security boundaries: signed sessions, trusted peers, admission and bounded uploads."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from frontiers.app import create_app, COOKIE
from frontiers.rooms import RoomStore, RoomError
from frontiers.security import SessionSigner, SourceResolver, AbuseGuard, SecurityError, InputPolicy


class SessionTests(unittest.TestCase):
    def test_signed_sessions_reject_forgery_expiry_and_other_key(self):
        signer=SessionSigner(b"a"*32)
        token=signer.issue()
        self.assertIsNotNone(signer.verify(token))
        for invalid in ("a"*43, token+"x", token.replace(token.split(".")[1],"b"*43), "0."+token.split(".",1)[1]):
            self.assertIsNone(signer.verify(invalid))
        self.assertIsNone(SessionSigner(b"b"*32).verify(token))
        with patch("frontiers.security.time.time", return_value=time.time()+604801):
            self.assertIsNone(signer.verify(token))

    def test_fixed_unsigned_cookie_is_not_adopted(self):
        app=create_app(secure_cookies=False)
        with TestClient(app) as owner, TestClient(app) as outsider:
            owner.cookies.set(COOKIE,"known-fixed-token-"+"a"*32)
            created=owner.post("/api/rooms",json={"name":"Owner"})
            token=created.cookies.get(COOKIE)
            self.assertIsNotNone(app.state.sessions.verify(token))
            outsider.cookies.set(COOKIE,"known-fixed-token-"+"a"*32)
            self.assertEqual(outsider.get("/api/rooms/"+created.json()["code"]).status_code,403)

    def test_host_prefix_and_hsts_only_for_https(self):
        app=create_app(secure_cookies=True)
        with TestClient(app,base_url="https://frontiersgame.top") as client:
            response=client.get("/api/session")
            cookie=response.headers["set-cookie"]
            self.assertTrue(cookie.startswith("__Host-frontiers_session="))
            for value in ("Secure","HttpOnly","Path=/","SameSite=strict"):
                self.assertIn(value,cookie)
            self.assertNotIn("Domain=",cookie)
            self.assertEqual(response.headers["strict-transport-security"],"max-age=31536000")
        with TestClient(app,base_url="http://frontiersgame.top",client=("203.0.113.10",1000)) as client:
            response=client.get("/healthz",headers={"X-Frontiers-Proto":"https","X-Frontiers-Client-IP":"198.51.100.1"})
            self.assertNotIn("strict-transport-security",response.headers)

    def test_production_requires_private_session_key(self):
        with patch.dict("os.environ",{"FRONTIERS_REQUIRE_SESSION_SECRET":"1","FRONTIERS_SESSION_SECRET":""}):
            with self.assertRaises(ValueError):
                create_app()


class SourceTests(unittest.TestCase):
    def test_only_exact_trusted_peer_can_supply_source_and_tls(self):
        resolver=SourceResolver("127.0.0.1/32")
        scope={"client":("203.0.113.8",1),"scheme":"http","headers":[(b"x-frontiers-client-ip",b"198.51.100.2"),(b"x-frontiers-proto",b"https"),(b"x-forwarded-for",b"192.0.2.1")]}
        self.assertEqual(resolver.resolve(scope),("203.0.113.8",False))
        scope["client"]=("127.0.0.1",1)
        self.assertEqual(resolver.resolve(scope),("198.51.100.2",True))

    def test_ipv6_rotation_within_64_keeps_source(self):
        resolver=SourceResolver("")
        def source(ip): return resolver.resolve({"client":(ip,1),"headers":[],"scheme":"http"})[0]
        self.assertEqual(source("2001:db8:1:2::1"),source("2001:db8:1:2::abcd"))
        self.assertNotEqual(source("2001:db8:1:2::1"),source("2001:db8:1:3::1"))
        self.assertEqual(source("::ffff:192.0.2.1"),source("192.0.2.1"))


class AdmissionTests(unittest.TestCase):
    def test_cookie_and_untrusted_header_rotation_do_not_reset_limit(self):
        app=create_app(secure_cookies=False)
        with TestClient(app,client=("203.0.113.9",1000)) as client:
            for index in range(4):
                client.cookies.clear()
                response=client.post("/api/rooms",json={"name":"Player"},headers={"X-Frontiers-Client-IP":f"192.0.2.{index}"})
                self.assertEqual(response.status_code,201 if index<3 else 429)
            self.assertGreater(int(response.headers["retry-after"]),0)
            self.assertEqual(len(app.state.rooms.rooms),3)

    def test_existing_search_and_poll_do_not_spend_new_search_allowance(self):
        app=create_app(secure_cookies=False)
        with TestClient(app) as client:
            for _ in range(12):
                self.assertEqual(client.post("/api/matchmaking",json={"name":"P"}).status_code,200)
                self.assertEqual(client.get("/api/matchmaking").status_code,200)
        searches=app.state.abuse.buckets[("testclient","search")][1]
        self.assertEqual(len(searches),1)

    def test_blocked_creation_does_not_block_existing_game(self):
        guard=AbuseGuard(limits={"create":(1,1),"search":(3,6),"entry":(60,120),"poll":(120,1200),"verify":(5,10)})
        app=create_app(secure_cookies=False,abuse=guard)
        with TestClient(app) as a, TestClient(app) as b:
            room=a.post("/api/rooms",json={"name":"A"}).json()["code"]
            self.assertEqual(a.post("/api/rooms",json={"name":"A"}).status_code,429)
            self.assertEqual(b.post(f"/api/rooms/{room}/join",json={"name":"B"}).status_code,200)
            for client in (a,b): self.assertEqual(client.post(f"/api/rooms/{room}/ready",json={}).status_code,200)
            for version,client in enumerate((a,b)):
                self.assertEqual(client.post(f"/api/rooms/{room}/actions",json={"type":"mulligan","version":version}).status_code,200)

    def test_captcha_is_bound_validated_and_not_reusable(self):
        guard=AbuseGuard("public-site-key","private-test-key","testserver")
        app=create_app(secure_cookies=False,abuse=guard)
        with TestClient(app) as client:
            for _ in range(3): self.assertEqual(client.post("/api/rooms",json={"name":"P"}).status_code,201)
            response=client.post("/api/rooms",json={"name":"P"})
            self.assertEqual(response.status_code,403)
            challenge=response.json()["detail"]
            self.assertEqual(challenge["code"],"challenge_required")
            self.assertNotIn("private-test-key",response.text)
            valid={"success":True,"hostname":"testserver","action":"create","cdata":challenge["challenge"]}
            with patch.object(guard,"_siteverify",return_value=valid) as verify:
                body={"challenge":challenge["challenge"],"token":"test-response"}
                self.assertEqual(client.post("/api/security/verify",json=body).status_code,200)
                self.assertEqual(client.post("/api/security/verify",json=body).status_code,403)
                self.assertEqual(verify.call_count,1)
            for _ in range(3): self.assertEqual(client.post("/api/rooms",json={"name":"P"}).status_code,201)
            self.assertEqual(client.post("/api/rooms",json={"name":"P"}).status_code,403)

    def test_wrong_hostname_action_or_cdata_and_service_failure_do_not_grant(self):
        for field in ("hostname","action","cdata","success","service"):
            guard=AbuseGuard("site","secret","testserver")
            with TestClient(create_app(secure_cookies=False,abuse=guard)) as client:
                for _ in range(3): client.post("/api/rooms",json={"name":"P"})
                challenge=client.post("/api/rooms",json={"name":"P"}).json()["detail"]
                result={"success":True,"hostname":"testserver","action":"create","cdata":challenge["challenge"]}
                result[field]=False if field=="success" else "wrong"
                with patch.object(guard,"_siteverify",side_effect=OSError() if field=="service" else None,return_value=result):
                    response=client.post("/api/security/verify",json={"challenge":challenge["challenge"],"token":"test-response"})
                self.assertIn(response.status_code,(403,503))
                self.assertFalse(guard.grants)

    def test_captcha_cannot_bypass_hard_minute_cap(self):
        guard=AbuseGuard()
        guard.limits["create"]=(1,2)
        guard.check("source","create","session")
        guard.grants[("source","session","create")]=[time.monotonic()+300,3]
        guard.check("source","create","session")
        with self.assertRaises(SecurityError): guard.check("source","create","session")


class InputTests(unittest.IsolatedAsyncioTestCase):
    async def invoke(self, chunks, max_bytes=5, delay=0, headers=None):
        called=[]; sent=[]
        async def app(scope,receive,send):
            called.append(await receive())
            await send({"type":"http.response.start","status":200,"headers":[]})
            await send({"type":"http.response.body","body":b"ok"})
        messages=iter(chunks)
        async def receive():
            if delay: await asyncio.sleep(delay)
            return next(messages)
        async def send(message): sent.append(message)
        policy=InputPolicy(app,SourceResolver(""),AbuseGuard(),"https://example.test",max_bytes=max_bytes,read_seconds=.01)
        await policy({"type":"http","method":"POST","path":"/api/rooms","scheme":"http","client":("192.0.2.1",1),"headers":headers or []},receive,send)
        return called,sent

    async def test_declared_and_chunked_oversize_rejected_before_app(self):
        for chunks,headers in (([],[(b"content-length",b"6")]),
            ([{"type":"http.request","body":b"1234","more_body":True},{"type":"http.request","body":b"56","more_body":False}],[])):
            called,sent=await self.invoke(chunks,headers=headers)
            self.assertFalse(called)
            self.assertEqual(sent[0]["status"],413)

    async def test_total_read_timeout_rejected_before_app(self):
        called,sent=await self.invoke([{"type":"http.request","body":b"x"}],delay=.03)
        self.assertFalse(called)
        self.assertEqual(sent[0]["status"],408)

    async def test_small_body_replayed_and_compressed_body_rejected(self):
        called,sent=await self.invoke([{"type":"http.request","body":b"12"}])
        self.assertEqual(called[0]["body"],b"12")
        self.assertEqual(sent[0]["status"],200)
        called,sent=await self.invoke([],headers=[(b"content-encoding",b"gzip")])
        self.assertFalse(called)
        self.assertEqual(sent[0]["status"],415)


class WaitingDeadlineTests(unittest.IsolatedAsyncioTestCase):
    async def test_open_socket_and_pings_cannot_extend_waiting_deadline(self):
        with patch("frontiers.rooms.time",SimpleNamespace(monotonic=unittest.mock.Mock(return_value=1000))) as room_time:
            clock=room_time.monotonic
            store=RoomStore(waiting_ttl=900)
            room=store.create("owner","P")
            socket=SimpleNamespace(close=AsyncMock())
            room.connections[0].add(type("Socket",(),{"close":AsyncMock()})())
            ws=next(iter(room.connections[0]))
            clock.return_value=1899
            room.touched=1899
            self.assertEqual(await store.cleanup(),0)
            clock.return_value=1900
            self.assertEqual(await store.cleanup(),1)
            ws.close.assert_awaited_once_with(code=1008,reason="Waiting room expired")
            self.assertEqual(store.expired_waiting,1)

    async def test_started_game_survives_and_finished_game_gets_new_deadline(self):
        with patch("frontiers.rooms.time",SimpleNamespace(monotonic=unittest.mock.Mock(return_value=1000))) as room_time:
            clock=room_time.monotonic
            store=RoomStore(waiting_ttl=900)
            room=store.create("a","A")
            room.join("b","B")
            from frontiers.catalog import STARTER_DECK
            for side in (0,1): room.set_ready(side,"sun",list(STARTER_DECK),True)
            socket=type("Socket",(),{"close":AsyncMock()})()
            room.connect(0,socket)
            clock.return_value=2000
            self.assertEqual(await store.cleanup(),0)
            room.apply(0,{"type":"concede"},0)
            clock.return_value=2899
            self.assertEqual(await store.cleanup(),0)
            clock.return_value=2900
            self.assertEqual(await store.cleanup(),1)


class DeploymentSetupTests(unittest.TestCase):
    def test_setup_preserves_settings_and_never_prints_secret(self):
        import contextlib
        import io
        import runpy
        import sys
        import tempfile
        from pathlib import Path
        script=Path(__file__).resolve().parents[1]/"tools/configure-security.py"
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/"compose.yaml").write_text("name: frontiers\n",encoding="utf-8")
            (root/".env").write_text("EXISTING=keep\n",encoding="utf-8")
            def docker(command,**kwargs):
                self.assertNotIn("compose",command)  # .env is not initialized yet.
                if command[1]=="ps":
                    return "test-caddy\n" if command[-1].endswith("=caddy") else "test-app\n"
                network={"IPAddress":"172.18.0.2"} if command[-1]=="test-caddy" else {"Gateway":"172.18.0.1"}
                return json.dumps([{"NetworkSettings":{"Networks":{"default":network}}}])
            output=io.StringIO()
            with patch.object(sys,"argv",[str(script),"--project",directory]),patch("subprocess.check_output",side_effect=docker),contextlib.redirect_stdout(output):
                runpy.run_path(str(script),run_name="__main__")
                first=(root/".env").read_text(encoding="utf-8")
                runpy.run_path(str(script),run_name="__main__")
                second=(root/".env").read_text(encoding="utf-8")
            def values(text): return dict(line.split("=",1) for line in text.splitlines() if "=" in line)
            first,second=values(first),values(second)
            self.assertEqual(second["EXISTING"],"keep")
            self.assertEqual(first["FRONTIERS_SESSION_SECRET"],second["FRONTIERS_SESSION_SECRET"])
            self.assertGreaterEqual(len(second["FRONTIERS_SESSION_SECRET"]),32)
            self.assertNotIn(second["FRONTIERS_SESSION_SECRET"],output.getvalue())
            self.assertEqual("172.18.0.2/32",second["FRONTIERS_TRUSTED_PROXIES"])

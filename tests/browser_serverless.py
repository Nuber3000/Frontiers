"""Exercise cloud session and actions in the UI with real coordinator and JS rules."""

import argparse
import os
from pathlib import Path
from unittest.mock import patch

from browser_guest import GUEST_ON_ENTRY
from browser_registration import serve
from check_serverless_engine import worker
from playwright.sync_api import expect, sync_playwright
from test_serverless import ENV, HEADERS, PATH

from frontiers.app import create_app
from frontiers.serverless_rules import REVISION
from frontiers.telegram_backend import load_game


def run(channel, output):
    output.mkdir(parents=True, exist_ok=True)
    with patch.dict(os.environ, ENV):
        app = create_app()
    errors = []
    calls = []
    try:
        with serve(app) as url, worker() as engine, sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True, **({"channel": channel} if channel != "chromium" else {})
            )
            pages = []
            for uid in (40, 41):
                context = browser.new_context(
                    service_workers="block", viewport={"width": 1440, "height": 900}
                )
                page = context.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.add_init_script(GUEST_ON_ENTRY)
                page.add_init_script(
                    "localStorage.setItem('frontiers.sound',JSON.stringify({enabled:false,volume:0,musicEnabled:false,musicVolume:0}));"
                )
                sdk = """window.Telegram={WebApp:{initData:'test-launch',ready(){},expand(){},Serverless:{call(name,input,cb){fetch('/__cloud/'+name,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(input)}).then(r=>r.json()).then(data=>cb(null,data),e=>cb(e));}}}};"""
                page.route(
                    "https://telegram.org/js/telegram-web-app.js*",
                    lambda route, request, sdk=sdk: route.fulfill(
                        content_type="text/javascript", body=sdk
                    ),
                )

                def route_cloud(route, request, *, uid=uid, context=context):
                    data = route.request.post_data_json

                    def rpc(operation, **body):
                        result = context.request.post(
                            url + PATH,
                            data={"operation": operation, "user_id": uid, **body},
                            headers=HEADERS,
                        )
                        assert result.ok, result.text()
                        return result.json()

                    if route.request.url.endswith("/session"):
                        reply = rpc(
                            "session",
                            challenge=data["challenge"],
                            name="Cloud" + str(uid),
                        )
                    else:
                        calls.append(uid)
                        packet = rpc(
                            "export",
                            code=data["code"],
                            revision=REVISION,
                            action=data["action"],
                        )
                        game = engine(
                            load_game(packet["game"]),
                            packet["side"],
                            packet["action"],
                            packet["ids"],
                        )
                        reply = rpc(
                            "commit",
                            code=data["code"],
                            revision=REVISION,
                            receipt=packet["receipt"],
                            game=game,
                        )
                    route.fulfill(json=reply)

                page.route("**/__cloud/*", route_cloud)
                page.goto(url + "/telegram")
                expect(page.locator("#find-match")).to_be_enabled()
                page.locator("#find-match").click()
                page.locator("#tutorial-offer-later").click()
                pages.append(page)
            for page in pages:
                expect(page.locator("#connection.online")).to_be_attached()
                page.locator("#ready-button").click()
            for page in pages:
                page.locator("#mulligan-button").click()
            for page in pages:
                page.wait_for_function(
                    "() => document.body.classList.contains('in-match')"
                )
            code = pages[0].locator("#room-label").inner_text()
            room = app.state.rooms.get(code)
            assert room.backend == "serverless" and room.game.phase == "playing"
            assert len(calls) == 2
            turn = room.game.turn
            moves = [
                m
                for m in room.game.legal_moves(turn)
                if m["type"] == "play" and m.get("row") == "melee"
            ]
            if moves:
                page = pages[turn]
                page.locator(
                    '#hand [data-card-id="' + moves[0]["card_id"] + '"]'
                ).click()
                page.locator(".play-card-button").click()
                page.wait_for_timeout(1200)
                assert room.game.version == 3 and room.backend == "serverless"
            pages[0].screenshot(path=str(output / "cloud-match.png"))
            assert not errors, errors
            browser.close()
    finally:
        app.state.accounts.db.close()
    print("PASS: cloud identity, matchmaking, real JS game actions, websocket updates")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", default="msedge")
    parser.add_argument("--output", type=Path, default=Path("artifacts/serverless"))
    args = parser.parse_args()
    run(args.browser, args.output)

"""Exercise the real Mini App/backend flow with a mocked Telegram SDK launch."""
import argparse
import asyncio
import os
from pathlib import Path
import socket
import threading
import time
from unittest.mock import patch

from playwright.sync_api import sync_playwright
import uvicorn
from frontiers.app import create_app
from test_telegram import TOKEN, launch
from browser_smoke import snapshot
from browser_guest import GUEST_SESSION


def run(channel, output):
    output.mkdir(parents=True, exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with patch.dict(os.environ, {"FRONTIERS_TELEGRAM_BOT_TOKEN": TOKEN, "FRONTIERS_PLATFORM_WAIT_SECONDS": "0"}):
        app = create_app(secure_cookies=False)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=3))
    loop = asyncio.SelectorEventLoop()
    thread = threading.Thread(target=lambda: loop.run_until_complete(server.serve()), daemon=True)
    thread.start()
    deadline = time.monotonic()+15
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("Server did not start")
        time.sleep(.05)
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel=channel, headless=True)
            tg = browser.new_context(locale="ru-RU", viewport={"width": 1440, "height": 1000})
            tg.add_init_script(GUEST_SESSION)
            web = browser.new_context(locale="ru-RU", viewport={"width": 1440, "height": 1000})
            web.add_init_script(GUEST_SESSION)
            # The server still validates this fixture; initDataUnsafe is deliberately absent.
            import json
            sdk = "window.Telegram={WebApp:{initData:"+json.dumps(launch())+",ready(){},expand(){}}};"
            tg.route("https://telegram.org/js/telegram-web-app.js*", lambda route: route.fulfill(content_type="text/javascript", body=sdk))
            first, second = tg.new_page(), web.new_page()
            for guest_surface in (first, second): guest_surface.add_init_script(GUEST_SESSION)
            for page in (first, second):
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.set_default_timeout(15000)
            url = f"http://127.0.0.1:{port}"
            first.goto(url+"/telegram")
            first.wait_for_function("() => !document.getElementById('find-match').disabled")
            assert first.locator("#player-name").input_value() == "Игрок Telegram"
            assert first.url.endswith("/telegram")
            first.locator("#language-button").click()
            assert first.url.endswith("/telegram")
            first.reload()
            first.wait_for_function("() => !document.getElementById('find-match').disabled")
            first.locator("#find-match").click()
            first.locator("#tutorial-offer-later").click()
            first.wait_for_function("() => document.getElementById('matchmaking-status').textContent.includes('both') || document.getElementById('matchmaking-status').textContent.includes('обеих')")
            second.goto(url)
            second.wait_for_function("() => !document.getElementById('find-match').disabled")
            assert second.locator('script[src*="telegram.org"]').count() == 0
            second.locator("#player-name").fill("Browser")
            second.locator("#find-match").click()
            second.locator("#tutorial-offer-later").click()
            for page in (first, second):
                page.wait_for_selector("#connection.online")
            assert first.locator("#room-label").inner_text() == second.locator("#room-label").inner_text()
            first.screenshot(path=str(output/"telegram-lobby.png"))
            # Authentication survives reload, and the same room is restored.
            code = first.locator("#room-label").inner_text()
            first.reload()
            first.wait_for_selector("#connection.online")
            assert first.locator("#room-label").inner_text() == code
            for page in (first, second):
                page.locator("#ready-button").click()
            for page in (first, second):
                page.locator("#mulligan-button").wait_for(state="visible")
                page.locator("#mulligan-button").click()
            first.wait_for_function("() => document.body.classList.contains('in-match')")
            assert snapshot(first, code)["game"]["phase"] == "playing"
            assert snapshot(second, code)["game"]["phase"] == "playing"
            first.screenshot(path=str(output/"telegram-match.png"))
            assert "/telegram" in first.url
            # Invalid launch must leave all entry controls disabled.
            tg.route("https://telegram.org/js/telegram-web-app.js*", lambda route: route.fulfill(content_type="text/javascript", body=sdk.replace("test-query", "forged")))
            first.reload()
            try:
                first.wait_for_function("() => !document.getElementById('toast').hidden")
            except Exception:
                print(first.evaluate("async () => ({url: location.pathname, sdk: !!window.Telegram, identity: await window.FrontiersTelegram?.ready.catch(e => e.message), toast: document.getElementById('toast').textContent, errors: document.body.className})"))
                print(errors)
                first.screenshot(path=str(output/"failure.png"))
                raise
            for control in ("find-match", "create-room", "join-room", "play-bot"):
                assert first.locator("#"+control).is_disabled()
            assert not errors, errors
            browser.close()
        print("PASS: Telegram verified launch, language/reload, mixed matchmaking, reconnect, forged launch, website isolation")
    finally:
        server.should_exit = True
        thread.join(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--output", type=Path, default=Path("artifacts/telegram"))
    args = parser.parse_args()
    run(args.channel, args.output)

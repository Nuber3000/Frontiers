"""Exercise the local worker with the real browser CSP and without network play."""

import argparse
import asyncio
import socket
import threading
import time

from playwright.sync_api import expect, sync_playwright
import uvicorn

from frontiers.app import create_app
from browser_guest import GUEST_SESSION


def run(channel, language, difficulty="normal", faction="burgundy"):
    app = create_app()
    hold_rules, rules_requested = threading.Event(), threading.Event()

    @app.middleware("http")
    async def delay_rules(request, call_next):
        if request.url.path == "/api/local-engine" and hold_rules.is_set():
            rules_requested.set()
            while hold_rules.is_set():
                await asyncio.sleep(.02)
        return await call_next(request)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=2))
        def serve():
            loop = asyncio.SelectorEventLoop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(server.serve(sockets=[listener]))
            finally:
                loop.close()
        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if time.monotonic() > deadline:
                    raise RuntimeError("Test server did not start")
                time.sleep(0.05)

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=channel)
                context = browser.new_context(service_workers="block", locale="ru-RU", viewport={"width": 1280, "height": 720}, reduced_motion="reduce")
                context.add_init_script(GUEST_SESSION)
                page = context.new_page()
                page.add_init_script(GUEST_SESSION)
                page.add_init_script("localStorage.setItem('frontiers.sound',JSON.stringify({enabled:false,volume:0,musicVolume:0}))")
                errors, online_requests, web_sockets = [], [], []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda message: errors.append(message.text) if message.type == "error"
                        and "net::ERR_INTERNET_DISCONNECTED" not in message.text else None)
                page.on("request", lambda request: online_requests.append(request.url) if "/api/rooms" in request.url else None)
                page.on("websocket", lambda ws: web_sockets.append(ws.url))
                page.goto(f"http://127.0.0.1:{port}")
                if language == "en":
                    page.locator("#language-button").click()
                    expect(page.locator("html")).to_have_attribute("lang", "en")
                    expect(page.locator("#play-bot")).to_have_text("Play against a bot")
                page.locator("#player-name").fill("Тест")
                page.locator("#play-bot").click()
                page.locator("#tutorial-offer-later").click()
                expect(page.locator("#bot-setup-dialog")).to_be_visible()
                # Escape closes setup without starting a worker or server room.
                page.keyboard.press("Escape")
                expect(page.locator("#bot-setup-dialog")).to_be_hidden()
                page.locator("#play-bot").click()
                page.locator("#tutorial-offer-later").click()
                # A cancelled download must not leave a worker or a busy button.
                hold_rules.set()
                page.locator("#bot-setup-start").click()
                expect(page.locator("#bot-loading")).to_be_visible()
                deadline = time.monotonic() + 10
                while not rules_requested.is_set() and time.monotonic() < deadline:
                    page.wait_for_timeout(50)
                assert rules_requested.is_set(), "Worker did not request the rules"
                page.locator("#bot-setup-cancel").click()
                expect(page.locator("#bot-setup-dialog")).to_be_hidden()
                expect(page.locator("#play-bot")).to_be_enabled()
                hold_rules.clear()
                expect(page.locator("#room")).to_be_hidden()
                page.locator("#play-bot").click()
                page.locator("#tutorial-offer-later").click()
                page.locator(f'input[name="bot-difficulty"][value="{difficulty}"]').check()
                page.locator("#bot-setup-start").click()
                expect(page.locator("#bot-loading")).to_be_visible()
                try:
                    expect(page.locator("#connection")).to_have_text(
                        "Local game" if language == "en" else "Локальная игра", timeout=25000)
                except AssertionError as error:
                    raise AssertionError(f"Worker startup failed: {errors}") from error
                expect(page.locator("#copy-invite")).to_be_hidden()
                assert page.evaluate("localStorage.getItem('frontiers.bot-difficulty')") == difficulty
                expect(page.locator("#bot-setup-dialog")).to_be_hidden()
                context.set_offline(True)
                page.locator("#faction-select").select_option(faction)
                page.locator("#ready-button").click()
                page.locator("#starter-dialog[open], #mulligan-dialog[open]").first.wait_for()
                if page.locator("#starter-dialog").is_visible():
                    page.locator("#starter-opponent").click()
                page.locator("#mulligan-button").click()
                for _ in range(3):
                    page.locator("#pass-button:enabled, #result-dialog[open]").first.wait_for(timeout=20000)
                    if page.locator("#result-dialog").is_visible():
                        break
                    page.locator("#pass-button").click()
                expect(page.locator("#result-dialog")).to_be_visible(timeout=20000)
                if language == "en":
                    assert page.locator("#result-title").inner_text() in {"Victory!", "Defeat", "Draw"}
                page.locator("#result-continue").click()
                page.locator("#ready-button").click()
                page.locator("#starter-dialog[open], #mulligan-dialog[open]").first.wait_for()
                if page.locator("#starter-dialog").is_visible():
                    page.locator("#starter-me").click()
                expect(page.locator("#mulligan-dialog")).to_be_visible()
                assert not online_requests, online_requests
                assert not web_sockets, web_sockets
                assert not app.state.rooms.rooms
                assert not errors, errors
                browser.close()
        finally:
            hold_rules.clear()
            server.should_exit = True
            thread.join(timeout=5)

    print("Local worker started, played a match offline and began a rematch without opening a server room.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", default="msedge")
    parser.add_argument("--language", choices=("ru", "en"), default="ru")
    parser.add_argument("--difficulty", choices=("easy", "normal", "hard"), default="normal")
    parser.add_argument("--faction", default="burgundy")
    args = parser.parse_args()
    run(args.browser, args.language, args.difficulty, args.faction)

"""Two real HTTP servers and the browser. Only the external Telegram API is stubbed."""

import argparse
import asyncio
import os
import re
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright
from test_telegram import launch
from test_telegram_service import ENV, message

from frontiers.app import create_app
from frontiers.telegram_service import create_service


@contextmanager
def serve(app):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=3)
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        deadline = time.monotonic() + 15
        try:
            while not server.started:
                if time.monotonic() > deadline or not thread.is_alive():
                    raise RuntimeError("Server startup failed")
                time.sleep(0.05)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(10)


def test_flow(browser, url, inbox, outbox, output):
    page = browser.new_page(
        locale="ru-RU",
        viewport={"width": 320, "height": 640},
        has_touch=True,
        service_workers="block",
    )
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(url + "/ru/")
    page.get_by_role("button", name="Нет аккаунта? Создать").tap()
    page.locator("#account-username").fill("telegram_user")
    for field in ("#account-password", "#account-confirm-password"):
        page.locator(field).fill("Pass-test-456")
    submit = page.locator("#account-register-form button[type=submit]")
    submit.tap()
    link = page.locator(".telegram-link")
    expect(link).to_be_visible()
    first = link.get_attribute("href")
    page.get_by_role("button", name="Запросить новый код").tap()
    expect(link).not_to_have_attribute("href", first)
    href = link.get_attribute("href")
    assert re.fullmatch(
        r"https://t.me/test_frontiers_bot\?start=[a-zA-Z0-9_-]{32}", href
    )
    assert page.request.get(url + "/api/account").json()["user"] is None
    inbox.put({"update_id": 5, "message": message(href.split("=")[1])})
    reply = outbox.get(timeout=5)
    assert reply["chat_id"] == 123 and "telegram_user" in reply["text"]
    code = re.search(r"\b\d{8}\b", reply["text"])[0]
    assert code not in page.locator("body").inner_text()
    dialog = page.locator("#account-auth-dialog")
    assert dialog.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    dialog.screenshot(path=str(output / "verification.png"))
    page.locator("#telegram-code").fill(code)
    with page.expect_navigation():
        submit.tap()
    expect(page.locator("#dashboard-player-name")).to_have_text("telegram_user")
    page.locator("#dashboard-player-name").tap()
    expect(page.locator(".friend-stats dd")).to_have_text(["1000", "0", "—"])
    page.locator("#info-dialog").screenshot(path=str(output / "own-profile.png"))
    assert not errors, errors
    # Exercise RPC with actual signed launch data on both clients.
    other = browser.new_context()
    for i, client in enumerate((page.request, other.request)):
        assert client.post(
            url + "/api/telegram/session", data={"init_data": launch(100 + i)}
        ).ok
        match = client.post(
            url + "/api/matchmaking",
            data={"name": str(i)},
            headers={"X-Frontiers-Client": "telegram"},
        ).json()
    assert match["backend"] == "telegram"
    room = url + "/api/rooms/" + match["room"]["code"]
    for client in (page.request, other.request):
        assert client.post(room + "/ready", data={}).ok
    for i, client in enumerate((page.request, other.request)):
        assert client.post(
            room + "/actions", data={"version": i, "type": "mulligan"}
        ).ok
    assert page.request.get(room).json()["game"]["phase"] == "playing"
    return match["room"]["code"]


def run(channel, output):
    output.mkdir(parents=True, exist_ok=True)
    inbox, outbox = Queue(), Queue()

    async def api(method, **params):
        if method == "getMe":
            return {"username": "test_frontiers_bot"}
        if method == "getUpdates":
            await asyncio.sleep(0.03)
            try:
                return [inbox.get_nowait()]
            except Empty:
                return []
        assert method == "sendMessage"
        outbox.put(params)
        return True

    with patch.dict(os.environ, ENV):
        worker = create_service()
        worker.state.bot.api = api
        with serve(worker) as endpoint:
            os.environ["FRONTIERS_TELEGRAM_SERVICE_URL"] = endpoint
            app = create_app()
            try:
                with serve(app) as url, sync_playwright() as p:
                    browser = p.chromium.launch(
                        headless=True,
                        **({"channel": channel} if channel != "chromium" else {}),
                    )
                    code = test_flow(browser, url, inbox, outbox, output)
                    assert app.state.rooms.get(code).backend == "telegram"
                    browser.close()
            finally:
                app.state.accounts.db.close()
    print(
        "PASS: Telegram registration, code reissue, dashboard profile and two-server game"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", default="msedge")
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/telegram-accounts")
    )
    args = parser.parse_args()
    run(args.browser, args.output)

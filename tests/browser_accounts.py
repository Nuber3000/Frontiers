"""Account UI across independent browsers, shared decks, safe text and cloud persistence."""

import argparse
import asyncio
import json
import socket
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

import uvicorn
from browser_guest import GUEST_ON_ENTRY
from playwright.sync_api import sync_playwright

from frontiers.app import create_app


def run(channel, output):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        app = create_app(account_path=str(Path(temporary) / "accounts.sqlite3"))
        loop = (
            asyncio.SelectorEventLoop()
            if hasattr(asyncio, "SelectorEventLoop")
            else asyncio.new_event_loop()
        )
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        )
        thread = threading.Thread(
            target=lambda: loop.run_until_complete(server.serve()), daemon=True
        )
        thread.start()
        deadline = time.monotonic() + 15
        while not server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("Server did not start")
            time.sleep(0.05)
        url = f"http://127.0.0.1:{port}"
        errors = []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True, channel=channel)
                contexts = [
                    browser.new_context(
                        locale="ru-RU", viewport={"width": 1440, "height": 1000}
                    )
                    for _ in range(3)
                ]
                pages = [context.new_page() for context in contexts]
                for guest_surface in pages: guest_surface.add_init_script(GUEST_ON_ENTRY)
                for page in pages:
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("dialog", lambda dialog: dialog.accept())
                first, second, other = pages

                def account(page, name, register=True):
                    page.goto(url + "/ru/")
                    page.wait_for_selector("#play-bot:not([disabled])")
                    page.locator("#account-button").click()
                    if register:
                        page.get_by_role("button", name="Нет аккаунта? Создать", exact=True).click()
                    page.locator("#account-username").fill(name)
                    page.locator("#account-password").fill(
                        "Safe ' <html> !123"
                    )
                    if register:
                        page.locator("#account-confirm-password").fill("Safe ' <html> !123")
                    with page.expect_navigation():
                        page.locator("#account-auth-dialog").get_by_role(
                            "button",
                            name="Создать аккаунт" if register else "Войти",
                            exact=True,
                        ).click()
                    page.locator("#account-button").filter(has_text=name).wait_for()

                def lobby(page):
                    page.locator("#player-name").fill("Хранитель")
                    page.locator("#create-room").click()
                    if page.locator("#tutorial-offer-later").is_visible():
                        page.locator("#tutorial-offer-later").click()
                    page.wait_for_selector("#connection.online")

                try:
                    account(first, "deck_author")
                    lobby(first)
                    first.locator("#saved-decks").click()
                    first.locator("#saved-deck-name").fill(
                        "<img src=x onerror=alert(1)>"
                    )
                    first.locator(".save-deck-form button").click()
                    first.locator("#toast").filter(has_text="без HTML").wait_for()
                    assert first.locator(".saved-deck-item").count() == 0
                    first.locator("#saved-deck-name").fill("Стража O’Brien")
                    first.locator(".save-deck-form button").click()
                    first.locator("[data-action=share]").click()
                    link = first.get_by_label("Ссылка на колоду").input_value()
                    first.locator("#info-dialog").screenshot(
                        path=str(output / "share-dialog.png")
                    )
                    account(second, "deck_author", False)
                    lobby(second)
                    second.locator("#saved-decks").click()
                    second.get_by_role(
                        "heading", name="Стража O’Brien", exact=True
                    ).wait_for()
                    assert second.locator(".saved-deck-item").count() == 1
                    account(other, "deck_reader")
                    other.goto(link)
                    other.get_by_role(
                        "heading", name="Добавить колоду", exact=True
                    ).wait_for()
                    assert not other.locator("#account-auth-dialog").is_visible()
                    other.get_by_role(
                        "button", name="Сохранить колоду", exact=True
                    ).click()
                    other.locator("#toast").filter(has_text="сохранена").wait_for()
                    lobby(other)
                    other.locator("#saved-decks").click()
                    other.get_by_role(
                        "heading", name="Стража O’Brien", exact=True
                    ).wait_for()
                    assert other.locator(".saved-deck-item").count() == 1
                    other.locator("#close-info").click()
                    other.locator("#leave-view").click()
                    other.goto(url + "/en/")
                    other.set_viewport_size({"width": 390, "height": 844})
                    other.locator("#account-button").click()
                    other.locator(".account-dialog").filter(
                        has_text="Rating:"
                    ).wait_for()
                    assert not other.locator(".account-dialog").evaluate(
                        "element => /[А-Яа-яЁё]/.test(element.textContent)"
                    )
                    assert other.evaluate(
                        "document.documentElement.scrollWidth <= innerWidth"
                    )
                    other.locator("#info-dialog").screenshot(
                        path=str(output / "account-mobile-en.png")
                    )
                    assert not errors, errors
                    print(
                        json.dumps(
                            {
                                "cross_device": "ok",
                                "shared_import": "ok",
                                "html_rejected": "ok",
                                "mobile_and_english": "ok",
                                "js_errors": errors,
                            }
                        )
                    )
                except Exception:
                    for i, page in enumerate(pages):
                        with suppress(Exception):
                            page.screenshot(
                                path=str(output / f"accounts-failure-{i}.png"),
                                full_page=True,
                            )
                    raise
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            loop.close()
            app.state.accounts.db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", default="msedge")
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/browser-accounts")
    )
    args = parser.parse_args()
    run(args.browser, args.output)

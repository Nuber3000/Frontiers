"""Offline edits survive restart, conflicts retain both copies, retries and account switches are safe."""

import argparse
import asyncio
import socket
import threading
import time
from contextlib import suppress
from pathlib import Path

import uvicorn
from browser_guest import GUEST_ON_ENTRY
from playwright.sync_api import expect, sync_playwright

from frontiers.app import create_app

PASSWORD = "Deck-sync-123!"


def run(channel, output):
    output.mkdir(parents=True, exist_ok=True)
    app = create_app()
    app.state.abuse.limits["auth"] = (100, 100)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    loop = (
        asyncio.SelectorEventLoop()
        if hasattr(asyncio, "SelectorEventLoop")
        else asyncio.new_event_loop()
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            timeout_graceful_shutdown=2,
        )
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
    origin = f"http://127.0.0.1:{port}"
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True, **({"channel": channel} if channel != "chromium" else {})
            )
            contexts = [
                browser.new_context(
                    locale="ru-RU", viewport={"width": 1440, "height": 1000}
                )
                for _ in range(2)
            ]
            a, b = [context.new_page() for context in contexts]
            for guest_surface in (a, b): guest_surface.add_init_script(GUEST_ON_ENTRY)
            for page in (a, b):
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("dialog", lambda dialog: dialog.accept())
                page.set_default_timeout(30000)

            def wait_for(predicate, page=a, timeout=30000):
                deadline = time.monotonic() + timeout / 1000
                while not predicate():
                    if time.monotonic() > deadline:
                        raise AssertionError("Condition timed out")
                    page.wait_for_timeout(100)

            def sign_in(page, register):
                page.goto(origin + "/ru/")
                page.wait_for_selector("#play-bot:not([disabled])")
                page.locator("#account-button").click()
                if register:
                    page.get_by_role("button", name="Нет аккаунта? Создать", exact=True).click()
                page.locator("#account-username").fill("sync_alpha")
                page.locator("#account-password").fill(PASSWORD)
                if register:
                    page.locator("#account-confirm-password").fill(PASSWORD)
                with page.expect_navigation():
                    page.locator("#account-auth-dialog").get_by_role(
                        "button",
                        name="Создать аккаунт" if register else "Войти",
                        exact=True,
                    ).click()
                page.locator("#account-button").filter(has_text="sync_alpha").wait_for()

            def lobby(page):
                page.locator("#player-name").fill("Sync player")
                page.locator("#create-room").click()
                if page.locator("#tutorial-offer-dialog").is_visible():
                    page.locator("#tutorial-offer-later").click()
                page.wait_for_selector("#connection.online")

            def saved(page):
                page.locator("#saved-decks").click()

            try:
                sign_in(a, True)
                uid = a.request.get(origin + "/api/account").json()["user"]["id"]
                alpha_cookie = next(
                    cookie
                    for cookie in contexts[0].cookies()
                    if cookie["name"] == "frontiers_account"
                )
                lobby(a)
                saved(a)
                a.locator("#saved-deck-name").fill("Shared strategy")
                a.locator(".save-deck-form button").click()
                a.get_by_role("heading", name="Shared strategy", exact=True).wait_for()
                a.locator("#close-info").click()
                wait_for(lambda: len(app.state.accounts.decks(uid)) == 1)
                original = app.state.accounts.decks(uid)[0]
                sign_in(b, False)
                lobby(b)
                contexts[0].set_offline(True)
                a.locator(
                    "#collection .card-adjust button:not([disabled])"
                ).first.click()
                saved(a)
                a.locator("[data-action=update]").click()
                a.locator("#close-info").click()
                b.locator("#leader-select").select_option("fog")
                saved(b)
                b.locator("[data-action=update]").click()
                b.locator("#close-info").click()
                wait_for(lambda: app.state.accounts.decks(uid)[0]["leader"] == "fog", b)
                contexts[0].set_offline(False)
                wait_for(lambda: len(app.state.accounts.decks(uid)) == 2)
                cloud = app.state.accounts.decks(uid)
                self_original = next(
                    deck for deck in cloud if deck["id"] == original["id"]
                )
                copy = next(deck for deck in cloud if deck["id"] != original["id"])
                assert self_original["leader"] == "fog"
                assert (
                    len(copy["cards"]) == len(original["cards"]) + 1
                    and "локальная копия" in copy["name"]
                )
                saved(a)
                a.locator(".saved-deck-item").filter(
                    has=a.get_by_role("heading", name=copy["name"], exact=True)
                ).wait_for()
                contexts[0].set_offline(True)
                a.locator(".saved-deck-item").filter(
                    has=a.get_by_role("heading", name=copy["name"], exact=True)
                ).locator("[data-action=delete]").click()
                expect(a.locator(".saved-deck-item")).to_have_count(1)
                a.locator("#close-info").click()
                contexts[0].set_offline(False)
                wait_for(lambda: len(app.state.accounts.decks(uid)) == 1)
                lost = [False]

                def lose_ack(route):
                    body = route.request.post_data_json
                    if not lost[0] and any(
                        op["type"] == "put" for op in body.get("operations", [])
                    ):
                        route.fetch()
                        route.abort("failed")
                        lost[0] = True
                    else:
                        route.continue_()

                a.route("**/api/account/deck-sync", lose_ack)
                saved(a)
                a.locator("#saved-deck-name").fill("Lost response")
                a.locator(".save-deck-form button").click()
                a.get_by_role("heading", name="Lost response", exact=True).wait_for()
                a.locator("#close-info").click()
                wait_for(
                    lambda: (
                        lost[0]
                        and any(
                            deck["name"] == "Lost response"
                            for deck in app.state.accounts.decks(uid)
                        )
                    )
                )
                a.unroute("**/api/account/deck-sync", lose_ack)
                a.reload()
                a.wait_for_selector("#connection.online")
                wait_for(
                    lambda: (
                        len(
                            [
                                deck
                                for deck in app.state.accounts.decks(uid)
                                if deck["name"] == "Lost response"
                            ]
                        )
                        == 1
                    )
                )
                # Same browser changes cookies while edits still belong to alpha's local outbox.
                contexts[0].set_offline(True)
                a.locator(
                    "#collection .card-adjust button:not([disabled])"
                ).first.click()
                saved(a)
                a.locator(".saved-deck-item").filter(
                    has=a.get_by_role("heading", name="Shared strategy", exact=True)
                ).locator("[data-action=update]").click()
                a.locator("#close-info").click()
                token, beta = app.state.accounts.authenticate(
                    "sync_beta", PASSWORD, True
                )
                contexts[0].add_cookies([{**alpha_cookie, "value": token}])
                before = app.state.accounts.decks(uid)
                contexts[0].set_offline(False)
                a.wait_for_timeout(1500)
                assert app.state.accounts.decks(beta["id"]) == []
                assert app.state.accounts.decks(uid) == before
                contexts[0].add_cookies([alpha_cookie])
                a.evaluate("dispatchEvent(new Event('online'))")
                wait_for(
                    lambda: any(
                        deck["id"] == original["id"]
                        and len(deck["cards"]) != len(original["cards"])
                        for deck in app.state.accounts.decks(uid)
                    )
                )
                assert app.state.accounts.decks(beta["id"]) == []
                assert not errors, errors
                print(
                    {
                        "offline_edits": "ok",
                        "cross_device_conflict_copy": "ok",
                        "delete_sync": "ok",
                        "lost_response_retry": "ok",
                        "account_switch_isolation": "ok",
                        "js_errors": errors,
                    }
                )
            except Exception:
                for index, page in enumerate((a, b)):
                    with suppress(Exception):
                        page.screenshot(
                            path=str(output / f"failure-{index}.png"), full_page=True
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
    parser.add_argument("--output", type=Path, default=Path("artifacts/browser-sync"))
    args = parser.parse_args()
    run(args.browser, args.output)

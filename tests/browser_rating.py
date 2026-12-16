"""Server rating changes survive reload and remain readable offline."""

import argparse
import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import uvicorn
from browser_smoke import assert_lobby_fits
from playwright.sync_api import expect, sync_playwright

from frontiers.app import create_app


def run(channel, output):
    output.mkdir(parents=True, exist_ok=True)
    app = create_app()
    app.state.abuse.limits["auth"] = (100, 100)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    loop = asyncio.new_event_loop()
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="error",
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
                    locale=locale,
                    viewport={"width": 1440, "height": 900},
                    service_workers="block",
                    reduced_motion="reduce",
                )
                for locale in ("ru-RU", "en-US")
            ]
            pages = [context.new_page() for context in contexts]
            for index, page in enumerate(pages):
                page.add_init_script(
                    "localStorage.setItem('frontiers.sound',JSON.stringify({enabled:false,volume:0,musicEnabled:false,musicVolume:0}));"
                )
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("dialog", lambda dialog: dialog.accept())
                reply = contexts[index].request.post(
                    origin + "/api/account/register",
                    data={
                        "username": f"rating_{index}",
                        "password": "test password 123",
                    },
                )
                assert reply.status == 201, reply.text()
                page.goto(origin + ("/ru/" if index == 0 else "/en/"))
                expect(page.locator("#account-button")).to_contain_text("1000")
            first = pages[0]
            try:
                for index, page in enumerate(pages):
                    page.locator("#player-name").fill(f"Player {index}")
                    page.locator("#find-match").click()
                    if page.locator("#tutorial-offer-dialog").is_visible():
                        page.locator("#tutorial-offer-later").click()
                for page in pages:
                    expect(page.locator("#lobby-rating")).to_contain_text(
                        "1000", timeout=15000
                    )
                for width, height in ((1920, 1080), (1366, 768), (1280, 720), (1024, 768)):
                    first.set_viewport_size({"width": width, "height": height})
                    assert_lobby_fits(first)
                first.set_viewport_size({"width": 1440, "height": 900})
                code = first.locator("#room-label").inner_text()
                first.locator("#lobby").screenshot(
                    path=str(output / "rating-deck-selection.png")
                )
                for page in pages:
                    page.locator("#ready-button").click()
                first.locator("#mulligan-dialog").wait_for(state="visible")
                first.locator("#mulligan-concede").click()
                for index, page in enumerate(pages):
                    expect(page.locator("#result-dialog")).to_be_visible(timeout=15000)
                    page.locator("#result-continue").click()
                    expect(page.locator("#lobby-rating")).to_have_text(
                        "Рейтинг: 988" if index == 0 else "Rating: 1012"
                    )
                    page.locator("#match-history").click()
                    expect(page.locator(".history-rating")).to_have_text(
                        "Рейтинг: −12 · 1000 → 988"
                        if index == 0
                        else "Rating: +12 · 1000 → 1012"
                    )
                    expect(page.locator(".history-rating")).to_have_class(
                        "history-rating rating-loss"
                        if index == 0
                        else "history-rating rating-gain"
                    )
                    page.locator("#close-info").click()
                first.evaluate(
                    """() => { const key='frontiers.profile.v1.history'; const items=JSON.parse(localStorage.getItem(key)); delete items[0].rating; localStorage.setItem(key,JSON.stringify(items)); }"""
                )
                first.reload()
                expect(first.locator("#result-dialog")).to_be_visible()
                first.locator("#result-continue").click()
                first.locator("#match-history").click()
                expect(first.locator(".history-rating")).to_have_text(
                    "Рейтинг: −12 · 1000 → 988"
                )
                assert first.locator(".history-item").count() == 1
                for width, height in ((320, 568), (390, 844), (844, 390), (1440, 900)):
                    first.set_viewport_size({"width": width, "height": height})
                    assert first.locator("#info-dialog").evaluate(
                        "el => el.scrollWidth <= el.clientWidth + 1"
                    )
                first.set_viewport_size({"width": 390, "height": 844})
                first.locator("#info-dialog").screenshot(
                    path=str(output / "rating-history-mobile.png")
                )
                first.locator("#close-info").click()
                expect(first.locator("#lobby-rating")).to_have_text("Рейтинг: 988")
                assert first.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
                contexts[0].set_offline(True)
                first.locator("#match-history").click()
                expect(first.locator(".history-rating")).to_have_text(
                    "Рейтинг: −12 · 1000 → 988"
                )
                contexts[0].set_offline(False)
                first.locator("#close-info").click()
                # The same room can exercise the unranked result path without test APIs.
                room = app.state.rooms.get(code)

                async def unrank():
                    async with room.lock:
                        room.ranked = False

                asyncio.run_coroutine_threadsafe(unrank(), loop).result(5)
                for page in pages:
                    page.locator("#ready-button").click()
                first.locator("#mulligan-dialog").wait_for(state="visible")
                first.locator("#mulligan-concede").click()
                for index, page in enumerate(pages):
                    expect(page.locator("#result-dialog")).to_be_visible()
                    page.locator("#result-continue").click()
                    page.locator("#match-history").click()
                    expect(page.locator(".history-rating").first).to_have_text(
                        "Рейтинг: 0 · Нерейтинговый матч"
                        if index == 0
                        else "Rating: 0 · Unranked match"
                    )
                    assert page.locator(".history-item").count() == 2
                assert not errors, errors
                print(
                    json.dumps(
                        {
                            "deck_rating": "ok",
                            "win_loss_deltas": "ok",
                            "reload_recovery": "ok",
                            "offline_history": "ok",
                            "unranked": "ok",
                            "mobile_ru_en": "ok",
                            "js_errors": errors,
                        }
                    )
                )
            except Exception:
                for index, page in enumerate(pages):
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
    parser.add_argument("--output", type=Path, default=Path("artifacts/browser-rating"))
    args = parser.parse_args()
    run(args.browser, args.output)

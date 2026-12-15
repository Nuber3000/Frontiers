"""Touch access to both public discard piles across mobile layouts and turns."""

import argparse
import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import uvicorn
from browser_guest import GUEST_ON_ENTRY
from playwright.sync_api import expect, sync_playwright
from test_engine import fixture, put

from frontiers.app import create_app


def run(channel, output):
    output.mkdir(parents=True, exist_ok=True)
    app = create_app()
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
                    viewport={"width": 390, "height": 844},
                    has_touch=True,
                    is_mobile=True,
                    service_workers="block",
                    reduced_motion="reduce",
                )
                for locale in ("ru-RU", "en-US")
            ]
            pages = [context.new_page() for context in contexts]
            for page in pages:
                page.add_init_script(GUEST_ON_ENTRY)
                page.add_init_script(
                    "localStorage.setItem('frontiers.sound',JSON.stringify({enabled:false,volume:0,musicEnabled:false,musicVolume:0}));"
                )
                page.on("pageerror", lambda error: errors.append(str(error)))
            first, second = pages
            try:
                first.goto(origin + "/ru/")
                first.locator("#player-name").fill("Первый")
                first.locator("#create-room").click()
                if first.locator("#tutorial-offer-dialog").is_visible():
                    first.locator("#tutorial-offer-later").click()
                first.wait_for_selector("#connection.online", state="attached")
                code = first.locator("#room-label").inner_text()
                second.goto(origin + "/en/?room=" + code)
                second.locator("#player-name").fill("Second")
                second.locator("#join-room").click()
                second.wait_for_selector("#connection.online", state="attached")
                game = fixture(
                    ["scorch"] + ["knight"] * 9,
                    ["crossbow", "spy_scribe"] + ["knight"] * 8,
                )
                game.players[0].discard = [
                    game._new_card("knight"),
                    game._new_card("scorch"),
                ]
                game.players[1].discard = [game._new_card("crossbow")]
                put(game, 0, "knight")
                put(game, 1, "knight")

                async def install():
                    room = app.state.rooms.rooms[code]
                    async with room.lock:
                        room.game = game
                        room.changed()

                asyncio.run_coroutine_threadsafe(install(), loop).result(timeout=5)
                for page, language in zip(pages, ("ru", "en")):
                    page.goto(origin + f"/{language}/?room=" + code)
                    expect(page.locator("#arena")).to_be_visible()

                def check_button(page, selector):
                    trigger = page.locator(selector)
                    expect(trigger).to_be_visible()
                    assert trigger.evaluate(
                        """e => {const r=e.getBoundingClientRect();return r.width>=40 && r.height>=30 && r.x>=0 && r.y>=0 && r.right<=innerWidth && r.bottom<=innerHeight && (()=>{const h=document.querySelector(".hand-panel").getBoundingClientRect();return r.right<=h.x || r.x>=h.right || r.bottom<=h.y || r.y>=h.bottom;})() && document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.closest('button')===e;}"""
                    ), (selector, page.viewport_size, trigger.bounding_box())
                    return trigger

                layouts = [
                    (320, 568),
                    (360, 640),
                    (390, 844),
                    (430, 932),
                    (768, 1024),
                    (568, 320),
                    (667, 375),
                    (844, 390),
                    (932, 430),
                    (1080, 460),
                ]
                for width, height in layouts:
                    first.set_viewport_size({"width": width, "height": height})
                    own = check_button(first, "#mobile-own-discard")
                    enemy = check_button(first, "#mobile-enemy-discard")
                    expect(own).to_have_text("Сброс · 2")
                    expect(enemy).to_have_text("Сброс · 1")
                    own.tap()
                    expect(first.locator("#info-content h2")).to_have_text("Ваш сброс")
                    expect(
                        first.locator('#info-content [data-discard-side="0"] .card')
                    ).to_have_count(2)
                    assert not first.locator(
                        '#info-content [data-card-key="spy_scribe"]'
                    ).count()
                    if (width, height) == (390, 844):
                        first.locator('#info-content [data-card-key="knight"]').tap()
                        expect(
                            first.locator("#info-content .card-details")
                        ).to_be_visible()
                    first.locator("#close-info").tap()
                    enemy.tap()
                    expect(first.locator("#info-content h2")).to_have_text(
                        "Сброс соперника"
                    )
                    expect(
                        first.locator('#info-content [data-discard-side="1"] .card')
                    ).to_have_count(1)
                    first.locator("#close-info").tap()
                    assert first.evaluate(
                        "document.documentElement.scrollWidth <= innerWidth"
                    )
                    if (width, height) in {(320, 568), (390, 844), (844, 390)}:
                        first.screenshot(
                            path=str(output / f"discard-{width}x{height}.png")
                        )
                second.locator("#mobile-own-discard").tap()
                expect(second.locator("#info-content h2")).to_have_text(
                    "Your discard pile"
                )
                expect(
                    second.locator('#info-content [data-discard-side="1"] .card')
                ).to_have_count(1)
                second.locator("#close-info").tap()
                second.locator("#mobile-enemy-discard").tap()
                expect(second.locator("#info-content h2")).to_have_text(
                    "Opponent’s discard pile"
                )
                expect(
                    second.locator('#info-content [data-discard-side="0"] .card')
                ).to_have_count(2)
                second.locator("#close-info").tap()

                # Counts and inspection also work after a real move, during the other turn.
                first.set_viewport_size({"width": 390, "height": 844})
                first.locator('#hand [data-card-key="scorch"]').tap()
                first.locator("#selection-info .primary").tap()
                expect(first.locator("#mobile-own-discard")).to_have_text(
                    "Сброс · 4", timeout=15000
                )
                expect(first.locator("#mobile-enemy-discard")).to_have_text("Сброс · 2")
                expect(first.locator("#pass-button")).to_be_disabled()
                first.locator("#mobile-own-discard").tap()
                expect(
                    first.locator('#info-content [data-discard-side="0"] .card')
                ).to_have_count(4)
                first.locator("#close-info").tap()
                first.set_viewport_size({"width": 1440, "height": 900})
                expect(first.locator("#mobile-own-discard")).to_be_hidden()
                first.locator("#own-discard").click()
                expect(
                    first.locator('#info-content [data-discard-side="0"] .card')
                ).to_have_count(4)
                first.locator("#close-info").click()
                # Empty piles remain inspectable and identify the correct player.
                game.players[1].discard.clear()
                asyncio.run_coroutine_threadsafe(install(), loop).result(timeout=5)
                second.reload()
                expect(second.locator("#mobile-own-discard")).to_have_text(
                    "Discard · 0"
                )
                second.locator("#mobile-own-discard").tap()
                expect(second.locator("#info-content")).to_contain_text(
                    "The discard pile is empty."
                )
                assert not errors, errors
                print(
                    json.dumps(
                        {
                            "portrait_and_landscape": layouts,
                            "both_discards": "ok",
                            "both_player_sides": "ok",
                            "ru_en": "ok",
                            "counts_after_scorch": "ok",
                            "opponent_turn": "ok",
                            "empty_discard": "ok",
                            "desktop": "ok",
                            "js_errors": errors,
                        }
                    )
                )
            except Exception:
                first.screenshot(path=str(output / "failure.png"), full_page=True)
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
        "--output", type=Path, default=Path("artifacts/browser-mobile-discard")
    )
    args = parser.parse_args()
    run(args.browser, args.output)

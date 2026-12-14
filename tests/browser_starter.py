"""Choose initiative before mulligan; keep swaps and respect chooser permissions."""

import argparse
import asyncio
from pathlib import Path
import socket
import threading
import time

import uvicorn
from playwright.sync_api import expect, sync_playwright

from frontiers.app import create_app
from frontiers.catalog import STARTER_DECK
from frontiers.ellifarn import ELLIFARN_DECK
from frontiers.engine import Game
from browser_guest import GUEST_ON_ENTRY


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    app = create_app()
    loops = []
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2))

        def serve():
            loop = asyncio.SelectorEventLoop()
            loops.append(loop)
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
                time.sleep(.05)
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="msedge")
                pages = [browser.new_page(locale=locale, viewport={"width":1366,"height":900})
                         for locale in ("ru-RU", "en-US")]
                for guest_surface in pages: guest_surface.add_init_script(GUEST_ON_ENTRY)
                errors = []
                for page in pages:
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.add_init_script("localStorage.setItem('frontiers.sound',JSON.stringify({enabled:false,volume:0,musicVolume:0}))")
                code = pages[0].request.post(base + "/api/rooms", data={"name":"First"}).json()["code"]
                pages[1].request.post(base + f"/api/rooms/{code}/join", data={"name":"Second"})
                room = app.state.rooms.rooms[code]

                def load(leaders, live=False):
                    decks = [ELLIFARN_DECK if leader.startswith("ellifarn_") else STARTER_DECK
                             for leader in leaders]
                    room.game = Game.create(["First", "Second"], decks, leaders, seed=7)
                    room.changed()
                    if live:
                        asyncio.run_coroutine_threadsafe(room.broadcast(), loops[0]).result(5)
                    else:
                        for page in pages:
                            page.goto(base + f"/?room={code}")
                            expect(page.locator("#connection.online")).to_be_visible()

                for chooser, leaders in ((0, ["ellifarn_trade", "sun"]),
                                         (1, ["sun", "ellifarn_aim"])):
                    load(leaders, live=chooser == 1)
                    mine, other = pages[chooser], pages[1 - chooser]
                    assert room.game.starter_chooser == chooser
                    expect(mine.locator("#starter-dialog")).to_be_visible()
                    expect(mine.locator("#mulligan-dialog")).to_be_hidden()
                    expect(other.locator("#starter-dialog")).to_be_hidden()
                    expect(other.locator("#mulligan-dialog")).to_be_visible()
                    mine.keyboard.press("Escape")
                    expect(mine.locator("#starter-dialog")).to_be_visible()
                    expect(mine.locator("#starter-title")).to_have_text(
                        "Кто ходит первым?" if chooser == 0 else "Who goes first?")
                    if chooser == 1:
                        mine.set_viewport_size({"width":390,"height":844})
                    assert mine.locator("#starter-dialog").evaluate(
                        "e => {const r=e.getBoundingClientRect();return r.left>=0 && r.top>=0 && r.right<=innerWidth && r.bottom<=innerHeight && e.scrollWidth<=e.clientWidth}")
                    mine.screenshot(path=str(output / f"starter-{chooser}.png"))
                    version = room.game.version
                    mine.locator("#starter-opponent").click()
                    expect(mine.locator("#starter-dialog")).to_be_hidden()
                    expect(mine.locator("#mulligan-dialog")).to_be_visible()
                    assert room.game.version == version
                    # Selecting a different first player never confirms or loses chosen swaps.
                    mine.locator("#mulligan-select").click()
                    selected = mine.locator("#mulligan-cards .selected").get_attribute("data-card-id")
                    mine.locator("#starter-change").click()
                    expect(mine.locator("#starter-dialog")).to_be_visible()
                    expect(mine.locator("#mulligan-dialog")).to_be_hidden()
                    mine.locator("#starter-me").click()
                    expect(mine.locator("#mulligan-count")).to_have_text("1/4")
                    assert mine.locator("#mulligan-cards .selected").get_attribute("data-card-id") == selected
                    assert room.game.version == version
                    # Exercise both choices and both confirmation orders.
                    target = chooser
                    if chooser == 0:
                        mine.locator("#starter-change").click()
                        mine.locator("#starter-opponent").click()
                        target = 1 - chooser
                        other.locator("#mulligan-button").click()
                        expect(other.locator("#mulligan-dialog")).to_have_class("mulligan-dialog waiting")
                    mine.locator("#mulligan-button").click()
                    if chooser == 1:
                        expect(mine.locator("#mulligan-dialog")).to_have_class("mulligan-dialog waiting")
                        expect(mine.locator("#starter-dialog")).to_be_hidden()
                        other.locator("#mulligan-button").click()
                    for page in pages:
                        expect(page.locator("#mulligan-dialog")).to_be_hidden()
                        expect(page.locator("#starter-dialog")).to_be_hidden()
                    assert (room.game.phase, room.game.turn, room.game.round_starter) == ("playing",target,target)
                    assert selected not in [card.id for card in room.game.players[chooser].hand]

                # In a mirror, only the server-authorized side sees the initiative choice.
                load(["ellifarn_trade", "ellifarn_aim"], live=True)
                chooser = room.game.starter_chooser
                expect(pages[chooser].locator("#starter-dialog")).to_be_visible()
                expect(pages[1 - chooser].locator("#starter-dialog")).to_be_hidden()
                expect(pages[1 - chooser].locator("#mulligan-dialog")).to_be_visible()
                pages[chooser].locator("#starter-home").click()
                expect(pages[chooser].locator("#landing")).to_be_visible()
                expect(pages[chooser].locator("#starter-dialog")).to_be_hidden()
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(5)
    print("Initiative picker before mulligan, both sides, actual turn, preserved swaps, rematch, mirror, RU/EN and mobile passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/browser/starter"))
    run(parser.parse_args().output)

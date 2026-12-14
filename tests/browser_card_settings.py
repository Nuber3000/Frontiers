import argparse
import asyncio
from pathlib import Path
import socket
import threading
import time

import uvicorn
from playwright.sync_api import expect, sync_playwright
from frontiers.app import create_app
from test_engine import fixture, put
from browser_guest import GUEST_ON_ENTRY


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        app = create_app()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2))
        def serve():
            loop = asyncio.SelectorEventLoop()
            asyncio.set_event_loop(loop)
            try: loop.run_until_complete(server.serve(sockets=[listener]))
            finally: loop.close()
        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if time.monotonic() > deadline: raise RuntimeError("Server did not start")
                time.sleep(.05)
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="msedge")
                page = browser.new_page(locale="ru-RU", viewport={"width":1366,"height":900})
                page.add_init_script(GUEST_ON_ENTRY)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                code = page.request.post(url + "/api/rooms", data={"name":"Review"}).json()["code"]
                page.goto(url + f"/?room={code}")
                expect(page.locator("#connection.online")).to_be_visible()
                expect(page.locator("#sound-button")).not_to_have_attribute("title")
                page.locator("#sound-button").hover()
                expect(page.locator("#game-tooltip")).to_have_text("Настройки звука")
                page.locator("#sound-button").click()
                expect(page.locator("#sound-enabled")).to_have_count(0)
                expect(page.locator('label[for="sound-volume"] span')).to_have_text("Эффекты")
                page.locator("#effects-mute").click()
                expect(page.locator("#effects-mute")).to_have_attribute("aria-pressed","true")
                page.locator("#music-mute").click()
                expect(page.locator("#music-mute")).to_have_attribute("aria-pressed","true")
                expect(page.locator("#music-volume")).to_have_value("20")
                page.locator("#effects-mute").click()
                expect(page.locator("#effects-mute")).to_have_attribute("aria-pressed","false")
                expect(page.locator("#music-mute")).to_have_attribute("aria-pressed","true")
                page.reload()
                expect(page.locator("#connection.online")).to_be_visible()
                page.locator("#sound-button").click()
                expect(page.locator("#music-mute")).to_have_attribute("aria-pressed","true")
                expect(page.locator("#sound-volume")).to_have_value("25")
                page.screenshot(path=str(output / "sound-controls.png"))
                page.locator("#music-mute").click()
                expect(page.locator("#music-mute")).to_have_attribute("aria-pressed","false")
                expect(page.locator("#music-volume")).to_have_value("20")
                page.locator("#sound-close").click()
                page.locator("#leader-select").select_option("academy")
                page.locator("#lobby-leader").click()
                expect(page.locator(".leader-detail-card .card-name, .leader-detail-card .card-ribbon")).to_have_count(0)
                expect(page.locator(".leader-detail-card .leader-preview-caption")).to_contain_text("Военная академия")
                frame = page.locator(".leader-detail-card").bounding_box()
                art = page.locator(".leader-detail-card .card-art").bounding_box()
                assert abs(frame["width"] / frame["height"] - .75) < .02
                assert art["height"] >= frame["height"] - 10
                page.screenshot(path=str(output / "leader-description.png"))
                page.locator("#close-info").click()
                catalog = page.request.get(url + "/api/catalog").json()
                for relation in ("transform_to", "summon_to"):
                    card = next(card for card in catalog["cards"] if card.get(relation) and card["collectible"] and card.get("available",True))
                    page.locator("#faction-select").select_option(card["faction"] if card["faction"] != "neutral" else "burgundy")
                    before = page.locator("#deck-stats").inner_text()
                    page.locator(f'#collection [data-card-key="{card["key"]}"], #deck-cards [data-card-key="{card["key"]}"]').first.click()
                    page.locator("#card-second-form").click()
                    expect(page.locator("#info-content .card")).to_have_attribute("data-card-key", card[relation])
                    expect(page.locator("#card-original-form")).to_be_visible()
                    page.screenshot(path=str(output / f"second-form-{relation}.png"))
                    page.locator("#card-original-form").click()
                    expect(page.locator("#info-content .card")).to_have_attribute("data-card-key", card["key"])
                    page.locator("#close-info").click()
                    assert page.locator("#deck-stats").inner_text() == before
                # Exercise the actual table, native dialogs, faction tooltip and play action.
                room = app.state.rooms.rooms[code]
                room.join("other-review", "Other")
                room.game = fixture(["knight"], ["knight"])
                put(room.game, 0, "knight")
                room.changed()
                page.reload()
                expect(page.locator("#arena")).to_be_visible()
                row_icon = page.locator('#hand [data-card-key="knight"] .combat-seal')
                expect(row_icon.locator("title")).to_have_count(0)
                row_icon.hover()
                expect(page.locator("#game-tooltip")).to_have_text("Ближний бой")
                page.mouse.move(0,0)
                emblem = page.locator("#my-score .player-emblem")
                emblem.hover()
                expect(page.locator("#game-tooltip")).to_have_text(catalog["factions"]["burgundy"]["ability"])
                expect(emblem).not_to_have_attribute("title")
                page.screenshot(path=str(output / "faction-tooltip.png"))
                emblem.click()
                expect(page.locator("#info-content .faction-details")).to_be_visible()
                expect(page.locator(".faction-ability")).to_have_text(catalog["factions"]["burgundy"]["ability"])
                assert page.locator(".faction-ability").evaluate("node => getComputedStyle(node).userSelect") == "none"
                page.evaluate("getSelection().removeAllRanges()")
                bounds = page.locator(".faction-ability").bounding_box()
                page.mouse.move(bounds["x"]+3, bounds["y"]+5)
                page.mouse.down()
                page.mouse.move(bounds["x"]+bounds["width"]-5, bounds["y"]+20, steps=8)
                page.mouse.up()
                assert page.evaluate("getSelection().toString()") == ""
                page.screenshot(path=str(output / "faction-description.png"))
                page.locator("#close-info").click()
                page.locator('#hand [data-card-key="knight"]').click()
                play_button = page.locator("#selection-info .play-card-button")
                expect(play_button).to_be_visible()
                assert play_button.evaluate("node => getComputedStyle(node,'::after').animationDuration") == "4.5s"
                assert play_button.evaluate("node => getComputedStyle(node,'::after').animationDirection") == "alternate"
                banner = page.locator("#turn-banner.your-turn")
                expect(banner).to_be_visible()
                assert "linear-gradient" in banner.evaluate("node => getComputedStyle(node).backgroundImage")
                assert banner.evaluate("node => getComputedStyle(node,'::after').animationDuration") == "4.5s"
                assert banner.evaluate("node => getComputedStyle(node,'::after').animationDirection") == "alternate"
                expect(page.locator("#selection-info .selected-card-name")).to_have_text("Бургундский рыцарь")
                expect(page.locator("#selection-info .card-info-button")).to_have_text("О карте")
                assert "linear-gradient" in play_button.evaluate("node => getComputedStyle(node).backgroundImage")
                page.mouse.move(0,0)
                page.screenshot(path=str(output / "gold-play-button.png"))
                for width, height in ((390,844), (844,390)):
                    page.set_viewport_size({"width":width,"height":height})
                    for selector in (".selected-card-name", ".card-info-button", ".play-card-button"):
                        element = page.locator("#selection-info " + selector)
                        expect(element).to_be_visible()
                        assert element.evaluate("e => {const r=e.getBoundingClientRect();return r.width>25 && r.left>=0 && r.right<=innerWidth && r.bottom<=document.querySelector('#hand').getBoundingClientRect().top}")
                    page.screenshot(path=str(output / f"gold-controls-{width}.png"))
                page.set_viewport_size({"width":1366,"height":900})
                page.locator("#selection-info .card-info-button").click()
                expect(page.locator("#info-dialog")).to_be_visible()
                page.locator("#close-info").click()
                page.emulate_media(reduced_motion="reduce")
                for element in (play_button, banner):
                    assert element.evaluate("node => getComputedStyle(node,'::after').animationName") == "none"
                page.emulate_media(reduced_motion="no-preference")
                play_button.click()
                expect(page.locator("#hand .card")).to_have_count(0)
                page.locator("#sound-button").click()
                assert page.locator("#sound-title").evaluate("node => getComputedStyle(node).userSelect") == "none"
                page.locator("#sound-close").click()
                page.locator("#leave-view").click()
                page.locator("#language-button").click()
                page.locator("#sound-button").click()
                expect(page.locator('label[for="sound-volume"] span')).to_have_text("Effects")
                page.set_viewport_size({"width":390,"height":844})
                page.screenshot(path=str(output / "sound-mobile-en.png"))
                expect(page.locator("#sound-button")).not_to_have_attribute("title")
                # Include hidden dialogs and dynamically created table/card controls.
                expect(page.locator('[title], svg title')).to_have_count(0)
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(5)
    print("Independent mute/persistence, leader portrait, both alternate-form types and EN/mobile UI passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("artifacts/browser/card-settings"))
    run(parser.parse_args().output)

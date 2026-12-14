"""iPhone unsupported/installed modes and real desktop fullscreen, RU/EN and SPA navigation."""

import argparse
import asyncio
import socket
import threading
import time
from contextlib import suppress
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from frontiers.app import create_app
from browser_guest import GUEST_SESSION

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1"
NO_FULLSCREEN = """Object.defineProperty(document, 'fullscreenEnabled', {get: () => false});
Object.defineProperty(document, 'webkitFullscreenEnabled', {get: () => false});
Object.defineProperty(Element.prototype, 'requestFullscreen', {value: undefined, configurable: true});
Object.defineProperty(Element.prototype, 'webkitRequestFullscreen', {value: undefined, configurable: true});"""


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    app = create_app()
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            timeout_graceful_shutdown=2,
        )
    )
    loop = asyncio.SelectorEventLoop()
    thread = threading.Thread(
        target=lambda: loop.run_until_complete(server.serve()), daemon=True
    )
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("Test server did not start")
        time.sleep(0.05)
    origin = f"http://127.0.0.1:{port}"
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, channel="msedge")
            mobile = browser.new_context(
                user_agent=IPHONE,
                is_mobile=True,
                has_touch=True,
                locale="ru-RU",
                viewport={"width": 393, "height": 852},
                device_scale_factor=2,
            )
            mobile.add_init_script(GUEST_SESSION)
            mobile.add_init_script(NO_FULLSCREEN)
            page = mobile.new_page()
            page.add_init_script(GUEST_SESSION)
            page.on("pageerror", lambda error: errors.append(str(error)))
            try:
                page.goto(origin + "/ru/")
                toggle = page.locator("#fullscreen-button")
                expect(toggle).to_be_visible()
                expect(toggle).to_have_attribute("data-fullscreen-mode", "install")
                for width in (320, 360, 393, 430):
                    page.set_viewport_size({"width": width, "height": 852})
                    assert page.evaluate(
                        "document.documentElement.scrollWidth<=innerWidth"
                    ), width
                    box = toggle.bounding_box()
                    assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, (
                        width
                    )
                page.set_viewport_size({"width": 393, "height": 852})
                toggle.click()
                expect(page.locator("#fullscreen-help")).to_be_visible()
                assert page.locator("#fullscreen-help li").count() == 3
                page.screenshot(path=str(output / "iphone-help-ru.png"))
                page.locator("#fullscreen-help button").click()
                page.locator('a[href="/ru/rules"]').first.click()
                page.wait_for_url("**/ru/rules")
                toggle.click()
                expect(page.locator("#fullscreen-help")).to_be_visible()
                assert page.locator("#fullscreen-help").count() == 1
                page.locator("#fullscreen-help button").click()
                page.locator("#language-button").click()
                page.wait_for_url("**/en/rules")
                toggle.click()
                expect(page.locator("#fullscreen-help h2")).to_have_text(
                    "Play without Safari bars"
                )
                assert not page.locator("#fullscreen-help").evaluate(
                    "element => /[А-Яа-яЁё]/.test(element.textContent)"
                )
                page.locator("#fullscreen-help").screenshot(
                    path=str(output / "iphone-help-en.png")
                )
                page.goto(origin + "/en/guide")
                toggle.click()
                expect(page.locator("#fullscreen-help")).to_be_visible()
                assert (
                    page.locator(
                        'meta[name="apple-mobile-web-app-capable"]'
                    ).get_attribute("content")
                    == "yes"
                )
                manifest = page.request.get(origin + "/static/app.webmanifest")
                assert (
                    manifest.status == 200
                    and manifest.json()["display"] == "standalone"
                )
                icon = page.request.get(origin + manifest.json()["icons"][0]["src"])
                assert icon.status == 200 and icon.body().startswith(b"\x89PNG")
                installed = browser.new_context(
                    user_agent=IPHONE,
                    is_mobile=True,
                    viewport={"width": 393, "height": 852},
                )
                installed.add_init_script(GUEST_SESSION)
                installed.add_init_script(
                    NO_FULLSCREEN
                    + "Object.defineProperty(navigator,'standalone',{get:()=>true});"
                )
                standalone = installed.new_page()
                standalone.add_init_script(GUEST_SESSION)
                standalone.goto(origin + "/ru/")
                expect(standalone.locator("#fullscreen-button")).to_be_hidden()
                installed.close()
                desktop = browser.new_page()
                desktop.add_init_script(GUEST_SESSION)
                desktop.goto(origin + "/en/")
                native = desktop.locator("#fullscreen-button")
                expect(native).to_be_visible()
                native.click()
                desktop.wait_for_function(
                    "document.fullscreenElement===document.documentElement"
                )
                native.click()
                desktop.wait_for_function("document.fullscreenElement===null")
                desktop.close()
                assert not errors, errors
                print(
                    {
                        "iphone_capabilities_emulated": "ok",
                        "installed_mode": "ok",
                        "ru_en_and_articles": "ok",
                        "320_to_430px": "ok",
                        "real_desktop_fullscreen": "ok",
                        "js_errors": errors,
                    }
                )
            except Exception:
                with suppress(Exception):
                    page.screenshot(path=str(output / "failure.png"), full_page=True)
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
    parser.add_argument("--output", type=Path, default=Path("artifacts/browser-iphone"))
    run(parser.parse_args().output)

"""Download, fully restart offline, play a real bot match and preserve an offline package across updates."""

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
from fastapi.responses import Response
from playwright.sync_api import expect, sync_playwright

from frontiers.app import STATIC, create_app
from frontiers.offline_package import package


def launch_bot(page):
    page.locator("#player-name").fill("Offline player")
    page.locator("#play-bot").click()
    if page.locator("#tutorial-offer-dialog").is_visible():
        page.locator("#tutorial-offer-later").click()
    page.locator("#bot-setup-start").click()
    page.wait_for_function(
        "() => document.getElementById('connection').textContent==='Локальная игра'",
        timeout=45000,
    )


def run(channel, output):
    output.mkdir(parents=True, exist_ok=True)
    app = create_app()
    app.state.abuse.limits["auth"] = (100, 100)
    update = [False]
    incompatible_document = [False]
    fail_download = [True]

    @app.middleware("http")
    async def updated_worker(request, call_next):
        if request.url.path == "/ru/" and incompatible_document[0]:
            return Response("<!doctype html><title>Next build</title><p id='incompatible-document'>Next build</p>", media_type="text/html")
        if (
            request.url.path == "/static/images/udul/udul_horde.webp"
            and fail_download[0]
        ):
            fail_download[0] = False
            return Response("temporary download error", status_code=503)
        if request.url.path == "/service-worker.js" and update[0]:
            manifest = package("https://frontiersgame.top").copy()
            manifest["version"] = "test-" + manifest["version"]
            return Response(
                (STATIC / "offline-worker.js")
                .read_text(encoding="utf-8")
                .replace("__FRONTIERS_PACKAGE__", json.dumps(manifest)),
                media_type="application/javascript",
                headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
            )
        return await call_next(request)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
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
    room_requests = []
    try:
        with (
            tempfile.TemporaryDirectory(prefix="frontiers-offline-browser-") as profile,
            sync_playwright() as p,
        ):

            def browser():
                options = {
                    "headless": True,
                    "locale": "ru-RU",
                    "viewport": {"width": 1366, "height": 900},
                    "reduced_motion": "reduce",
                }
                if channel != "chromium":
                    options["channel"] = channel
                context = p.chromium.launch_persistent_context(profile, **options)
                context.add_init_script(GUEST_ON_ENTRY)

                def watch(page):
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("dialog", lambda dialog: dialog.accept())

                for page in context.pages:
                    watch(page)
                context.on("page", watch)
                context.on(
                    "request",
                    lambda request: (
                        room_requests.append(request.url)
                        if "/api/rooms" in request.url
                        else None
                    ),
                )
                return context

            context = browser()
            page = context.pages[0]
            try:
                page.goto(origin + "/ru/")
                page.locator("#offline-button").click()
                expect(page.locator("#offline-download")).to_be_enabled(timeout=60000)
                page.locator("#offline-download").click()
                page.locator("#toast").filter(
                    has_text="Не удалось скачать игру полностью"
                ).wait_for(timeout=90000)
                assert page.evaluate("!window.FrontiersOffline.ready")
                expect(page.locator("#offline-download")).to_be_enabled()
                page.locator("#offline-download").click()
                page.locator("#offline-status").filter(has_text="Игра готова").wait_for(
                    timeout=180000
                )
                page.locator("#close-info").click()
                print("Complete offline package downloaded.", flush=True)
                context.close()
                context = browser()
                context.set_offline(True)
                page = context.pages[0]
                page.goto(origin + "/", wait_until="domcontentloaded")
                expect(page.locator("#find-match")).to_be_disabled()
                expect(page.locator("#account-auth-dialog")).not_to_be_visible()
                expect(page.locator("#create-room")).to_be_disabled()
                expect(page.locator("#play-bot")).to_be_enabled(timeout=20000)
                launch_bot(page)
                page.locator("#saved-decks").click()
                page.locator("#saved-deck-name").fill("Guest offline deck")
                page.locator(".save-deck-form button").click()
                page.get_by_role(
                    "heading", name="Guest offline deck", exact=True
                ).wait_for()
                page.locator("#close-info").click()
                page.locator("#ready-button").click()
                page.locator(
                    "#starter-dialog[open], #mulligan-dialog[open]"
                ).first.wait_for()
                if page.locator("#starter-dialog").is_visible():
                    page.locator("#starter-opponent").click()
                page.locator("#mulligan-button").click()
                for _ in range(3):
                    page.locator(
                        "#pass-button:enabled, #result-dialog[open]"
                    ).first.wait_for(timeout=30000)
                    if page.locator("#result-dialog").is_visible():
                        break
                    page.locator("#pass-button").click()
                expect(page.locator("#result-dialog")).to_be_visible(timeout=30000)
                page.screenshot(path=str(output / "offline-bot-result.png"))
                assert not app.state.rooms.rooms
                print("Cold offline launch and real bot match completed.", flush=True)
                # Cached audio must satisfy the Range requests used by Safari.
                audio = page.evaluate(
                    """async () => {const r=await fetch('/static/audio/music-background.ogg',{headers:{Range:'bytes=0-63'}});return {status:r.status,length:(await r.arrayBuffer()).byteLength,range:r.headers.get('Content-Range')};}"""
                )
                assert (
                    audio["status"] == 206
                    and audio["length"] == 64
                    and audio["range"].startswith("bytes 0-63/")
                ), audio
                keys = page.evaluate(
                    """async () => {const result=[];for(const name of await caches.keys()){if(name.startsWith('frontiers-offline-')){const cache=await caches.open(name);result.push(...(await cache.keys()).map(r=>new URL(r.url).pathname));}}return result;}"""
                )
                assert not any(
                    key.startswith(
                        (
                            "/api/account",
                            "/api/rooms",
                            "/api/session",
                            "/api/matchmaking",
                        )
                    )
                    for key in keys
                ), keys
                assert "/static/pyodide-0.29.3/pyodide.asm.wasm" in keys
                page.locator("#result-continue").click()
                context.set_offline(False)
                page.goto(origin + "/ru/")
                page.locator("#account-button").click()
                page.get_by_role("button", name="Нет аккаунта? Создать", exact=True).click()
                page.locator("#account-username").fill("offline_account")
                page.locator("#account-password").fill(
                    "Offline-account-123!"
                )
                page.locator("#account-confirm-password").fill("Offline-account-123!")
                with page.expect_navigation():
                    page.locator("#account-auth-dialog").get_by_role(
                        "button", name="Создать аккаунт", exact=True
                    ).click()
                page.locator("#account-button").filter(
                    has_text="offline_account"
                ).wait_for()
                uid = page.request.get(origin + "/api/account").json()["user"]["id"]
                launch_bot(page)
                page.locator("#saved-decks").click()
                page.locator("#saved-deck-name").fill("Account offline deck")
                page.locator(".save-deck-form button").click()
                page.get_by_role("heading", name="Account offline deck", exact=True).wait_for()
                page.locator(".deck-sync-status").filter(
                    has_text="на устройстве и на сервере"
                ).wait_for(timeout=30000)
                original = app.state.accounts.decks(uid)[0]
                context.close()
                context = browser()
                context.set_offline(True)
                page = context.pages[0]
                page.goto(origin + "/ru/", wait_until="domcontentloaded")
                page.locator("#account-button").filter(
                    has_text="offline_account"
                ).wait_for()
                expect(page.locator("#play-bot")).to_be_enabled(timeout=20000)
                launch_bot(page)
                page.locator(
                    "#collection .card-adjust button:not([disabled])"
                ).first.click()
                page.locator("#saved-decks").click()
                page.locator("[data-action=update]").click()
                page.locator("#toast").filter(has_text="Колода обновлена").wait_for()
                context.close()
                context = browser()
                context.set_offline(True)
                page = context.pages[0]
                page.goto(origin + "/ru/", wait_until="domcontentloaded")
                expect(page.locator("#play-bot")).to_be_enabled(timeout=20000)
                launch_bot(page)
                page.locator("#saved-decks").click()
                page.get_by_role(
                    "heading", name="Account offline deck", exact=True
                ).wait_for()
                assert not page.get_by_role(
                    "heading", name="Guest offline deck", exact=True
                ).count()
                context.set_offline(False)
                page.locator(".deck-sync-status").filter(
                    has_text="на устройстве и на сервере"
                ).wait_for(timeout=45000)
                assert (
                    len(app.state.accounts.decks(uid)[0]["cards"])
                    == len(original["cards"]) + 1
                )
                page.locator("#close-info").click()
                incompatible_document[0] = True
                page.goto(origin + "/ru/", wait_until="domcontentloaded")
                expect(page.locator("#play-bot")).to_be_enabled(timeout=20000)
                assert not page.locator("#incompatible-document").count()
                incompatible_document[0] = False
                update[0] = True
                page.evaluate(
                    "async () => {window.__beforeUpdate=performance.timeOrigin;await (await navigator.serviceWorker.getRegistration('/')).update();}"
                )
                page.wait_for_function(
                    "async () => !!(await navigator.serviceWorker.getRegistration('/')).waiting",
                    timeout=90000,
                )
                assert page.evaluate("window.__beforeUpdate===performance.timeOrigin")
                context.close()
                context = browser()
                context.set_offline(True)
                page = context.pages[0]
                page.goto(origin + "/ru/", wait_until="domcontentloaded")
                expect(page.locator("#play-bot")).to_be_enabled(timeout=20000)
                launch_bot(page)
                page.locator("#saved-decks").click()
                page.get_by_role(
                    "heading", name="Account offline deck", exact=True
                ).wait_for()
                assert not room_requests, room_requests
                assert not errors, errors
                print(
                    json.dumps(
                        {
                            "cold_offline_start": "ok",
                            "full_bot_match": "ok",
                            "guest_decks_persist": "ok",
                            "account_decks_after_offline_restart": "ok",
                            "interrupted_download_retry": "ok",
                            "audio_range": "ok",
                            "private_api_not_cached": "ok",
                            "coherent_document_and_scripts": "ok",
                            "update_without_midmatch_reload": "ok",
                            "package_survives_update": "ok",
                            "js_errors": errors,
                        }
                    )
                )
            except Exception:
                with suppress(Exception):
                    page.screenshot(path=str(output / "failure.png"), full_page=True)
                raise
            finally:
                context.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        loop.close()
        app.state.accounts.db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", default="msedge")
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/browser-offline")
    )
    args = parser.parse_args()
    run(args.browser, args.output)

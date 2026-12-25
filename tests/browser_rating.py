"""Server rating changes survive reload and remain readable offline."""

import argparse
import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import uvicorn
from browser_offline import launch_bot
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
                expect(first.locator("#player-dashboard")).to_be_visible()
                first.locator("#dashboard-player-name").click()
                expect(first.locator(".friend-stats dd")).to_have_text(
                    ["1000", "0", "—"]
                )
                first.locator(".friend-profile .text-button").click()
                first.locator("#dashboard-decks").click()
                expect(first.locator("#room-label")).to_have_text("Редактор колоды")
                expect(first.locator("#ready-button")).to_be_hidden()
                card_count = first.locator("#deck-stats dd").first
                before = int(card_count.inner_text())
                first.locator("#collection .card-adjust button").first.click()
                expect(card_count).to_have_text(str(before + 1))
                first.locator("#saved-decks").click()
                first.locator("#saved-deck-name").fill("Колода из кабинета")
                first.locator(".save-deck-form button").click()
                expect(first.locator(".saved-deck-item h3")).to_have_text(
                    "Колода из кабинета"
                )
                first.locator("#close-info").click()
                first.locator("#leave-view").click()
                first.locator("#dashboard-friends").click()
                first.locator("#friend-username").fill("rating_1")
                first.locator(".save-deck-form button").click()
                expect(first.locator(".outgoing strong")).to_have_text("rating_1")
                second = pages[1]
                second.locator("#dashboard-friends").click()
                expect(second.locator(".incoming strong")).to_have_text("rating_0")
                second.locator(".incoming .primary").click()
                expect(second.locator(".friends small")).to_have_text("Online")
                second.locator(".friend-link").click()
                expect(second.locator(".friend-stats dd")).to_have_text(
                    ["1000", "0", "—"]
                )
                expect(second.locator(".friend-profile")).to_contain_text(
                    "No achievements earned yet."
                )
                second.locator(".friend-profile .text-button").click()
                expect(second.locator(".friends small")).to_have_text("Online")
                first.locator("#close-info").click()
                first.locator("#dashboard-friends").click()
                expect(first.locator(".friends small")).to_have_text("В сети")
                first.locator(".friends .primary").click()
                expect(first.locator("#ready-hint")).to_contain_text(
                    "Приглашение отправлено"
                )
                expect(second.locator(".invites .primary")).to_be_visible(timeout=16000)
                second.locator(".invites .primary").click()
                expect(second.locator("#room-label")).to_have_text(
                    first.locator("#room-label").inner_text()
                )
                for page in pages:
                    expect(page.locator("#seats .seat:not(.waiting)")).to_have_count(2)
                    page.locator("#leave-view").click()
                for index, page in enumerate(pages):
                    page.locator("#player-name").fill(f"Player {index}")
                    page.locator("#find-match").click()
                    if page.locator("#tutorial-offer-dialog").is_visible():
                        page.locator("#tutorial-offer-later").click()
                for page in pages:
                    expect(page.locator("#ready-button")).to_be_visible(timeout=15000)
                    expect(page.locator("#lobby-rating")).to_contain_text(
                        "1000", timeout=15000
                    )
                for width, height in (
                    (1920, 1080),
                    (1366, 768),
                    (1280, 720),
                    (1024, 768),
                ):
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
                    """() => Object.keys(localStorage).filter(key => key.startsWith('frontiers.profile.v1.history.account.')).forEach(key => localStorage.removeItem(key))"""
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
                # A clean phone has no local data, but sees both matches from the PC.
                mobile_context = browser.new_context(
                    locale="ru-RU",
                    viewport={"width": 390, "height": 844},
                    is_mobile=True,
                    has_touch=True,
                    service_workers="block",
                    reduced_motion="reduce",
                )
                mobile = mobile_context.new_page()
                mobile.on("dialog", lambda dialog: dialog.accept())
                mobile.on("pageerror", lambda error: errors.append(str(error)))
                mobile.goto(origin + "/ru/")
                prior_owner = (
                    contexts[1]
                    .request.get(origin + "/api/account")
                    .json()["user"]["id"]
                )
                old_match = {
                    "id": "b" * 32 + ":0",
                    "finishedAt": int(time.time() * 1000) - 172800000,
                    "outcome": "draw",
                    "players": [
                        {"name": "Previously imported", "faction": "burgundy"},
                        {"name": "Opponent", "faction": "burgundy"},
                    ],
                    "rounds": [],
                }
                imported = contexts[1].request.post(
                    origin + "/api/account/match-history",
                    data={"owner": prior_owner, "entries": [old_match]},
                )
                assert imported.ok, imported.text()
                mobile.evaluate(
                    """({owner, oldMatch}) => {
                  const prefix = 'frontiers.profile.v1.';
                  localStorage.setItem(prefix + 'history.account.' + owner, JSON.stringify({imported: [oldMatch.id]}));
                  localStorage.setItem(prefix + 'history', JSON.stringify([oldMatch, {
                    id:'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:0',finishedAt:Date.now()-86400000,outcome:'draw',
                    players:[{name:'Legacy player',faction:'burgundy'},{name:'Legacy opponent',faction:'burgundy'}],rounds:[]
                  }]));
                }""",
                    {"owner": prior_owner, "oldMatch": old_match},
                )

                # Block the first upload to exercise recovery after restarting the app.
                def interrupt_upload(route):
                    if route.request.method == "POST":
                        route.abort()
                    else:
                        route.continue_()

                mobile.route("**/api/account/match-history", interrupt_upload)
                login = mobile_context.request.post(
                    origin + "/api/account/login",
                    data={"username": "rating_0", "password": "test password 123"},
                )
                assert login.status == 200, login.text()
                mobile.reload()
                mobile.locator("#landing-history").click()
                expect(mobile.locator(".history-item")).to_have_count(3)
                expect(mobile.get_by_text("Ожидают синхронизации: 1.")).to_be_visible()
                expect(mobile.locator("#import-match-history")).to_have_count(0)
                mobile.unroute("**/api/account/match-history", interrupt_upload)
                mobile.reload()
                mobile.locator("#landing-history").click()
                expect(mobile.locator(".history-item")).to_have_count(3)
                expect(mobile.get_by_text("Legacy player", exact=False)).to_be_visible()
                expect(mobile.locator(".history-rating").nth(1)).to_have_text(
                    "Рейтинг: −12 · 1000 → 988"
                )
                expect(mobile.get_by_text("Ожидают синхронизации: 1.")).to_be_hidden()
                mobile.locator("#close-info").click()

                mobile.locator("#dashboard-friends").click()
                mobile.locator(".friend-link").tap()
                expect(mobile.locator(".friend-profile h2")).to_have_text("rating_1")
                expect(mobile.locator(".friend-stats dd")).to_have_text(
                    ["1012", "2", "100%"]
                )
                expect(
                    mobile.locator(".friend-profile .achievement-earned")
                ).to_have_count(2)
                assert mobile.locator("#info-dialog").evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 1"
                )
                mobile.locator("#info-dialog").screenshot(
                    path=str(output / "friend-profile-mobile.png")
                )
                mobile.locator("#close-info").click()

                # Play against the local bot after losing network. Reconnect to upload.
                launch_bot(mobile)
                mobile.locator("#ready-button").click()
                mobile.locator("#mulligan-dialog").wait_for(state="visible")
                mobile_context.set_offline(True)
                mobile.locator("#mulligan-concede").click()
                expect(mobile.locator("#result-dialog")).to_be_visible(timeout=15000)
                mobile.locator("#result-continue").click()
                mobile.locator("#match-history").click()
                expect(mobile.locator(".history-item")).to_have_count(4)
                expect(mobile.get_by_text("Ожидают синхронизации: 1.")).to_be_visible()
                # Another device only sees the three already uploaded summaries.
                first.locator("#close-info").click()
                first.locator("#match-history").click()
                expect(first.locator(".history-item")).to_have_count(3)
                mobile_context.set_offline(False)
                expect(mobile.get_by_text("Ожидают синхронизации: 1.")).to_be_hidden()
                first.locator("#close-info").click()
                first.locator("#match-history").click()
                expect(first.locator(".history-item")).to_have_count(4)
                expect(first.locator(".history-rating").first).to_have_text(
                    "Рейтинг: 0 · Нерейтинговый матч"
                )
                mobile.locator("#info-dialog").screenshot(
                    path=str(output / "synced-history-mobile.png")
                )
                # Switching accounts on the same device must not expose the first history.
                login = mobile_context.request.post(
                    origin + "/api/account/login",
                    data={"username": "rating_1", "password": "test password 123"},
                )
                assert login.status == 200, login.text()
                mobile.goto(origin + "/ru/")
                mobile.locator("#landing-history").click()
                expect(mobile.locator(".history-item")).to_have_count(3)
                expect(
                    mobile.get_by_text("Previously imported", exact=False)
                ).to_be_visible()
                expect(mobile.get_by_text("Legacy player", exact=False)).to_have_count(
                    0
                )
                mobile.locator("#close-info").click()
                mobile.set_viewport_size({"width": 320, "height": 568})
                expect(mobile.locator("#dashboard-player-name")).to_have_css(
                    "font-size", "18px"
                )
                mobile.locator("#dashboard-player-name").tap()
                expect(mobile.locator(".friend-stats dd")).to_have_text(
                    ["1012", "2", "100%"]
                )
                expect(mobile.locator(".achievement-earned")).to_have_count(2)
                mobile.locator(".friend-profile .text-button").tap()
                mobile.locator("#leaderboard-button").click()
                standings = mobile.locator(".leaderboard-table tbody tr")
                expect(standings).to_have_count(2)
                expect(standings.first.locator("td")).to_have_text(
                    ["1", "rating_1", "1012"]
                )
                expect(standings.last.locator("td")).to_have_text(
                    ["2", "rating_0", "988"]
                )
                assert mobile.locator("#info-dialog").evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 1"
                )
                mobile.locator("#info-dialog").screenshot(
                    path=str(output / "leaderboard-mobile.png")
                )
                back = mobile.locator(".friend-profile .text-button")
                actions = mobile.locator(".profile-actions")
                standings.first.locator("button").press("Enter")
                expect(actions).to_have_text("Это ваш профиль")
                expect(actions.locator("button")).to_have_count(0)
                back.tap()
                standings.last.locator("td").first.tap()
                expect(actions).to_have_text("Уже в друзьях")
                back.tap()
                friends_url = origin + "/api/account/friends"
                assert mobile_context.request.post(
                    friends_url + "/remove", data={"username": "rating_0"}
                ).ok
                standings.last.locator("td").last.tap()
                expect(mobile.locator(".friend-profile h2")).to_have_text("rating_0")
                expect(mobile.locator(".friend-stats dd")).to_have_text(
                    ["988", "2", "0%"]
                )
                expect(
                    mobile.locator(".friend-profile .achievement-earned")
                ).to_have_count(1)
                expect(actions.locator("button")).to_have_text("Отправить заявку")
                assert mobile.locator("#info-dialog").evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 1"
                )
                mobile.locator("#info-dialog").screenshot(
                    path=str(output / "leaderboard-profile.png")
                )
                actions.locator("button").tap()
                expect(actions).to_contain_text("Заявка отправлена")
                expect(actions.locator("button")).to_be_hidden()
                assert contexts[0].request.get(friends_url).json()["incoming"] == [
                    "rating_1"
                ]
                back.tap()
                standings.last.locator("button").tap()
                expect(actions).to_contain_text("Заявка отправлена")
                assert (
                    contexts[0]
                    .request.post(
                        friends_url + "/remove", data={"username": "rating_1"}
                    )
                    .ok
                )
                assert (
                    contexts[0]
                    .request.post(friends_url, data={"username": "rating_1"})
                    .ok
                )
                back.tap()
                standings.last.locator("button").tap()
                mobile.get_by_role("button", name="Принять заявку").tap()
                expect(actions).to_contain_text("Уже в друзьях")
                assert (
                    contexts[0].request.get(friends_url).json()["friends"][0]["name"]
                    == "rating_1"
                )
                mobile.locator("#close-info").click()
                mobile.locator("#dashboard-achievements").click()
                expect(mobile.locator(".achievement-earned")).to_have_count(2)
                expect(mobile.locator(".dashboard-list li")).to_have_count(14)
                expect(
                    mobile.locator(".dashboard-list li[data-faction]")
                ).to_have_count(5)
                expect(
                    mobile.locator(".dashboard-list li[data-faction=burgundy]")
                ).to_contain_text("2 / 100")
                expect(
                    mobile.locator(".dashboard-list li[data-faction=udul]")
                ).to_contain_text("Удул Сурэг")
                expect(mobile.locator(".dashboard-list li").nth(8)).to_contain_text(
                    "500 силы"
                )
                expect(mobile.locator(".dashboard-list li").first).to_contain_text(
                    "100% игроков"
                )
                assert mobile.locator("#info-dialog").evaluate(
                    "el => el.scrollWidth <= el.clientWidth + 1"
                )
                mobile.locator("#info-dialog").screenshot(
                    path=str(output / "achievements-mobile.png")
                )
                mobile.locator(".dashboard-list li").last.scroll_into_view_if_needed()
                mobile.locator("#info-dialog").screenshot(
                    path=str(output / "factions-mobile.png")
                )
                expect(mobile.locator(".dashboard-list")).to_contain_text(
                    "Одержать первую рейтинговую победу"
                )
                mobile.locator("#close-info").click()
                assert mobile.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
                mobile.screenshot(
                    path=str(output / "player-dashboard-mobile.png"), full_page=True
                )
                mobile_context.close()

                guest = browser.new_page(locale="en-US", service_workers="block")
                guest.on("pageerror", lambda error: errors.append(str(error)))
                guest.goto(origin + "/en/")
                guest.locator("#account-auth-guest").click()
                guest.locator("#leaderboard-button").click()
                guest.get_by_role("button", name="View rating_1’s profile").click()
                expect(guest.locator(".friend-stats dd")).to_have_text(
                    ["1012", "2", "100%"]
                )
                guest.get_by_role("button", name="Sign in to add as a friend").click()
                expect(guest.locator("#account-auth-dialog")).to_be_visible()
                guest.close()
                assert not errors, errors
                print(
                    json.dumps(
                        {
                            "deck_rating": "ok",
                            "win_loss_deltas": "ok",
                            "reload_recovery": "ok",
                            "offline_history": "ok",
                            "unranked": "ok",
                            "phone_and_pc_history": "ok",
                            "offline_bot_upload": "ok",
                            "legacy_import_and_account_isolation": "ok",
                            "mobile_ru_en": "ok",
                            "leaderboard_updated_after_ranked_game": "ok",
                            "leaderboard_profiles_and_requests": "ok",
                            "player_dashboard_decks_friends_achievements": "ok",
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

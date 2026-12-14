"""Check real browser language routes, public pages, invites and mobile layout.

Use --prepare-previews to capture the public game screenshot and social image.
"""

import argparse
import asyncio
import base64
from pathlib import Path
import socket
import threading
import time

import uvicorn
from playwright.sync_api import expect, sync_playwright
from frontiers.app import create_app, STATIC
from browser_guest import GUEST_SESSION


def prepare_social_preview(browser, language):
    captions = {
        "ru": ("СТРАТЕГИЧЕСКИЕ КАРТОЧНЫЕ ДУЭЛИ", "Одна рука. Три линии.<br>Твоя стратегия.", "Играть бесплатно"),
        "en": ("STRATEGIC CARD DUELS", "One hand. Three rows.<br>Your strategy.", "Play free"),
    }
    caption, message, action = captions[language]
    def asset(name):
        return "data:image/webp;base64," + base64.b64encode((STATIC / "images" / name).read_bytes()).decode()
    markup = '''<!doctype html><html lang="{{language}}"><head><meta charset="utf-8"><style>
    *{box-sizing:border-box}body{margin:0;width:1200px;height:630px;background:radial-gradient(ellipse at 75% 30%,#513c26,#171314 75%);color:#efe7d6;font-family:Georgia,serif;overflow:hidden}
    main{padding:90px 70px;width:760px}small{color:#d2ac65;font:18px Arial;letter-spacing:5px}h1{font-size:76px;letter-spacing:5px;margin:32px 0 18px}p{font-size:32px;line-height:1.4;margin:0 0 40px}.url{font:20px Arial;color:#d2ac65}.cards{position:absolute;left:800px;top:125px;display:flex;gap:12px;transform:rotate(8deg)}img{width:205px;height:330px;object-fit:cover;border:2px solid #b08a4f;border-radius:10px;box-shadow:0 20px 50px #0009}.cards img+img{margin-top:110px;margin-left:-80px;transform:rotate(-18deg)}
    </style></head><body><main><small>{{caption}}</small><h1>FRONTIERS</h1><p>{{message}}</p><span class="url">{{action}} · frontiersgame.top</span></main><div class="cards"><img src="{{champion}}"><img src="{{ranger}}"></div></body></html>'''
    for key, value in {"language": language, "caption": caption, "message": message, "action": action,
                       "champion": asset("burgundy/champion.webp"), "ranger": asset("skone/ranger.webp")}.items():
        markup = markup.replace("{{" + key + "}}", value)
    preview = browser.new_page(viewport={"width": 1200, "height": 630}, device_scale_factor=1)
    preview.add_init_script(GUEST_SESSION)
    try:
        preview.set_content(markup)
        preview.evaluate("async () => { await document.fonts.ready; await Promise.all([...document.images].map(img => img.decode())); }")
        name = "social-preview-ru.jpg" if language == "ru" else "social-preview.jpg"
        preview.screenshot(path=str(STATIC / "images/common" / name), type="jpeg", quality=90)
    finally:
        preview.close()


def check_persistent_navigation(browser, origin, errors):
    # Observe the real HTMLAudioElement, keeping playback and the browser's fullscreen API intact.
    for start in ("/ru/", "/ru/guide"):
        context = browser.new_context(locale="ru-RU", viewport={"width": 1366, "height": 768})
        context.add_init_script(GUEST_SESSION)
        context.add_init_script("""(() => {
          window.__audioPlayers = [];
          window.Audio = new Proxy(window.Audio, {construct(Target, args) {
            const audio = Reflect.construct(Target, args);
            window.__audioPlayers.push(audio);
            return audio;
          }});
        })();""")
        page = context.new_page()
        page.add_init_script(GUEST_SESSION)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(origin + start)
        page.locator("#sound-button").click()
        page.locator("#sound-close").click()
        page.wait_for_function("() => window.__audioPlayers.some(a => a.src.endsWith('music-background.ogg') && !a.paused && a.currentTime > .1)")
        page.evaluate("""() => {
          window.__originalMusic = window.__audioPlayers.find(a => a.src.endsWith('music-background.ogg'));
          window.__audioInterruptions = [];
          for (const event of ['pause', 'emptied', 'ended', 'loadstart'])
            window.__originalMusic.addEventListener(event, () => window.__audioInterruptions.push(event));
          window.__navigationOrigin = performance.timeOrigin;
          window.__lastMusicTime = window.__originalMusic.currentTime;
        }""")
        page.locator("#fullscreen-button").click()
        expect(page.locator("#fullscreen-button")).to_have_attribute("aria-pressed", "true")

        def verify(path):
            expect(page).to_have_url(origin + path)
            page.wait_for_function("() => window.FrontiersNavigation && !window.FrontiersNavigation.navigating")
            assert page.evaluate("""() => {
              const audio = window.__originalMusic;
              const same = performance.timeOrigin === window.__navigationOrigin &&
                document.fullscreenElement === document.documentElement &&
                window.__audioPlayers.filter(a => a.src.endsWith('music-background.ogg')).length === 1 &&
                audio && !audio.paused && audio.currentTime >= window.__lastMusicTime &&
                window.__audioInterruptions.length === 0;
              if (audio) window.__lastMusicTime = audio.currentTime;
              return same;
            }"""), (start, path)
            expect(page.locator("#display-controls")).to_have_count(1)
            expect(page.locator("#sound-dialog")).to_have_count(1)
            canonical = page.locator('link[rel="canonical"]').get_attribute("href")
            assert canonical == "https://frontiersgame.top" + path.split("?", 1)[0], (path, canonical)

        def click_page(name, path):
            page.locator(f'a[data-local-path="{name}"]:visible').first.click()
            verify(path)

        click_page("about", "/ru/about")
        click_page("rules", "/ru/rules")
        click_page("guide", "/ru/guide")
        page.locator("#language-button").click()
        verify("/en/guide")
        click_page("", "/en/")
        expect(page.locator("#find-match")).to_be_enabled()
        # A failed request keeps the working page, player and fullscreen; retry succeeds.
        page.route("**/en/about", lambda intercepted: intercepted.abort())
        page.locator('a[data-local-path="about"]:visible').first.click()
        expect(page.locator("#navigation-error")).to_be_visible()
        verify("/en/")
        page.unroute("**/en/about")
        click_page("about", "/en/about")
        expect(page.locator("#navigation-error")).to_be_hidden()
        page.go_back()
        verify("/en/")
        page.go_forward()
        verify("/en/about")
        page.locator("#language-button").click()
        verify("/ru/about")
        click_page("", "/ru/")
        page.locator("#player-name").fill("Navigation player")
        page.locator("#create-room").click()
        page.locator("#tutorial-offer-later").click()
        expect(page.locator("#room-label")).to_be_visible()
        assert page.evaluate("document.fullscreenElement === document.documentElement")
        code = page.locator("#room-label").inner_text()
        page.go_back()
        verify("/ru/about")
        peer = browser.new_context()
        peer.add_init_script(GUEST_SESSION)
        joined = peer.request.post(origin + f"/api/rooms/{code}/join", data={"name": "Navigation peer"})
        assert joined.ok, joined.text()
        revision = joined.json()["revision"]
        page.wait_for_function("revision => Number(document.body.dataset.revision) >= revision", arg=revision)
        verify("/ru/about")
        page.go_forward()
        verify(f"/ru/?room={code}")
        expect(page.locator("#room-label")).to_have_text(code)
        peer.close()
        context.close()
    print("Continuous real music and fullscreen passed: home/article entry, languages, Back/Forward, failed request/retry and starting a game.")


def run(prepare_previews=False):
    output = Path("artifacts/browser/seo")
    output.mkdir(parents=True, exist_ok=True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(create_app(), log_level="error", timeout_graceful_shutdown=2))
        def serve():
            loop = asyncio.SelectorEventLoop()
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
                    raise RuntimeError("SEO test server did not start")
                time.sleep(.05)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="msedge")
                errors = []
                check_persistent_navigation(browser, origin, errors)
                if prepare_previews:
                    for language in ("ru", "en"):
                        prepare_social_preview(browser, language)

                # Create a real two-player match, then capture its board without private user data.
                contexts = [browser.new_context(locale="en-US", viewport={"width": 1366, "height": 768}) for _ in range(2)]
                for guest_surface in contexts: guest_surface.add_init_script(GUEST_SESSION)
                first, second = [context.new_page() for context in contexts]
                for guest_surface in (first, second): guest_surface.add_init_script(GUEST_SESSION)
                for page in (first, second):
                    page.on("pageerror", lambda e: errors.append(str(e)))
                first.goto(origin + "/en/")
                first.locator("#player-name").fill("Player 1")
                first.locator("#create-room").click()
                first.locator("#tutorial-offer-later").click()
                expect(first.locator("#room-label")).to_be_visible()
                code = first.locator("#room-label").inner_text()
                expect(first).to_have_url(origin + f"/en/?room={code}")
                first.locator("#language-button").click()
                expect(first).to_have_url(origin + f"/ru/?room={code}")
                expect(first.locator("#room-label")).to_have_text(code)
                first.locator("#language-button").click()
                second.goto(origin + f"/en/?room={code}")
                second.locator("#player-name").fill("Player 2")
                second.locator("#join-room").click()
                expect(second.locator("#ready-button")).to_be_visible()
                first.locator("#ready-button").click()
                second.locator("#ready-button").click()
                for page in (first, second):
                    expect(page.locator("#mulligan-dialog")).to_be_visible()
                    page.locator("#mulligan-button").click()
                expect(first.locator("#mulligan-dialog")).to_be_hidden()
                first.wait_for_function("() => document.body.classList.contains('in-match')")
                # Populate both sides using real, legal unit actions.
                for _ in range(6):
                    state = first.request.get(origin + f"/api/rooms/{code}").json()
                    side = state["game"]["turn"]
                    actor = (first, second)[side]
                    state = actor.request.get(origin + f"/api/rooms/{code}").json()
                    units = [c for c in state["game"]["players"][side]["hand"] if c["kind"] == "unit" and not {"medic", "spy"}.intersection(c["abilities"])]
                    if not units:
                        break
                    card = units[0]
                    result = actor.request.post(origin + f"/api/rooms/{code}/actions", data={"type": "play", "version": state["game"]["version"], "card_id": card["id"], "row": card["rows"][0]})
                    assert result.ok, result.text()
                first.wait_for_function("() => document.querySelectorAll('.row-cards .card').length > 0")
                first.mouse.move(1, 1)
                expect(first.locator("#opponent-play")).to_have_count(0, timeout=15000)
                expect(first.locator("#match-announcement")).to_be_hidden(timeout=15000)
                first.wait_for_timeout(300)
                first.screenshot(path=str(output / "match.png"))
                if prepare_previews:
                    first.screenshot(path=str(STATIC / "images/common/game-preview.jpg"), type="jpeg", quality=85)
                for context in contexts:
                    context.close()

                for language in ("ru", "en"):
                    context = browser.new_context(locale="en-US" if language == "ru" else "ru-RU")
                    context.add_init_script(GUEST_SESSION)
                    page = context.new_page()
                    page.add_init_script(GUEST_SESSION)
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    for width, height in ((1366, 768), (390, 844), (360, 640)):
                        page.set_viewport_size({"width": width, "height": height})
                        for path in (f"/{language}/", f"/{language}/about", f"/{language}/rules", f"/{language}/guide"):
                            page.goto(origin + path)
                            expect(page.locator("html")).to_have_attribute("lang", language)
                            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (path, width)
                            expect(page.locator("h1").first).to_be_visible()
                            expect(page.locator("a[data-language-other], a[data-language]")).to_have_count(0)
                            expect(page.locator("#display-controls button")).to_have_count(3)
                            if path.endswith("/"):
                                expect(page.locator("#find-match")).to_be_enabled()
                                expect(page.locator("main > .public-content")).to_have_count(0)
                                if width == 1366:
                                    page.mouse.move(1, 1)
                                    link = page.locator('#landing a[data-local-path="about"]')
                                    assert link.evaluate("el => getComputedStyle(el).borderTopColor") == "rgba(0, 0, 0, 0)"
                                    link.hover()
                                    assert link.evaluate("el => getComputedStyle(el).borderTopColor") == "rgb(210, 172, 101)"
                                page.locator('#landing a[data-local-path="about"]').click()
                                expect(page).to_have_url(origin + f"/{language}/about")
                                page.locator('.public-content a[data-local-path=""]').first.click()
                                expect(page).to_have_url(origin + f"/{language}/")
                            elif width == 1366:
                                page.locator("#sound-button").click()
                                expect(page.locator("#sound-dialog")).to_be_visible()
                                page.locator("#sound-volume").evaluate("el => { el.value = 37; el.dispatchEvent(new Event('input', {bubbles: true})); }")
                                expect(page.locator("#sound-level")).to_have_text("37%")
                                assert page.evaluate("JSON.parse(localStorage.getItem('frontiers.sound')).volume") == .37
                                page.locator("#sound-close").click()
                                expect(page.locator("#sound-dialog")).to_be_hidden()
                                fullscreen = page.locator("#fullscreen-button")
                                if fullscreen.is_visible():
                                    fullscreen.click()
                                    expect(fullscreen).to_have_attribute("aria-pressed", "true")
                                    fullscreen.click()
                                    expect(fullscreen).to_have_attribute("aria-pressed", "false")
                                page.locator("#language-button").click()
                                other = "en" if language == "ru" else "ru"
                                expect(page).to_have_url(origin + path.replace(f"/{language}/", f"/{other}/", 1))
                                expect(page.locator("html")).to_have_attribute("lang", other)
                                expect(page.locator("#language-button")).to_have_text(language.upper())
                                page.locator("#language-button").click()
                                expect(page).to_have_url(origin + path)
                            if path.endswith("/about"):
                                page.locator(".public-content img").scroll_into_view_if_needed()
                                page.wait_for_function("() => document.querySelector('.public-content img').naturalWidth > 0")
                                page.evaluate("scrollTo(0,0)")
                            page.mouse.move(1, 1)
                            page.screenshot(path=str(output / f"{language}-{path.rstrip('/').split('/')[-1]}-{width}.png"), full_page=True)
                    context.close()
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(5)
    print("SEO browser checks passed: bilingual HTML, language switching in a room, real match, public images and three viewport sizes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare-previews", action="store_true")
    run(parser.parse_args().prepare_previews)

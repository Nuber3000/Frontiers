"""Mobile entry forms and real streamed music gain with read-only media volume."""

import argparse
import asyncio
import io
import json
import math
import socket
import struct
import threading
import time
import wave
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from frontiers.app import create_app

PROBE = """(() => {
  localStorage.setItem('frontiers.sound', JSON.stringify({enabled:false,volume:.9,musicEnabled:true,musicVolume:.8}));
  Object.defineProperty(HTMLMediaElement.prototype, 'volume', {configurable:true,get(){return 1},set(_value){}});
  window.audioProbe = {sources:0};
  const Native = window.AudioContext;
  window.AudioContext = class extends Native {
    constructor() {
      super();
      this.silentOutput = super.createGain();
      this.silentOutput.gain.value = 0;
      this.silentOutput.connect(super.destination);
    }
    get destination() { return this.silentOutput || super.destination; }
    createMediaElementSource(element) {
      const source = super.createMediaElementSource(element), connect = source.connect.bind(source);
      audioProbe.sources++; audioProbe.music = element;
      source.connect = target => {
        audioProbe.gain = target;
        audioProbe.analyser = this.createAnalyser();
        target.connect(audioProbe.analyser);
        return connect(target);
      };
      return source;
    }
  };
  window.musicRMS = () => {
    if (!audioProbe.analyser) return 0;
    const samples = new Float32Array(audioProbe.analyser.fftSize);
    audioProbe.analyser.getFloatTimeDomainData(samples);
    return Math.sqrt(samples.reduce((sum,value) => sum + value*value,0)/samples.length);
  };
})();"""


def run(channel, output):
    output.mkdir(parents=True, exist_ok=True)
    app = create_app()
    app.state.abuse.limits["auth"] = (30, 30)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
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
            raise RuntimeError("Test server did not start")
        time.sleep(0.05)
    sample = io.BytesIO()
    with wave.open(sample, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(
            b"".join(
                struct.pack(
                    "<h", round(12000 * math.sin(2 * math.pi * 440 * i / 48000))
                )
                for i in range(96000)
            )
        )
    errors, registrations = [], []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True, **({"channel": channel} if channel != "chromium" else {})
            )
            context = browser.new_context(
                locale="ru-RU",
                viewport={"width": 390, "height": 844},
                is_mobile=True,
                has_touch=True,
                service_workers="block",
            )
            context.add_init_script(PROBE)
            context.route(
                "**/static/audio/music-background.ogg",
                lambda route: route.fulfill(
                    content_type="audio/wav", body=sample.getvalue()
                ),
            )
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("dialog", lambda dialog: dialog.accept())
            page.on(
                "request",
                lambda request: (
                    registrations.append(request.url)
                    if request.url.endswith("/api/account/register")
                    else None
                ),
            )
            try:
                page.goto(f"http://127.0.0.1:{port}/ru/")
                expect(page.locator("#account-button")).to_be_enabled()
                icon = page.evaluate(
                    """async () => {const image=await createImageBitmap(await (await fetch('/static/images/common/app-icon-black.png')).blob());const canvas=document.createElement('canvas');canvas.width=image.width;canvas.height=image.height;const ctx=canvas.getContext('2d');ctx.drawImage(image,0,0);return {width:image.width,height:image.height,corners:[[0,0],[1023,0],[0,1023],[1023,1023]].map(([x,y])=>Array.from(ctx.getImageData(x,y,1,1).data))};}"""
                )
                assert icon == {
                    "width": 1024,
                    "height": 1024,
                    "corners": [[0, 0, 0, 255]] * 4,
                }, icon

                assert not page.locator("#display-controls #account-button").count()
                expect(page.locator("#play-bot")).to_be_enabled()
                expect(page.locator("#account-auth-dialog")).to_be_visible()
                expect(page.locator("#account-login-form")).to_be_visible()
                expect(page.locator("#info-dialog")).not_to_be_visible()
                assert not page.locator("#account-banner, #account-register, #account-guest").count()
                page.screenshot(path=str(output / "manual-login-mobile.png"), full_page=True)
                page.locator("#account-auth-guest").click()
                expect(page.locator("#account-auth-dialog")).not_to_be_visible()
                page.locator("#account-button").click()
                expect(page.locator("[data-auth-mode=login]")).to_be_visible()
                assert not page.locator("#account-confirm-password").count()
                page.locator("#account-password").fill("Clear-me-123")
                page.keyboard.press("Escape")
                expect(page.locator("#account-auth-dialog")).not_to_be_visible()
                expect(page.locator("#account-password")).to_have_value("")
                page.reload()
                expect(page.locator("#play-bot")).to_be_enabled()
                expect(page.locator("#account-auth-dialog")).to_be_visible()
                page.locator("#account-auth-close").click()
                page.locator("#account-button").click()
                expect(page.locator("#account-auth-dialog")).to_be_visible()
                page.get_by_role(
                    "button", name="Нет аккаунта? Создать", exact=True
                ).click()
                expect(page.locator("[data-auth-mode=register]")).to_be_visible()
                page.locator("#account-username").fill("mobile_entry")
                page.locator("#account-password").fill("short7!")
                page.locator("#account-confirm-password").fill("short7!")
                assert not page.locator("#account-register-form").evaluate(
                    "form => form.checkValidity()"
                )
                password = "Eight8!x"
                page.locator("#account-password").fill(password)
                page.locator("#account-confirm-password").fill("Mismatch")
                assert not page.locator("#account-register-form").evaluate(
                    "form => form.checkValidity()"
                )
                assert not registrations
                page.locator("#account-confirm-password").fill(password)
                page.locator("#account-auth-dialog").screenshot(
                    path=str(output / "register-mobile.png")
                )
                with page.expect_navigation():
                    page.locator("#account-register-form button[type=submit]").click()
                expect(page.locator("#account-button")).to_contain_text("mobile_entry")
                assert len(registrations) == 1
                expect(page.locator("#account-auth-dialog")).not_to_be_visible()
                page.locator("#account-button").click()
                with page.expect_navigation():
                    page.get_by_role("button", name="Выйти", exact=True).click()
                expect(page.locator("#account-auth-dialog")).to_be_visible()
                page.locator("#account-username").fill("mobile_entry")
                page.locator("#account-password").fill(password)
                with page.expect_navigation():
                    page.locator("#account-login-form button[type=submit]").click()
                expect(page.locator("#account-button")).to_contain_text("mobile_entry")
                page.screenshot(path=str(output / "entry-mobile.png"), full_page=True)
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
                page.locator("#player-name").fill("Mobile")
                page.locator("#create-room").click()
                if page.locator("#tutorial-offer-dialog").is_visible():
                    page.locator("#tutorial-offer-later").click()
                page.wait_for_function(
                    "() => document.getElementById('connection').classList.contains('online')"
                )
                expect(page.locator("#account-control")).to_be_hidden()
                expect(page.locator("#account-auth-dialog")).not_to_be_visible()
                expect(page.locator("#account-button")).to_be_hidden()
                page.locator("#sound-button").click()
                page.wait_for_function("() => musicRMS() > .02")
                page.wait_for_timeout(250)

                def sample_music():
                    return page.evaluate(
                        """async () => {let peak=0;for(let i=0;i<10;i++){peak=Math.max(peak,musicRMS());await new Promise(resolve=>setTimeout(resolve,40));}return peak;}"""
                    )

                high = sample_music()
                page.locator("#music-volume").evaluate(
                    "e => {e.value='20';e.dispatchEvent(new Event('input',{bubbles:true}));}"
                )
                page.wait_for_timeout(250)
                low = sample_music()
                assert (
                    0.04 < high < 0.065 and 0.009 < low < 0.018 and 3 < high / low < 5
                ), (high, low)
                page.locator("#effects-mute").click()
                page.wait_for_timeout(150)
                assert abs(page.evaluate("audioProbe.gain.gain.value") - 0.05) < 0.001
                page.locator("#music-mute").click()
                page.wait_for_function(
                    "() => audioProbe.music.paused && audioProbe.gain.gain.value < .0001"
                )
                page.locator("#music-mute").click()
                page.wait_for_function(
                    "() => !audioProbe.music.paused && musicRMS() > .005"
                )
                assert page.evaluate("audioProbe.sources") == 1
                assert (
                    page.evaluate(
                        "JSON.parse(localStorage.getItem('frontiers.sound')).musicVolume"
                    )
                    == 0.2
                )
                page.locator("#sound-dialog").screenshot(
                    path=str(output / "music-mobile.png")
                )
                page.locator("#sound-close").click()
                page.locator("#leave-view").click()
                page.goto(f"http://127.0.0.1:{port}/en/")
                page.locator("#account-button").click()
                page.get_by_role("button", name="Change password", exact=True).click()
                expect(page.locator("label[for=account-new-password]")).to_have_text(
                    "New password (8–20 characters)"
                )
                invited = browser.new_context(locale="ru-RU", service_workers="block")
                try:
                    guest_page = invited.new_page()
                    guest_page.on("pageerror", lambda error: errors.append(str(error)))
                    guest_page.goto(f"http://127.0.0.1:{port}/ru/?room=ABCD2345")
                    expect(guest_page.locator("#play-bot")).to_be_enabled()
                    expect(
                        guest_page.locator("#account-auth-dialog")
                    ).not_to_be_visible()
                    guest_page.goto(f"http://127.0.0.1:{port}/ru/")
                    expect(guest_page.locator("#play-bot")).to_be_enabled()
                    expect(guest_page.locator("#account-auth-dialog")).to_be_visible()
                    guest_page.locator("#account-auth-close").click()
                    guest_page.locator("#account-button").click()
                    expect(guest_page.locator("#account-auth-dialog")).to_be_visible()
                    guest_page.locator("#account-auth-close").click()
                    expect(
                        guest_page.locator("#account-auth-dialog")
                    ).not_to_be_visible()
                    guest_page.reload()
                    expect(guest_page.locator("#play-bot")).to_be_enabled()
                    expect(guest_page.locator("#account-auth-dialog")).to_be_visible()
                finally:
                    invited.close()
                assert not errors, errors
                print(
                    json.dumps(
                        {
                            "login_on_entry_and_by_button": "ok",
                            "invitation_and_close_button": "ok",
                            "manual_reopen_and_no_banner": "ok",
                            "separate_forms": "ok",
                            "guest_choice": "ok",
                            "password_boundaries": "ok",
                            "landing_only_banner": "ok",
                            "read_only_media_volume": "ok",
                            "real_music_rms_high": high,
                            "real_music_rms_low": low,
                            "independent_channels": "ok",
                            "single_media_source": "ok",
                            "mobile_layout": "ok",
                            "english": "ok",
                            "js_errors": errors,
                        }
                    )
                )
            except Exception:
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
    parser.add_argument("--browser", default="msedge")
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/browser-entry-audio")
    )
    args = parser.parse_args()
    run(args.browser, args.output)

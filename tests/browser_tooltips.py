"""Verify tooltip hover delay with a paused browser clock."""
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
from browser_guest import GUEST_ON_ENTRY


def run():
    script = Path(__file__).resolve().parents[1] / 'src/frontiers/static/game-tooltips.js'
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='msedge')
        page = browser.new_page()
        page.add_init_script(GUEST_ON_ENTRY)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.set_content('''<style>button { width:300px; height:100px; } #game-tooltip { position:fixed; pointer-events:none; }</style>
            <button id="one" data-tooltip="First"><span>One</span></button>
            <button id="two" data-tooltip="Second">Two</button>
            <dialog><button data-tooltip="Dialog">Inside</button></dialog>''')
        page.clock.install(time=0)
        page.clock.pause_at(1000)
        page.add_script_tag(path=str(script))
        tip = page.locator('#game-tooltip')
        box = page.locator('#one').bounding_box()
        x, y = box['x'] + 20, box['y'] + 30
        page.mouse.move(x, y)
        for offset in range(1, 5):
            page.clock.run_for(400)
            expect(tip).to_be_hidden()
            page.mouse.move(x + offset * 10, y)
        # More than 600 ms since entry, but not since the last movement.
        page.clock.run_for(599)
        expect(tip).to_be_hidden()
        page.clock.run_for(1)
        expect(tip).to_be_visible()
        expect(tip).to_have_text('First')
        expect(page.locator('#one')).to_have_attribute('aria-describedby', 'game-tooltip')
        page.mouse.move(x + 60, y)
        expect(tip).to_be_hidden()
        page.clock.run_for(600)
        expect(tip).to_be_visible()
        page.mouse.move(900, 600)
        expect(tip).to_be_hidden()
        page.locator('#one').hover()
        page.clock.run_for(400)
        page.locator('#two').hover()
        page.clock.run_for(599)
        expect(tip).to_be_hidden()
        page.clock.run_for(1)
        expect(tip).to_have_text('Second')
        expect(tip).to_be_visible()
        page.locator('#two').evaluate('e => e.remove()')
        expect(tip).to_be_hidden()
        page.mouse.move(900, 600)
        page.locator('#one').focus()
        page.clock.run_for(599)
        expect(tip).to_be_hidden()
        page.clock.run_for(1)
        expect(tip).to_be_visible()
        page.keyboard.press('Escape')
        expect(tip).to_be_hidden()
        page.evaluate('document.activeElement.blur()')
        page.evaluate('document.querySelector("dialog").showModal()')
        page.locator('dialog button').hover()
        page.clock.run_for(600)
        expect(page.locator('dialog #game-tooltip')).to_be_visible()
        page.evaluate('document.querySelector("dialog").close()')
        expect(tip).to_be_hidden()
        assert not errors, errors
        browser.close()
    print('600 ms after final movement, continuous movement, switching, removal, keyboard, Escape and modal tooltip checks passed.')


if __name__ == '__main__':
    run()

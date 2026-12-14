"""Browser verification of conditional challenge, retry, cancellation and room deadline."""
import argparse
import asyncio
import json
from pathlib import Path
import socket
import threading
import time

from playwright.sync_api import sync_playwright
import uvicorn
from frontiers.app import create_app
from frontiers.security import AbuseGuard
from browser_guest import GUEST_SESSION


def run(channel, output):
    output.mkdir(parents=True,exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0)); port=sock.getsockname()[1]
    guard=AbuseGuard("test-site-key","test-secret-key","127.0.0.1")
    guard.limits["create"]=(1,10)
    guard._siteverify=lambda token: {"success":True,"hostname":"127.0.0.1","action":"create","cdata":token}
    app=create_app(secure_cookies=False,abuse=guard)
    loop=asyncio.SelectorEventLoop()
    server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,log_level="warning",timeout_graceful_shutdown=3))
    thread=threading.Thread(target=lambda:loop.run_until_complete(server.serve()),daemon=True)
    thread.start(); deadline=time.monotonic()+15
    while not server.started:
        if time.monotonic()>deadline: raise RuntimeError("Server did not start")
        time.sleep(.05)
    errors=[]
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel=channel,headless=True)
            context=browser.new_context(locale="ru-RU",viewport={"width":1440,"height":1000})
            context.add_init_script(GUEST_SESSION)
            page=context.new_page(); page.set_default_timeout(15000)
            page.add_init_script(GUEST_SESSION)
            page.on("pageerror",lambda error:errors.append(str(error)))
            # Only external SDK/Siteverify are fixtures. The application's signed session,
            # admission, binding, one-use nonce and retry endpoints are real.
            sdk="""window.turnstile={render(el,options){
              const button=document.createElement('button'); button.id='solve-test-challenge';
              button.textContent='Подтвердить'; button.onclick=()=>options.callback(options.cData);
              el.append(button); return 1;
            },remove(){}};"""
            context.route("https://challenges.cloudflare.com/turnstile/v0/api.js*",lambda route:route.fulfill(content_type="application/javascript",body=sdk))
            base=f"http://127.0.0.1:{port}"
            first=context.request.post(base+"/api/rooms",data={"name":"Existing"})
            assert first.status==201
            page.goto(base+"/ru/")
            page.wait_for_function("() => !document.getElementById('create-room').disabled")
            page.locator("#player-name").fill("Защита")
            page.locator("#create-room").click(); page.locator("#tutorial-offer-later").click()
            page.locator("#solve-test-challenge").wait_for()
            page.screenshot(path=str(output/"challenge.png"))
            page.locator("#solve-test-challenge").click()
            page.wait_for_selector("#connection.online")
            assert len(app.state.rooms.rooms)==2
            assert guard.counts["verified"]==1
            assert page.locator("#solve-test-challenge").count()==0
            page.screenshot(path=str(output/"verified-room.png"))
            # The signed session survives reload and restores the same seat.
            code=page.locator("#room-label").inner_text()
            page.reload(); page.wait_for_selector("#connection.online")
            assert page.locator("#room-label").inner_text()==code
            # A fresh UI action can be cancelled without creating a room.
            page.locator("#leave-view").click()
            guard.grants.clear()
            guard.buckets[("127.0.0.1","create")][0]=0
            guard.buckets[("127.0.0.1","create")][2]=time.monotonic()
            page.locator("#create-room").click(); page.locator("#tutorial-offer-later").click()
            page.locator("#solve-test-challenge").wait_for()
            page.get_by_role("button",name="Отмена",exact=True).click()
            page.wait_for_function("() => !document.getElementById('create-room').disabled")
            assert len(app.state.rooms.rooms)==2
            # Small deadline on another app-created room: actual socket closed by cleanup.
            page.locator("#room-code").fill(code)
            page.locator("#join-room").click()
            page.wait_for_selector("#connection.online")
            page.clock.install()
            page.clock.fast_forward(15*60*1000)
            # Wall-clock UI warning is advisory; the server deadline is tested below.
            room=app.state.rooms.get(code)
            room.waiting_since=time.monotonic()-room.waiting_ttl-1
            asyncio.run_coroutine_threadsafe(app.state.rooms.cleanup(),loop).result(timeout=5)
            page.clock.resume()
            page.wait_for_function("() => document.getElementById('toast').textContent.includes('Время ожидания')")
            assert code not in app.state.rooms.rooms
            assert page.locator("#connection.online").count()==0
            assert not errors,errors
            browser.close()
        print("PASS: challenge, server verification, retry once, cancel, signed reconnect and connected-room expiry")
    finally:
        server.should_exit=True
        thread.join(10)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--channel",default="msedge")
    parser.add_argument("--output",type=Path,default=Path("artifacts/security"))
    args=parser.parse_args(); run(args.channel,args.output)

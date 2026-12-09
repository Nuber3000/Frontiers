"""Run inside the final Docker image, without development/test dependencies."""

import http.cookiejar
import json
import os
from pathlib import Path
import shutil
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request

from frontiers.app import STATIC


assert os.getuid() == 10001
assert not Path("/app/src").exists(), "Runtime contains a second source copy"
assert shutil.which("uv") is None, "Build tooling leaked into runtime"
webp_count = len(list(STATIC.rglob("*.webp")))
assert (STATIC / "images/skone/ting.webp").is_file()
assert set(STATIC.rglob("*.png")) == {STATIC / "images/common/app-icon.png", STATIC / "images/common/app-icon-black.png", STATIC / "images/common/app-icon-maskable.png"}
assert len(list((STATIC / "audio").glob("*.ogg"))) == 14
assert not list((STATIC / "audio").glob("*.mp3"))

base = "http://127.0.0.1:8000"
def start_server():
    process = subprocess.Popen([sys.executable, "-m", "frontiers", "--host", "127.0.0.1", "--port", "8000"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for attempt in range(100):
            try:
                with urllib.request.urlopen(base + "/healthz", timeout=1) as response:
                    assert json.load(response)["status"] == "ok"
                return process
            except (urllib.error.URLError, TimeoutError):
                if process.poll() is not None:raise RuntimeError(process.stderr.read().decode())
                time.sleep(.1)
        raise RuntimeError("Runtime did not become healthy")
    except BaseException:
        process.terminate();process.wait(timeout=10);raise


server = start_server()
try:
    with urllib.request.urlopen(base + "/api/catalog") as response:
        catalog = json.load(response)
    for path, mime in [("/", "text/html"), ("/service-worker.js", "javascript"), ("/static/deck-sync.js", "javascript"), ("/api/offline-package", "application/json"), ("/static/app.webmanifest", "manifest+json"), ("/static/images/common/app-icon-black.png", "image/png"), ("/static/local-profile.js", "javascript"),
                       ("/static/images/common/scorch.webp", "image/webp"), ("/static/images/skone/valknut.svg", "image/svg+xml"),
                       ("/static/audio/sound-victory.ogg", "audio/ogg")]:
        with urllib.request.urlopen(base + path) as response:
            assert mime in response.headers["Content-Type"], (path, response.headers["Content-Type"])
    for key, leader in catalog["leaders"].items():
        with urllib.request.urlopen(base + "/static/" + leader.get("portrait", f"leader_{key}.webp")) as response:
            assert response.headers["Content-Type"] == "image/webp"
    clients = [urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())) for _ in range(2)]

    def post(client, path, data):
        request = urllib.request.Request(base + path, json.dumps(data).encode(), {"Content-Type": "application/json"})
        with client.open(request) as response:
            return json.load(response)

    room = post(clients[0], "/api/rooms", {"name": "Runtime A"})
    code = room["code"]
    post(clients[1], f"/api/rooms/{code}/join", {"name": "Runtime B"})
    for client in clients:
        room = post(client, f"/api/rooms/{code}/ready", {"leader": room["my_leader"], "deck": room["my_deck"], "ready": True})
    assert room["game"]["phase"] == "mulligan"
    username = "smoke_" + secrets.token_hex(4)
    account = post(clients[0], "/api/account/register", {"username": username, "password": secrets.token_urlsafe(15)})["user"]
    payload = {"name": "Runtime persistence", "faction": "burgundy", "leader": "sun", "cards": room["my_deck"]}
    saved = post(clients[0], "/api/account/decks", payload)
    shared = post(clients[0], "/api/account/decks/" + saved["id"] + "/share", {})
    with clients[1].open(base + "/api/shared-decks/" + shared["code"]) as response:
        assert json.load(response) == payload
    server.terminate();server.wait(timeout=10)
    server = start_server()
    with clients[0].open(base + "/api/account") as response:
        assert json.load(response)["user"]["id"] == account["id"]
    with clients[0].open(base + "/api/account/decks") as response:
        assert json.load(response)["decks"] == [saved]
    print(json.dumps({"runtime": "healthy", "uid": os.getuid(), "webp": webp_count,
                      "static_bytes": sum(path.stat().st_size for path in STATIC.rglob("*") if path.is_file()),
                      "all_leader_assets": "ok", "accounts_after_restart": "ok", "shared_decks": "ok", "two_player_match": "ok", "no_duplicate_source": True}))
finally:
    server.terminate()
    server.wait(timeout=10)

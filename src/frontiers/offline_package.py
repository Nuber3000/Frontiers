"""Public, content-addressed resource list for a coherent offline game build."""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from fastapi.responses import JSONResponse

from frontiers.catalog import catalog_view
from frontiers.public_pages import PAGES, page_path, render_page

STATIC = Path(__file__).with_name("static")
ENGINE_FILES = (
    "__init__.py",
    "cards.py",
    "models.py",
    "media.py",
    "shiron.py",
    "skone.py",
    "ellifarn.py",
    "udul.py",
    "catalog.py",
    "engine.py",
    "rooms.py",
    "bot.py",
    "tutorial.py",
    "local_match.py",
)


@lru_cache(maxsize=8)
def package(origin, google="", yandex="", security=""):
    entries = []

    def add(url, body, core):
        entries.append(
            {
                "url": url,
                "bytes": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
                "core": core,
            }
        )

    for path in sorted(STATIC.rglob("*")):
        if (
            path.is_symlink()
            or not path.is_file()
            or path.name in {"index.html", "offline-worker.js"}
        ):
            continue
        relative = path.relative_to(STATIC)
        add(
            "/static/" + relative.as_posix(),
            path.read_bytes(),
            len(relative.parts) == 1,
        )
    add("/api/catalog", JSONResponse(catalog_view()).body, True)
    sources = {
        name: STATIC.with_name(name).read_text(encoding="utf-8")
        for name in ENGINE_FILES
    }
    add("/api/local-engine", JSONResponse(sources).body, True)
    for language in ("ru", "en"):
        for page in PAGES:
            add(
                page_path(language, page),
                render_page(language, page, origin, google, yandex).encode(),
                True,
            )
    identity = json.dumps(entries, sort_keys=True, separators=(",", ":")) + (
        STATIC / "offline-worker.js"
    ).read_text(encoding="utf-8")
    identity += security + STATIC.with_name("app.py").read_text(encoding="utf-8")
    return {
        "version": hashlib.sha256(identity.encode()).hexdigest()[:24],
        "bytes": sum(item["bytes"] for item in entries),
        "files": entries,
    }

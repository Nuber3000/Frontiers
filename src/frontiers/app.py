"""HTTP и WebSocket API. Каждая команда обрабатывается под блокировкой комнаты."""

import asyncio
from collections import deque
from contextlib import asynccontextmanager, suppress
import hashlib
import json
import logging
import mimetypes
import os
from pathlib import Path
import secrets
import time
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from frontiers.catalog import STARTER_DECK, catalog_view
from frontiers.engine import RuleError, StaleState
from frontiers.matchmaking import Matchmaking
from frontiers.rooms import RoomError, RoomStore
from frontiers.public_pages import PAGES, page_path, render_page, verification_values


COOKIE = "frontiers_session"
STATIC = Path(__file__).with_name("static")
LOCAL_ENGINE_FILES = ("__init__.py", "cards.py", "models.py", "media.py", "shiron.py", "skone.py", "ellifarn.py",
                      "udul.py", "catalog.py", "engine.py", "rooms.py", "bot.py", "tutorial.py", "local_match.py")
logger = logging.getLogger("frontiers")


class NameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="Игрок", min_length=1, max_length=32)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("Введите имя без управляющих символов.")
        return value


class ReadyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    leader: str = Field(default="sun", max_length=32)
    deck: list[str] = Field(default_factory=lambda: list(STARTER_DECK), min_length=22, max_length=60)
    ready: bool = True


class ActionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["mulligan", "play", "choose", "leader", "pass", "concede"]
    version: int = Field(ge=0, strict=True)
    card_id: str | None = Field(default=None, max_length=64)
    row: Literal["melee", "ranged", "siege"] | None = None
    target_id: str | None = Field(default=None, max_length=64)
    card_ids: list[str] = Field(default_factory=list, max_length=4)
    starter: int | None = Field(default=None, ge=0, le=1, strict=True)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def same_origin(origin: str | None, host: str | None) -> bool:
    if not origin:
        return True  # Небраузерные клиенты не обязаны передавать Origin.
    parsed = urlparse(origin)
    return parsed.scheme in {"http", "https"} and parsed.netloc == host


def create_app(store: RoomStore | None = None, secure_cookies: bool | None = None) -> FastAPI:
    # Slim containers may lack /etc/mime.types; keep audio serving consistent.
    mimetypes.add_type("audio/ogg", ".ogg")
    room_store = store if store is not None else RoomStore(
        max_rooms=int(os.getenv("FRONTIERS_MAX_ROOMS", "128")),
        disconnected_ttl=float(os.getenv("FRONTIERS_DISCONNECTED_ROOM_TTL", "120")))
    matchmaking = Matchmaking(room_store)
    cookie_secure = (os.getenv("FRONTIERS_SECURE_COOKIES", "0").lower() in {"1", "true", "yes"}
                     if secure_cookies is None else secure_cookies)
    metrics_token = os.getenv("FRONTIERS_METRICS_TOKEN", "").strip()
    public_origin = os.getenv("FRONTIERS_PUBLIC_ORIGIN", "https://frontiersgame.top").rstrip("/")
    parsed_origin = urlparse(public_origin)
    if parsed_origin.scheme not in {"http", "https"} or not parsed_origin.netloc or parsed_origin.path or parsed_origin.query or parsed_origin.fragment:
        raise ValueError("FRONTIERS_PUBLIC_ORIGIN must be an HTTP(S) origin without a path")
    google_verification, yandex_verification = verification_values(
        public_origin, os.getenv("FRONTIERS_GOOGLE_SITE_VERIFICATION", ""),
        os.getenv("FRONTIERS_YANDEX_VERIFICATION", ""))

    @asynccontextmanager
    async def lifespan(application):
        async def clean_rooms():
            while True:
                await asyncio.sleep(10)
                await room_store.cleanup()
                matchmaking.cleanup()
        task = asyncio.create_task(clean_rooms())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Frontiers", version="0.1.0", lifespan=lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.state.rooms = room_store

    @app.middleware("http")
    async def request_policy(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not same_origin(
                request.headers.get("origin"), request.headers.get("host")):
            return JSONResponse({"detail": "Запрос с другого сайта запрещён."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        scripts = "'self' 'wasm-unsafe-eval'" if request.url.path == "/static/local-bot-worker.js" else "'self'"
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; script-src {scripts}; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'")
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith(("/api/rooms", "/api/matchmaking", "/api/stats")) else "no-cache"
        if request.url.path.startswith(("/api/", "/ws/")) or request.url.path in {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json", "/healthz", "/metrics"} or "room" in request.query_params:
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        if "room" in request.query_params:
            response.headers["Cache-Control"] = "no-store"
        if response.status_code in {200, 206, 304} and request.url.path.startswith("/static/pyodide-0.29.3/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    @app.exception_handler(RoomError)
    async def room_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    @app.exception_handler(StaleState)
    async def stale_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(RuleError)
    async def rule_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=400)

    def session(request, response: Response | None = None) -> str:
        token = request.cookies.get(COOKIE, "")
        if not 32 <= len(token) <= 128:
            if response is None:
                raise RoomError("Сессия не найдена. Откройте приглашение и войдите в комнату.", 403)
            token = secrets.token_urlsafe(32)
        if response is not None:
            response.set_cookie(COOKIE, token, httponly=True, secure=cookie_secure,
                                samesite="strict", max_age=604800, path="/")
        return digest(token)

    def membership(request, code):
        room = room_store.get(code)
        return room, room.member(session(request))

    @app.get("/healthz")
    async def health():
        return {"status": "ok", "version": "0.1.0"}

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request):
        if not metrics_token:
            raise HTTPException(status_code=404)
        authorization = request.headers.get("authorization", "")
        if not secrets.compare_digest(authorization.encode(), f"Bearer {metrics_token}".encode()):
            raise HTTPException(status_code=401, headers={"WWW-Authenticate": "Bearer"})

        active_rooms = room_store.online_count
        return Response(
            "# HELP frontiers_active_rooms Online rooms with at least one connected player.\n"
            "# TYPE frontiers_active_rooms gauge\n"
            f"frontiers_active_rooms {active_rooms}\n",
            media_type="text/plain; version=0.0.4",
        )

    @app.get("/api/stats")
    async def public_stats():
        return {"online_rooms": room_store.online_count}

    @app.get("/api/catalog")
    async def catalog():
        return catalog_view()

    @app.get("/api/local-engine", include_in_schema=False)
    async def local_engine():
        return {name: STATIC.with_name(name).read_text(encoding="utf-8") for name in LOCAL_ENGINE_FILES}

    @app.post("/api/rooms", status_code=201)
    async def create_room(body: NameBody, request: Request, response: Response):
        await room_store.cleanup()
        room = room_store.create(session(request, response), body.name)
        return room.view(0)

    @app.post("/api/matchmaking")
    async def start_search(body: NameBody, request: Request, response: Response):
        return matchmaking.start(session(request, response), body.name)

    @app.get("/api/matchmaking")
    async def search_status(request: Request):
        return matchmaking.status(session(request))

    @app.post("/api/matchmaking/cancel")
    async def cancel_search(request: Request):
        return matchmaking.cancel(session(request))

    @app.post("/api/rooms/{code}/join")
    async def join_room(code: str, body: NameBody, request: Request, response: Response):
        room = room_store.get(code)
        async with room.lock:
            room_store.get(code)
            side = room.join(session(request, response), body.name)
            await room.broadcast()
            return room.view(side)

    @app.get("/api/rooms/{code}")
    async def room_state(code: str, request: Request):
        room, side = membership(request, code)
        return room.view(side)

    @app.post("/api/rooms/{code}/ready")
    async def ready(code: str, body: ReadyBody, request: Request):
        room, side = membership(request, code)
        async with room.lock:
            room_store.get(code)
            try:
                room.set_ready(side, body.leader, body.deck, body.ready)
            except ValueError as error:
                if isinstance(error, RoomError):
                    raise
                raise RoomError(str(error)) from None
            await room.broadcast()
            return room.view(side)

    @app.post("/api/rooms/{code}/actions")
    async def action(code: str, body: ActionBody, request: Request):
        room, side = membership(request, code)
        async with room.lock:
            room_store.get(code)
            room.apply(side, body.model_dump(exclude={"version"}, exclude_none=True), body.version)
            await room.broadcast()
            return room.view(side)

    @app.websocket("/ws/rooms/{code}")
    async def websocket_room(socket: WebSocket, code: str):
        if not same_origin(socket.headers.get("origin"), socket.headers.get("host")):
            await socket.close(code=1008)
            return
        try:
            room, side = membership(socket, code)
        except RoomError:
            await socket.close(code=1008)
            return
        async with room.lock:
            if room_store.rooms.get(room.code) is not room:
                await socket.close(code=1008)
                return
            if len(room.connections[side]) >= 3:
                await socket.close(code=1008)
                return
            await socket.accept()
            room.connect(side, socket)
            matchmaking.arrived(room.seats[side].session, room)
            await room.broadcast()
        times = deque()
        try:
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                now = time.monotonic()
                while times and times[0] < now - 10:
                    times.popleft()
                times.append(now)
                text = message.get("text")
                if len(times) > 180 or not isinstance(text, str) or len(text) > 16384:
                    await socket.close(code=1008)
                    break
                try:
                    data = json.loads(text)
                    if data == {"type": "ping"}:
                        room.touched = now
                        await socket.send_json({"type": "pong"})
                        continue
                    body = ActionBody.model_validate(data)
                    async with room.lock:
                        room.apply(side, body.model_dump(exclude={"version"}, exclude_none=True), body.version)
                        await room.broadcast()
                except (json.JSONDecodeError, ValidationError):
                    await socket.send_json({"type": "error", "message": "Неверный формат команды."})
                except (RuleError, RoomError) as error:
                    await socket.send_json({"type": "error", "message": str(error), "state": room.view(side)})
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("Ошибка соединения комнаты %s", code)
        finally:
            async with room.lock:
                room.disconnect(side, socket)
                await room.broadcast()

    @app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def robots():
        # Do not disallow noindex URLs: crawlers must fetch their indexing headers.
        return Response(f"User-agent: *\nAllow: /\nSitemap: {public_origin}/sitemap.xml\n", media_type="text/plain")

    @app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
    async def sitemap():
        from xml.sax.saxutils import escape
        urls = "".join(f"<url><loc>{escape(public_origin + page_path(lang, page))}</loc></url>"
                       for lang in ("ru", "en") for page in PAGES)
        return Response('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + urls + '</urlset>', media_type="application/xml")

    @app.api_route("/static/index.html", methods=["GET", "HEAD"], include_in_schema=False)
    async def legacy_index(request: Request):
        return RedirectResponse("/" + ("?" + request.url.query if request.url.query else ""), status_code=301)

    def public_page(language, page=""):
        return HTMLResponse(render_page(language, page, public_origin, google_verification, yandex_verification),
                            headers={"Content-Language": language})

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def index():
        # x-default: useful English HTML even without JS; the browser selects a localized URL.
        return public_page("en")

    def page_handler(language, page):
        async def handler():
            return public_page(language, page)
        return handler

    for language in ("ru", "en"):
        for page in PAGES:
            app.add_api_route(page_path(language, page), page_handler(language, page),
                              methods=["GET", "HEAD"], include_in_schema=False)

    app.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")
    return app


app = create_app()

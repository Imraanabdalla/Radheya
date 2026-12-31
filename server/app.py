"""
The web version: the same assistant in a browser, on this PC, a phone or a server.

    python main.py --serve                    http://127.0.0.1:8080, only for this PC
    python main.py --serve --host 0.0.0.0     for the home network; asks for a token
    python main.py --serve --pc-control       ... and it may control this PC

One assistant serves one person. Browsers send commands with POST requests and hear about everything
that happens as a stream of events, so a phone and a PC always show the same conversation.
Listening and speaking is done by the browser. Docker runs exactly this.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import re
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from config import settings as cfg
from core.assistant import Assistant
from core.timeparse import describe, describe_recurrence
from llm import LLMError
from server.auth import COOKIE, MIN_TOKEN, SESSION_SECONDS, Auth, is_loopback, stored_token
from server.events import EventHub
from services.email_service import EMAIL_RE
from utils.logger import get_logger
from utils.text import is_stop_command

log = get_logger("server")

STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 256 * 1024
MAX_WAITING = 5                             # messages in the queue
# The registry of some Windows PCs says that .js is plain text, and then browsers refuse to run it.
for _type, _ending in (("text/javascript", ".js"), ("text/css", ".css"), ("image/svg+xml", ".svg"),
                       ("application/manifest+json", ".webmanifest")):
    mimetypes.add_type(_type, _ending)

HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'self'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
# The settings that mean something in a browser.
WEB_SETTINGS = ("assistant_name", "user_name", "default_city", "weather_units", "news_country", "whatsapp_country_code", "theme", "confirm_sensitive",
                "voice_enabled", "tts_rate", "max_spoken_chars", "stt_language",
                "routing_mode", "fallback_order", "history_turns")


# ------------------------------------------------------------------ requests
class LoginBody(BaseModel):
    token: str = Field(max_length=500)


class ChatBody(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    source: Literal["text", "voice"] = "text"
    wait: bool = False                      # answer with the reply itself; practical for scripts


class ItemBody(BaseModel):
    text: str = Field("", max_length=5_000)
    name: str = Field("", max_length=200)
    email: str = Field("", max_length=320)
    phone: str = Field("", max_length=40)


class DoneBody(BaseModel):
    done: bool


class ProviderBody(BaseModel):
    name: str = Field(max_length=40)
    model: str = Field("", max_length=200)


class ZoneBody(BaseModel):
    name: str = Field(max_length=60, pattern=r"^[A-Za-z][A-Za-z0-9_+/-]*$")


class Guard:
    """Security headers for every answer, and no oversized requests."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        extra = dict(HEADERS)
        extra["Cache-Control"] = "no-store" if scope["path"].startswith("/api") else "no-cache"     # no-cache = ask if it's new
        encoded = [(k.lower().encode(), v.encode()) for k, v in extra.items()]

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                names = {k for k, _ in encoded}
                message["headers"] = [h for h in message.get("headers", ()) if h[0].lower() not in names] + encoded
            await send(message)

        length = dict(scope["headers"]).get(b"content-length", b"0")
        if not length.isdigit() or int(length) > MAX_BODY:
            return await JSONResponse({"detail": "That is too long."}, 413)(scope, receive, send_with_headers)
        seen = 0

        async def limited():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > MAX_BODY:
                raise HTTPException(413, "That is too long.")
            return message

        await self.app(scope, limited, send_with_headers)


class Clock:
    """Keeps a server in its user's time zone. A container lives in UTC, but "at 6 pm" has to mean the user's 6 pm."""

    def __init__(self, memory):
        self.memory = memory
        self.fixed = not hasattr(time, "tzset") or bool(os.getenv("TZ"))       # a PC knows its zone; TZ= was chosen on purpose
        if not self.fixed and (saved := memory.get_setting("time_zone", "")):
            self._apply(saved)

    def use(self, name: str) -> bool:
        """The browser tells its zone. True if the server now runs in it."""
        if self.fixed:
            return False
        if name != self.memory.get_setting("time_zone", ""):
            if not self._apply(name):
                return False
            self.memory.set_setting("time_zone", name)
            log.info("Time zone is now %s", name)
        return True

    @staticmethod
    def _apply(name: str) -> bool:
        # Browsers still send old names such as Asia/Calcutta. Debian no longer has those, but the tzdata package
        # does; and with a name that the system doesn't know, tzset() would silently use UTC.
        try:
            import tzdata

            ZoneInfo(name)
            path = Path(tzdata.__file__).parent / "zoneinfo" / name
        except Exception:  # noqa: BLE001 - unknown zone, or tzdata is missing
            log.warning("Unknown time zone %s", name)
            return False
        os.environ["TZ"] = f":{path}" if path.is_file() else name
        time.tzset()
        return True


# ----------------------------------------------------------------------- app
def create_app(a: Assistant, auth: Auth, hub: EventHub | None = None) -> FastAPI:
    hub = hub or EventHub()
    clock = Clock(a.memory)
    waiting = threading.BoundedSemaphore(MAX_WAITING)

    def screenshot_url(path: str | None) -> str | None:
        return f"/api/screenshots/{Path(path).name}" if path and a.desktop else None

    def on_event(kind: str, data: dict):
        if kind == "assistant":
            data = {**data, "image": screenshot_url(data.get("image"))}
        hub.publish(kind, data)

    @asynccontextmanager
    async def lifespan(_app):
        hub.attach(asyncio.get_running_loop())
        a.add_listener(on_event)
        a.start()
        yield
        a.remove_listener(on_event)
        a.shutdown()

    app = FastAPI(title="Voice assistant", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Guard)

    # ---------------------------------------------------------------- access
    def address(request: Request) -> str:
        return request.client.host if request.client else "?"

    def check_token(token: str, request: Request) -> None:
        wait = auth.seconds_to_wait(address(request))
        if wait:
            raise HTTPException(429, f"Too many wrong tokens. Try again in {wait // 60 + 1} minutes.", {"Retry-After": str(wait)})
        if not auth.valid_token(token, address(request)):
            log.warning("Wrong token from %s", address(request))
            raise HTTPException(401, "That token is not right.")

    async def same_site(request: Request) -> None:
        if not auth.origin_ok(request.method, request.headers):
            raise HTTPException(403, "This request came from another website.")

    async def signed_in(request: Request) -> None:
        if not auth.required:
            if not auth.host_ok(request.headers):
                raise HTTPException(403, "Open the assistant as http://localhost, or set RADHEYA_AUTH_TOKEN.")
        elif not auth.valid_session(request.cookies.get(COOKIE, "")):
            kind, _, token = request.headers.get("authorization", "").partition(" ")
            if kind.lower() != "bearer":
                raise HTTPException(401, "Please sign in.")
            check_token(token.strip(), request)

    public = APIRouter(prefix="/api", dependencies=[Depends(same_site)])
    api = APIRouter(prefix="/api", dependencies=[Depends(same_site), Depends(signed_in)])      # everything else

    @public.get("/session")
    async def session(request: Request):
        ok = not auth.required or auth.valid_session(request.cookies.get(COOKIE, ""))
        return {"signed_in": ok, "name": a.setting("assistant_name")}

    @public.post("/login")
    async def login(body: LoginBody, request: Request, response: Response):
        if auth.required:
            check_token(body.token.strip(), request)
            https = request.url.scheme == "https" or request.headers.get("origin", "").startswith("https://")
            response.set_cookie(COOKIE, auth.new_session(), max_age=SESSION_SECONDS, httponly=True, samesite="strict", secure=https)
        return {"signed_in": True}

    @public.post("/logout")
    async def logout(response: Response):
        response.delete_cookie(COOKIE, httponly=True, samesite="strict")
        return {"signed_in": not auth.required}

    # ------------------------------------------------------------------ chat
    @api.get("/events")
    async def events():
        if hub.full:
            raise HTTPException(503, "Too many open windows.")
        return StreamingResponse(hub.stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @api.get("/state")
    def state():
        m = a.memory
        title = m.query("SELECT title FROM conversations WHERE id = ?", (m.conversation_id,))
        pending = a.pending
        if pending and pending.conversation_id not in (None, m.conversation_id):
            pending = None                          # asked in another chat
        return {
            "version": cfg.APP_VERSION, "pc_control": a.desktop, "sign_out": auth.required,
            "name": a.setting("assistant_name"), "user_name": a.setting("user_name"), "brain": a.llm.describe_active(),
            "settings": {k: a.setting(k) for k in ("theme", "voice_enabled", "tts_rate", "stt_language")},
            "conversation": {"id": m.conversation_id, "title": title[0]["title"] if title else ""},
            "messages": m.recent_messages(60),
            "question": pending.question if pending and time.time() < pending.expires else None,
            "thinking": a.is_busy,
        }

    @api.post("/chat", status_code=202)
    def chat(body: ChatBody):
        def work() -> str:
            try:
                return a.handle(body.text, body.source)
            finally:
                if counted:
                    waiting.release()

        counted = not is_stop_command(body.text, str(a.setting("wake_word") or ""))     # "stop" never has to queue
        if counted and not waiting.acquire(blocking=False):
            raise HTTPException(429, "I'm still busy with your earlier messages.")
        if body.wait:
            return {"reply": work(), "needs_confirmation": a.pending is not None}
        threading.Thread(target=work, name="assistant-turn", daemon=True).start()
        return {"reply_expected": counted}

    @api.post("/stop")
    def stop():
        return {"stopped": a.stop_speaking()}

    @api.get("/screenshots/{name}")
    def screenshot(name: str):
        path = cfg.SCREENSHOT_DIR / name
        if not a.desktop or not re.fullmatch(r"[\w-]+\.png", name) or not path.is_file():
            raise HTTPException(404, "Not found.")
        return FileResponse(path, media_type="image/png")

    # --------------------------------------------------------- conversations
    @api.get("/conversations")
    def conversations():
        return a.memory.list_conversations(200)

    @api.post("/conversations", status_code=201)
    def new_conversation():
        a.new_conversation()
        return {"id": a.memory.conversation_id}

    @api.get("/conversations/{cid}")
    def conversation(cid: int):
        return a.memory.recent_messages(500, cid)

    @api.post("/conversations/{cid}/open")
    def open_conversation(cid: int):
        if not a.open_conversation(cid):
            raise HTTPException(404, "This conversation doesn't exist any more.")
        return {"id": cid}

    @api.delete("/conversations/{cid}")
    def delete_conversation(cid: int):
        current = cid == a.memory.conversation_id
        a.memory.delete_conversation(cid)
        if current:
            a.new_conversation()
        return {"deleted": True}

    @api.get("/search")
    def search(q: str):
        return a.memory.search_history(q, 50) if q.strip() else []

    # ------------------------------------------------------------------ data
    def rows(name: str) -> list[dict]:
        m = a.memory
        if name == "reminders":
            return [{"id": r["id"], "text": r["text"], "when": describe(datetime.fromisoformat(r["due_at"])),
                     "repeats": describe_recurrence(r["recurrence"]), "status": r["status"]}
                    for r in m.list_reminders(include_failed=True)]
        read = {"todos": lambda: m.list_todos(include_done=True), "notes": m.list_notes,
                "memories": m.list_memories, "contacts": m.list_contacts}.get(name)
        if not read:
            raise HTTPException(404, "Not found.")
        return read()

    @api.get("/data/{name}")
    def data(name: str):
        return rows(name)

    @api.post("/data/{name}", status_code=201)
    def add_item(name: str, body: ItemBody):
        text, person = body.text.strip(), body.name.strip()
        if name == "contacts":
            if not person or not (body.email or body.phone):
                raise HTTPException(400, "A contact needs a name and an e-mail address or phone number.")
            if body.email and not EMAIL_RE.match(body.email.strip()):
                raise HTTPException(400, f"“{body.email}” doesn't look like an e-mail address.")
            a.memory.upsert_contact(person, body.email.strip(), body.phone.strip())
        else:
            add = {"todos": a.memory.add_todo, "notes": a.memory.add_note, "memories": a.memory.remember}.get(name)
            if not add:
                raise HTTPException(404, "Not found.")
            if not text:
                raise HTTPException(400, "Type something first.")
            add(text)
        a.emit("data_changed", table=name)
        return rows(name)

    @api.patch("/data/todos/{item}")
    def set_done(item: int, body: DoneBody):
        a.memory.set_todo_done(item, body.done)
        a.emit("data_changed", table="todos")
        return rows("todos")

    @api.delete("/data/{name}/{item}")
    def delete_item(name: str, item: int):
        m = a.memory
        delete = {"reminders": m.cancel_reminder, "todos": m.delete_todo, "notes": m.delete_note, "memories": m.forget,
                  "contacts": m.delete_contact}.get(name)
        if not delete:
            raise HTTPException(404, "Not found.")
        delete(item)
        a.emit("data_changed", table=name)
        return rows(name)

    # -------------------------------------------------------------- settings
    @api.get("/settings")
    def settings():
        out = []
        for key in WEB_SETTINGS:
            value, item = a.setting(key), {"key": key, "help": cfg.USER_EDITABLE_SETTINGS[key]}
            if key in cfg.SETTING_CHOICES:
                item.update(type="choice", choices=cfg.SETTING_CHOICES[key])
            elif isinstance(value, bool):
                item["type"] = "switch"
            elif isinstance(value, (int, float)):
                item.update(type="number", min=cfg.SETTING_RANGES[key][0], max=cfg.SETTING_RANGES[key][1])
            else:
                item["type"] = "text"
            out.append({**item, "value": value})
        return out

    @api.patch("/settings")
    def change_settings(changes: dict[str, Any]):
        good, problems = {}, {}
        for key, value in changes.items():
            try:
                if key not in WEB_SETTINGS:
                    raise ValueError("this can't be changed here")
                good[key] = cfg.coerce_setting(key, value)
            except ValueError as e:
                problems[key] = str(e)
        for key, value in good.items():
            a.memory.set_setting(key, value)
        if good:
            a.emit("settings_changed")
        return {"saved": list(good), "problems": problems}

    @api.get("/providers")
    def providers():
        return {"chosen": a.setting("provider"), "brain": a.llm.describe_active(), "providers": a.llm.status()}

    @api.post("/providers")
    def choose_provider(body: ProviderBody):
        try:
            a.llm.set_active(body.name, body.model.strip() or None)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        a.emit("settings_changed")
        return providers()

    @api.get("/providers/{name}/models")
    def models(name: str):
        if name not in cfg.PROVIDERS:
            raise HTTPException(404, "Not found.")
        try:
            return a.llm.list_models(name)
        except LLMError as e:
            raise HTTPException(502, str(e)) from None

    @api.post("/timezone")
    def timezone(body: ZoneBody):
        return {"used": clock.use(body.name)}

    # ----------------------------------------------------------------- pages
    @app.get("/healthz")
    def healthz():
        a.memory.query("SELECT 1")
        if not a.scheduler.running:
            raise HTTPException(503, "The reminder scheduler has stopped.")
        return {"status": "ok", "version": cfg.APP_VERSION}

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    app.include_router(public)
    app.include_router(api)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


class _Server(uvicorn.Server):
    def __init__(self, config, hub: EventHub, ready: str = ""):
        super().__init__(config)
        self._hub, self._ready = hub, ready

    async def startup(self, sockets=None):
        await super().startup(sockets)      # ends the program if the port is taken
        if self._ready:
            print(self._ready, flush=True)

    def handle_exit(self, sig, frame):
        self._hub.close()                   # open event streams would delay the shutdown
        super().handle_exit(sig, frame)


def serve(host: str | None = None, port: int | None = None, pc_control: bool | None = None) -> int:
    host, port = host or cfg.SERVER_HOST, port or cfg.SERVER_PORT
    pc_control = cfg.SERVER_PC_CONTROL if pc_control is None else pc_control
    token, new = cfg.SERVER_AUTH_TOKEN, False
    if not is_loopback(host):
        if not token:
            token, new = stored_token(cfg.DATA_DIR)
        elif len(token) < MIN_TOKEN:
            print(f"RADHEYA_AUTH_TOKEN is too short: use at least {MIN_TOKEN} characters, because this server can be reached "
                  "from other computers.", file=sys.stderr)
            return 2
    for handler in logging.getLogger("assistant").handlers:
        if type(handler) is logging.StreamHandler:
            handler.setLevel(logging.INFO)          # a server's log belongs on the console
    for warning in cfg.CONFIG_WARNINGS:
        log.warning("Settings: %s", warning)

    assistant = Assistant(enable_audio=False, desktop=pc_control)
    hub = EventHub()
    app = create_app(assistant, Auth(token, cfg.SERVER_ALLOWED_ORIGINS), hub)
    ready = [f"{assistant.setting('assistant_name')} {cfg.APP_VERSION} is ready at http://localhost:{port}"]
    if new:
        ready.append(f"Sign in with this token: {token}")
    elif cfg.SERVER_AUTH_TOKEN:
        ready.append("Sign in with the token from RADHEYA_AUTH_TOKEN.")
    elif token:
        ready.append(f"Sign in with the token from {cfg.DATA_DIR / 'web_token.txt'}")
    if pc_control:
        ready.append("It can control this PC.")
    server = _Server(uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False, server_header=False,
                                    limit_concurrency=100, timeout_graceful_shutdown=3), hub, "\n".join(ready))
    server.run()
    return 0 if server.started else 1

"""The web application: JSON API, live events, live browser window and the static web interface."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import ipaddress
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from starlette.requests import ClientDisconnect, HTTPConnection

from . import __version__, backup, checkup, clock, desktop, live
from .browser import BrowserBusy, BrowserError, Browsers
from .compose import check_target
from .config import Config
from .db import Database
from .events import Bus
from .handout import Handout
from .keys import ApiKeys, bearer
from .keys import allowed as key_allowed
from .language import CODES, HEADER, tr
from .language import current as current_language
from .media import IMAGE_TYPES, MB, MIMES, PHOTO_TYPES, MediaError, Pipeline, photo_to_jpeg, probe, thumbnail, upright
from .people import EDITOR, MANAGER, MIN_PASSWORD, NOBODY, OPEN, Access, People, Person, plain_name, require_access
from .people import current as current_person
from .phone import ADDRESS, Phone, PhoneError
from .platforms import DRIVERS
from .platforms.base import DriverError, files_in
from .publisher import SETTINGS, Publisher, public_address
from .renewal import Renewal, stamped
from .vault import Sessions, Vault, check_password, hash_password

LOG = logging.getLogger("castwerk")
COOKIE = "castwerk_session"
OPEN_PATHS = {path for _, path in OPEN}
COLOR = r"^#[0-9a-fA-F]{6}$"
NOT_LOCKED = "only the owner can open windows here, because this installation does not run in the container of Castwerk"


# ---------------------------------------------------------------- request bodies

# Every text has a limit, also because pydantic only looks for broken Unicode where it has something to check.
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
PersonName = Annotated[str, Field(max_length=80), AfterValidator(plain_name), Field(min_length=1)]
Word = Annotated[str, Field(max_length=100)]


def _web_address(value: str | None) -> str | None:
    if value and not re.fullmatch(r"https?://\S+", value):
        raise ValueError("the link has to start with https://")
    return value


Link = Annotated[str, Field(max_length=2000), AfterValidator(_web_address)]
Secrets = dict[Word, Annotated[str, Field(max_length=10_000)]]


class KnownOptions(BaseModel):
    """The options the core reads itself. All others belong to the drivers and pass through as they are."""

    model_config = ConfigDict(strict=True)
    text: str | None = Field(default=None, max_length=60_000)
    title: str | None = Field(default=None, max_length=300)
    link: Link | None = None
    media: list[int] | None = Field(default=None, max_length=50)
    cover: int | None = None
    cover_at: float | Annotated[str, Field(max_length=10)] | None = None
    alt: dict[str, str] | None = None
    answers: Annotated[list[Annotated[str, Field(max_length=1000)]], Field(max_length=50)] | Annotated[str, Field(max_length=10_000)] | None = None
    fit: Literal["", "auto", "blur", "crop", "none"] | None = None
    mode: Literal["", "auto", "assist"] | None = None
    daily_limit: Annotated[int, Field(ge=0, le=1000)] | Literal[""] | None = None
    min_gap_minutes: Annotated[int, Field(ge=0, le=10_080)] | Literal[""] | None = None
    max_text: Annotated[str, Field(max_length=6, pattern=r"^[\x20-\x7e]*$")] | int | None = None
    phone: Annotated[str, Field(pattern=ADDRESS.pattern)] | Literal[""] | None = None


def _storable(options: dict) -> dict:
    json.dumps(options, ensure_ascii=False, allow_nan=False).encode()  # NaN or half an emoji would break every later answer
    KnownOptions.model_validate(options)
    return options


def _lines(value: Any) -> Any:
    """Windows ends a line with two characters. Most editors would make two lines of them."""
    if isinstance(value, dict):
        return {key: _lines(part) for key, part in value.items()}
    return value.replace("\r\n", "\n").replace("\r", "\n") if isinstance(value, str) else value


def _being_typed(options: dict) -> dict:
    """While somebody types a link, it is not one yet. The check says so next to the account instead of refusing everything."""
    link = options.get("link")
    _storable({**options, "link": None} if isinstance(link, str) and len(link) <= 5000 else options)
    return options


Text = Annotated[str, AfterValidator(_lines)]
Options = Annotated[dict[str, Any], AfterValidator(_storable), AfterValidator(_lines)]


class Password(BaseModel):
    password: str = Field(min_length=1, max_length=500)


class FirstPassword(Password):
    timezone: str = Field(default="", max_length=100)  # that of the browser


class SignIn(FirstPassword):
    name: str = Field(default="", max_length=80)  # only needed when there is more than one person


class NewPassword(BaseModel):
    current: str = Field(max_length=500)
    password: str = Field(min_length=MIN_PASSWORD, max_length=500)


class JoinBody(BaseModel):
    token: str = Field(min_length=1, max_length=200)
    password: str = Field(default="", max_length=500)  # empty: only ask whose link this is


class MeBody(BaseModel):
    name: PersonName | None = None
    language: Literal["", *CODES] | None = None  # empty: that of the browser


class PersonBody(BaseModel):
    name: PersonName
    owner: bool = False
    projects: dict[int, Literal["manager", "editor"]] = Field(default={}, max_length=1000)


class BrandBody(BaseModel):
    name: Name
    color: str = Field(default="#ff6a3d", pattern=COLOR)
    phone: bool | None = None  # may use the phone from the settings, only the owner can say so


class BrandSettingsBody(BaseModel):
    notify_url: Link | None = None
    notify_on: Literal["problems", "all", "never"] | None = None


class AccountBody(BaseModel):
    brand_id: int
    platform: Word
    label: Name
    options: Options = {}
    secrets: Secrets = {}


class AccountPatch(BaseModel):
    label: Name | None = None
    brand_id: int | None = None
    options: Options | None = None
    secrets: Secrets | None = None


class TargetBody(BaseModel):
    account_id: int
    post_type: Word
    options: Options = {}


class CheckTarget(TargetBody):
    options: Annotated[dict[str, Any], AfterValidator(_being_typed), AfterValidator(_lines)] = {}


class PostBody(BaseModel):
    brand_id: int | None = None  # empty: the brand of the first account
    title: str = Field(default="", max_length=300)
    text: Text = Field(default="", max_length=60_000)
    link: Link = ""
    media: list[int] = Field(default=[], max_length=50)
    targets: list[TargetBody] = Field(default=[], max_length=100)
    action: Literal["draft", "schedule", "queue", "now", "live"] = "draft"
    on_live: Literal["", "once", "always"] = ""  # for “live”: only the next stream, or every one. A draft keeps the choice
    scheduled_at: Word | None = None
    timezone: Word | None = None
    repeat: Literal["", "daily", "weekdays", "weekly", "biweekly", "monthly"] = ""
    repeat_until: Word | None = None
    base: Word | None = None  # the updated_at these changes were made to


class CheckBody(BaseModel):
    text: Text = Field(default="", max_length=200_000)
    title: str = Field(default="", max_length=5000)
    link: str = Field(default="", max_length=5000)
    media: list[int] = Field(default=[], max_length=500)
    targets: list[CheckTarget] = Field(default=[], max_length=100)
    action: Literal["draft", "schedule", "queue", "now", "live"] = "draft"  # what the user is about to do with it


class KeyBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    brand_id: int | None = None  # empty: the first project of whoever asks


class MoveBody(BaseModel):
    scheduled_at: Word


class ConfirmBody(BaseModel):
    posted: bool
    url: Link = ""


class SlotsBody(BaseModel):
    slots: list[dict[str, Any]] = Field(max_length=200)


class SnippetBody(BaseModel):
    brand_id: int
    name: Name
    text: Text = Field(max_length=5000)


class SettingsBody(BaseModel):
    grace_minutes: int | None = Field(default=None, ge=1, le=10_080)
    timezone: Word | None = None
    cache_gb: int | None = Field(default=None, ge=1, le=1000)
    pause: bool | None = None
    checkup: Literal["never", "weekly"] | None = None
    checkup_day: int | None = Field(default=None, ge=0, le=6)
    checkup_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class PhoneBody(BaseModel):
    address: str = Field(max_length=200)
    pair_address: str = Field(default="", max_length=200)
    code: str = Field(default="", max_length=12, pattern=r"^\d*$")


class TouchBody(BaseModel):
    kind: Literal["tap", "swipe", "text", "key"]
    x: float = Field(default=0, ge=0, le=1)
    y: float = Field(default=0, ge=0, le=1)
    x2: float = Field(default=0, ge=0, le=1)
    y2: float = Field(default=0, ge=0, le=1)
    text: str = Field(default="", max_length=2000)


# ---------------------------------------------------------------- application


class BodyLimit:
    """Only uploads may be large. Everything else is read into memory, for the sign-in even before the password is known."""

    def __init__(self, app, limit: int = 8 * MB) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["path"] in ("/api/media", "/api/restore"):
            await self.app(scope, receive, send)
            return
        received = 0

        async def counted():
            nonlocal received
            message = await receive()
            received += len(message.get("body") or b"")
            if received > self.limit:
                raise HTTPException(413, "this is too much text")
            return message

        await self.app(scope, counted, send)


def _local_name(host: str) -> bool:
    """An address or a name that only exists in the own network, so no website can own it."""
    name = re.sub(r":\d+$", "", host.lower()).strip("[]").rstrip(".")
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return bool(name) and ("." not in name or name.endswith((".localhost", ".local", ".lan", ".internal", ".home.arpa")))


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config()
    backup.finish_restore(config)  # before anything opens the database
    db = Database(config.db_path)
    bus, vault, sessions = Bus(), Vault(config.data_dir), Sessions(db)
    keys, people, access = ApiKeys(db), People(db), Access(db)
    need = access.need
    browsers, pipeline = Browsers(config), Pipeline(config)
    phone = Phone(config, db)
    drawing = asyncio.Semaphore(2)  # thumbnails at the same time
    publisher = Publisher(config, db, bus, vault, browsers, pipeline, phone)
    handout = publisher.handout = Handout(config.files_url, config.files_host, config.files_port)
    renewal = Renewal(db, bus, vault)
    checks = checkup.Checkup(publisher)
    watchers = live.Watchers(db, bus, vault, publisher)

    fixed_user = 0  # whose password is the one of CASTWERK_PASSWORD
    if config.password:
        # It belongs to the first owner. When that one is none any more, it must not become the password of the next one,
        # who has one of their own: others know this one. Only a new one in the container is a way in for whoever is first then.
        given = db.setting("given_password") or {}
        if not given or not check_password(config.password, given["password"]):
            owner = people.first_owner() or {"id": people.add("Owner", True, {})}
            given = {"user": owner["id"], "password": hash_password(config.password)}
            db.set_setting("given_password", given)
        if db.one("SELECT id FROM users WHERE id=? AND owner=1", given["user"]):
            fixed_user = given["user"]
            if not people.knows(fixed_user, config.password):
                people.set_password(fixed_user, config.password)
                sessions.revoke_all(fixed_user)
                db.run("DELETE FROM api_keys WHERE user_id=?", fixed_user)  # whoever knew the old password may have made one
        else:
            LOG.warning("CASTWERK_PASSWORD was given to somebody who is not an owner any more. Change it to give it to the first owner.")
    if not db.one("SELECT id FROM brands LIMIT 1"):
        db.insert("brands", name="My project", created_at=clock.iso(clock.now()))
    if db.setting("installation") is None:
        db.set_setting("installation", secrets.token_hex(8))

    async def housekeeping() -> None:
        while True:
            await asyncio.sleep(60)
            try:
                if await browsers.sweep():
                    bus.send("accounts")
                await asyncio.to_thread(pipeline.prune, db.setting("cache_gb", SETTINGS["cache_gb"]) * 1024 * MB)
                await asyncio.to_thread(_prune_shots, config, db)
                await renewal.sweep()
            except Exception:
                LOG.exception("housekeeping failed")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Two servers on one data directory (an update while the old container still runs) would post everything twice.
        with (config.run_dir / "lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError(f"another Castwerk is already running with {config.data_dir}") from error
            except OSError:
                LOG.warning("this file system has no locks: make sure that only one Castwerk uses %s", config.data_dir)
            for leftover in (*config.media_dir.glob("part-*"), *config.cache_dir.glob("*.part.*")):
                leftover.unlink(missing_ok=True)
            for old in config.profiles_dir.glob("*/instagrapi.json"):  # from the time before _graph.py, it holds a session
                old.unlink(missing_ok=True)
            db.run("DELETE FROM checks WHERE message LIKE 'The sign-in works. More cannot%'")  # a check of that time proves nothing now
            async with serving():
                yield

    @asynccontextmanager
    async def serving():
        tasks = [asyncio.create_task(job) for job in (publisher.run(), housekeeping(), checks.run(), watchers.run(), handout.run())]
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await publisher.stop()
        await browsers.stop_all()
        db.close()

    async def ask_again(connection: HTTPConnection) -> None:
        """The body of a request may arrive long after its head. Whoever was removed in between must not get anything done."""
        if connection.scope["type"] == "http" and connection.scope["path"].startswith("/api/"):
            current_person.set(identify(connection) or NOBODY)

    app = FastAPI(
        title="Castwerk", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
        dependencies=[Depends(ask_again), Depends(require_access)],
    )
    app.state.db, app.state.publisher, app.state.browsers, app.state.vault, app.state.watchers = db, publisher, browsers, vault, watchers

    # ------------------------------------------------------------ access control

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, error: RequestValidationError):
        # The standard answer repeats the input, which may be a password or a number that JSON cannot hold.
        problems = [f"{'.'.join(str(part) for part in problem['loc'][1:])}: {problem['msg'].removeprefix('Value error, ')}" for problem in error.errors()]
        return JSONResponse({"detail": tr("\n".join(problems[:5]))}, 422)

    @app.exception_handler(OverflowError)
    async def too_big(_request: Request, _error: OverflowError):
        return JSONResponse({"detail": tr("a number is out of range")}, 422)

    @app.exception_handler(HTTPException)
    async def refused(_request: Request, error: HTTPException):
        return JSONResponse({"detail": tr(error.detail) if isinstance(error.detail, str) else error.detail}, error.status_code, headers=error.headers)

    app.add_middleware(BodyLimit)

    def identify(request: HTTPConnection) -> Person | None:
        """Who is asking: a script with a key, or somebody who has signed in. None for a key that is not valid."""
        key = bearer(request.headers.get("authorization"))
        return keys.person(key) if key is not None else people.person(sessions.user(request.cookies.get(COOKIE))) or NOBODY

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.scope["path"]  # the one the router uses, unlike a URL that is put together from headers
        wanted = request.headers.get(HEADER, "")
        current_language.set(wanted if wanted in CODES else "en")
        if path.startswith("/api/"):
            if (person := identify(request)) is None:
                return JSONResponse({"detail": tr("this API key is not valid")}, 401)
            if person.key_id is not None:  # a script: browsers never add this header by themselves
                if path not in OPEN_PATHS and not key_allowed(request.method, path, person.scope):
                    return JSONResponse({"detail": tr("an API key cannot do this, use the web interface")}, 403)
            elif request.method not in ("GET", "HEAD") and request.headers.get("x-castwerk") != "1":
                # A foreign website cannot send this header, so it cannot act in the user's name.
                return JSONResponse({"detail": "missing X-Castwerk header"}, 403)
            elif path not in OPEN_PATHS and person is NOBODY:
                return JSONResponse({"detail": tr("please sign in")}, 401)
            current_person.set(person)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline';"
            " connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        return response

    def client(request: Request) -> str:
        """Who is asking, for the limit on wrong passwords. Behind a reverse proxy every request comes from the proxy, and
        a stranger with wrong passwords would lock out everybody. The last address in the header is the one the proxy added."""
        address = request.client.host if request.client else "?"
        if config.secure_cookie and (forwarded := ",".join(request.headers.getlist("x-forwarded-for")).split(",")[-1].strip()):
            address = forwarded[:60]
        with suppress(ValueError):
            if (number := ipaddress.ip_address(address.split("%")[0])).version == 6 and not number.ipv4_mapped:
                return str(ipaddress.ip_network((number, 64), strict=False))  # every connection has billions of these addresses
        return address

    def set_cookie(response: Response, user_id: int) -> None:
        db.update("users", user_id, seen_at=clock.iso(clock.now()))
        response.set_cookie(COOKIE, sessions.create(user_id), max_age=30 * 86400, httponly=True, samesite="strict", secure=config.secure_cookie, path="/")

    def first_zone(name: str) -> None:
        """Until somebody chooses a time zone, the one of the first visitor is the best guess."""
        if db.setting("timezone") is None and name:
            try:
                clock.zone(name)
                db.set_setting("timezone", name)
            except ValueError:
                pass

    @app.get("/api/health")
    def health():
        db.one("SELECT 1 AS ok")
        if time.monotonic() - publisher.beat > 120:  # Docker shows the container as unhealthy, instead of posts that silently stay behind
            raise HTTPException(503, "the scheduler has stopped, restart Castwerk")
        return {"ok": True}

    @app.get("/api/state")
    def state():
        person = current_person.get()
        signed_in = person is not NOBODY and person.key_id is None
        # Whoever is alone here signs in with a password only, and does not have to know that there are names.
        names = people.count() > 1
        only = person is NOBODY and not names and people.first_owner()  # the sign-in page already speaks their language
        answer: dict[str, Any] = {"setup": not people.exist(), "signed_in": signed_in, "language": only["language"] if only else person.language, "names": names}
        if signed_in:
            answer |= {
                "version": __version__, "browser": browsers.available(), "sandbox": browsers.sandboxed, "locked": browsers.locked,
                "ffmpeg": bool(shutil.which("ffmpeg")), "adb": bool(shutil.which(config.adb)),
                "pause": db.setting("pause", False), "timezone": db.setting("timezone", SETTINGS["timezone"]),
                "installation": db.setting("installation"),  # changes with every restore: the same numbers mean other posts and files then
                "me": {"id": person.id, "name": person.name, "owner": person.owner, "projects": {str(brand): role for brand, role in person.roles.items()}},
            }
        return answer

    @app.post("/api/setup")
    def setup(body: SignIn, request: Request, response: Response):
        if not _local_name(request.headers.get("host", "")):
            # A website can let its own name point to this computer. Before there is a password, nothing else would stop it.
            raise HTTPException(403, "to choose the first password, open Castwerk with localhost or its IP address, or set CASTWERK_PASSWORD")
        if len(body.password) < MIN_PASSWORD:
            raise HTTPException(422, "use at least 10 characters")
        with db.transaction():
            if people.exist():
                raise HTTPException(409, "a password is already set")
            user_id = people.add(body.name.strip() or tr("Owner"), True, {})
            people.set_password(user_id, body.password)
        first_zone(body.timezone)
        db.set_setting("seen_language", current_language.get())
        db.run("UPDATE brands SET name=? WHERE name IN ('My project', 'My brand')", tr("My project"))
        set_cookie(response, user_id)
        return {"ok": True}

    @app.post("/api/login")
    def login(body: SignIn, request: Request, response: Response):
        who = client(request)
        if not sessions.attempt(who):
            raise HTTPException(429, "too many attempts, wait five minutes")
        user = people.sign_in(body.name, body.password)
        with db.transaction():
            if user is None or not people.unchanged(user):
                raise HTTPException(401, "wrong name or password" if people.count() > 1 else "wrong password")
            set_cookie(response, user["id"])
        sessions.succeeded(who)
        if user["id"] == people.first_owner()["id"]:
            first_zone(body.timezone)
            if db.setting("seen_language") is None:  # nobody has seen the page for the first password, because CASTWERK_PASSWORD is set
                db.run("UPDATE brands SET name=? WHERE name='My project'", tr("My project"))
            db.set_setting("seen_language", current_language.get())  # for messages, as long as nobody has chosen one
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        sessions.revoke(request.cookies.get(COOKIE, ""))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/password")
    def change_password(body: NewPassword, request: Request, response: Response):
        who, person = client(request), current_person.get()
        if person.id == fixed_user and person.owner:
            raise HTTPException(409, "the password is set by CASTWERK_PASSWORD, change it there")
        if not sessions.attempt(who):
            raise HTTPException(429, "too many attempts, wait five minutes")
        if not people.knows(person.id, body.current):
            raise HTTPException(403, "the current password is wrong")
        sessions.succeeded(who)
        people.set_password(person.id, body.password)
        sessions.revoke_all(person.id)
        set_cookie(response, person.id)
        return {"ok": True}

    # ------------------------------------------------------------ people

    @app.put("/api/me")
    def edit_me(body: MeBody):
        person = current_person.get()
        if body.name is not None:
            people.rename(person.id, body.name)
        if body.language is not None:
            db.update("users", person.id, language=body.language)
        bus.send("people")
        return {"ok": True}

    @app.get("/api/people")
    def list_people():
        return people.all()

    @app.post("/api/people")
    def add_person(body: PersonBody):
        """The answer holds the key of the invitation, once. The web interface makes a link of it."""
        user_id = people.add(body.name, body.owner, body.projects)
        token = people.invite(user_id)
        bus.send("people")
        return {"id": user_id, "token": token}

    @app.put("/api/people/{user_id}")
    def edit_person(user_id: int, body: PersonBody):
        need("users", user_id)
        people.change(user_id, body.name, body.owner, body.projects)
        bus.send("people")
        bus.send("keys")
        return {"ok": True}

    @app.post("/api/people/{user_id}/invite")
    def invite_person(user_id: int):
        """A new link, for somebody who lost the first one or their password. Until it is used, the old password still works."""
        if need("users", user_id)["owner"] and user_id == fixed_user:
            raise HTTPException(409, "the password is set by CASTWERK_PASSWORD, change it there")
        token = people.invite(user_id)
        bus.send("people")
        return {"id": user_id, "token": token}

    @app.delete("/api/people/{user_id}")
    def remove_person(user_id: int):
        need("users", user_id)
        if user_id == current_person.get().id:
            raise HTTPException(409, "you cannot remove yourself")
        people.remove(user_id)
        bus.send("people")
        bus.send("keys")
        return {"ok": True}

    @app.post("/api/join")
    def join(body: JoinBody, request: Request, response: Response):
        """Somebody follows the link they were given, and chooses their password."""
        who = client(request)
        if not sessions.attempt(who):
            raise HTTPException(429, "too many attempts, wait five minutes")
        row = people.invited(body.token)
        if row is None:
            raise HTTPException(404, "this link does not work any more, ask for a new one")
        sessions.succeeded(who)
        if not body.password:
            return {"name": row["name"], "ok": False}
        if len(body.password) < MIN_PASSWORD:
            raise HTTPException(422, "use at least 10 characters")
        if row["id"] == fixed_user and row["owner"]:
            raise HTTPException(409, "the password is set by CASTWERK_PASSWORD, change it there")
        with db.transaction():
            if people.invited(body.token) is None:  # somebody else was a moment faster with the same link
                raise HTTPException(404, "this link does not work any more, ask for a new one")
            people.set_password(row["id"], body.password)
            sessions.revoke_all(row["id"])  # whoever knew the old one
        set_cookie(response, row["id"])
        bus.send("people")
        return {"name": row["name"], "ok": True}

    # ------------------------------------------------------------ keys for scripts

    @app.get("/api/keys")
    def list_keys():
        where, brands = access.within("k.brand_id", MANAGER)
        return keys.all(where, brands)

    @app.post("/api/keys")
    def add_key(body: KeyBody):
        brand_id = access.default_brand(body.brand_id, MANAGER)
        key_id, token = keys.create(body.name.strip(), brand_id, current_person.get().id)
        bus.send("keys")
        return {"id": key_id, "key": token}

    @app.delete("/api/keys/{key_id}")
    def delete_key(key_id: int):
        where, brands = access.within("brand_id", MANAGER)
        if not db.run(f"DELETE FROM api_keys WHERE id=? AND {where}", key_id, *brands):
            raise HTTPException(404, "not found")
        bus.send("keys")
        return {"ok": True}

    # ------------------------------------------------------------ catalogue and settings

    @app.get("/api/platforms")
    def platforms():
        return [_translated(driver.platform.public()) for driver in DRIVERS.values()]

    @app.get("/api/settings")
    def get_settings():
        """The ones of the whole installation. Only the owner can change them, those of a project are at the project."""
        return {key: db.setting(key, default) for key, default in SETTINGS.items()}

    @app.put("/api/settings")
    def put_settings(body: SettingsBody):
        values = body.model_dump(exclude_none=True)
        if "timezone" in values:
            _zone(values["timezone"])
        for key, value in values.items():
            db.set_setting(key, value)
        if body.pause is False:
            db.run("DELETE FROM settings WHERE key='restored'")  # whoever ends the pause has dealt with the note about it, see backup.py
        checks.plan()
        bus.send("settings")
        publisher.wake()
        return get_settings()

    # ------------------------------------------------------------ projects (brands), slots, snippets

    @app.get("/api/brands")
    def list_brands():
        where, mine = access.within("id")
        brands = db.all(f"SELECT * FROM brands WHERE {where} ORDER BY id", *mine)
        for brand in brands:
            brand["slots"] = db.all("SELECT weekday, time FROM slots WHERE brand_id=? ORDER BY weekday, time", brand["id"])
            brand["snippets"] = db.all("SELECT id, name, text FROM snippets WHERE brand_id=? ORDER BY name", brand["id"])
        return brands

    @app.post("/api/brands")
    def add_brand(body: BrandBody):
        brand_id = db.insert("brands", name=body.name, color=body.color, phone=int(bool(body.phone)), created_at=clock.iso(clock.now()))
        bus.send("brands")
        return need("brands", brand_id)

    @app.put("/api/brands/{brand_id}")
    def edit_brand(brand_id: int, body: BrandBody):
        need("brands", brand_id, MANAGER)
        db.update("brands", brand_id, name=body.name, color=body.color)
        if body.phone is not None and current_person.get().owner:
            db.update("brands", brand_id, phone=int(body.phone))
        bus.send("brands")
        return need("brands", brand_id)

    @app.get("/api/brands/{brand_id}/settings")
    def get_brand_settings(brand_id: int):
        need("brands", brand_id, MANAGER)
        address, by = publisher.address(brand_id), publisher.addressee(brand_id) or people.first_owner() or {"owner": 1, "name": ""}
        # Messages of other projects may go to the same address of the owner, and whoever knows it can often read them all.
        hidden = bool(address and by["owner"] and not current_person.get().owner)
        return {"notify_url": "" if hidden else address, "notify_on": publisher.brand_setting(brand_id, "notify_on"), "notify_by": by["name"] if hidden else ""}

    @app.put("/api/brands/{brand_id}/settings")
    async def put_brand_settings(brand_id: int, body: BrandSettingsBody):
        need("brands", brand_id, MANAGER)
        values, person = body.model_dump(exclude_none=True), current_person.get()
        if values.get("notify_url") == get_brand_settings(brand_id)["notify_url"]:
            del values["notify_url"]  # as it was shown
        if "notify_url" in values:
            if values["notify_url"] and not person.owner and not await asyncio.to_thread(public_address, values["notify_url"]):
                raise HTTPException(422, "only the owner can enter an address in the network at home")
            values |= {"notify_by": person.id, "notify_language": current_language.get()}  # whoever has entered the address reads the messages
        for key, value in values.items():
            db.of(brand_id).set_setting(key, value)
        bus.send("brands")
        return get_brand_settings(brand_id)

    @app.post("/api/brands/{brand_id}/settings/test")
    async def test_notification(brand_id: int):
        need("brands", brand_id, MANAGER)
        if not publisher.address(brand_id):
            raise HTTPException(409, "enter an address first")
        if problem := await publisher.send(brand_id, "Castwerk can reach you. 🎉"):
            raise HTTPException(502, problem)
        return {"ok": True}

    @app.delete("/api/brands/{brand_id}")
    async def delete_brand(brand_id: int):
        need("brands", brand_id)
        if db.one("SELECT COUNT(*) AS n FROM brands")["n"] == 1:
            raise HTTPException(409, "at least one project has to stay")
        if db.one("SELECT id FROM accounts WHERE brand_id=? LIMIT 1", brand_id):
            raise HTTPException(409, "remove or move the accounts of this project first")
        with db.transaction():  # an account that moved to another brand can still have posts here
            if db.one("SELECT t.id FROM targets t JOIN posts p ON p.id=t.post_id WHERE p.brand_id=? AND t.status IN ('queued','running','waiting')", brand_id):
                raise HTTPException(409, "this project still has planned posts")
            watchers.of(brand_id).disconnect()  # it may be the last one that uses the connection from before there were projects
            db.run("DELETE FROM brands WHERE id=?", brand_id)
        bus.send("brands")
        return {"ok": True}

    @app.put("/api/brands/{brand_id}/slots")
    def put_slots(brand_id: int, body: SlotsBody):
        need("brands", brand_id, MANAGER)
        wanted = set()
        for slot in body.slots:
            if slot.get("weekday") not in range(7) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(slot.get("time", ""))):
                raise HTTPException(422, "a slot needs a weekday (0-6) and a time (HH:MM)")
            wanted.add((slot["weekday"], slot["time"]))
        with db.transaction():
            db.run("DELETE FROM slots WHERE brand_id=?", brand_id)
            for weekday, at in sorted(wanted):
                db.insert("slots", brand_id=brand_id, weekday=weekday, time=at)
        bus.send("brands")
        return {"ok": True}

    @app.post("/api/snippets")
    def add_snippet(body: SnippetBody):
        need("brands", body.brand_id)
        snippet_id = db.insert("snippets", **body.model_dump())
        bus.send("brands")
        return need("snippets", snippet_id)

    @app.delete("/api/snippets/{snippet_id}")
    def delete_snippet(snippet_id: int):
        need("snippets", snippet_id)
        db.run("DELETE FROM snippets WHERE id=?", snippet_id)
        bus.send("brands")
        return {"ok": True}

    # ------------------------------------------------------------ accounts

    def show_account(account: dict) -> dict:
        shown = {key: value for key, value in account.items() if key != "secrets"}
        shown["has_secrets"] = bool(account["secrets"])
        session = browsers.sessions.get(account["id"])
        shown["checking"] = checks.uses(account["id"])
        shown["window"] = bool(session and session.alive) and not shown["checking"]
        shown["busy"] = account["id"] in publisher._busy_accounts
        shown["status_note"] = tr(account["status_note"])
        if not current_person.get().owner:
            shown["options"] = {key: value for key, value in shown["options"].items() if key != "phone"}  # an address in the network of the owner
        return shown

    def without_phone(options: dict, before: dict | None = None) -> dict:
        """Phones belong to the owner. Whoever could enter an address could look at any phone that ever was connected here."""
        if current_person.get().owner:
            return options
        kept = {"phone": before["phone"]} if before and before.get("phone") else {}
        return {**{key: value for key, value in options.items() if key != "phone"}, **kept}

    def driver_of(account: dict):
        driver = DRIVERS.get(account["platform"])
        if driver is None:
            raise HTTPException(409, "this platform is not supported any more")
        return driver

    async def key_of(driver, account: dict) -> tuple[str, str]:
        """Whom the key for some of the post types belongs to, and what is wrong with it."""
        try:
            handle = await driver.check_key(vault.open(account["secrets"]), account["options"])
        except (DriverError, ValueError) as error:
            return account["handle"], str(error)[:1000]
        return handle, "" if handout.address else "the access token works, but stories also need CASTWERK_FILES_URL, see docs/INSTAGRAM.md"

    async def verify(account: dict) -> dict:
        """Test the stored credentials or the browser sign-in and remember the outcome."""
        driver = driver_of(account)
        status, note, handle = account["status"], "", account["handle"]
        try:
            if driver.verify:
                handle = await driver.verify(vault.open(account["secrets"]), account["options"])
                status = "connected"
            elif driver.platform.method == "phone":
                await phone.of(account["id"]).connect()
                status = "connected"
            else:
                status = "connected" if browsers.signed_in(account["id"], driver.platform.login_cookies) else "needs_login"
                if driver.check_key and account["secrets"]:  # only some post types need it, so it says nothing about the sign-in
                    handle, note = await key_of(driver, account)
        except (DriverError, PhoneError, ValueError) as error:
            # A platform that does not answer says nothing about the sign-in.
            status, note = "connected" if status == "connected" and getattr(error, "retry", False) else "needs_login", str(error)[:1000]
        except Exception as error:
            LOG.exception("the account %s could not be checked", account["id"])
            note = f"could not be checked ({type(error).__name__})"
        db.update("accounts", account["id"], status=status, status_note=note, handle=(handle or "")[:200], checked_at=clock.iso(clock.now()))
        bus.send("accounts")
        return show_account(need("accounts", account["id"]))

    @app.get("/api/accounts")
    def list_accounts():
        where, brands = access.within("brand_id")
        return [show_account(account) for account in db.all(f"SELECT * FROM accounts WHERE {where} ORDER BY brand_id, platform, label", *brands)]

    @app.post("/api/accounts")
    async def add_account(body: AccountBody):
        need("brands", body.brand_id, MANAGER)
        if body.platform not in DRIVERS:
            raise HTTPException(422, "unknown platform")
        platform = DRIVERS[body.platform].platform
        missing = [o.label for o in platform.credentials if o.required and not body.secrets.get(o.key, "").strip()]
        if missing:
            raise HTTPException(422, f"missing: {', '.join(missing)}")
        await own_server(body.secrets)
        account_id = db.insert(
            "accounts", brand_id=body.brand_id, platform=body.platform, label=body.label, options=without_phone(body.options),
            secrets=sealed(body.platform, body.secrets), created_at=clock.iso(clock.now()),
        )
        # A profile folder left over from an earlier account with this number must never be reused.
        await asyncio.to_thread(shutil.rmtree, browsers.profile(account_id), True)
        account = need("accounts", account_id)
        if DRIVERS[body.platform].verify or DRIVERS[body.platform].check_key and account["secrets"]:
            return await verify(account)
        bus.send("accounts")
        return show_account(account)

    def sealed(platform: str, entered: dict, before: dict | None = None) -> str:
        known = {key: value.strip() for key, value in entered.items() if value.strip()}
        return vault.seal({**(before or {}), **stamped(DRIVERS[platform], known)})

    async def own_server(secrets: dict) -> None:
        """Some platforms run on a server of somebody's choice, and Castwerk shows what it answers."""
        if secrets.get("server", "").strip() and not current_person.get().owner and not await asyncio.to_thread(public_address, secrets["server"]):
            raise HTTPException(422, "only the owner can enter an address in the network at home")

    @app.patch("/api/accounts/{account_id}")
    async def edit_account(account_id: int, body: AccountPatch):
        account = need("accounts", account_id, MANAGER)
        values = body.model_dump(exclude_none=True, exclude={"secrets"})
        if "brand_id" in values:
            need("brands", values["brand_id"], MANAGER)
        if "options" in values:
            values["options"] = without_phone(values["options"], account["options"])
        changed = {k: v.strip() for k, v in (body.secrets or {}).items() if v.strip()}
        await own_server(changed)
        if changed:
            try:
                current = vault.open(account["secrets"])
            except ValueError:
                current = {}
            values["secrets"] = sealed(account["platform"], changed, current)
        db.update("accounts", account_id, **values)
        bus.send("accounts")
        account = need("accounts", account_id)
        return await verify(account) if changed and (driver_of(account).verify or driver_of(account).check_key) else show_account(account)

    @app.delete("/api/accounts/{account_id}")
    async def delete_account(account_id: int):
        need("accounts", account_id, MANAGER)
        if account_id in publisher._busy_accounts:
            raise HTTPException(409, "this account is in use right now")
        db.run("DELETE FROM accounts WHERE id=?", account_id)
        await browsers.forget(account_id)
        bus.send("accounts")
        bus.send("posts")
        return {"ok": True}

    @app.post("/api/accounts/{account_id}/check")
    async def check_account(account_id: int, signed_in: bool = False):
        account = need("accounts", account_id, MANAGER)
        if signed_in and driver_of(account).platform.method == "browser":
            # The check knows a session by the name of its cookie. When a site renames it, the user knows better.
            db.update("accounts", account_id, status="connected", status_note="", checked_at=clock.iso(clock.now()))
            bus.send("accounts")
            return show_account(need("accounts", account_id))
        shown = await verify(account)
        return shown

    def may_look(account: dict | None, person: Person | None = None) -> bool:
        """Whether somebody may sit in front of the browser of an account. It runs inside of Castwerk's own container, so for
        everybody but the owner this takes the rules that keep it away from the files of Castwerk, see deploy/chromium-policy.json."""
        person = person or current_person.get()
        return account is not None and person.may(account["brand_id"], MANAGER) and (person.owner or browsers.locked)

    @app.post("/api/accounts/{account_id}/window")
    async def open_window(account_id: int):
        account = need("accounts", account_id, MANAGER)
        if not may_look(account):
            raise HTTPException(403, NOT_LOCKED)
        platform = driver_of(account).platform
        if not platform.login_url:
            raise HTTPException(409, "this platform needs no browser")
        try:
            async with publisher.for_the_user(account_id):
                await browsers.open_for_human(account_id, platform.login_url)
        except BrowserBusy as error:
            raise HTTPException(409, str(error)) from error
        except BrowserError as error:
            raise HTTPException(503, str(error)) from error
        bus.send("accounts")
        return show_account(account)

    @app.delete("/api/accounts/{account_id}/window")
    async def close_window(account_id: int):
        account = need("accounts", account_id, MANAGER)
        if browsers.lock(account_id).locked():
            raise HTTPException(409, "this account is in use right now")
        await browsers.stop(account_id)  # closing also makes Chromium write its cookies to disk
        return await verify(account)

    @app.websocket("/api/accounts/{account_id}/screen")
    async def screen(socket: WebSocket, account_id: int):
        origin, token = urlsplit(socket.headers.get("origin", "")).netloc, socket.cookies.get(COOKIE)

        def allowed() -> bool:
            """Asked again every few seconds: somebody may be removed from the project while they look."""
            person = people.person(sessions.user(token))
            return person is not None and may_look(db.one("SELECT * FROM accounts WHERE id=?", account_id), person)

        if origin != socket.headers.get("host") or not allowed():
            await socket.close(4401, "please sign in")
            return
        if checks.uses(account_id):
            await socket.close(4409, "this account is being checked")  # a press on Post would publish the sample
            return
        await desktop.bridge(socket, browsers, account_id, allowed)

    # ------------------------------------------------------------ phone

    # ``account`` picks the phone of this account, 0 is the one from the settings. All of this is for the owner alone.
    @app.get("/api/phone")
    async def phone_state(account: int = 0):
        return await phone.of(account).state()

    @app.put("/api/phone")
    async def phone_connect(body: PhoneBody, account: int = 0):
        if account:
            need("accounts", account)
        try:
            return await phone.of(account).setup(body.address, body.pair_address, body.code)
        except PhoneError as error:
            raise HTTPException(502, str(error)) from error

    def nobody_checks(account: int) -> None:
        if checks.uses_phone(phone.of(account).address):  # a tap on the last button would publish the sample
            raise HTTPException(409, "the check-up uses this phone right now")

    @app.get("/api/phone/screen")
    async def phone_screen(account: int = 0):
        nobody_checks(account)
        try:
            return Response(await phone.of(account).picture(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        except PhoneError as error:
            raise HTTPException(502, str(error)) from error

    @app.post("/api/phone/touch")
    async def phone_touch(body: TouchBody, account: int = 0):
        nobody_checks(account)
        try:
            await phone.of(account).touch(body.kind, body.x, body.y, body.x2, body.y2, body.text)
        except PhoneError as error:
            raise HTTPException(502, str(error)) from error
        return {"ok": True}

    # ------------------------------------------------------------ media

    def show_media(item: dict) -> dict:
        return {key: value for key, value in item.items() if key not in ("file", "sha256")}

    @app.get("/api/media")
    def list_media(limit: int = 200, before: int = 0, ids: str = "", brand: int = 0):
        if ids:  # the files of one post, however old they are
            wanted = [int(number) for number in ids.split(",")[:100] if number.isdecimal() and len(number) < 16]
            found = db.all(f"SELECT * FROM media WHERE id IN ({','.join('?' * len(wanted))})", *wanted)
            return [show_media(item) for item in found if access.sees_media(item)]
        where, brands = access.within("brand_id")
        rows = db.all(
            f"SELECT * FROM media WHERE {where} AND (?=0 OR brand_id=?) AND (?=0 OR id < ?) ORDER BY id DESC LIMIT ?",
            *brands, brand, brand, before, before, min(max(limit, 1), 500),
        )
        return [show_media(item) for item in rows]

    @app.post("/api/media")
    async def add_media(request: Request, name: str, brand: int | None = None):
        """The request body is the file itself, so it goes to disk once and never through memory as a whole."""
        def home() -> int | None:
            """An old key works for all projects. It does not say for which one this is, and members of the wrong one would see it."""
            unknown = brand is None and current_person.get().owner and current_person.get().key_id and db.one("SELECT COUNT(*) AS n FROM brands")["n"] > 1
            return None if unknown else access.default_brand(brand)

        home()
        name = Path(name.replace("\\", "/")).name or "file"
        suffix = Path(name).suffix.lower()
        name = f"{Path(name).stem[:190]}{suffix}" if len(name) > 200 else name
        if suffix not in MIMES and suffix not in PHOTO_TYPES:
            raise HTTPException(415, "use JPG, PNG, WebP, HEIC, AVIF, GIF, MP4, MOV, WebM, MKV or PDF files")
        token = secrets.token_hex(16)
        target = config.media_dir / f"part-{token}{suffix}"  # a leftover of a crash is deleted at the next start
        digest, size = hashlib.sha256(), 0
        try:
            with target.open("wb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > config.max_upload_mb * MB:
                        raise HTTPException(413, f"files may have up to {config.max_upload_mb} MB")
                    digest.update(chunk)
                    await asyncio.to_thread(out.write, chunk)
            if not size:
                raise MediaError("the file is empty")
            if suffix in PHOTO_TYPES:
                photo, target = target, target.with_suffix(".jpg")
                try:
                    await asyncio.to_thread(photo_to_jpeg, photo, target)
                finally:
                    photo.unlink(missing_ok=True)
            if suffix in PHOTO_TYPES or suffix != ".gif" and suffix in IMAGE_TYPES and await asyncio.to_thread(upright, target):
                size, digest = target.stat().st_size, hashlib.sha256(await asyncio.to_thread(target.read_bytes))
            info = await probe(target)
            current_person.set(identify(request) or NOBODY)  # an upload can take hours, and somebody may be out of the project by now
            brand_id = home()
            target = target.rename(config.media_dir / f"{token}{info['suffix']}")
            media_id = db.insert(
                "media", name=name, file=target.name, kind=info["kind"], mime=MIMES[target.suffix], pages=info.get("pages", 0),
                width=info["width"], height=info["height"], duration=info["duration"], size=size, sha256=digest.hexdigest(),
                has_audio=int(info["has_audio"]), brand_id=brand_id, created_at=clock.iso(clock.now()),
            )
        except MediaError as error:
            target.unlink(missing_ok=True)
            raise HTTPException(422, f"{name}: {error}") from error
        except OSError as error:
            target.unlink(missing_ok=True)
            raise HTTPException(507, f"{name} could not be saved: {error.strerror}") from error
        except ClientDisconnect:
            target.unlink(missing_ok=True)
            return Response(status_code=400)  # the upload was stopped, nobody reads this
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        bus.send("media")
        return show_media(need("media", media_id))

    @app.get("/api/media/{media_id}/file")
    def media_file(media_id: int):
        item = need("media", media_id)
        return FileResponse(config.media_dir / item["file"], media_type=item["mime"], headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/media/{media_id}/thumb")
    async def media_thumb(media_id: int):
        item = need("media", media_id)
        path = config.cache_dir / f"thumb-{Path(item['file']).stem}.jpg"
        if not path.exists():
            try:
                async with drawing:
                    await thumbnail(config.media_dir / item["file"], path, item["kind"], item["duration"])
            except MediaError as error:
                raise HTTPException(422, str(error)) from error
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.put("/api/media/{media_id}/design")
    def put_design(media_id: int, design: dict[str, Any]):
        """What the picture editor made this picture from. Castwerk only keeps it, the editor in the browser reads it."""
        item = own_file(media_id)
        version = design.get("version")
        if type(version) is not int or version < 1:
            raise HTTPException(422, "this is not a design of the picture editor")
        try:
            text = json.dumps(design, ensure_ascii=False, allow_nan=False)
            size = len(text.encode())
        except (ValueError, RecursionError) as error:  # NaN or half an emoji would break every later answer
            raise HTTPException(422, "this design holds characters that cannot be saved") from error
        if size > 20_000:
            raise HTTPException(413, "this design is too large, use shorter texts")
        if item["kind"] != "image":
            raise HTTPException(409, "only a picture can have a design")
        behind = design.get("picture") or 0
        if type(behind) is not int:
            raise HTTPException(422, "this is not a design of the picture editor")
        if behind and need("media", behind)["kind"] != "image":  # whoever sees this picture will also see the one in its background
            raise HTTPException(409, "only a picture can be in the background")
        db.update("media", media_id, design=text)
        bus.send("media")
        return show_media(need("media", media_id))

    def own_file(media_id: int) -> dict:
        """To change or delete a file takes a member of its own project. Others may only see it, because a post of theirs uses it."""
        item = need("media", media_id)
        if not current_person.get().may(item["brand_id"]):
            raise HTTPException(403, "this file belongs to another project")
        return item

    @app.delete("/api/media/{media_id}")
    def delete_media(media_id: int):
        item = own_file(media_id)
        for post in db.all(
            "SELECT DISTINCT p.id, p.media FROM posts p JOIN targets t ON t.post_id=p.id WHERE t.status IN ('queued','running','waiting')"
            " OR p.status='scheduled' AND p.repeat<>'' AND p.repeated=0"  # this one was skipped, but the series goes on
            " OR p.status='live'"
        ):
            overrides = db.all("SELECT options FROM targets WHERE post_id=?", post["id"])
            if media_id in post["media"] or any(media_id in files_in(row["options"]) for row in overrides):
                raise HTTPException(409, "a planned post still uses this file")
        db.run("DELETE FROM media WHERE id=?", media_id)
        (config.media_dir / item["file"]).unlink(missing_ok=True)
        (config.cache_dir / f"thumb-{Path(item['file']).stem}.jpg").unlink(missing_ok=True)
        bus.send("media")
        return {"ok": True}

    # ------------------------------------------------------------ posts

    def show_posts(where: str, *args: Any) -> list[dict]:
        posts = db.all(f"SELECT * FROM posts WHERE {where}", *args)
        if not posts:
            return []
        marks = ",".join("?" * len(posts))
        grouped: dict[int, list[dict]] = {post["id"]: [] for post in posts}
        mine = {row["id"] for row in db.all("SELECT id, brand_id FROM accounts") if current_person.get().may(row["brand_id"])}
        for target in db.all(f"SELECT * FROM targets WHERE post_id IN ({marks}) ORDER BY id", *grouped):
            if target["account_id"] not in mine:  # it has moved to another project, and what happens there is not for everybody
                target |= {"error": "", "hint": "", "url": "", "shot": ""}
            grouped[target["post_id"]].append({**target, "error": tr(target["error"]), "hint": tr(target["hint"])})
        names = {user["id"]: user["name"] for user in db.all("SELECT id, name FROM users")}
        for post in posts:
            post["made_by"] = names.get(post.pop("created_by"), "")
            del post["released_by"]
            post["targets"] = grouped[post["id"]]
            post["state"] = _post_state(post["status"], [target["status"] for target in post["targets"]])
        return posts

    def show_post(post_id: int) -> dict:
        need("posts", post_id)
        return show_posts("id=?", post_id)[0]

    @app.get("/api/posts")
    def list_posts(start: str = "", end: str = "", status: str = "", limit: int = 0):
        mine, brands = access.within("brand_id")
        where, args = [mine], [*brands]
        tz = db.setting("timezone", SETTINGS["timezone"])
        for bound, sign in ((start, ">="), (end, "<")):
            if bound:
                where.append(f"scheduled_at {sign} ?")
                args.append(clock.iso(_time(bound, tz)))
        status = "scheduled" if status == "queued" else status  # the word for a single account
        if status and status not in STATES:
            raise HTTPException(422, f"unknown status, use one of: {', '.join(STATES)}")
        everything_open = not limit and not status
        limit = min(max(limit or 500, 1), 2000)
        order = "ORDER BY COALESCE(scheduled_at, updated_at) DESC, id DESC LIMIT ?"
        # The state of a post follows from those of its accounts, so it is only known after reading them.
        if not everything_open:
            return [post for post in show_posts(f"{' AND '.join(where)} {order}", *args, 20_000 if status else limit) if not status or post["state"] == status][:limit]
        # What is not over yet always comes along: posts planned far ahead must not hide what needs somebody today.
        is_open = "(status='draft' OR id IN (SELECT post_id FROM targets WHERE status NOT IN ('done','cancelled')))"
        found = ' AND '.join(where)
        return show_posts(f"{found} AND ({is_open} OR id IN (SELECT id FROM posts WHERE {found} AND NOT {is_open} {order})) {order}", *args, *args, limit, 20_000)

    def own_parts(body: PostBody | CheckBody) -> None:
        """Every account and every file of a post has to be one that this person can see."""
        files = [*body.media, *(number for target in body.targets for number in files_in(target.options))]
        for number in dict.fromkeys(files):
            item = db.one("SELECT * FROM media WHERE id=?", number)  # one that was deleted is a problem of the post, see compose.py
            if item is None and number > (db.one("SELECT seq FROM sqlite_sequence WHERE name='media'") or {"seq": 0})["seq"]:
                raise HTTPException(404, "a file was deleted from the media library")  # it was never there, and the next upload would get this number
            if item and not access.sees_media(item):
                raise HTTPException(404, "a file of this post belongs to another project, take it out")
        for target in body.targets:
            account = need("accounts", target.account_id)
            if target.options.get("mode") == "auto" and not current_person.get().may(account["brand_id"], MANAGER):
                driver = DRIVERS.get(account["platform"])
                kind = driver.platform.type(target.post_type) if driver else None
                usual = account["options"].get("mode") or (kind.default_mode if kind else "") or (driver.platform.default_mode if driver else "")
                if usual == "assist":  # it may cost the account, so it is not for everybody to decide
                    raise HTTPException(403, "only a manager of this project can let this account post by itself")
                del target.options["mode"]  # it changes nothing now, but it would when a manager chooses otherwise for the account

    @app.get("/api/posts/{post_id}")
    def get_post(post_id: int):
        return show_post(post_id)

    def checked(body: PostBody | CheckBody, target: TargetBody, account: dict) -> dict:
        post, options = body.model_dump(), target.options
        if body.action == "live":  # checked with an example, a real title that is longer is cut
            post, options = live.filled(post, options, live.SAMPLE)
        found = check_target(db, post, account, target.post_type, options)
        if body.action in ("schedule", "queue", "now"):
            driver = DRIVERS.get(account["platform"])
            kind = driver.platform.type(target.post_type) if driver else None
            found["notes"] += live.left_open(post, options, bool(kind) and (kind.needs_title or any(option.key == "title" for option in kind.options)))
        return found

    @app.post("/api/check")
    def check_post(body: CheckBody):
        """Live check for the editor."""
        own_parts(body)
        results = []
        for target in body.targets:
            account = need("accounts", target.account_id)
            found = checked(body, target, account)
            results.append({"account_id": target.account_id, "post_type": target.post_type, **{key: list(map(tr, texts)) for key, texts in found.items()}})
        return results

    def plan(body: PostBody, post_id: int | None, request_key: str | None = None) -> dict:
        if body.brand_id is None and post_id is not None:
            body.brand_id = need("posts", post_id)["brand_id"]
        if body.brand_id is None and body.targets:
            body.brand_id = need("accounts", body.targets[0].account_id)["brand_id"]
        body.brand_id = access.default_brand(body.brand_id)
        own_parts(body)
        tz = body.timezone or db.setting("timezone", SETTINGS["timezone"])
        _zone(tz)
        now = clock.now()
        due = None
        if body.action == "schedule":
            if not body.scheduled_at:
                raise HTTPException(422, "choose a date and time")
            due = _time(body.scheduled_at, tz)
            if due < now - timedelta(minutes=2):
                raise HTTPException(422, "this time is in the past")
        elif body.action == "now":
            due = now
        elif body.action == "draft" and body.scheduled_at:
            due = _time(body.scheduled_at, tz)
        elif body.action == "queue":
            slots = db.all("SELECT weekday, time FROM slots WHERE brand_id=?", body.brand_id)
            planned = db.all("SELECT scheduled_at FROM posts WHERE brand_id=? AND status='scheduled' AND id<>?", body.brand_id, post_id or 0)
            due = clock.next_slot(slots, tz, now, {row["scheduled_at"] for row in planned})
            if due is None:
                raise HTTPException(409, "this project has no posting times yet, add some in the settings")
        if body.action != "draft":
            if not body.targets:
                raise HTTPException(422, "choose at least one account")
            problems = []
            for target in body.targets:
                account = need("accounts", target.account_id)
                problems += [f"{account['label']}: {problem}" for problem in checked(body, target, account)["errors"]]
            if problems:
                raise HTTPException(422, "\n".join(problems))
        seen = set()
        for target in body.targets:
            need("accounts", target.account_id)
            if (target.account_id, target.post_type) in seen:
                raise HTTPException(422, "the same account and post type is selected twice")
            seen.add((target.account_id, target.post_type))
        values = {
            "brand_id": body.brand_id, "title": body.title.strip(), "text": body.text, "link": body.link, "media": body.media,
            "status": body.action if body.action in ("draft", "live") else "scheduled", "scheduled_at": clock.iso(due) if due else None,
            "on_live": body.on_live or "always" if body.action == "live" else body.on_live if body.action == "draft" else "", "timezone": tz,
            "valid_until": "",
            "repeat": "" if body.action == "live" else body.repeat, **_rhythm(due, tz, body.repeat, None),
            "repeat_until": clock.iso(_time(body.repeat_until, tz)) if body.repeat_until else None,
            "repeated": 0, "updated_at": clock.iso(now),
        }
        values["released_by"] = current_person.get().releases
        with db.transaction():
            if post_id is None:
                post_id = db.insert("posts", **values, created_at=clock.iso(now), created_by=current_person.get().id, request_key=request_key)
            else:
                before = need("posts", post_id)
                if body.base and body.base != before["updated_at"]:
                    raise HTTPException(409, "this post was changed somewhere else in the meantime")
                values["updated_at"] = _changed(before)
                values["repeated"] = before["repeated"]  # its follow-up exists already, a second one would post twice
                values |= _rhythm(due, tz, body.repeat, before)
                states = [row["status"] for row in db.all("SELECT status FROM targets WHERE post_id=?", post_id)]
                if any(status in ("running", "done", "uncertain", "waiting") for status in states):
                    raise HTTPException(409, "this post is already on its way, duplicate it instead")
                db.update("posts", post_id, **values)
                db.run("DELETE FROM targets WHERE post_id=?", post_id)
            for target in body.targets:
                db.insert(
                    "targets", post_id=post_id, account_id=target.account_id, post_type=target.post_type, options=target.options,
                    status="draft" if body.action in ("draft", "live") else "queued", due_at=clock.iso(due) if due and body.action != "draft" else None,
                )
        bus.send("posts")
        publisher.wake()
        return show_post(post_id)

    @app.post("/api/posts")
    async def add_post(body: PostBody, request: Request):
        # A script that lost the answer can send the same request again without posting twice.
        person, request_key = current_person.get(), request.headers.get("idempotency-key", "").strip()[:200] or None
        if request_key:  # two scripts may choose the same one, for example the date
            request_key = f"{person.id}/{person.key_id or ''}/{request_key}"
        # A key from before there were projects may repeat a request from before the update.
        before = request.headers["idempotency-key"].strip()[:200] if request_key and person.key_id and person.owner else request_key
        if request_key and (made := db.one("SELECT id FROM posts WHERE request_key IN (?, ?)", request_key, before)):
            return show_post(made["id"])
        return plan(body, None, request_key)

    @app.put("/api/posts/{post_id}")
    async def edit_post(post_id: int, body: PostBody):
        need("posts", post_id)
        return plan(body, post_id)

    @app.post("/api/posts/{post_id}/move")
    async def move_post(post_id: int, body: MoveBody):
        """Drag and drop in the calendar."""
        post = need("posts", post_id)
        if post["status"] == "live":
            raise HTTPException(409, "this post waits for your stream, edit it to give it a time instead")
        due = _time(body.scheduled_at, post["timezone"])
        if due < clock.now() - timedelta(minutes=2):
            raise HTTPException(422, "this time is in the past")
        with db.transaction():
            targets = db.all("SELECT * FROM targets WHERE post_id=?", post_id)
            if any(target["status"] not in ("draft", "queued", "missed", "failed", "cancelled") for target in targets):
                raise HTTPException(409, "this post is already on its way")
            db.update(
                "posts", post_id, scheduled_at=clock.iso(due), valid_until="", updated_at=_changed(post), **_rhythm(due, post["timezone"], post["repeat"], post),
            )
            publisher.stand_behind(post_id, current_person.get(), [target["id"] for target in targets if access.sees_target(target["id"])])
            for target in targets:
                # An account may have moved to another project meanwhile. Only somebody there may start it again.
                if target["status"] == "queued" or target["status"] in ("missed", "failed") and access.sees_target(target["id"]):
                    db.update("targets", target["id"], status="queued", due_at=clock.iso(due), attempts=0, error="", hint="", finished_at=None)
        bus.send("posts")
        publisher.wake()
        return show_post(post_id)

    @app.post("/api/posts/{post_id}/duplicate")
    def duplicate_post(post_id: int):
        post = need("posts", post_id)
        stamp = clock.iso(clock.now())
        with db.transaction():
            copy = db.insert(
                "posts", brand_id=post["brand_id"], title=post["title"], text=post["text"], link=post["link"], media=post["media"],
                timezone=post["timezone"], on_live=post["on_live"], created_by=current_person.get().id, created_at=stamp, updated_at=stamp,
            )
            for target in db.all("SELECT * FROM targets WHERE post_id=? ORDER BY id", post_id):
                db.insert("targets", post_id=copy, account_id=target["account_id"], post_type=target["post_type"], options=target["options"])
        bus.send("posts")
        return show_post(copy)

    @app.delete("/api/posts/{post_id}")
    def delete_post(post_id: int):
        post = need("posts", post_id)
        fresh = db.one("SELECT id FROM targets WHERE post_id=? AND committed_at > ?", post_id, clock.iso(clock.now() - timedelta(hours=24)))
        if fresh and not current_person.get().may(post["brand_id"], MANAGER):
            raise HTTPException(403, "this post still counts for the limits of its account. For 24 hours, only a manager of this project can delete it")
        with db.transaction():  # this runs in a worker thread, the publisher must not start the post in between
            if db.one("SELECT id FROM targets WHERE post_id=? AND status='running'", post_id):
                raise HTTPException(409, "this post is being published right now")
            db.run("DELETE FROM posts WHERE id=?", post_id)
        bus.send("posts")
        return {"ok": True}

    # ------------------------------------------------------------ single targets

    def idle_target(target_id: int, *allowed: str, role: str = EDITOR) -> dict:
        target = need("targets", target_id, role)
        if target["status"] == "running":
            raise HTTPException(409, "this post is being published right now")
        if allowed and target["status"] not in allowed:
            raise HTTPException(409, f"not possible while the status is “{target['status']}”")
        return target

    async def put_away(account_id: int) -> None:
        """The page that was filled in for the user is not needed any more, unless somebody looks at it or it holds another post."""
        if db.one("SELECT id FROM targets WHERE account_id=? AND status='waiting' AND shot<>'' AND error=''", account_id):
            return
        if not browsers.lock(account_id).locked() and not browsers.in_use(account_id):
            await browsers.stop(account_id)

    @app.get("/api/targets/{target_id}/log")
    def target_log(target_id: int):
        need("targets", target_id)
        return [{**line, "message": tr(line["message"])} for line in db.all("SELECT * FROM log WHERE target_id=? ORDER BY id", target_id)]

    @app.post("/api/targets/{target_id}/retry")
    async def retry_target(target_id: int):
        target = idle_target(target_id, "failed", "missed", "uncertain", "cancelled", "queued", "waiting")
        db.update("targets", target_id, status="queued", due_at=clock.iso(clock.now()), attempts=0, committed_at=None, error="", hint="", finished_at=None)
        db.run("UPDATE posts SET status='scheduled', valid_until='', scheduled_at=COALESCE(scheduled_at, ?) WHERE id=?", clock.iso(clock.now()), target["post_id"])
        publisher.stand_behind(target["post_id"], current_person.get(), [target_id])
        publisher.log(target_id, "Started again by hand")
        bus.send("posts")
        publisher.wake()
        return need("targets", target_id)

    @app.post("/api/targets/{target_id}/cancel")
    async def cancel_target(target_id: int):
        target = idle_target(target_id, "queued", "waiting", "missed", "failed")
        db.update("targets", target_id, status="cancelled", error="", hint="")
        publisher.log(target_id, "Skipped by you")
        if target["status"] == "waiting":
            await put_away(target["account_id"])
        bus.send("posts")
        return need("targets", target_id)

    @app.post("/api/targets/{target_id}/confirm")
    async def confirm_target(target_id: int, body: ConfirmBody):
        """The user says what happened to a post that needed a human."""
        target = idle_target(target_id, "waiting", "uncertain", "failed", "missed")
        stamp = clock.iso(clock.now())
        if body.posted:
            db.update("targets", target_id, status="done", url=body.url, error="", hint="", finished_at=stamp, committed_at=target["committed_at"] or stamp)
        else:
            db.update("targets", target_id, status="failed", error="Not posted", hint="", finished_at=stamp, committed_at=None)
        publisher.log(target_id, "Confirmed by you: it is online" if body.posted else "Confirmed by you: not posted")
        await put_away(target["account_id"])
        bus.send("posts")
        return need("targets", target_id)

    @app.post("/api/targets/{target_id}/{mode}")
    async def start_target(target_id: int, mode: Literal["rehearse", "assist"]):
        allowed = ("waiting", "failed", "missed", "uncertain", "queued") if mode == "assist" else ()
        role = MANAGER if mode == "assist" else EDITOR  # what is filled in waits in a window, and that takes a manager
        async with publisher.for_the_user(idle_target(target_id, *allowed, role=role)["account_id"]):
            idle_target(target_id, *allowed, role=role)  # it may have been skipped or deleted meanwhile
            try:
                publisher.start_by_hand(target_id, mode)
            except RuntimeError as error:
                raise HTTPException(409, str(error)) from error
        return need("targets", target_id)

    @app.get("/api/shots/{name}")
    def shot(name: str):
        if not re.fullmatch(r"[0-9a-f]{24}\.jpg", name) or not (config.shots_dir / name).is_file():
            raise HTTPException(404, "not found")
        shown = [row["id"] for row in db.all("SELECT id FROM targets WHERE shot=? UNION SELECT target_id FROM log WHERE shot=?", name, name)]
        tested = [row["account_id"] for row in db.all("SELECT account_id FROM checks WHERE shot=?", name)]
        if not any(map(access.sees_target, shown)):
            for account_id in tested or [0]:  # the picture of a check
                need("accounts", account_id, MANAGER)
        return FileResponse(config.shots_dir / name, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})

    # ------------------------------------------------------------ live events

    @app.get("/api/events")
    async def events(request: Request):
        token = request.cookies.get(COOKIE)

        async def stream():
            queue = bus.subscribe()
            try:
                yield "retry: 3000\n\n"
                while not await request.is_disconnected():
                    person = people.person(sessions.user(token))
                    if person is None:
                        return
                    current_person.set(person)  # their projects may have changed since the last event
                    try:
                        event = await asyncio.wait_for(queue.get(), 20)
                        if event is None:
                            return
                        if not person.owner and "target" in event and not access.sees_target(event["target"]):
                            continue
                        yield f"data: {json.dumps(event)}\n\n"
                    except TimeoutError:
                        yield ": still here\n\n"
            finally:
                bus.unsubscribe(queue)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    app.include_router(checkup.routes(checks, access))
    app.include_router(live.routes(watchers, access))
    app.include_router(backup.routes(config, db, people, publisher, browsers, sessions, client, COOKIE, _local_name))

    # ------------------------------------------------------------ web interface

    @app.get("/{path:path}")
    def interface(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "not found")
        root = config.web_dir
        try:
            file = (root / path).resolve()
            found = path and file.is_relative_to(root.resolve()) and file.is_file()
        except (OSError, ValueError) as error:  # too long, or with a zero byte
            raise HTTPException(404, "not found") from error
        if found:
            kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(file, media_type=kind, headers={"Cache-Control": cache})
        index = root / "index.html"
        if not index.is_file():
            raise HTTPException(404, "the web interface is not built, run: npm run build")
        return FileResponse(index, media_type="text/html", headers={"Cache-Control": "no-cache"})

    return app


# ---------------------------------------------------------------- helpers


def _time(value: str, tz: str = ""):
    try:
        return clock.parse(value, tz)
    except ValueError as error:
        raise HTTPException(422, f"not a valid time: {value}") from error


def _zone(value: str):
    try:
        return clock.zone(value)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def _changed(before: dict) -> str:
    """The time of this change. Never the same twice: “base” tells the versions of a post apart by it, and it only has whole seconds."""
    return clock.iso(max(clock.now(), clock.parse(before["updated_at"]) + timedelta(seconds=1)))


def _rhythm(due: datetime | None, tz: str, repeat: str, before: dict | None) -> dict:
    """What the follow-ups of a repeating post hold on to: the day of the month and the time of day."""
    if due is None:
        return {"repeat_day": 0, "repeat_time": ""}
    local = due.astimezone(clock.zone(tz))
    day, time_of_day = local.day, f"{local:%H:%M}"
    if before and before["scheduled_at"] and (before["timezone"], before["repeat"]) == (tz, repeat):
        # A post of the 31st may be on the 28th now. That is no wish of the user as long as they leave the day alone.
        old = clock.parse(before["scheduled_at"]).astimezone(clock.zone(tz))
        if old.date() == local.date():
            day = before["repeat_day"] or day
            if f"{old:%H:%M}" == time_of_day:
                time_of_day = before["repeat_time"] or time_of_day
    return {"repeat_day": day, "repeat_time": time_of_day}


def _translated(part: Any, key: str = "") -> Any:
    """The catalogue of the platforms in the language of the user."""
    if isinstance(part, dict):
        return {name: _translated(value, name) for name, value in part.items()}
    if isinstance(part, list):
        return [_translated(value, key) for value in part]
    return tr(part) if key in ("label", "help", "note", "risk_note", "setup_help", "leaves") and isinstance(part, str) else part


STATES = ("draft", "live", "scheduled", "running", "uncertain", "waiting", "failed", "missed", "done", "cancelled")


def _post_state(status: str, targets: list[str]) -> str:
    """One word for the whole post, worst news first."""
    if status in ("draft", "live"):
        return status
    for state in ("running", "uncertain", "waiting", "failed", "missed", "queued"):
        if state in targets:
            return "scheduled" if state == "queued" else state
    return "done" if "done" in targets else "cancelled"


def _prune_shots(config: Config, db: Database) -> None:
    """Keep screenshots for 60 days."""
    limit = clock.now().timestamp() - 60 * 86400
    for file in config.shots_dir.glob("*.jpg"):
        if file.stat().st_mtime < limit:
            file.unlink(missing_ok=True)


def main() -> None:
    import uvicorn

    logging.basicConfig(level=os.environ.get("CASTWERK_LOG", "INFO").upper(), format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs full addresses, and that of a Discord webhook is its password
    os.umask(0o077)
    uvicorn.run(
        create_app(), host=os.environ.get("CASTWERK_HOST", "127.0.0.1"), port=int(os.environ.get("CASTWERK_PORT", "8420")),
        proxy_headers=False, server_header=False, timeout_graceful_shutdown=5, log_level="warning",
    )



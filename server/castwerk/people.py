"""Who may sign in, and what they may do.

The owner may do everything. Everybody else is a member of projects (the table is called “brands”), as one of these:

    manager   connects the accounts of the project, opens their windows, and everything below
    editor    writes and plans posts for the accounts that a manager has connected

A window is a signed-in browser. Whoever sits in front of it can use the whole account, so an editor never gets one.

Two rules keep this safe when something is added later:

* An address of the API is for the owner alone until it is listed in MEMBERS. `require_access` asks this for every request.
* Nothing is read by its number without `Access.need`, which answers 404 for what belongs to somebody else's project.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import unicodedata
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import timedelta

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from . import clock
from .db import Database
from .vault import check_password, hash_password

EDITOR, MANAGER = "editor", "manager"
RANK = {EDITOR: 1, MANAGER: 2}
INVITE_DAYS = 7
MIN_PASSWORD = 10

# Everything here still looks at the project, through Access.need or Access.within.
MEMBERS = {
    ("GET", "/api/platforms"), ("GET", "/api/settings"), ("GET", "/api/events"), ("POST", "/api/password"), ("PUT", "/api/me"),
    ("GET", "/api/brands"), ("PUT", "/api/brands/{brand_id}"), ("PUT", "/api/brands/{brand_id}/slots"),
    ("GET", "/api/brands/{brand_id}/settings"), ("PUT", "/api/brands/{brand_id}/settings"), ("POST", "/api/brands/{brand_id}/settings/test"),
    ("POST", "/api/snippets"), ("DELETE", "/api/snippets/{snippet_id}"),
    ("GET", "/api/keys"), ("POST", "/api/keys"), ("DELETE", "/api/keys/{key_id}"),
    ("GET", "/api/accounts"), ("POST", "/api/accounts"), ("PATCH", "/api/accounts/{account_id}"), ("DELETE", "/api/accounts/{account_id}"),
    ("POST", "/api/accounts/{account_id}/check"), ("POST", "/api/accounts/{account_id}/window"), ("DELETE", "/api/accounts/{account_id}/window"),
    ("GET", "/api/media"), ("POST", "/api/media"), ("DELETE", "/api/media/{media_id}"), ("PUT", "/api/media/{media_id}/design"),
    ("GET", "/api/media/{media_id}/file"), ("GET", "/api/media/{media_id}/thumb"),
    ("GET", "/api/posts"), ("POST", "/api/posts"), ("POST", "/api/check"), ("GET", "/api/posts/{post_id}"), ("PUT", "/api/posts/{post_id}"),
    ("DELETE", "/api/posts/{post_id}"), ("POST", "/api/posts/{post_id}/move"), ("POST", "/api/posts/{post_id}/duplicate"),
    ("GET", "/api/targets/{target_id}/log"), ("POST", "/api/targets/{target_id}/retry"), ("POST", "/api/targets/{target_id}/cancel"),
    ("POST", "/api/targets/{target_id}/confirm"), ("POST", "/api/targets/{target_id}/{mode}"), ("GET", "/api/shots/{name}"),
    ("GET", "/api/checkup"), ("POST", "/api/checkup"), ("DELETE", "/api/checkup"),
    ("GET", "/api/live"), ("POST", "/api/live"), ("PUT", "/api/live"), ("POST", "/api/live/now"),
    ("POST", "/api/live/twitch"), ("DELETE", "/api/live/twitch"), ("POST", "/api/live/script"),
}
# Before anybody has signed in. The ones of the backup look after themselves: on a fresh installation nobody can be signed in, see backup.py.
OPEN = {
    ("GET", "/api/health"), ("GET", "/api/state"), ("POST", "/api/setup"), ("POST", "/api/login"), ("POST", "/api/logout"), ("POST", "/api/join"),
    ("POST", "/api/restore"), ("POST", "/api/restore/now"),
}


@dataclass(frozen=True)
class Person:
    """Whoever is asking: somebody at the web interface, or a script with a key, which acts for the one who made it."""

    id: int | None = None
    name: str = ""
    owner: bool = False
    roles: dict[int, str] = field(default_factory=dict)
    language: str = ""
    key_id: int | None = None
    scope: str = ""  # of the key, see keys.py

    @property
    def releases(self) -> int:
        """Who stands behind a post, see Publisher._foreign. Below 0: only the key of one project, which this person has made."""
        number = self.id or 0
        return -number if self.key_id is not None and not self.owner else number

    def may(self, brand_id: int | None, role: str = EDITOR) -> bool:
        return self.owner or RANK.get(self.roles.get(brand_id, ""), 0) >= RANK[role]


# Letters and signs without a picture. The others that nobody can see have a category of their own.
UNSEEN = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u2800\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8\U000e0000-\U000e0fff]")


def plain_name(name: str) -> str:
    """Written in one way only, and without characters that nobody can see. Otherwise two people could look the same, and
    somebody could not sign in with a name that looks right on their screen."""
    shown = "".join(sign for sign in unicodedata.normalize("NFKC", name) if unicodedata.category(sign) not in ("Cc", "Cf", "Zl", "Zp") and not UNSEEN.match(sign))
    return " ".join(shown.split())


def _same(one: str, other: str) -> bool:
    return plain_name(one).casefold() == plain_name(other).casefold()


NOBODY = Person()
current: ContextVar[Person] = ContextVar("person", default=NOBODY)


async def require_access(connection: HTTPConnection) -> None:
    """A dependency of the whole application, so it also holds for addresses that somebody adds later and forgets about."""
    if connection.scope["type"] != "http":
        return  # the only websocket asks by itself, before it accepts anything
    path = connection.scope["route"].path
    if not path.startswith("/api/"):
        return
    method = "GET" if connection.scope["method"] == "HEAD" else connection.scope["method"]
    person = current.get()
    if (method, path) in OPEN or person.owner or person is not NOBODY and (method, path) in MEMBERS:
        return
    raise HTTPException(403, "only the owner of this Castwerk can do this")


class Access:
    """Reads rows on behalf of whoever is asking right now."""

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def within(column: str, role: str = EDITOR) -> tuple[str, list[int]]:
        """A condition for SQL: only the projects in which this person has at least this role."""
        person = current.get()
        if person.owner:
            return "1=1", []
        brands = [brand for brand in person.roles if person.may(brand, role)]
        return f"{column} IN ({','.join('?' * len(brands))})", brands

    @staticmethod
    def check(brand_id: int | None, role: str) -> None:
        """404 for a project of somebody else, so nobody learns what exists. 403 for something that takes another role."""
        person = current.get()
        if not person.may(brand_id, EDITOR):
            raise HTTPException(404, "not found")
        if not person.may(brand_id, role):
            raise HTTPException(403, "only a manager of this project can do this")

    def need(self, table: str, row_id: int, role: str = EDITOR) -> dict:
        row = self.db.one(f"SELECT * FROM {table} WHERE id=?", row_id)
        if row is None:
            raise HTTPException(404, "not found")
        if table == "brands":
            self.check(row["id"], role)
        elif table == "targets":  # the post and the account may belong to two projects, after an account has moved
            for part, part_id in (("posts", row["post_id"]), ("accounts", row["account_id"])):
                self.need(part, part_id, role)
        elif table == "media":
            if not self.sees_media(row):
                raise HTTPException(404, "not found")
            if row["brand_id"] is not None and role != EDITOR:
                self.check(row["brand_id"], role)
        elif table in ("accounts", "posts", "snippets"):
            self.check(row["brand_id"], role)
        elif not current.get().owner:  # a table that nobody has thought about
            raise HTTPException(404, "not found")
        return row

    def sees_media(self, item: dict) -> bool:
        """Its own project, and every project that uses it in a post or as the background of a picture."""
        if current.get().may(item["brand_id"]):
            return True
        where, brands = self.within("p.brand_id")
        behind = f"SELECT p.id FROM media p WHERE {where} AND p.design<>'' AND json_extract(p.design, '$.picture')=? LIMIT 1"
        return bool(brands) and (
            self.db.one(f"SELECT p.id FROM posts p WHERE {where} AND {USES} LIMIT 1", *brands, *(item["id"],) * 3) is not None
            or self.db.one(behind, *brands, item["id"]) is not None
        )

    def sees_target(self, target_id: int) -> bool:
        try:
            self.need("targets", target_id)
            return True
        except HTTPException:
            return False

    def default_brand(self, wanted: int | None, role: str = EDITOR) -> int:
        """The project that a request is about. Without one in it: the only one of this person, or the first one."""
        if wanted is None:
            where, brands = self.within("id", role)
            row = self.db.one(f"SELECT MIN(id) AS id FROM brands WHERE {where}", *brands)
            if row["id"] is None:
                raise HTTPException(403, "you are not a member of any project yet, ask the owner")
            return row["id"]
        return self.need("brands", wanted, role)["id"]


# Whether the post p uses a file, for all accounts or for one of them, or as the cover of a video. Takes the number of the file three times.
USES = (
    "(EXISTS (SELECT 1 FROM json_each(p.media) f WHERE f.value=?)"
    " OR EXISTS (SELECT 1 FROM targets t, json_each(t.options, '$.media') f WHERE t.post_id=p.id AND f.value=?)"
    " OR EXISTS (SELECT 1 FROM targets t WHERE t.post_id=p.id AND json_extract(t.options, '$.cover')=?))"
)


class People:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._decoy = hash_password(secrets.token_hex(16))

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def exist(self) -> bool:
        return self.db.one("SELECT id FROM users LIMIT 1") is not None

    def count(self) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM users WHERE password<>''")["n"]

    def first_owner(self) -> dict | None:
        """Somebody who has never followed the invitation comes last."""
        return self.db.one("SELECT * FROM users WHERE owner=1 ORDER BY password='', id LIMIT 1")

    def person(self, user_id: int | None) -> Person | None:
        row = self.db.one("SELECT * FROM users WHERE id=?", user_id) if user_id else None
        if row is None:
            return None
        roles = {member["brand_id"]: member["role"] for member in self.db.all("SELECT * FROM members WHERE user_id=?", user_id)}
        return Person(row["id"], row["name"], bool(row["owner"]), {} if row["owner"] else roles, row["language"])

    def all(self) -> list[dict]:
        members = self.db.all("SELECT * FROM members")
        return [
            {
                "id": row["id"], "name": row["name"], "owner": bool(row["owner"]), "seen_at": row["seen_at"], "created_at": row["created_at"],
                "invited": not row["password"], "link_open": bool(row["invite_hash"]) and row["invite_expires"] > clock.iso(clock.now()),
                "projects": {str(member["brand_id"]): member["role"] for member in members if member["user_id"] == row["id"]},
            }
            for row in self.db.all("SELECT * FROM users ORDER BY owner DESC, name COLLATE NOCASE")
        ]

    # ------------------------------------------------------------ signing in

    def sign_in(self, name: str, password: str) -> dict | None:
        """The row of the user, or None. It takes as long for a name that does not exist."""
        users = self.db.all("SELECT * FROM users WHERE password<>'' ORDER BY id")
        # As long as somebody is alone here, nobody has to know that there are names.
        row = next((user for user in users if _same(user["name"], name)), None) if name.strip() or len(users) != 1 else users[0]
        return row if check_password(password, row["password"] if row else self._decoy) else None

    def unchanged(self, row: dict) -> bool:
        """Comparing a password takes a moment, and in this moment it may have been changed to keep somebody out."""
        return self.db.one("SELECT id FROM users WHERE id=? AND password=?", row["id"], row["password"]) is not None

    def knows(self, user_id: int, password: str) -> bool:
        row = self.db.one("SELECT password FROM users WHERE id=?", user_id)
        return bool(row and row["password"]) and check_password(password, row["password"])

    def set_password(self, user_id: int, password: str) -> None:
        self.db.update("users", user_id, password=hash_password(password), invite_hash="", invite_expires="")

    # ------------------------------------------------------------ inviting

    def invite(self, user_id: int) -> str:
        """A link with which somebody chooses a password, for the first time or because they forgot it. The one before stops working."""
        token = secrets.token_urlsafe(32)
        self.db.update("users", user_id, invite_hash=self._hash(token), invite_expires=clock.iso(clock.now() + timedelta(days=INVITE_DAYS)))
        return token

    def invited(self, token: str) -> dict | None:
        if not token:
            return None
        row = self.db.one("SELECT * FROM users WHERE invite_hash=?", self._hash(token))
        return row if row and row["invite_expires"] > clock.iso(clock.now()) else None

    # ------------------------------------------------------------ changing

    def add(self, name: str, owner: bool, roles: dict[int, str]) -> int:
        with self.db.transaction():
            self._free(name)
            user_id = self.db.insert("users", name=name, owner=int(owner), created_at=clock.iso(clock.now()))
            self._set_roles(user_id, {} if owner else roles)
        return user_id

    def change(self, user_id: int, name: str, owner: bool, roles: dict[int, str]) -> None:
        with self.db.transaction():
            self._free(name, user_id)
            if not owner:
                self._keep_an_owner(user_id)
            self.db.update("users", user_id, name=name, owner=int(owner))
            self._set_roles(user_id, {} if owner else roles)

    def rename(self, user_id: int, name: str) -> None:
        with self.db.transaction():
            self._free(name, user_id)
            self.db.update("users", user_id, name=name)

    def remove(self, user_id: int) -> None:
        """With everything that would still let them in: open pages and the keys they have made."""
        with self.db.transaction():
            self._keep_an_owner(user_id)
            self.db.run("DELETE FROM api_keys WHERE user_id=?", user_id)
            self.db.run("DELETE FROM users WHERE id=?", user_id)

    def _free(self, name: str, user_id: int = 0) -> None:
        if any(_same(row["name"], name) for row in self.db.all("SELECT name FROM users WHERE id<>?", user_id)):
            raise HTTPException(409, "somebody with this name is here already")

    def _keep_an_owner(self, user_id: int) -> None:
        if not self.db.one("SELECT id FROM users WHERE owner=1 AND password<>'' AND id<>? LIMIT 1", user_id):
            raise HTTPException(409, "there has to be at least one owner who can sign in")

    def _set_roles(self, user_id: int, roles: dict[int, str]) -> None:
        self.db.run("DELETE FROM members WHERE user_id=?", user_id)
        for brand_id, role in roles.items():
            if not self.db.one("SELECT id FROM brands WHERE id=?", brand_id):
                raise HTTPException(404, "not found")
            self.db.insert("members", user_id=user_id, brand_id=brand_id, role=role)
        # A key can do what a manager can. Whoever is none any more keeps no key either.
        self.db.run(
            "DELETE FROM api_keys WHERE user_id=? AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id=api_keys.user_id AND u.owner=1)"
            " AND NOT EXISTS (SELECT 1 FROM members m WHERE m.user_id=api_keys.user_id AND m.brand_id=api_keys.brand_id AND m.role='manager')", user_id,
        )

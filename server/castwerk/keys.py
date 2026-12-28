"""Keys for scripts. A key can write and follow posts of one project, but it can never touch accounts, settings or people."""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import timedelta

from . import clock
from .db import Database
from .people import MANAGER, Person

PREFIX = "cwk_"

# Everything that is not listed here answers 403. A key that leaks can post, but it cannot take over the installation.
ALLOWED = (
    ("GET", r"/api/(platforms|brands|accounts|media|posts)"),
    ("GET", r"/api/media/\d+/(file|thumb)"),
    ("GET", r"/api/posts/\d+"),
    ("GET", r"/api/targets/\d+/log"),
    ("GET", r"/api/shots/[0-9a-f]+\.jpg"),
    ("POST", r"/api/(media|check|posts|live)"),
    ("POST", r"/api/posts/\d+/(move|duplicate)"),
    ("POST", r"/api/targets/\d+/(retry|cancel|confirm|rehearse|assist)"),
    ("PUT", r"/api/posts/\d+"),
    ("DELETE", r"/api/(posts|media)/\d+"),
)


def allowed(method: str, path: str, scope: str = "") -> bool:
    if scope == "live":
        return (method, path) == ("POST", "/api/live")
    return any(method in (verb, "HEAD" if verb == "GET" else verb) and re.fullmatch(pattern, path) for verb, pattern in ALLOWED)


def bearer(header: str | None) -> str | None:
    """The key in an Authorization header, or None when the request uses no key at all."""
    scheme, _, token = (header or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else None


class ApiKeys:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def revoke_all(self) -> None:
        self.db.run("DELETE FROM api_keys")

    def create(self, name: str, brand_id: int, user_id: int | None, scope: str = "") -> tuple[int, str]:
        """The key itself is returned once and never stored."""
        token = PREFIX + secrets.token_urlsafe(32)
        key_id = self.db.insert(
            "api_keys", name=name, brand_id=brand_id, user_id=user_id, token_hash=self._hash(token), ending=token[-4:], scope=scope,
            created_at=clock.iso(clock.now()),
        )
        return key_id, token

    def all(self, where: str, args: list[int]) -> list[dict]:
        return self.db.all(
            "SELECT k.id, k.name, k.ending, k.scope, k.brand_id, k.created_at, k.used_at, u.name AS made_by FROM api_keys k"
            f" LEFT JOIN users u ON u.id=k.user_id WHERE {where} ORDER BY k.id", *args,
        )

    def person(self, token: str) -> Person | None:
        """Who a script with this key is. One from before there were projects can reach all of them."""
        if not token.startswith(PREFIX):
            return None
        # Whoever has made it still has to be an owner or a manager of the project. One from before there were people belongs to the owner.
        row = self.db.one(
            "SELECT k.* FROM api_keys k JOIN users u ON u.id=k.user_id WHERE k.token_hash=? AND (u.owner=1 OR EXISTS"
            " (SELECT 1 FROM members m WHERE m.user_id=u.id AND m.brand_id=k.brand_id AND m.role='manager'))", self._hash(token),
        )
        if row is None:
            return None
        now = clock.now()
        if not row["used_at"] or row["used_at"] < clock.iso(now - timedelta(minutes=1)):  # not a write for every single request
            self.db.update("api_keys", row["id"], used_at=clock.iso(now))
        everything = row["brand_id"] is None
        return Person(row["user_id"], row["name"], everything, {} if everything else {row["brand_id"]: MANAGER}, key_id=row["id"], scope=row["scope"])

    def revoke(self, key_id: int) -> None:
        self.db.run("DELETE FROM api_keys WHERE id=?", key_id)

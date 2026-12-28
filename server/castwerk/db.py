"""SQLite storage. One file, one connection, short statements: enough for a home server."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = [
    """
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
    CREATE TABLE brands (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, color TEXT NOT NULL DEFAULT '#ff6a3d', created_at TEXT NOT NULL);
    CREATE TABLE accounts (
        id INTEGER PRIMARY KEY,
        brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
        platform TEXT NOT NULL,
        label TEXT NOT NULL,
        handle TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'new',
        status_note TEXT NOT NULL DEFAULT '',
        options TEXT NOT NULL DEFAULT '{}',
        secrets TEXT NOT NULL DEFAULT '',
        checked_at TEXT,
        created_at TEXT NOT NULL);
    CREATE TABLE media (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        file TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL,
        mime TEXT NOT NULL,
        width INTEGER NOT NULL DEFAULT 0,
        height INTEGER NOT NULL DEFAULT 0,
        duration REAL NOT NULL DEFAULT 0,
        size INTEGER NOT NULL DEFAULT 0,
        sha256 TEXT NOT NULL,
        has_audio INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL);
    CREATE TABLE posts (
        id INTEGER PRIMARY KEY,
        brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
        title TEXT NOT NULL DEFAULT '',
        text TEXT NOT NULL DEFAULT '',
        link TEXT NOT NULL DEFAULT '',
        media TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'draft',
        scheduled_at TEXT,
        timezone TEXT NOT NULL DEFAULT 'UTC',
        repeat TEXT NOT NULL DEFAULT '',
        repeat_day INTEGER NOT NULL DEFAULT 0,
        repeat_until TEXT,
        repeated INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL);
    CREATE INDEX posts_by_time ON posts(scheduled_at);
    CREATE TABLE targets (
        id INTEGER PRIMARY KEY,
        post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        post_type TEXT NOT NULL,
        options TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'draft',
        due_at TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        committed_at TEXT,
        finished_at TEXT,
        url TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        hint TEXT NOT NULL DEFAULT '',
        shot TEXT NOT NULL DEFAULT '');
    CREATE INDEX targets_by_status ON targets(status, due_at);
    CREATE INDEX targets_by_post ON targets(post_id);
    CREATE TABLE log (
        id INTEGER PRIMARY KEY,
        target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
        at TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL, shot TEXT NOT NULL DEFAULT '');
    CREATE INDEX log_by_target ON log(target_id);
    CREATE TABLE slots (
        id INTEGER PRIMARY KEY,
        brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
        weekday INTEGER NOT NULL, time TEXT NOT NULL, UNIQUE(brand_id, weekday, time));
    CREATE TABLE snippets (
        id INTEGER PRIMARY KEY,
        brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
        name TEXT NOT NULL, text TEXT NOT NULL);
    """,
    # The status a rehearsal or an assisted fill-in has to return to when the server stops in the middle.
    "ALTER TABLE targets ADD COLUMN resume TEXT NOT NULL DEFAULT '';",
    """
    CREATE TABLE api_keys (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, ending TEXT NOT NULL,
        created_at TEXT NOT NULL, used_at TEXT);
    -- Chosen by a script, so that sending the same request twice makes one post.
    ALTER TABLE posts ADD COLUMN request_key TEXT;
    CREATE UNIQUE INDEX posts_by_request ON posts(request_key);
    """,
    """
    -- AUTOINCREMENT: the number of a deleted file must not be given to a new one, a post may still ask for the old one.
    CREATE TABLE new_media (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        file TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL,
        mime TEXT NOT NULL,
        width INTEGER NOT NULL DEFAULT 0,
        height INTEGER NOT NULL DEFAULT 0,
        duration REAL NOT NULL DEFAULT 0,
        size INTEGER NOT NULL DEFAULT 0,
        sha256 TEXT NOT NULL,
        has_audio INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL);
    INSERT INTO new_media SELECT * FROM media;
    -- Files deleted before this change: their numbers may still be in a post.
    DELETE FROM sqlite_sequence WHERE name='new_media';
    INSERT INTO sqlite_sequence(name, seq) SELECT 'new_media', max(
        (SELECT coalesce(max(id), 0) FROM media),
        (SELECT coalesce(max(CAST(j.value AS INTEGER)), 0) FROM posts, json_each(posts.media) j),
        (SELECT coalesce(max(CAST(j.value AS INTEGER)), 0) FROM targets, json_each(targets.options, '$.media') j));
    DROP TABLE media;
    ALTER TABLE new_media RENAME TO media;
    -- The time of day a series wants, which does not exist in the night when summer time begins.
    ALTER TABLE posts ADD COLUMN repeat_time TEXT NOT NULL DEFAULT '';
    """,
    "ALTER TABLE media ADD COLUMN pages INTEGER NOT NULL DEFAULT 0;",  # of a PDF
    """
    -- The last rehearsal of each post type of an account, see checkup.py
    CREATE TABLE checks (
        id INTEGER PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        post_type TEXT NOT NULL,
        status TEXT NOT NULL,
        message TEXT NOT NULL DEFAULT '',
        hint TEXT NOT NULL DEFAULT '',
        shot TEXT NOT NULL DEFAULT '',
        checked_at TEXT,
        UNIQUE(account_id, post_type));
    -- '', or a post that waits until the stream starts: 'once' or 'always', see live.py
    ALTER TABLE posts ADD COLUMN on_live TEXT NOT NULL DEFAULT '';
    -- When such a post went out for the last time, and until when a copy of it may still go out
    ALTER TABLE posts ADD COLUMN live_at TEXT NOT NULL DEFAULT '';
    ALTER TABLE posts ADD COLUMN valid_until TEXT NOT NULL DEFAULT '';
    -- What the picture was made from, so that it can be opened and changed again
    ALTER TABLE media ADD COLUMN design TEXT NOT NULL DEFAULT '';
    -- 'live': this key can only say that the stream has started. Anybody who opens the script in OBS can read it.
    ALTER TABLE api_keys ADD COLUMN scope TEXT NOT NULL DEFAULT '';
    """,
    """
    -- Who may sign in, and what for, see people.py. Without a password somebody is invited, but has not chosen one yet.
    CREATE TABLE users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password TEXT NOT NULL DEFAULT '',
        owner INTEGER NOT NULL DEFAULT 0,
        language TEXT NOT NULL DEFAULT '',
        invite_hash TEXT NOT NULL DEFAULT '',
        invite_expires TEXT NOT NULL DEFAULT '',
        seen_at TEXT,
        created_at TEXT NOT NULL);
    CREATE TABLE members (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('manager', 'editor')),
        PRIMARY KEY (user_id, brand_id));
    -- What belongs to one project: where its messages go, and everything about its stream
    CREATE TABLE brand_settings (
        brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        PRIMARY KEY (brand_id, key));
    ALTER TABLE sessions ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE posts ADD COLUMN created_by INTEGER REFERENCES users(id) ON DELETE SET NULL;
    -- Who has planned or changed it last, so who stands behind what it says now. Below 0: a key of this person for one project.
    -- Whoever only starts it again takes over where it would stay behind otherwise, see Publisher.stand_behind.
    ALTER TABLE posts ADD COLUMN released_by INTEGER NOT NULL DEFAULT 0;
    -- Without a brand: a file whose project is gone, and a key from before there were projects. Both belong to the owner.
    ALTER TABLE media ADD COLUMN brand_id INTEGER REFERENCES brands(id) ON DELETE SET NULL;
    ALTER TABLE api_keys ADD COLUMN brand_id INTEGER REFERENCES brands(id) ON DELETE CASCADE;
    ALTER TABLE api_keys ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    -- Whether the accounts of this project may use the phone from the settings, although others work in it. See phone.py
    ALTER TABLE brands ADD COLUMN phone INTEGER NOT NULL DEFAULT 0;

    INSERT INTO users(name, password, owner, language, created_at)
        SELECT CASE WHEN (SELECT value FROM settings WHERE key='language')='"de"' THEN 'Admin' ELSE 'Owner' END, json_extract(value, '$'), 1,
            COALESCE((SELECT json_extract(value, '$') FROM settings WHERE key='language'), ''), strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        FROM settings WHERE key='password' AND json_type(value)='text';
    UPDATE sessions SET user_id=(SELECT MIN(id) FROM users);
    UPDATE api_keys SET user_id=(SELECT MIN(id) FROM users);
    UPDATE posts SET created_by=(SELECT MIN(id) FROM users), released_by=COALESCE((SELECT MIN(id) FROM users), 0);
    INSERT INTO brand_settings(brand_id, key, value)
        SELECT b.id, s.key, s.value FROM brands b JOIN settings s
        ON s.key IN ('notify_url', 'notify_on', 'live_delay', 'live_again', 'live_confirm', 'live_memory', 'checkup_last');
    INSERT INTO brand_settings(brand_id, key, value) SELECT b.id, 'notify_by', u.id FROM brands b JOIN users u JOIN settings s ON s.key='notify_url';
    -- There was one connection to Twitch for all brands. It stays that way until one of them gets its own, see live.py
    INSERT INTO brand_settings(brand_id, key, value) SELECT b.id, 'twitch_shared', 'true' FROM brands b JOIN settings s ON s.key='twitch';
    DELETE FROM settings WHERE key IN (
        'password', 'language', 'notify_url', 'notify_on', 'live_delay', 'live_again', 'live_confirm', 'live_memory', 'checkup_last');
    -- A file belongs to the project that used it first. Others that use it can see it all the same. One that nobody uses
    -- stays without a project when there are several, because it is not known for which one it was.
    CREATE TEMP TABLE used AS SELECT CAST(file AS INTEGER) AS file, MIN(post) AS post FROM (
        SELECT m.value AS file, p.id AS post FROM posts p, json_each(p.media) m
        UNION ALL SELECT m.value, t.post_id FROM targets t, json_each(t.options, '$.media') m) GROUP BY 1;
    CREATE UNIQUE INDEX temp.used_by_file ON used(file);
    UPDATE media SET brand_id=COALESCE(
        (SELECT p.brand_id FROM used u JOIN posts p ON p.id=u.post WHERE u.file=media.id),
        (SELECT CASE COUNT(*) WHEN 1 THEN MIN(id) END FROM brands));
    DROP TABLE used;
    """,
]

JSON_FIELDS = {"options", "media"}


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    record = dict(row)
    for key in JSON_FIELDS & record.keys():
        record[key] = json.loads(record[key])
    return record


PEOPLE = 7  # the step that brought them
# A number that was deleted must not be given to something new. Otherwise what still waits for the old one, or an open page, would
# mean the new one, which may belong to another project.
ONCE = ("brands", "accounts", "posts", "targets", "snippets", "api_keys")


class Database:
    def __init__(self, path: Path | str) -> None:
        self._lock = threading.RLock()
        self._depth = 0
        self._con = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA busy_timeout=5000")
        self._migrate()
        self._con.execute("PRAGMA foreign_keys=ON")

    def _migrate(self) -> None:
        version = self._con.execute("PRAGMA user_version").fetchone()[0]
        if version > len(SCHEMA):
            raise RuntimeError("this data directory was written by a newer Castwerk version")
        self._con.execute("PRAGMA foreign_keys=OFF")  # to replace a table without losing what refers to it
        for number, script in enumerate(SCHEMA[version:], start=version + 1):
            self._con.executescript(f"BEGIN;{script};")
            for table in ONCE if number == PEOPLE else ():
                self._count_on(table)
            self._con.execute(f"PRAGMA user_version={number}")
            self._con.execute("COMMIT")

    def _count_on(self, table: str) -> None:
        """SQLite can only do this while a table is created, so it is copied."""
        parts = self._con.execute("SELECT type, sql FROM sqlite_master WHERE tbl_name=? AND sql IS NOT NULL", (table,)).fetchall()
        create = next(sql for kind, sql in parts if kind == "table")
        columns = create[create.index("(") :].replace("INTEGER PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT", 1)
        self._con.execute(f"CREATE TABLE new_{table} {columns}")
        self._con.execute(f"INSERT INTO new_{table} SELECT * FROM {table}")
        self._con.execute(f"DROP TABLE {table}")
        self._con.execute(f"ALTER TABLE new_{table} RENAME TO {table}")
        for sql in (sql for kind, sql in parts if kind != "table"):
            self._con.execute(sql)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            if self._depth:  # nested: the outer transaction decides
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self._con.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield
                self._con.execute("COMMIT")
            except BaseException:
                if self._con.in_transaction:  # a full disk can end the transaction by itself, or make COMMIT fail
                    self._con.execute("ROLLBACK")
                raise
            finally:
                self._depth = 0

    def run(self, sql: str, *args: Any) -> int:
        with self._lock:
            return self._con.execute(sql, args).rowcount

    def one(self, sql: str, *args: Any) -> dict | None:
        with self._lock:
            return _row(self._con.execute(sql, args).fetchone())

    def all(self, sql: str, *args: Any) -> list[dict]:
        with self._lock:
            return [_row(row) for row in self._con.execute(sql, args).fetchall()]

    def insert(self, table: str, **values: Any) -> int:
        names = ", ".join(values)
        marks = ", ".join("?" * len(values))
        with self._lock:
            return self._con.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", self._encode(values)).lastrowid

    def update(self, table: str, row_id: int, **values: Any) -> int:
        if not values:
            return 0
        names = ", ".join(f"{name}=?" for name in values)
        with self._lock:
            return self._con.execute(f"UPDATE {table} SET {names} WHERE id=?", [*self._encode(values), row_id]).rowcount

    @staticmethod
    def _encode(values: dict) -> list:
        return [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in values.values()]

    def setting(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM settings WHERE key=?", key)
        return default if row is None else json.loads(row["value"])

    def set_setting(self, key: str, value: Any) -> None:
        self.run(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            key,
            json.dumps(value, ensure_ascii=False),
        )

    def of(self, brand_id: int) -> BrandSettings:
        return BrandSettings(self, brand_id)

    def close(self) -> None:
        with self._lock:
            self._con.close()


class BrandSettings:
    """The settings of one project, with the same two methods as those of the whole installation."""

    def __init__(self, db: Database, brand_id: int) -> None:
        self.db, self.brand_id = db, brand_id

    def setting(self, key: str, default: Any = None) -> Any:
        row = self.db.one("SELECT value FROM brand_settings WHERE brand_id=? AND key=?", self.brand_id, key)
        return default if row is None else json.loads(row["value"])

    def set_setting(self, key: str, value: Any) -> None:
        """Does nothing for a project that was deleted a moment ago."""
        self.db.run(
            "INSERT INTO brand_settings(brand_id, key, value) SELECT id, ?, ? FROM brands WHERE id=?"
            " ON CONFLICT(brand_id, key) DO UPDATE SET value=excluded.value",
            key, json.dumps(value, ensure_ascii=False), self.brand_id,
        )

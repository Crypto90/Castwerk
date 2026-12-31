# ruff: noqa: F811, I001 - the fixtures of test_api.py are imported
"""Who may do what. The table below has a row for every address of the API: whoever adds one has to say for whom it is."""

import asyncio
import dataclasses
import json
import sqlite3
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
import websockets
from test_api import PASSWORD, add_account, addresses, at, body, connect, listening, ok, refused, running, sign_in
from test_api import client, fake, guest  # noqa: F401

from castwerk import db as db_module
from castwerk import people as people_module
from castwerk.app import COOKIE
from castwerk.db import Database
from castwerk.keys import ApiKeys
from castwerk.people import MEMBERS, OPEN, People
from castwerk.phone import PhoneError
from castwerk.platforms import DRIVERS
from castwerk.platforms.base import DriverError, NeedsLogin
from castwerk.publisher import public_address

pytest_plugins = ()
WHO = ("owner", "manager", "editor", "stranger", "lonely", "nobody")
SHOT = "0123456789abcdef01234567.jpg"


def only(*names: str, other: int = 403, stranger: int = 404) -> dict[str, int]:
    """Who gets a good answer. Members of another project learn nothing, and without a cookie there is nothing at all."""
    answer = {"owner": 0, "manager": other, "editor": other, "stranger": stranger, "lonely": stranger, "nobody": 401}
    return answer | dict.fromkeys(names, 0) | ({"owner": 0} if "owner" not in names else {})


OWNER = only("owner", stranger=403)
MANAGERS = only("manager")
MEMBER = only("manager", "editor")
SIGNED_IN = only("manager", "editor", "stranger", "lonely")
EVERYBODY = dict.fromkeys(WHO, 0)

# (method, address): (what is sent, who gets an answer). 0 stands for “not refused”: it may still say that something is missing.
TABLE = {
    ("GET", "/api/health"): (None, EVERYBODY),
    ("GET", "/api/state"): (None, EVERYBODY),
    ("POST", "/api/setup"): ({"password": "a password of a stranger"}, dict.fromkeys(WHO, 409)),
    ("POST", "/api/login"): ({"name": "Nobody", "password": "x"}, dict.fromkeys(WHO, 401)),
    ("POST", "/api/join"): ({"token": "x"}, dict.fromkeys(WHO, 404)),
    ("POST", "/api/logout"): ({}, EVERYBODY),
    ("POST", "/api/password"): ({"current": "x", "password": "another password"}, dict.fromkeys(WHO, 403) | {"nobody": 401}),
    ("PUT", "/api/me"): ({}, SIGNED_IN),
    ("GET", "/api/people"): (None, OWNER),
    ("POST", "/api/people"): ({"name": "New"}, OWNER),
    ("PUT", "/api/people/{user_id}"): ({"name": "Lonely", "owner": True}, OWNER),
    ("POST", "/api/people/{user_id}/invite"): ({}, OWNER),
    ("DELETE", "/api/people/{user_id}"): (None, OWNER),
    ("GET", "/api/keys"): (None, SIGNED_IN),
    ("POST", "/api/keys"): ({"name": "k", "brand_id": 1}, MANAGERS),
    ("DELETE", "/api/keys/{key_id}"): (None, only("manager", other=404)),
    ("GET", "/api/platforms"): (None, SIGNED_IN),
    ("GET", "/api/settings"): (None, SIGNED_IN),
    ("PUT", "/api/settings"): ({}, OWNER),
    ("GET", "/api/brands"): (None, SIGNED_IN),
    ("POST", "/api/brands"): ({"name": "New"}, OWNER),
    ("PUT", "/api/brands/{brand_id}"): ({"name": "New"}, MANAGERS),
    ("DELETE", "/api/brands/{brand_id}"): (None, OWNER),
    ("PUT", "/api/brands/{brand_id}/slots"): ({"slots": []}, MANAGERS),
    ("GET", "/api/brands/{brand_id}/settings"): (None, MANAGERS),
    ("PUT", "/api/brands/{brand_id}/settings"): ({"notify_on": "all"}, MANAGERS),
    ("POST", "/api/brands/{brand_id}/settings/test"): ({}, MANAGERS),
    ("POST", "/api/snippets"): ({"brand_id": 1, "name": "s", "text": "t"}, MEMBER),
    ("DELETE", "/api/snippets/{snippet_id}"): (None, MEMBER),
    ("GET", "/api/accounts"): (None, SIGNED_IN),
    ("POST", "/api/accounts"): ({"brand_id": 1, "platform": "fake", "label": "l", "secrets": {"token": "abcdef"}}, MANAGERS),
    ("PATCH", "/api/accounts/{account_id}"): ({"label": "New"}, MANAGERS),
    ("DELETE", "/api/accounts/{account_id}"): (None, MANAGERS),
    ("POST", "/api/accounts/{account_id}/check"): ({}, MANAGERS),
    ("POST", "/api/accounts/{account_id}/window"): ({}, MANAGERS),
    ("DELETE", "/api/accounts/{account_id}/window"): (None, MANAGERS),
    ("GET", "/api/phone"): (None, OWNER),
    ("PUT", "/api/phone"): ({"address": ""}, OWNER),
    ("GET", "/api/phone/screen"): (None, OWNER),
    ("POST", "/api/phone/touch"): ({"kind": "tap"}, OWNER),
    ("GET", "/api/media"): (None, SIGNED_IN),
    ("POST", "/api/media"): (b"x", SIGNED_IN | {"lonely": 403}),
    ("GET", "/api/media/{media_id}/file"): (None, MEMBER),
    ("GET", "/api/media/{media_id}/thumb"): (None, MEMBER),
    ("PUT", "/api/media/{media_id}/design"): ({"version": 1}, MEMBER),
    ("DELETE", "/api/media/{media_id}"): (None, MEMBER),
    ("GET", "/api/posts"): (None, SIGNED_IN),
    ("GET", "/api/posts/{post_id}"): (None, MEMBER),
    ("POST", "/api/check"): ({"targets": [{"account_id": 1, "post_type": "post"}]}, MEMBER),
    ("POST", "/api/posts"): ({"targets": [{"account_id": 1, "post_type": "post"}]}, MEMBER),
    ("PUT", "/api/posts/{post_id}"): ({"targets": [{"account_id": 1, "post_type": "post"}]}, MEMBER),
    ("POST", "/api/posts/{post_id}/move"): ({"scheduled_at": "2100-01-01T10:00"}, MEMBER),
    ("POST", "/api/posts/{post_id}/duplicate"): ({}, MEMBER),
    ("DELETE", "/api/posts/{post_id}"): (None, MEMBER),
    ("GET", "/api/targets/{target_id}/log"): (None, MEMBER),
    ("POST", "/api/targets/{target_id}/retry"): ({}, MEMBER),
    ("POST", "/api/targets/{target_id}/cancel"): ({}, MEMBER),
    ("POST", "/api/targets/{target_id}/confirm"): ({"posted": True}, MEMBER),
    ("POST", "/api/targets/{target_id}/{mode}"): ({}, MANAGERS),
    ("GET", "/api/shots/{name}"): (None, MEMBER),
    ("GET", "/api/events"): (None, None),  # it never ends, so it has tests of its own
}


@pytest.fixture
async def office(client, config, fake):
    """Two projects. The owner has made something of every kind in the first one, and the stranger works in the second one."""
    second = (await ok(client.post("/api/brands", json={"name": "Second"})))["id"]
    account = await add_account(client, platform="web")
    other = await add_account(client, label="Other", brand_id=second)
    media = client.db.insert("media", name="a.jpg", file="a.jpg", kind="image", mime="image/jpeg", size=1, sha256="", brand_id=1, created_at="now")
    client.config = config
    (config.media_dir / "a.jpg").write_bytes(b"picture")
    (config.shots_dir / SHOT).write_bytes(b"picture")
    post = await ok(client.post("/api/posts", json=body(account, action="schedule", scheduled_at=at(hours=1), media=[media])))
    target = post["targets"][0]["id"]
    client.db.insert("log", target_id=target, at="now", level="info", message="m", shot=SHOT)
    snippet = client.db.insert("snippets", brand_id=1, name="s", text="t")
    key, _ = ApiKeys(client.db).create("k", 1, 1)
    cookies = {
        "owner": client.cookies[COOKIE], "manager": sign_in(client.db, "Manager", False, {1: "manager"}), "editor": sign_in(client.db, "Editor", False, {1: "editor"}),
        "stranger": sign_in(client.db, "Stranger", False, {second: "manager"}), "lonely": sign_in(client.db, "Lonely", False), "nobody": "",
    }
    numbers = {
        "brand_id": 1, "account_id": account, "media_id": media, "post_id": post["id"], "target_id": target, "snippet_id": snippet, "key_id": key,
        "user_id": 5, "name": SHOT, "mode": "assist", "token": "x",
    }

    async def ask(who: str, method: str, path: str, sent=None, **more):
        client.cookies.clear()
        if cookies[who]:
            client.cookies.set(COOKIE, cookies[who])
        part = {"content": sent} if isinstance(sent, bytes) else {} if sent is None else {"json": sent}
        return await client.request(method, path.format(**numbers), **part, **more)

    yield SimpleNamespace(client=client, db=client.db, ask=ask, cookies=cookies, second=second, other=other, **numbers)


# These have their own files, with a table of the same kind: tests/test_live.py, test_checkup.py and test_backup.py
ELSEWHERE = {
    (method, path) for method, path in (
        ("GET", "/api/live"), ("POST", "/api/live"), ("PUT", "/api/live"), ("POST", "/api/live/now"), ("POST", "/api/live/twitch"),
        ("DELETE", "/api/live/twitch"), ("POST", "/api/live/script"), ("GET", "/api/checkup"), ("POST", "/api/checkup"), ("DELETE", "/api/checkup"),
        ("GET", "/api/backup"), ("POST", "/api/backup"), ("GET", "/api/backup/{token}"), ("POST", "/api/backup/before"), ("DELETE", "/api/backup/before"),
        ("POST", "/api/restore"), ("POST", "/api/restore/now"),
    )
}


async def test_no_address_is_missing_in_the_table(client):
    found = addresses(client.app)
    assert found == set(TABLE) | ELSEWHERE
    assert found >= MEMBERS | OPEN  # nothing is opened for members that does not exist any more


@pytest.mark.parametrize(("method", "path"), [row for row, (_, who) in TABLE.items() if who], ids=lambda part: part.replace("/api/", ""))
async def test_the_table(office, monkeypatch, method, path):
    sent, expected = TABLE[method, path]
    monkeypatch.setattr(type(office.client.app.state.browsers), "locked", property(lambda _self: True))
    before = sqlite3.connect(":memory:")
    office.db._con.backup(before)
    for who in WHO:
        before.backup(office.db._con)  # as if nobody had asked before
        reply = await office.ask(who, method, path, sent, params={"name": "a.jpg"} if (method, path) == ("POST", "/api/media") else None)
        if expected[who]:
            assert reply.status_code == expected[who], (who, reply.text)
        else:
            assert reply.status_code not in (401, 403, 404), (who, reply.status_code, reply.text)
        if who not in ("owner", "manager", "editor") and path != "/api/platforms":
            assert reply.content != b"picture" and "Main" not in reply.text


async def test_lists_only_hold_what_is_mine(office):
    office.db.insert("media", name="b.jpg", file="b.jpg", kind="image", mime="image/jpeg", size=1, sha256="", brand_id=office.second, created_at="now")
    lists = {"brands": {1}, "accounts": {office.account_id}, "posts": {office.post_id}, "media": {office.media_id}, "keys": {office.key_id}}
    for path, mine in ((f"/api/{name}", numbers) for name, numbers in lists.items()):
        everything = {item["id"] for item in (await office.ask("owner", "GET", path)).json()}
        for who in ("manager", "editor"):
            assert {item["id"] for item in (await office.ask(who, "GET", path)).json()} == (set() if (who, path) == ("editor", "/api/keys") else mine), (who, path)
        assert {item["id"] for item in (await office.ask("stranger", "GET", path)).json()} == everything - mine, path
        assert (await office.ask("lonely", "GET", path)).json() == []
    assert (await office.ask("stranger", "GET", f"/api/media?ids={office.media_id}")).json() == []


async def test_nothing_of_another_project_gets_into_a_post(office):
    """Not by its number either, and not as a copy, a draft or a check."""
    mine = {"account_id": office.other, "post_type": "post"}
    for part, code in (
        ({"targets": [mine, {"account_id": office.account_id, "post_type": "post"}]}, 404), ({"brand_id": 1}, 404),
        ({"media": [office.media_id], "targets": [mine]}, 404),
        ({"targets": [{**mine, "options": {"media": [office.media_id]}}]}, 404), ({"targets": [{**mine, "options": {"cover": office.media_id}}]}, 404),
        ({"targets": [mine]}, 200),
    ):
        for path in ("/api/posts", "/api/check"):
            if (path, part) != ("/api/check", {"brand_id": 1}):
                assert (await office.ask("stranger", "POST", path, {"text": "x", **part})).status_code == code, (path, part)
    assert (await office.ask("stranger", "PATCH", f"/api/accounts/{office.other}", {"brand_id": 1})).status_code == 404
    assert (await office.ask("manager", "PATCH", f"/api/accounts/{office.account_id}", {"brand_id": office.second})).status_code == 404


@pytest.mark.parametrize("used", ["media", "cover"])
async def test_a_file_that_two_projects_use(office, used):
    """The owner puts a picture of the first project into a post of the second one. Its members see it, but cannot delete it."""
    target = {"account_id": office.other, "post_type": "post", "options": {"cover": office.media_id} if used == "cover" else {}}
    post = {"brand_id": office.second, "text": "x", "media": [office.media_id] if used == "media" else [], "targets": [target]}
    made = (await office.ask("owner", "POST", "/api/posts", post)).json()
    assert (await office.ask("stranger", "GET", "/api/media/{media_id}/file")).status_code == 200
    assert (await office.ask("stranger", "DELETE", "/api/media/{media_id}")).status_code == 403
    assert (await office.ask("stranger", "PUT", "/api/media/{media_id}/design", {"version": 1})).status_code == 403
    await office.ask("owner", "DELETE", f"/api/posts/{made['id']}")
    assert (await office.ask("stranger", "GET", "/api/media/{media_id}/file")).status_code == 404


async def test_a_post_with_an_account_of_a_project_that_is_not_mine(office):
    """The account has moved to the other project. The post stays, but only somebody of both may start it."""
    office.db.update("accounts", office.account_id, brand_id=office.second)
    assert (await office.ask("editor", "GET", "/api/posts/{post_id}")).status_code == 200
    for who in ("editor", "stranger"):
        assert (await office.ask(who, "POST", "/api/targets/{target_id}/retry", {})).status_code == 404
        assert (await office.ask(who, "GET", "/api/targets/{target_id}/log")).status_code == 404


async def test_only_a_manager_lets_an_account_post_by_itself(office):
    """“I press the button” protects the account. An editor must not get around it with an option of the post."""
    office.db.update("accounts", office.account_id, options={"mode": "assist"})
    post = body(office.account_id, action="draft")
    post["targets"][0]["options"] = {"mode": "auto"}
    for method, path in (("POST", "/api/posts"), ("PUT", "/api/posts/{post_id}")):
        assert (await office.ask("editor", method, path, post)).status_code == 403
    assert (await office.ask("manager", "POST", "/api/posts", post)).status_code == 200


async def test_the_phone_belongs_to_the_owner(office):
    """Whoever could enter an address could look at every phone that was ever connected here."""
    office.db.set_setting("phone_address", "192.168.1.20:5555")
    office.db.update("accounts", office.account_id, options={"phone": "192.168.1.30:5555"})
    await office.ask("manager", "PATCH", "/api/accounts/{account_id}", {"options": {"phone": "192.168.1.20:5555", "x": "1"}})
    assert office.db.one("SELECT options FROM accounts WHERE id=?", office.account_id)["options"] == {"x": "1", "phone": "192.168.1.30:5555"}
    [shown] = (await office.ask("manager", "GET", "/api/accounts")).json()
    assert shown["options"] == {"x": "1"}
    made = (await office.ask("manager", "POST", "/api/accounts", {**TABLE["POST", "/api/accounts"][0], "options": {"phone": "192.168.1.20:5555"}})).json()
    phone = office.client.publisher.phone
    assert phone.of(made["id"]).address == "" and phone.of(0).address == "192.168.1.20:5555"
    alone = (await office.ask("owner", "POST", "/api/brands", {"name": "Mine"})).json()["id"]
    office.db.update("accounts", made["id"], brand_id=alone)
    assert phone.of(made["id"]).address == "192.168.1.20:5555"  # nobody else works in this project
    office.db.update("accounts", made["id"], brand_id=office.second)
    await office.ask("stranger", "PUT", f"/api/brands/{office.second}", {"name": "Second", "phone": True})
    assert phone.of(made["id"]).address == ""
    await office.ask("owner", "PUT", f"/api/brands/{office.second}", {"name": "Second", "phone": True})
    assert phone.of(made["id"]).address == "192.168.1.20:5555"


async def test_no_messages_into_the_network_of_the_owner(office, monkeypatch):
    path = "/api/brands/1/settings"
    for address in ("http://127.0.0.1:8420/x", "http://192.168.1.1/", "http://[::1]/", "https://localhost/x", "http://10.0.0.5:5000/a", "http://169.254.169.254/"):
        assert (await office.ask("manager", "PUT", path, {"notify_url": address})).status_code == 422, address
        assert (await office.ask("owner", "PUT", path, {"notify_url": address})).status_code == 200, address
    monkeypatch.setattr("castwerk.publisher.socket.getaddrinfo", lambda *_: [(0, 0, 0, "", ("93.184.215.14", 0)), (0, 0, 0, "", ("10.0.0.1", 0))])
    assert not public_address("https://both.example")  # one of its addresses is at home
    monkeypatch.setattr("castwerk.publisher.socket.getaddrinfo", lambda *_: [(0, 0, 0, "", ("93.184.215.14", 0))])
    assert (await office.ask("manager", "PUT", path, {"notify_url": "https://ntfy.example/x"})).status_code == 200


# ---------------------------------------------------------------- windows


async def test_windows_take_the_rules_of_the_container(office, monkeypatch):
    """Without them, whoever sits in front of a window could read the files of Castwerk."""
    opened = []

    async def open_for_human(account_id, _url):
        opened.append(account_id)

    browsers = office.client.app.state.browsers
    monkeypatch.setattr(browsers, "open_for_human", open_for_human)
    path = "/api/accounts/{account_id}/window"
    monkeypatch.setattr(type(browsers), "locked", property(lambda _self: False))
    refusal = await office.ask("manager", "POST", path, {})
    assert refusal.status_code == 403 and "container" in refusal.text and not opened
    assert (await office.ask("owner", "POST", path, {})).status_code == 200
    monkeypatch.setattr(type(browsers), "locked", property(lambda _self: True))
    assert (await office.ask("manager", "POST", path, {})).status_code == 200
    assert (await office.ask("editor", "POST", path, {})).status_code == 403 and len(opened) == 2


@pytest.mark.parametrize(("who", "locked", "gets_in"), [
    ("owner", False, True), ("manager", True, True), ("manager", False, False), ("editor", True, False), ("stranger", True, False), ("lonely", True, False),
    ("nobody", True, False),
])
async def test_the_screen_of_a_window(office, tmp_path_factory, monkeypatch, who, locked, gets_in):
    path = tmp_path_factory.mktemp("s") / "vnc"

    async def screen(reader, writer):
        writer.write(b"the screen")
        await reader.read(1)
        writer.close()

    server = await asyncio.start_unix_server(screen, path)
    browsers = office.client.app.state.browsers
    monkeypatch.setattr(type(browsers), "locked", property(lambda _self: locked))
    browsers.sessions[office.account_id] = SimpleNamespace(alive=True, vnc=path, processes=[], touched=0.0, expected=0)
    try:
        async with listening(office.client.app) as port:
            window = SimpleNamespace(url=f"ws://127.0.0.1:{port}/api/accounts/{office.account_id}/screen")
            try:
                async with connect(window, office.cookies[who] or None, f"http://127.0.0.1:{port}") as socket:
                    assert await asyncio.wait_for(socket.recv(), 30) == b"the screen" and gets_in
            except websockets.InvalidStatus:
                assert not gets_in
    finally:
        server.close()
        browsers.sessions.clear()


# ---------------------------------------------------------------- events


async def test_events_of_other_projects_are_not_told(office):
    """An event only holds a number, but even that is none of their business."""
    async with listening(office.client.app) as port, httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as browser:
        found: dict[str, list] = {}

        async def follow(who: str) -> None:
            async with browser.stream("GET", "/api/events", cookies={COOKIE: office.cookies[who]}) as reply:
                async for line in reply.aiter_lines():
                    if line.startswith("data: "):
                        event = json.loads(line[6:])
                        if event["kind"] in ("target", "posts", "end"):
                            found.setdefault(who, []).append(event["kind"])
                        if event["kind"] == "end":
                            return

        tasks = [asyncio.create_task(follow(who)) for who in ("owner", "editor", "stranger")]
        bus = office.client.publisher.bus
        async with asyncio.timeout(30):
            while len(bus._listeners) < len(tasks):
                await asyncio.sleep(0.02)
        bus.send("target", target=office.target_id)
        bus.send("posts")
        bus.send("end")
        await asyncio.wait_for(asyncio.gather(*tasks), 30)
        assert found == {"owner": ["target", "posts", "end"], "editor": ["target", "posts", "end"], "stranger": ["posts", "end"]}


# ---------------------------------------------------------------- people come and go


async def test_an_invitation(office):
    made = (await office.ask("owner", "POST", "/api/people", {"name": "Anna", "projects": {"1": "editor"}})).json()
    [anna] = [person for person in (await office.ask("owner", "GET", "/api/people")).json() if person["name"] == "Anna"]
    assert anna["invited"] and anna["link_open"] and anna["projects"] == {"1": "editor"} and made["token"] not in json.dumps(office.db.all("SELECT * FROM users"))
    assert (await office.ask("nobody", "POST", "/api/join", {"token": made["token"]})).json() == {"name": "Anna", "ok": False}
    await refused(office.ask("nobody", "POST", "/api/join", {"token": made["token"], "password": "short"}), 422, "at least 10")
    joined = await office.ask("nobody", "POST", "/api/join", {"token": made["token"], "password": PASSWORD})
    assert joined.json() == {"name": "Anna", "ok": True} and COOKIE in joined.headers["set-cookie"]
    state = (await office.client.get("/api/state")).json()
    assert state["me"] == {"id": made["id"], "name": "Anna", "owner": False, "projects": {"1": "editor"}} and state["names"]
    await refused(office.ask("nobody", "POST", "/api/join", {"token": made["token"], "password": "a second password"}), 404, "does not work any more")
    await ok(office.ask("nobody", "POST", "/api/login", {"name": " anna ", "password": PASSWORD}))
    for name, password in (("Anna", "wrong password"), ("Nobody", PASSWORD), ("", PASSWORD)):
        await refused(office.ask("nobody", "POST", "/api/login", {"name": name, "password": password}), 401, "wrong name or password")


async def test_a_lost_password_and_an_old_link(office):
    first = (await office.ask("owner", "POST", "/api/people/3/invite", {})).json()["token"]
    second = (await office.ask("owner", "POST", "/api/people/3/invite", {})).json()["token"]
    assert (await office.ask("editor", "GET", "/api/brands")).status_code == 200  # until it is used, nothing changes
    await refused(office.ask("nobody", "POST", "/api/join", {"token": first}), 404, "")
    await ok(office.ask("nobody", "POST", "/api/join", {"token": second, "password": "a new password"}))
    assert (await office.ask("editor", "GET", "/api/brands")).status_code == 401  # whoever was signed in with the old one
    third = (await office.ask("owner", "POST", "/api/people/3/invite", {})).json()["token"]
    office.db.run("UPDATE users SET invite_expires=? WHERE id=3", at(seconds=-1))
    await refused(office.ask("nobody", "POST", "/api/join", {"token": third}), 404, "")


async def test_whoever_is_removed_has_nothing_left(office):
    """No open page, no key, no script in OBS."""
    key = (await office.ask("manager", "POST", "/api/keys", {"name": "mine", "brand_id": 1})).json()["key"]
    script = httpx.AsyncClient(transport=office.client._transport, base_url="http://castwerk.local", headers={"Authorization": f"Bearer {key}"})
    assert len((await script.get("/api/posts")).json()) == 1
    assert (await office.ask("owner", "DELETE", "/api/people/2")).status_code == 200
    assert (await office.ask("manager", "GET", "/api/posts")).status_code == 401 and (await script.get("/api/posts")).status_code == 401
    assert (await office.ask("owner", "GET", "/api/posts/{post_id}")).status_code == 200


async def test_another_role_counts_at_once(office):
    key = (await office.ask("manager", "POST", "/api/keys", {"name": "mine", "brand_id": 1})).json()["id"]
    await office.ask("owner", "PUT", "/api/people/2", {"name": "Manager", "projects": {"1": "editor"}})
    assert (await office.ask("manager", "PATCH", "/api/accounts/{account_id}", {"label": "x"})).status_code == 403
    assert not office.db.one("SELECT id FROM api_keys WHERE id=?", key) and office.db.one("SELECT id FROM api_keys WHERE id=?", office.key_id)
    await office.ask("owner", "PUT", "/api/people/2", {"name": "Manager", "projects": {}})
    assert (await office.ask("manager", "GET", "/api/posts/{post_id}")).status_code == 404


async def test_a_key_stays_in_its_project(office):
    key = (await office.ask("stranger", "POST", "/api/keys", {"name": "k"})).json()["key"]
    script = httpx.AsyncClient(transport=office.client._transport, base_url="http://castwerk.local", headers={"Authorization": f"Bearer {key}"})
    assert [item["id"] for item in (await script.get("/api/accounts")).json()] == [office.other]
    assert (await script.get(f"/api/posts/{office.post_id}")).status_code == 404 and (await script.get(f"/api/media/{office.media_id}/file")).status_code == 404
    assert (await script.post("/api/posts", json=body(office.account_id))).status_code == 404
    post = await ok(script.post("/api/posts", json={**body(office.other, action="draft"), "brand_id": office.second}, headers={"Idempotency-Key": "today"}))
    assert post["brand_id"] == office.second and post["made_by"] == "Stranger"
    mine = await ok(office.ask("editor", "POST", "/api/posts", body(office.account_id, action="draft"), headers={"Idempotency-Key": "today"}))
    assert mine["id"] != post["id"] and mine["made_by"] == "Editor"  # two scripts may choose the same key
    old = office.db.insert("api_keys", name="old", token_hash=ApiKeys._hash("cwk_old"), ending="x", user_id=1, created_at="now")
    script.headers["Authorization"] = "Bearer cwk_old"
    assert len((await script.get("/api/accounts")).json()) == 2 and (await script.put("/api/settings", json={})).status_code == 403 and old


async def test_there_is_always_an_owner(office):
    await refused(office.ask("owner", "PUT", "/api/people/1", {"name": "Owner", "owner": False}), 409, "at least one owner")
    await refused(office.ask("owner", "DELETE", "/api/people/1"), 409, "remove yourself")
    invited = (await office.ask("owner", "POST", "/api/people", {"name": "Second owner", "owner": True})).json()
    await refused(office.ask("owner", "PUT", "/api/people/1", {"name": "Owner", "owner": False}), 409, "at least one owner")  # nobody knows whether they ever come
    await ok(office.ask("nobody", "POST", "/api/join", {"token": invited["token"], "password": PASSWORD}))
    office.cookies["owner"] = office.client.cookies[COOKIE]
    assert (await office.ask("owner", "DELETE", "/api/people/1")).status_code == 200
    await refused(office.ask("owner", "POST", "/api/people", {"name": "EDITOR"}), 409, "this name")
    assert (await office.ask("editor", "PUT", "/api/me", {"name": "manager"})).status_code == 409
    await ok(office.ask("editor", "PUT", "/api/me", {"name": "Mia", "language": "de"}))
    state = (await office.ask("editor", "GET", "/api/state")).json()
    assert state["me"]["name"] == "Mia" and state["me"]["projects"] == {"1": "editor"} and state["language"] == "de"


async def test_the_password_from_outside_is_the_one_of_the_first_owner(config, fake):
    config.password = "from the outside"
    async with running(config) as client:
        await ok(client.post("/api/login", json={"password": "from the outside"}))
        token = (await ok(client.post("/api/people", json={"name": "Anna", "projects": {"1": "editor"}})))["token"]
        await refused(client.post("/api/password", json={"current": "from the outside", "password": "another password"}), 409, "CASTWERK_PASSWORD")
        await refused(client.post("/api/people/1/invite", json={}), 409, "CASTWERK_PASSWORD")
        mine = People(client.db).invite(1)  # from before it was set
        await refused(client.post("/api/join", json={"token": mine, "password": "another password"}), 409, "CASTWERK_PASSWORD")
        await ok(client.post("/api/join", json={"token": token, "password": PASSWORD}))
    config.password = "a different one now"
    async with running(config) as client:
        await ok(client.post("/api/login", json={"name": "Anna", "password": PASSWORD}))  # the others keep theirs
        await ok(client.post("/api/login", json={"name": "Owner", "password": "a different one now"}))


async def test_a_name_that_does_not_exist_takes_as_long(client, monkeypatch):
    asked = []
    monkeypatch.setattr(people_module, "check_password", lambda _given, stored: asked.append(stored) or False)
    people = People(client.db)
    people.sign_in("Owner", "x"), people.sign_in("Nobody", "x")
    assert len(asked) == 2


# ---------------------------------------------------------------- an installation from before


def test_an_older_installation_keeps_everything(tmp_path):
    """Whoever was alone becomes the owner, with the same password, and nobody is signed out."""
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    for number, step in enumerate(db_module.SCHEMA[: db_module.PEOPLE - 1], start=1):
        con.executescript(f"BEGIN;{step};PRAGMA user_version={number};COMMIT;")
    con.executescript("""
        INSERT INTO settings VALUES ('password', '"salt:hash"'), ('language', '"de"'), ('notify_url', '"https://ntfy.example/x"'), ('timezone', '"UTC"'),
            ('live_delay', '5'), ('live_memory', '{"fired": "2026-01-01T00:00:00Z"}'), ('twitch', '"sealed"');
        INSERT INTO sessions VALUES ('t', 'now', '2999-01-01T00:00:00Z');
        INSERT INTO brands(id, name, created_at) VALUES (1, 'A', 'now'), (2, 'B', 'now');
        INSERT INTO accounts(id, brand_id, platform, label, created_at) VALUES (1, 2, 'x', 'X', 'now');
        INSERT INTO media(id, name, file, kind, mime, size, sha256, created_at) VALUES
            (1, 'a', 'a', 'image', 'x', 1, '', 'now'), (2, 'b', 'b', 'image', 'x', 1, '', 'now'), (3, 'c', 'c', 'image', 'x', 1, '', 'now');
        INSERT INTO posts(id, brand_id, media, status, created_at, updated_at, timezone) VALUES (1, 2, '[1]', 'live', 'now', 'now', 'UTC');
        INSERT INTO targets(post_id, account_id, post_type, options) VALUES (1, 1, 'post', '{"media": [2]}');
        INSERT INTO api_keys(name, token_hash, ending, created_at) VALUES ('k', 'h', 'x', 'now');
    """)
    con.close()
    db = Database(path)
    [owner] = db.all("SELECT * FROM users")
    assert (owner["id"], owner["password"], owner["owner"], owner["language"]) == (1, "salt:hash", 1, "de")
    assert db.one("SELECT user_id FROM sessions")["user_id"] == 1 and db.one("SELECT user_id, brand_id FROM api_keys") == {"user_id": 1, "brand_id": None}
    assert [row["brand_id"] for row in db.all("SELECT brand_id FROM media ORDER BY id")] == [2, 2, None]
    for brand in (1, 2):
        settings = db.of(brand)
        assert (settings.setting("notify_url"), settings.setting("live_delay")) == ("https://ntfy.example/x", 5)
        assert settings.setting("live_memory")["fired"] == "2026-01-01T00:00:00Z"
    assert db.setting("twitch") == "sealed" and all(db.of(brand).setting("twitch_shared") and db.of(brand).setting("twitch") is None for brand in (1, 2))
    assert db.one("SELECT created_by, released_by FROM posts") == {"created_by": 1, "released_by": 1}
    assert db.of(1).setting("notify_by") == db.of(2).setting("notify_by") == 1  # so the messages stop when this person goes
    assert db.setting("password") is None and db.setting("timezone") == "UTC"
    # Some tables were copied on the way. Everything that belongs to them is still there, and still belongs to them.
    assert db.all("PRAGMA foreign_key_check") == [] and db.one("PRAGMA foreign_keys")["foreign_keys"] == 1
    fresh = Database(tmp_path / "fresh.db")
    things = "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    assert db.all(things) == fresh.all(things) and len(fresh.all("SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")) > 3
    fresh.close()
    with pytest.raises(sqlite3.IntegrityError):
        db.insert("accounts", brand_id=99, platform="x", label="X", created_at="now")
    db.run("DELETE FROM accounts")
    assert db.all("SELECT id FROM targets") == [] and db.insert("accounts", brand_id=1, platform="x", label="Y", created_at="now") == 2
    db.close()


def test_the_owner_has_a_name_in_their_language(tmp_path):
    for language, name in (("de", "Admin"), ("en", "Owner"), ("", "Owner")):
        path = tmp_path / f"{language or 'none'}.db"
        with sqlite3.connect(path) as con:
            for number, step in enumerate(db_module.SCHEMA[: db_module.PEOPLE - 1], start=1):
                con.executescript(f"BEGIN;{step};PRAGMA user_version={number};COMMIT;")
            con.execute("INSERT INTO settings VALUES ('password', '\"a:b\"'), ('language', ?)", (json.dumps(language),))
        con.close()
        db = Database(path)
        assert db.one("SELECT name FROM users")["name"] == name
        db.close()


def test_an_installation_that_was_never_used(tmp_path):
    db = Database(tmp_path / "new.db")
    assert not People(db).exist() and db.all("SELECT * FROM brand_settings") == []
    db.close()


# ---------------------------------------------------------------- what the reviews have found


async def test_no_number_is_given_twice(office):
    """What still waits for something that was deleted must not mean something new, which may belong to another project."""
    made = {
        "brands": {"name": "x"}, "accounts": {"brand_id": 1, "platform": "x", "label": "x"}, "users": {"name": "x"},
        "snippets": {"brand_id": 1, "name": "x", "text": "x"},
        "posts": {"brand_id": 1, "updated_at": "now", "timezone": "UTC"}, "targets": {"post_id": office.post_id, "account_id": office.account_id, "post_type": "post"},
        "media": {"name": "x", "file": "x", "kind": "image", "mime": "x", "size": 1, "sha256": ""}, "api_keys": {"name": "x", "token_hash": "x", "ending": "x"},
    }
    for table, values in made.items():
        values |= {"created_at": "now"} if table not in ("snippets", "targets") else {}
        first = office.db.insert(table, **values)
        office.db.run(f"DELETE FROM {table} WHERE id=?", first)
        assert office.db.insert(table, **values) == first + 1, table


async def test_my_own_sign_in_does_not_forgive_wrong_ones(office):
    """Otherwise somebody could guess the password of the owner for as long as they like."""
    office.db.run("UPDATE users SET password=(SELECT password FROM users WHERE id=1) WHERE id=3")
    codes = []
    for number in range(12):
        name, password = ("Editor", PASSWORD) if number % 3 == 2 else ("Owner", f"guess {number}")
        codes.append((await office.ask("nobody", "POST", "/api/login", {"name": name, "password": password})).status_code)
    assert codes == [401, 401, 200, 401, 401, 200, 401, 401, 200, 401, 401, 429]


async def test_the_first_owner_is_somebody_who_can_sign_in(office):
    office.db.insert("users", name="Never came", owner=1, created_at="now")
    office.db.insert("users", name="Carla", owner=1, password="x:y", created_at="now")
    office.db.run("DELETE FROM users WHERE id=1")
    assert People(office.db).first_owner()["name"] == "Carla"


async def test_moving_a_post_starts_nothing_in_another_project(office):
    """The account of this post has moved to a project that the editor is not in."""
    missed = office.db.insert("targets", post_id=office.post_id, account_id=office.account_id, post_type="post", status="failed", error="no")
    foreign = office.db.insert("targets", post_id=office.post_id, account_id=office.other, post_type="post", status="failed", error="no")
    assert (await office.ask("editor", "POST", "/api/posts/{post_id}/move", {"scheduled_at": "2100-01-01T10:00"})).status_code == 200
    status = {row["id"]: row["status"] for row in office.db.all("SELECT id, status FROM targets")}
    assert (status[office.target_id], status[missed], status[foreign]) == ("queued", "queued", "failed")
    await office.ask("owner", "POST", "/api/posts/{post_id}/move", {"scheduled_at": "2100-01-02T10:00"})
    assert office.db.one("SELECT status FROM targets WHERE id=?", foreign)["status"] == "queued"


async def test_a_file_of_another_project_says_what_to_do(office):
    post = {"text": "x", "media": [office.media_id], "targets": [{"account_id": office.other, "post_type": "post"}]}
    for path in ("/api/posts", "/api/check"):
        await refused(office.ask("stranger", "POST", path, post), 404, "a file of this post belongs to another project")


async def test_the_picture_in_the_background(office):
    """Whoever may change a picture needs what is behind it. But nobody gets to see a file by naming its number."""
    mine = office.db.insert("media", name="b.jpg", file="b.jpg", kind="image", mime="image/jpeg", size=1, sha256="", brand_id=office.second, created_at="now")
    path, behind = f"/api/media/{mine}/design", {"version": 1, "picture": office.media_id}
    for number, code in ((office.media_id, 404), (99, 404), (float(office.media_id), 422), (str(office.media_id), 422), ([office.media_id], 422), (True, 422), (0, 200)):
        assert (await office.ask("stranger", "PUT", path, {"version": 1, "picture": number})).status_code == code, number
        assert (await office.ask("stranger", "GET", "/api/media/{media_id}/file")).status_code == 404
    assert (await office.ask("owner", "PUT", path, behind)).status_code == 200
    assert (await office.ask("stranger", "GET", "/api/media/{media_id}/file")).status_code == 200
    assert [item["id"] for item in (await office.ask("stranger", "GET", f"/api/media?ids={office.media_id}")).json()] == [office.media_id]
    assert (await office.ask("stranger", "PUT", path, behind)).status_code == 200  # to change a word and save it again
    assert (await office.ask("stranger", "DELETE", "/api/media/{media_id}")).status_code == 403
    assert (await office.ask("lonely", "GET", "/api/media/{media_id}/file")).status_code == 404


async def test_messages_follow_whoever_has_entered_the_address(office, monkeypatch):
    sent, home = [], set()

    async def send(address, text):
        sent.append((address, text))
        return ""

    monkeypatch.setattr("castwerk.publisher.send_notification", send)
    monkeypatch.setattr("castwerk.publisher.socket.getaddrinfo", lambda host, *_: [(0, 0, 0, "", ("10.0.0.1" if host in home else "93.184.215.14", 0))])
    path, german = "/api/brands/1/settings", {"X-Castwerk-Language": "de"}
    await ok(office.ask("manager", "PUT", path, {"notify_url": "https://ntfy.example/x"}))
    await ok(office.ask("manager", "POST", f"{path}/test", {}, headers=german))
    await ok(office.ask("manager", "PUT", "/api/me", {"language": "de"}))
    await ok(office.ask("owner", "POST", f"{path}/test", {}))
    assert [text.split(".")[0] for _, text in sent] == ["Castwerk can reach you", "Castwerk kann dich erreichen"]
    home.add("ntfy.example")  # later the name points to the network at home
    await refused(office.ask("owner", "POST", f"{path}/test", {}), 502, "network at home")
    await ok(office.ask("manager", "PUT", path, {"notify_url": "https://ntfy.example/x", "notify_on": "all"}))  # the same address is no news
    assert len(sent) == 2
    await ok(office.ask("owner", "PUT", path, {"notify_url": "http://10.0.0.1/x"}))
    shown = await ok(office.ask("manager", "GET", path))
    assert shown == {"notify_url": "", "notify_on": "all", "notify_by": "Owner"}  # other projects may use the same one
    assert await ok(office.ask("manager", "PUT", path, {**shown, "notify_on": "problems"})) == {**shown, "notify_on": "problems"}  # and it stays
    await ok(office.ask("manager", "POST", f"{path}/test", {}))
    assert sent[-1][0] == "http://10.0.0.1/x"


@pytest.mark.parametrize("change", ["remove", "take the project", "make an editor", "make an owner"])
async def test_messages_stop_with_the_manager_who_has_entered_the_address(office, monkeypatch, change):
    """It is their own address, and what it hears of the project is none of their business any more."""
    sent = []

    async def send(address, text):
        sent.append(text)
        return ""

    monkeypatch.setattr("castwerk.publisher.send_notification", send)
    monkeypatch.setattr("castwerk.publisher.socket.getaddrinfo", lambda *_: [(0, 0, 0, "", ("93.184.215.14", 0))])
    path, publisher = "/api/brands/1/settings", office.client.publisher
    await ok(office.ask("manager", "PUT", path, {"notify_url": "https://ntfy.example/x", "notify_on": "all"}))
    publisher.tell(1, "before")
    if change == "remove":
        await ok(office.ask("owner", "DELETE", "/api/people/2"))
    else:
        projects = {"1": "editor"} if change == "make an editor" else {}
        await ok(office.ask("owner", "PUT", "/api/people/2", {"name": "Manager", "owner": change == "make an owner", "projects": projects}))
    publisher.tell(1, "after")
    publisher._notify_soon(office.target_id, "done", "", "")
    await asyncio.gather(*publisher._notices)
    shown = (await ok(office.ask("owner", "GET", path)))["notify_url"]
    if change == "make an owner":
        assert len(sent) == 3 and shown
    else:
        assert sent == ["My project: before"] and shown == ""  # so the owner sees that there is none
        await refused(office.ask("owner", "POST", f"{path}/test", {}), 409, "enter an address first")


@asynccontextmanager
async def held_back(app, method: str, path: str, sent: bytes, headers: dict[str, str]):
    """A request whose last byte does not arrive until the block ends. `answer` is there afterwards."""
    async with listening(app) as port:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        lines = {"Host": f"127.0.0.1:{port}", "Content-Length": str(len(sent)), "X-Castwerk": "1", "Connection": "close", **headers}
        writer.write(f"{method} {path} HTTP/1.1\r\n{''.join(f'{name}: {value}\r\n' for name, value in lines.items())}\r\n".encode() + sent[:-1])
        await writer.drain()
        await asyncio.sleep(0.2)
        held = SimpleNamespace(answer=0)
        yield held
        writer.write(sent[-1:])
        held.answer = int((await asyncio.wait_for(reader.read(), 30)).split()[1])
        writer.close()


@pytest.mark.parametrize(("who", "method", "path", "sent"), [
    ("editor", "POST", "/api/posts", {"text": "late", "brand_id": 1}), ("manager", "POST", "/api/keys", {"name": "late", "brand_id": 1}),
    ("second", "POST", "/api/people", {"name": "Ghost", "owner": True}), ("editor", "POST", "/api/media?name=a.jpg&brand=1", None),
])
@pytest.mark.parametrize("change", ["removed", "no project"])
async def test_a_request_that_was_held_back(office, monkeypatch, who, method, path, sent, change):
    """It begins while somebody still may, and its last byte comes after they were removed."""
    async def probe(_path):
        return {"suffix": ".jpg", "kind": "image", "width": 1, "height": 1, "duration": 0, "has_audio": False}

    monkeypatch.setattr("castwerk.app.probe", probe)
    monkeypatch.setattr("castwerk.app.upright", lambda _path: False)
    office.cookies["second"] = sign_in(office.db, "Second owner", True)
    number = {"manager": 2, "editor": 3, "second": 6}[who]
    count = f"SELECT {' + '.join(f'(SELECT COUNT(*) FROM {table})' for table in ('posts', 'api_keys', 'media'))} + (SELECT COUNT(*) FROM users WHERE name='Ghost') AS n"
    before = office.db.one(count)["n"]
    body, kind = (b"picture", "application/octet-stream") if sent is None else (json.dumps(sent).encode(), "application/json")
    async with held_back(office.client.app, method, path, body, {"Cookie": f"{COOKIE}={office.cookies[who]}", "Content-Type": kind}) as held:
        People(office.db).remove(number) if change == "removed" else People(office.db).change(number, "Somebody", False, {})
    assert held.answer in (401, 403, 404) and office.db.one(count)["n"] == before
    assert sorted(file.name for file in office.client.config.media_dir.iterdir()) == ["a.jpg"]


async def test_a_new_name_brings_no_role_back(office, monkeypatch):
    """The owner takes the project away while the request is on its way."""
    real = People._free

    def meanwhile(self, name, user_id=0):
        if name == "New name":
            office.db.run("DELETE FROM members WHERE user_id=2")
        real(self, name, user_id)

    monkeypatch.setattr(People, "_free", meanwhile)
    await ok(office.ask("manager", "PUT", "/api/me", {"name": "New name"}))
    assert (await office.ask("manager", "GET", "/api/state")).json()["me"]["projects"] == {}


async def test_a_key_is_worth_what_its_maker_is(office):
    """Also one that was made in the very moment in which they lost the role."""
    ones = (1, 1, True), (2, 1, True), (3, 1, False), (4, 1, False), (4, office.second, True), (4, None, False), (1, None, True), (None, None, False)
    for user, brand, works in ones:
        _, token = ApiKeys(office.db).create("k", brand, user)
        reply = await office.client.get("/api/posts", headers={"Authorization": f"Bearer {token}"})
        assert reply.status_code == (200 if works else 401), (user, brand)


async def test_a_sign_in_with_the_old_password(office, monkeypatch):
    """It has read the old password, and while it compares it, somebody chooses a new one to keep them out."""
    real = people_module.check_password

    def slow(given, stored):
        found = real(given, stored)
        if given == PASSWORD:
            office.db.run("UPDATE users SET password='x:y' WHERE id=1")
        return found

    monkeypatch.setattr(people_module, "check_password", slow)
    before = office.db.one("SELECT COUNT(*) AS n FROM sessions")["n"]
    await refused(office.ask("nobody", "POST", "/api/login", {"name": "Owner", "password": PASSWORD}), 401, "wrong name")
    assert office.db.one("SELECT COUNT(*) AS n FROM sessions")["n"] == before


async def test_two_people_with_the_same_link(office):
    token = (await office.ask("owner", "POST", "/api/people/3/invite", {})).json()["token"]
    replies = await asyncio.gather(*(office.client.post("/api/join", json={"token": token, "password": f"password {n} of somebody"}) for n in range(3)))
    assert sorted(reply.status_code for reply in replies) == [200, 404, 404]


async def test_names_that_look_the_same(office):
    """Written in another way, or with something that nobody can see."""
    jose = (await office.ask("owner", "POST", "/api/people", {"name": "Jose\u0301 \u200b"})).json()
    assert office.db.one("SELECT name FROM users WHERE id=?", jose["id"])["name"] == "Jos\u00e9"
    await ok(office.ask("nobody", "POST", "/api/join", {"token": jose["token"], "password": PASSWORD}))
    await ok(office.ask("nobody", "POST", "/api/login", {"name": "JOSE\u0301", "password": PASSWORD}))
    for name in ("Jos\u00e9", "owner\u200c", "Ow\ufe0fner", "Owner\u2800", "O\u115fwner\u3164", "Ow\u180bner", "Owner\U000e0080", "\uff2fwner", " Owner  ", "MANAGER"):
        await refused(office.ask("owner", "POST", "/api/people", {"name": name}), 409, "somebody with this name")
        await refused(office.ask("editor", "PUT", "/api/me", {"name": name}), 409, "somebody with this name")
    for name in ("\u200b", " ", "", "x" * 81):
        assert (await office.ask("editor", "PUT", "/api/me", {"name": name})).status_code == 422, repr(name)


async def test_the_password_from_outside_does_not_move_on(config, fake):
    """Others know it. The next owner has a password of their own, and must not get this one without a word."""
    config.password = "from the outside"
    async with running(config) as client:
        await ok(client.post("/api/login", json={"password": "from the outside"}))
        token = (await ok(client.post("/api/people", json={"name": "Ben", "owner": True})))["token"]
        await ok(client.post("/api/join", json={"token": token, "password": PASSWORD}))
        await ok(client.put("/api/people/1", json={"name": "First", "projects": {"1": "editor"}}))
        await ok(client.post("/api/password", json={"current": PASSWORD, "password": "another password"}))
    async with running(config) as client:
        await refused(client.post("/api/login", json={"name": "Ben", "password": "from the outside"}), 401, "wrong name")
        await ok(client.post("/api/login", json={"name": "Ben", "password": "another password"}))
    config.password = "Ben has forgotten his"
    for _ in range(2):  # with a new one, whoever is the first owner now gets in, also after every restart
        async with running(config) as client:
            await ok(client.post("/api/login", json={"name": "Ben", "password": "Ben has forgotten his"}))
            await ok(client.post("/api/login", json={"name": "First", "password": "from the outside"}))


@pytest.mark.parametrize(("addresses", "blocked"), [
    ([f"2001:db8:1:2::{n:x}" for n in range(1, 13)], True), ([f"2001:db8:1:{n:x}::1" for n in range(1, 13)], False),
    (["203.0.113.7"] * 12, True), ([f"203.0.113.{n}" for n in range(1, 13)], False), ([f"::ffff:203.0.113.{n}" for n in range(1, 13)], False),
])
async def test_an_ipv6_network_counts_as_one(client, config, monkeypatch, addresses, blocked):
    monkeypatch.setattr(people_module, "check_password", lambda *_: False)
    config.secure_cookie = True
    client.cookies.clear()
    codes = [(await client.post("/api/login", json={"password": "x"}, headers={"X-Forwarded-For": address})).status_code for address in addresses]
    assert (429 in codes) == blocked


async def test_file_numbers_that_do_not_exist_yet(office):
    """The next upload would get this number, and whoever has named it before would see the file."""
    mine = {"text": "x", "action": "draft", "brand_id": office.second, "targets": [{"account_id": office.other, "post_type": "post"}]}
    after = office.media_id + 1
    for part in ({"media": [after]}, *({"targets": [{**mine["targets"][0], "options": {"media": [number]}}]} for number in (after, float(after)))):
        for path in ("/api/posts", "/api/check"):
            assert (await office.ask("stranger", "POST", path, {**mine, **part})).status_code in (404, 422), (path, part)
    gone = office.db.insert("media", name="b", file="b", kind="image", mime="image/jpeg", size=1, sha256="", brand_id=office.second, created_at="now")
    office.db.run("DELETE FROM media WHERE id=?", gone)
    assert (await office.ask("stranger", "POST", "/api/posts", {**mine, "media": [gone]})).status_code == 200  # a draft with a file that was deleted


async def test_a_post_stays_in_its_project(office):
    """A script that only sends a new text says nothing about the project."""
    both = sign_in(office.db, "Both", False, {1: "editor", office.second: "editor"})
    office.cookies["both"] = both
    draft = (await office.ask("both", "POST", "/api/posts", {"text": "internal", "brand_id": office.second})).json()
    changed = await ok(office.ask("both", "PUT", f"/api/posts/{draft['id']}", {"text": "still internal"}))
    assert changed["brand_id"] == office.second


async def test_an_editor_does_not_get_around_the_limits(office):
    """A post that went out a moment ago counts for them. Without it, the next one would go out at once."""
    office.db.update("targets", office.target_id, status="done", committed_at=at(hours=-1))
    await refused(office.ask("editor", "DELETE", "/api/posts/{post_id}"), 403, "only a manager of this project")
    office.db.update("targets", office.target_id, committed_at=at(hours=-25))
    copy = (await office.ask("editor", "POST", "/api/posts/{post_id}/duplicate", {})).json()["id"]
    assert (await office.ask("editor", "DELETE", f"/api/posts/{copy}")).status_code == 200
    assert (await office.ask("editor", "DELETE", "/api/posts/{post_id}")).status_code == 200


async def test_a_mode_that_means_nothing_yet(office):
    """The account posts by itself. When a manager changes that later, a post of an editor must not know better."""
    office.db.update("accounts", office.account_id, options={"mode": "auto"})
    post = body(office.account_id, action="draft")
    post["targets"][0]["options"] = {"mode": "auto"}
    for who, options in (("editor", {}), ("manager", {"mode": "auto"})):
        assert (await office.ask(who, "POST", "/api/posts", post)).json()["targets"][0]["options"] == options


async def test_what_happens_at_an_account_that_has_moved(office):
    """The old project keeps its posts, but reads nothing more about the account."""
    news = {"error": "this account was warned", "hint": "look at it", "url": "https://secret.example", "shot": SHOT}
    office.db.update("targets", office.target_id, status="failed", **news)
    office.db.update("accounts", office.account_id, brand_id=office.second)
    for who, seen in (("owner", True), ("editor", False)):
        for path in ("/api/posts/{post_id}", "/api/posts"):
            found = (await office.ask(who, "GET", path)).json()
            [target] = (found[0] if isinstance(found, list) else found)["targets"]
            assert {key: target[key] for key in news} == (news if seen else dict.fromkeys(news, "")), (who, path)


@pytest.mark.parametrize(("author", "goes_out"), [(1, True), (2, False), (3, False), (4, True), (0, False), (99, False)])
async def test_a_planned_post_after_its_account_has_moved(office, monkeypatch, author, goes_out):
    """It only goes out when whoever wrote it may still post to this account."""
    publisher, launched = office.client.publisher, []
    monkeypatch.setattr(publisher, "_launch", lambda *what: launched.append(what))
    office.db.update("accounts", office.account_id, options={"mode": "auto"})
    office.db.update("targets", office.target_id, due_at=at(minutes=-1))
    office.db.update("posts", office.post_id, created_by=1, released_by=author)
    office.db.update("accounts", office.account_id, brand_id=office.second)
    publisher.tick()
    target = office.db.one("SELECT * FROM targets WHERE id=?", office.target_id)
    assert bool(launched) == goes_out and (target["status"] == "failed" and "another project now" in target["error"]) != goes_out


async def test_a_message_about_an_account_that_has_moved(office, monkeypatch):
    sent = []

    async def send(_address, text):
        sent.append(text)
        return ""

    monkeypatch.setattr("castwerk.publisher.send_notification", send)
    monkeypatch.setattr("castwerk.publisher.socket.getaddrinfo", lambda *_: [(0, 0, 0, "", ("93.184.215.14", 0))])
    await ok(office.ask("manager", "PUT", "/api/brands/1/settings", {"notify_url": "https://ntfy.example/x", "notify_on": "all"}))
    office.db.update("accounts", office.account_id, brand_id=office.second, label="Secret client")
    publisher = office.client.publisher
    publisher._notify_soon(office.target_id, "failed", "", "what the page says")
    await asyncio.gather(*publisher._notices)
    await ok(office.ask("owner", "PUT", "/api/brands/1/settings", {"notify_url": "https://ntfy.example/owner"}))
    publisher._notify_soon(office.target_id, "failed", "", "what the page says")
    await asyncio.gather(*publisher._notices)
    assert "Secret client" not in sent[0] and "what the page" not in sent[0] and "another project" in sent[0]
    assert "Secret client" in sent[1] and "what the page says" in sent[1]


async def test_only_the_owner_connects_a_server_at_home(office, monkeypatch):
    """Castwerk asks it, and shows what it answers."""
    known = {"social.example": "93.184.215.14"}
    monkeypatch.setattr("castwerk.publisher.socket.getaddrinfo", lambda host, *_: [(0, 0, 0, "", (known.get(host, "10.0.0.5"), 0))])
    new = {"brand_id": 1, "platform": "mastodon", "label": "M"}
    path = "/api/accounts"
    asked = []

    async def verify(secrets, _options):
        asked.append(secrets["server"])
        return "@me"

    monkeypatch.setitem(DRIVERS, "mastodon", dataclasses.replace(DRIVERS["mastodon"], verify=verify))
    for server in ("http://10.0.0.5", "https://router.local", "@me@10.0.0.5"):
        await refused(office.ask("manager", "POST", path, {**new, "secrets": {"server": server, "token": "t"}}), 422, "network at home")
    made = await ok(office.ask("manager", "POST", path, {**new, "secrets": {"server": "@me@social.example", "token": "t"}}))
    await refused(office.ask("manager", "PATCH", f"{path}/{made['id']}", {"secrets": {"server": "http://10.0.0.5"}}), 422, "network at home")
    await ok(office.ask("manager", "PATCH", f"{path}/{made['id']}", {"secrets": {"token": "another"}}))
    await ok(office.ask("owner", "PATCH", f"{path}/{made['id']}", {"secrets": {"server": "http://10.0.0.5"}}))
    assert asked == ["@me@social.example", "@me@social.example", "http://10.0.0.5"]


# ---------------------------------------------------------------- after the update from 0.1


async def test_the_address_from_before_belongs_to_the_owner(office, monkeypatch):
    """There was one for everything, so whoever reads it there reads the messages of all projects."""
    office.db.of(1).set_setting("notify_url", "https://ntfy.example/secret-topic")
    path = "/api/brands/1/settings"
    assert (await ok(office.ask("owner", "GET", path)))["notify_url"] == "https://ntfy.example/secret-topic"
    assert await ok(office.ask("manager", "GET", path)) == {"notify_url": "", "notify_on": "problems", "notify_by": "Owner"}
    monkeypatch.setattr("castwerk.publisher.socket.getaddrinfo", lambda *_: [(0, 0, 0, "", ("93.184.215.14", 0))])
    await ok(office.ask("manager", "PUT", path, {"notify_url": "https://ntfy.example/mine", "notify_on": "all"}))
    assert (await ok(office.ask("manager", "GET", path)))["notify_url"] == "https://ntfy.example/mine"


async def test_a_request_from_before_the_update_is_not_posted_again(office):
    """The script has the same key as before, and sends the same Idempotency-Key once more."""
    office.db.insert("api_keys", name="old", token_hash=ApiKeys._hash("cwk_old"), ending="x", user_id=1, created_at="now")
    office.db.update("posts", office.post_id, request_key="stream-2027-01-15")
    _, new = ApiKeys(office.db).create("new", 1, 1)
    for token, same in (("cwk_old", True), (new, False)):
        for _ in range(2):
            made = await ok(office.client.post(
                "/api/posts", json=body(office.account_id, action="draft"), headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "stream-2027-01-15"},
            ))
            assert (made["id"] == office.post_id) == same
    assert office.db.one("SELECT COUNT(*) AS n FROM posts")["n"] == 2


async def test_a_file_of_a_script_that_knows_no_projects(office, monkeypatch):
    """With several projects nobody knows for which one it is, and members of the wrong one would see it."""
    async def probe(_path):
        return {"suffix": ".jpg", "kind": "image", "width": 1, "height": 1, "duration": 0, "has_audio": False}

    monkeypatch.setattr("castwerk.app.probe", probe)
    monkeypatch.setattr("castwerk.app.upright", lambda _path: False)
    office.db.insert("api_keys", name="old", token_hash=ApiKeys._hash("cwk_old"), ending="x", user_id=1, created_at="now")
    _, new = ApiKeys(office.db).create("new", office.second, 1)
    for token, brand, home in (("cwk_old", "", None), ("cwk_old", "&brand=1", 1), ("cwk_old", f"&brand={office.second}", office.second), (new, "", office.second)):
        made = await ok(office.client.post(f"/api/media?name=a.jpg{brand}", content=b"x", headers={"Authorization": f"Bearer {token}"}))
        assert made["brand_id"] == home
    office.db.run("UPDATE accounts SET brand_id=1")
    office.db.run("DELETE FROM brands WHERE id=?", office.second)
    assert (await ok(office.client.post("/api/media?name=a.jpg", content=b"x", headers={"Authorization": "Bearer cwk_old"})))["brand_id"] == 1


async def test_the_language_of_somebody_who_is_alone(client):
    """The page for signing in already speaks it. With several people nobody knows who is coming."""
    await ok(client.put("/api/me", json={"language": "de"}))
    client.cookies.clear()
    assert (await client.get("/api/state")).json()["language"] == "de"
    sign_in(client.db, "Second", True)
    assert (await client.get("/api/state")).json()["language"] == ""


async def test_the_messages_keep_the_language_of_the_first_owner(office):
    sign_in(office.db, "Second", True)
    office.db.set_setting("seen_language", "de")
    for name, seen in (("Second", "de"), ("Editor", "de"), ("Owner", "en")):
        await ok(office.ask("nobody", "POST", "/api/login", {"name": name, "password": PASSWORD}, headers={"X-Castwerk-Language": "en"}))
        assert office.client.publisher.language(1) == seen


async def test_a_phone_that_the_project_may_not_use(office):
    """It is connected, so “no phone is connected yet” would send the owner to the wrong place."""
    phone = office.client.publisher.phone.of(office.account_id)
    with pytest.raises(PhoneError, match="no phone is connected"):
        await phone.connect()
    office.db.set_setting("phone_address", "192.168.1.20:5555")
    with pytest.raises(PhoneError, match="may not use the phone") as error:
        await phone.connect()
    assert "the owner has to allow it" in error.value.hint


async def test_who_stands_behind_a_post(office, monkeypatch):
    """Not whoever has made it, but whoever has said last what is in it and when it goes out."""
    publisher, launched, posts = office.client.publisher, [], "/api/posts/{post_id}"
    monkeypatch.setattr(publisher, "_launch", lambda target, *_: launched.append(target))
    monkeypatch.setattr(publisher, "wake", lambda: None)
    office.db.update("accounts", office.account_id, options={"mode": "auto"})
    _, key = ApiKeys(office.db).create("k", 1, 1)

    async def goes_out(target: int) -> bool:
        launched.clear()
        office.db.update("accounts", office.account_id, brand_id=office.second)
        office.db.update("targets", target, due_at=at(minutes=-1))
        publisher.tick()
        office.db.update("accounts", office.account_id, brand_id=1)
        publisher._busy_accounts.clear()
        return launched == [target]

    def target() -> int:
        return office.db.one("SELECT id FROM targets WHERE post_id=?", office.post_id)["id"]

    plan = body(office.account_id, action="schedule", scheduled_at=at(hours=1))
    assert await goes_out(office.target_id)  # the owner has made it
    await ok(office.ask("editor", "PUT", posts, {**plan, "text": "other words"}))
    assert not await goes_out(target()) and "another project now" in office.db.one("SELECT error FROM targets WHERE id=?", target())["error"]
    office.db.update("accounts", office.account_id, brand_id=office.second)
    await refused(office.ask("editor", "POST", f"/api/targets/{target()}/retry", {}), 404, "")
    await ok(office.ask("owner", "POST", f"/api/targets/{target()}/retry", {}))  # somebody who is in both projects says so
    assert await goes_out(target())
    # Another time or a new start changes no words. So it does not take the post away from the owner, whose other accounts may have moved.
    await ok(office.ask("editor", "POST", f"{posts}/move", {"scheduled_at": "2100-01-01T10:00"}))
    assert await goes_out(target())
    await ok(office.ask("editor", "POST", f"/api/targets/{target()}/retry", {}))
    assert await goes_out(target())
    await ok(office.ask("editor", "PUT", posts, {**plan, "text": "other words again"}))
    assert not await goes_out(target())
    office.db.update("accounts", office.account_id, brand_id=office.second)
    await ok(office.ask("owner", "POST", f"{posts}/move", {"scheduled_at": "2100-01-01T10:00"}))
    assert await goes_out(target())
    office.db.run("DELETE FROM targets")
    made = await ok(office.client.post("/api/posts", json=plan, headers={"Authorization": f"Bearer {key}"}))
    [scripted] = made["targets"]
    assert not await goes_out(scripted["id"])  # a key of the owner, but for one project, and others there may have it
    office.db.run("UPDATE targets SET status='queued'")
    office.db.run("DELETE FROM users WHERE owner=0")
    assert await goes_out(scripted["id"])  # nobody else is here, so it is a script of the owner
    office.db.run("UPDATE targets SET status='queued'")
    office.db.run("UPDATE posts SET released_by=-2")  # with a key of somebody who is gone
    assert not await goes_out(scripted["id"])
    assert "released_by" not in made


async def test_the_last_project_takes_the_shared_connection_along(office):
    vault = office.client.app.state.vault
    office.db.set_setting("twitch", vault.seal({"user_id": "77", "login": "mia"}))
    third = (await office.ask("owner", "POST", "/api/brands", {"name": "Third"})).json()["id"]
    for brand in (office.second, third):
        office.db.of(brand).set_setting("twitch_shared", True)
    office.db.run("DELETE FROM accounts WHERE brand_id=?", office.second)
    await ok(office.ask("owner", "DELETE", f"/api/brands/{office.second}"))
    assert vault.open(office.db.setting("twitch"))["user_id"] == "77"
    await ok(office.ask("owner", "DELETE", f"/api/brands/{third}"))
    assert vault.open(office.db.setting("twitch")) == {}


async def test_a_long_story_of_a_foreign_server_is_cut(office, monkeypatch):
    """It is stored, and sent to everybody who opens the page."""
    async def verify(_secrets, _options):
        raise NeedsLogin("no " * 100_000)

    monkeypatch.setitem(DRIVERS, "mastodon", dataclasses.replace(DRIVERS["mastodon"], verify=verify))
    made = await ok(office.ask("owner", "POST", "/api/accounts", {"brand_id": 1, "platform": "mastodon", "label": "M", "secrets": {"server": "x.example", "token": "t"}}))
    assert len(made["status_note"]) == 1000
    message, _ = office.client.publisher.explain("x", office.db.one("SELECT * FROM accounts WHERE id=?", made["id"]), DriverError("no " * 100_000))
    assert len(message) == 1000

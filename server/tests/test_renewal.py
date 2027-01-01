"""Access tokens that run out are renewed long before, and an account tells what is wrong with its own."""

from datetime import timedelta

import pytest
from test_backup import ok, opened, person, signed_in

from castwerk import clock
from castwerk.db import Database
from castwerk.platforms import DRIVERS
from castwerk.platforms.base import Driver, DriverError, Rejected
from castwerk.renewal import Renewal


@pytest.fixture
async def desk(config, monkeypatch):
    """An application with one owner. ``desk.says`` is what Meta answers."""
    says = {"check": "@castwerk", "renew": "next", "asked": []}

    async def check_key(secrets, _options):
        says["asked"].append(("check", secrets["token"]))
        if isinstance(says["check"], Exception):
            raise says["check"]
        return says["check"]

    async def renew(secrets):
        says["asked"].append(("renew", secrets["token"]))
        if isinstance(says["renew"], Exception):
            raise says["renew"]
        return says["renew"]

    old = DRIVERS["instagram"]
    monkeypatch.setitem(DRIVERS, "instagram", Driver(old.platform, old.publish, check_key=check_key, renew=renew))
    config.files_url = "https://files.example.org"
    async with opened(config) as client:
        person(client.db)
        signed_in(client)
        client.says, client.vault = says, client.app.state.vault
        client.renewal = Renewal(client.db, client.app.state.publisher.bus, client.vault)
        client.held = lambda number=1: client.vault.open(client.db.one("SELECT secrets FROM accounts WHERE id=?", number)["secrets"])
        yield client


async def account(desk, **secrets):
    return await ok(desk.post("/api/accounts", json={"brand_id": 1, "platform": "instagram", "label": "Insta", "secrets": secrets}))


def age(desk, **ago):
    held = {**desk.held(), "token_at": clock.iso(clock.now() - timedelta(**ago))}
    desk.db.update("accounts", 1, secrets=desk.vault.seal(held))


async def test_the_token_is_checked_when_it_is_entered(desk):
    shown = await account(desk)
    assert not shown["has_secrets"] and not desk.says["asked"]  # reels and posts do without
    shown = await ok(desk.patch("/api/accounts/1", json={"secrets": {"token": " first \n"}}))
    assert shown["handle"] == "@castwerk" and not shown["status_note"] and shown["status"] == "needs_login"  # the browser is not signed in
    assert desk.says["asked"] == [("check", "first")] and desk.held()["token"] == "first" and desk.held()["token_at"]
    assert "first" not in str(shown)


async def test_a_wrong_token_does_not_sign_the_account_out(desk, monkeypatch):
    monkeypatch.setattr(type(desk.app.state.browsers), "signed_in", lambda *_: True)
    desk.says["check"] = Rejected("the access token for stories is not valid any more")
    shown = await account(desk, token="wrong")
    assert shown["status"] == "connected" and "not valid any more" in shown["status_note"]
    desk.says["check"] = "@castwerk"
    assert not (await ok(desk.post("/api/accounts/1/check")))["status_note"]
    desk.app.state.publisher.handout.address = ""
    assert "CASTWERK_FILES_URL" in (await ok(desk.post("/api/accounts/1/check")))["status_note"]


async def test_it_is_renewed_every_week(desk):
    await account(desk, token="first")
    desk.says["asked"].clear()
    await desk.renewal.sweep()
    age(desk, days=6)
    await desk.renewal.sweep()
    assert not desk.says["asked"]
    age(desk, days=8)
    await desk.renewal.sweep()
    await desk.renewal.sweep()
    assert desk.says["asked"] == [("renew", "first")] and desk.held()["token"] == "next" and desk.held()["token_at"] > clock.iso(clock.now() - timedelta(minutes=1))


async def test_a_renewal_that_fails_is_tried_again_the_next_day(desk, monkeypatch):
    await account(desk, token="first")
    desk.says["asked"].clear()
    age(desk, days=8)
    desk.says["renew"] = DriverError("Instagram's interface cannot be reached")
    await desk.renewal.sweep()
    await desk.renewal.sweep()
    assert len(desk.says["asked"]) == 1 and not desk.db.one("SELECT status_note FROM accounts")["status_note"] and desk.held()["token"] == "first"
    now = clock.now()
    monkeypatch.setattr(clock, "now", lambda: now + timedelta(days=1, minutes=1))
    desk.says["renew"] = Rejected("the access token for stories is not valid any more")
    await desk.renewal.sweep()
    assert len(desk.says["asked"]) == 2 and "not valid any more" in desk.db.one("SELECT status_note FROM accounts")["status_note"]


async def test_a_token_entered_meanwhile_stays(desk, monkeypatch):
    await account(desk, token="first")
    age(desk, days=8)
    old = DRIVERS["instagram"]

    async def slow(_secrets):
        desk.db.update("accounts", 1, secrets=desk.vault.seal({"token": "mine"}))
        return "next"

    monkeypatch.setitem(DRIVERS, "instagram", Driver(old.platform, old.publish, check_key=old.check_key, renew=slow))
    await desk.renewal.sweep()
    assert desk.held()["token"] == "mine"


async def test_what_the_old_library_left_is_deleted(config):
    from castwerk.app import create_app

    left = config.profiles_dir / "7" / "instagrapi.json"
    left.parent.mkdir(parents=True)
    left.write_text("{}")
    db = Database(config.db_path)
    brand = db.insert("brands", name="Marke", created_at="now")
    number = db.insert("accounts", brand_id=brand, platform="instagram", label="Insta", created_at="now")
    db.insert("checks", account_id=number, post_type="story", status="passed", message="The sign-in works. More cannot be checked here, because …")
    db.insert("checks", account_id=number, post_type="reel", status="passed", message="Everything worked up to the last step. Nothing was published.")
    db.close()
    app = create_app(config)
    async with app.router.lifespan_context(app):
        assert not left.exists() and left.parent.exists()
        assert [row["post_type"] for row in app.state.publisher.db.all("SELECT post_type FROM checks")] == ["reel"]

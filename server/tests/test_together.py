# ruff: noqa: F811 - fixtures of other files are imported
"""Several people in the interface: inviting, joining, signing in, and what is there for whom. The real interface talks to the real server.

Whatever somebody sees or can press must not be refused by the server, so every test ends with a look at the answers.
"""

import asyncio
import os
import re
from types import SimpleNamespace

import pytest
import uvicorn
from conftest import NOWHERE
from playwright.async_api import async_playwright, expect
from test_api import PASSWORD, sign_in
from test_design import interface, packages  # noqa: F401

from castwerk.app import COOKIE, create_app
from castwerk.browser import Browsers
from castwerk.people import People

OWNER, EDITOR, MANAGER = (True, {}), (False, {1: "editor"}), (False, {1: "manager"})


@pytest.fixture
async def house(config, interface):
    """“Stream” (1) and “Studio” (2). `visit` opens Castwerk on a device of its own, for somebody who is signed in or for nobody."""
    config.web_dir = interface
    app = create_app(config)
    db = app.state.db
    db.update("brands", 1, name="Stream")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", timeout_graceful_shutdown=1))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    problems = []

    def user(name: str) -> dict | None:
        return db.one("SELECT * FROM users WHERE name=?", name)

    def second() -> int:
        return db.insert("brands", name="Studio", color="#12936a", created_at="now")

    def account(platform: str, brand: int = 1, **more) -> int:
        return db.insert("accounts", **{"brand_id": brand, "platform": platform, "label": f"My {platform}", "status": "connected", "created_at": "now", **more})

    def note(reply) -> None:
        asked = f"{reply.request.method} {reply.url.split('/api')[-1]} {reply.status}"
        if reply.status >= 400 and not re.fullmatch("GET .* 401", asked):  # what was on its way while somebody signed out
            problems.append(asked)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            executable_path=os.environ.get("CASTWERK_TEST_CHROMIUM") or None, env={**os.environ, **NOWHERE, "no_proxy": "castwerk.lan"},
            args=["--host-resolver-rules=MAP castwerk.lan 127.0.0.1"],
        )

        async def visit(name: str = "", role: tuple[bool, dict] = OWNER, path: str = "", host: str = "127.0.0.1", **options):
            context = await browser.new_context(base_url=f"http://{host}:{port}", **{"locale": "en-GB", **options})
            context.set_default_timeout(8000)
            if name:
                await context.add_cookies([{"name": COOKIE, "value": sign_in(db, name, *role), "url": f"http://{host}:{port}"}])
            page = await context.new_page()
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.on("response", note)
            await page.goto(f"/#/{path}")
            return page

        yield SimpleNamespace(db=db, visit=visit, user=user, second=second, account=account, problems=problems, people=People(db))
        await browser.close()
    server.should_exit = True
    await task
    assert problems == []


def button(page, name: str):
    return page.get_by_role("button", name=name, exact=True)


async def headings(page) -> list[str]:
    await expect(page.get_by_role("heading", name="Settings")).to_be_visible()
    await page.wait_for_load_state("networkidle")
    return await page.locator(".main h2").all_inner_texts()


# ---------------------------------------------------------------- alone


async def test_whoever_is_alone_hardly_notices_that_there_are_people(house):
    page = await house.visit()
    await expect(page.get_by_label("Password", exact=True)).to_be_visible()
    assert await page.get_by_label("Name").count() == 0
    await page.get_by_label("Password", exact=True).fill(PASSWORD)
    await page.get_by_label("Repeat the password").fill(PASSWORD)
    await button(page, "Create password").click()
    await page.get_by_role("link", name="Settings").click()
    assert await headings(page) == [
        "You", "Stream", "Name and posting times", "Text blocks", "Messages", "Going live", "API keys for scripts",
        "This Castwerk", "People", "Projects", "Time and space", "Android phone", "Backup", f"Castwerk {(await page.locator('.main h2').last.inner_text()).split()[-1]}",
    ]
    shown = await page.locator(".main").inner_text()
    assert "Owner" not in shown and "Editor" not in shown and "anager" not in shown and "sign in with it" not in shown
    await expect(button(page, "Invite somebody")).to_be_visible()
    await button(page, "Sign out").click()
    await expect(button(page, "Sign in")).to_be_visible()
    assert await page.get_by_label("Name").count() == 0


# ---------------------------------------------------------------- inviting and joining


async def test_from_the_invitation_to_the_first_visit(house):
    page = await house.visit("Owner", path="settings")
    await button(page, "Invite somebody").click()
    sheet = page.get_by_role("dialog")
    await sheet.get_by_label("Name", exact=True).fill("Anna")
    await sheet.get_by_label("Your own name").fill("Robin")  # from now on the sign-in asks for it
    await button(sheet, "Create the link").click()
    link = await sheet.get_by_label("Link", exact=True).input_value()
    await expect(sheet).to_contain_text("valid for 7 days")
    await expect(sheet).to_contain_text("only works on this computer, because you have opened Castwerk as 127.0.0.1")
    assert (await sheet.get_by_role("link").get_attribute("href")).endswith("#open-it-from-other-devices")
    await button(sheet, "Done").click()
    await expect(page.locator(".needs li", has_text="Anna")).to_contain_text("Stream: Editor")
    await expect(page.locator(".needs li", has_text="Anna")).to_contain_text("has not signed in yet")
    await expect(page.get_by_label("Name", exact=True).first).to_have_value("Robin")
    assert house.user("Robin") and house.db.all("SELECT brand_id, role FROM members") == [{"brand_id": 1, "role": "editor"}]

    # In the same browser it says who is signed in, under the new name. Staying changes nothing.
    await page.goto(link)
    await expect(page.locator(".gate")).to_contain_text("You are signed in as Robin")
    assert await page.get_by_label("Password", exact=True).count() == 0
    await button(page, "Stay signed in as Robin").click()
    await expect(page.get_by_role("link", name="Settings")).to_be_visible()
    await page.goto(link)
    await button(page, "Sign out").click()

    await expect(page.get_by_role("heading", name="Hello Anna!")).to_be_visible()
    await page.get_by_label("Password", exact=True).fill(PASSWORD)
    await page.get_by_label("Repeat the password").fill("something else")
    await button(page, "Create password").click()
    await expect(page.get_by_role("alert")).to_contain_text("different")
    await page.get_by_label("Repeat the password").fill(PASSWORD)
    await button(page, "Create password").click()
    await expect(page.get_by_role("link", name="Planner")).to_be_visible()
    assert "join" not in page.url
    await page.go_back()
    assert link not in page.url  # it does not stay in the history

    owner = await house.visit()  # on another device
    await owner.get_by_label("Name").fill("robin")
    await owner.get_by_label("Password").fill(PASSWORD)
    await button(owner, "Sign in").click()
    await owner.get_by_role("link", name="Settings").click()
    await expect(owner.locator(".needs li", has_text="Anna")).to_contain_text("Last sign-in")
    assert house.problems == []

    late = await house.visit(path=link.split("#/")[1])
    await expect(late.get_by_role("alert")).to_contain_text("does not work any more")
    house.problems.clear()
    await button(late, "To the sign-in page").click()
    await expect(button(late, "Sign in")).to_be_visible()


async def test_a_link_for_everybody_at_home(house):
    """Opened with its address in the network, nothing warns, and copying works there too although the browser has no clipboard for it."""
    page = await house.visit("Owner", path="settings", host="castwerk.lan")
    assert await page.evaluate("() => navigator.clipboard === undefined")
    await button(page, "Invite somebody").click()
    sheet = page.get_by_role("dialog")
    await sheet.get_by_label("Name", exact=True).fill("Anna")
    await button(sheet, "Create the link").click()
    assert (await sheet.get_by_label("Link", exact=True).input_value()).startswith("http://castwerk.lan:")
    assert "only works on this computer" not in await sheet.inner_text()
    await button(sheet, "Copy").click()
    await expect(sheet.get_by_text("Copied")).to_be_visible()


async def test_the_sign_in_notices_that_somebody_has_joined(house):
    """The page was open since before. Without a name, the right password would be wrong for ever."""
    sign_in(house.db, "Robin")
    page = await house.visit()
    await expect(button(page, "Sign in")).to_be_visible()
    assert await page.get_by_label("Name").count() == 0
    sign_in(house.db, "Anna", *EDITOR)
    await page.get_by_label("Password").fill(PASSWORD)
    await button(page, "Sign in").click()
    await page.get_by_label("Name").fill("Robin")
    await button(page, "Sign in").click()
    await expect(page.get_by_role("link", name="Planner")).to_be_visible()
    assert house.problems == ["POST /login 401"]
    house.problems.clear()


async def test_what_was_not_saved_is_only_there_for_whoever_wrote_it(house):
    house.account("discord")
    page = await house.visit("Robin", path="compose")
    sign_in(house.db, "Anna", *EDITOR)

    async def change_to(name: str) -> str:
        await page.goto("/#/settings")
        await button(page, "Sign out").click()
        await expect(button(page, "Sign in")).to_be_visible()
        await page.get_by_label("Name").fill(name)
        await page.get_by_label("Password").fill(PASSWORD)
        await button(page, "Sign in").click()
        await expect(page.get_by_role("link", name="Planner")).to_be_visible()
        await page.goto("/#/compose")
        return await page.get_by_label("Text", exact=True).input_value()

    await page.get_by_label("Text", exact=True).fill("A surprise for Anna")
    assert await change_to("Robin") == "A surprise for Anna"
    assert await change_to("Anna") == ""


# ---------------------------------------------------------------- the list of people


async def test_changing_and_removing_somebody(house):
    second = house.second()
    sign_in(house.db, "Ben", *MANAGER)
    house.db.insert("api_keys", name="OBS", token_hash="x", ending="x", brand_id=1, user_id=house.user("Ben")["id"], created_at="now")
    page = await house.visit("Robin", path="settings")
    row = page.locator(".needs li", has_text="Ben")
    await expect(row).to_contain_text("Stream: Manager")
    await button(page, "Edit Ben").click()
    sheet = page.get_by_role("dialog")
    await button(sheet.get_by_role("group", name="Studio"), "Manager").click()
    assert "keys" not in await sheet.inner_text()
    await button(sheet.get_by_role("group", name="Stream"), "Editor").click()
    await expect(sheet).to_contain_text("The keys Ben has made")
    await button(sheet, "Save").click()
    await expect(row).to_contain_text("Stream: Editor, Studio: Manager")
    assert house.people.person(house.user("Ben")["id"]).roles == {1: "editor", second: "manager"}

    await button(page, "Edit Ben").click()
    await sheet.get_by_role("switch", name="Owner").click()
    await expect(sheet).to_contain_text("can also remove you")
    await expect(sheet.get_by_role("group")).to_have_count(0)
    await button(sheet, "New link").click()  # changes nothing else
    await expect(sheet.get_by_label("Link", exact=True)).to_have_value(re.compile("/#/join/"))
    await button(sheet, "Done").click()
    assert not house.user("Ben")["owner"] and house.user("Ben")["invite_hash"]

    asked = []
    page.once("dialog", lambda dialog: (asked.append(dialog.message), asyncio.ensure_future(dialog.dismiss())))
    await button(page, "Edit Ben").click()
    await button(sheet, "Remove").click()
    await expect(sheet).to_be_visible()
    assert house.user("Ben") and "signed out everywhere" in asked[0] and "script in OBS" in asked[0]
    page.once("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
    await button(sheet, "Remove").click()
    await expect(row).to_have_count(0)
    assert house.user("Ben") is None


async def test_a_link_that_has_expired(house):
    anna = house.people.add("Anna", *EDITOR)
    house.people.invite(anna)
    page = await house.visit("Robin", path="settings")
    row = page.locator(".needs li", has_text="Anna")
    await expect(row).to_contain_text("has not signed in yet")
    house.db.update("users", anna, invite_expires="2026-01-01T00:00:00Z")
    await page.reload()
    await expect(row).to_contain_text("the link has expired")
    await button(row, "New link").click()
    await button(page.get_by_role("dialog"), "Done").click()
    await expect(row).to_contain_text("has not signed in yet")
    assert await page.locator(".needs li", has_text="Robin").get_by_role("button").count() == 0  # nobody takes the last rights from themselves


@pytest.mark.parametrize("allow", [True, False])
async def test_the_phone_is_mentioned_once(house, allow):
    house.db.set_setting("phone_address", "127.0.0.1:1")
    second = house.second()
    page = await house.visit("Robin", path="settings")
    await expect(page.get_by_text("Not reachable")).to_be_visible()  # it counts although it is switched off right now
    sheet, hint = page.get_by_role("dialog"), page.get_by_text("From now on, somebody else works in this project")

    async def invite(name: str) -> None:
        await button(page, "Invite somebody").click()
        await sheet.get_by_label("Name", exact=True).fill(name)
        await expect(hint).to_have_count(0)
        await button(sheet.get_by_role("group", name="Studio"), "Editor").click()

    async def finish() -> None:
        await button(sheet, "Create the link").click()
        await button(sheet, "Done").click()

    await invite("Anna")
    await expect(hint).to_have_count(1)
    if allow:
        await sheet.get_by_role("switch", name="May use the phone from the settings").click()
    await finish()
    await expect(page.locator(".needs li", has_text="Anna")).to_be_visible()
    assert [brand["phone"] for brand in house.db.all("SELECT phone FROM brands ORDER BY id")] == [0, int(allow)]
    await invite("Ben")
    await expect(hint).to_have_count(0)
    await finish()

    # Later it is in the settings of the project, but not where the owner is alone.
    switch = page.locator(".main").get_by_role("switch", name="May use the phone from the settings")
    await expect(switch).to_have_count(0)
    await page.get_by_label("Project", exact=True).select_option("Studio")
    await expect(switch).to_be_checked(checked=allow)
    await switch.click()
    await button(page.locator("form", has_text="Posting times"), "Save").click()
    await expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    assert house.db.one("SELECT phone FROM brands WHERE id=?", second)["phone"] == int(not allow)

    sign_in(house.db, "Clara", False)
    house.account("twitch", second)
    await page.goto("/#/accounts")
    await page.reload()
    await button(page, "Phone").click()
    await expect(sheet.get_by_text("The phone from the settings", exact=True)).to_be_visible()
    assert await sheet.get_by_text("only uses the phone from the settings when you allow it").count() == int(allow)  # it was changed above


async def test_no_word_about_a_phone_where_there_is_none(house):
    page = await house.visit("Robin", path="settings")
    await expect(page.get_by_text("No phone", exact=True)).to_be_visible()
    await button(page, "Invite somebody").click()
    await expect(button(page.get_by_role("group", name="Stream"), "Editor")).to_have_attribute("aria-pressed", "true")
    assert "phone" not in await page.get_by_role("dialog").inner_text()


# ---------------------------------------------------------------- the settings, for whom


@pytest.mark.parametrize(("role", "there"), [
    (EDITOR, ["You", "Stream", "Text blocks"]),
    (MANAGER, ["You", "Stream", "Name and posting times", "Text blocks", "Messages", "Going live", "API keys for scripts"]),
])
async def test_settings_for_members(house, role, there):
    sign_in(house.db, "Robin")
    house.second()
    page = await house.visit("Anna", role, "settings")
    assert await headings(page) == there
    assert ("A manager of this project looks after" in await page.locator(".main").inner_text()) == (role is EDITOR)
    await page.get_by_label("Name", exact=True).first.fill("Anna B")
    await button(page, "Save").first.click()
    await page.get_by_label("Name of the text block").fill("Tags")
    await page.get_by_label("Text", exact=True).fill("#live")
    await button(page, "Add").click()
    await expect(page.get_by_text("#live")).to_be_visible()
    assert house.user("Anna B")
    await button(page, "Change password").click()
    await page.get_by_label("Current password").fill(PASSWORD)
    await page.get_by_label("New password").fill("another password")
    await button(page.get_by_role("dialog"), "Change password").click()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    assert house.people.knows(house.user("Anna B")["id"], "another password")


async def test_the_chosen_project_is_the_one_that_changes(house):
    second = house.second()
    sign_in(house.db, "Robin")
    house.db.of(1).set_setting("notify_url", "https://ntfy.example/stream")
    house.db.insert("api_keys", name="Of the stream", token_hash="1", ending="x", brand_id=1, created_at="now")
    house.db.insert("api_keys", name="From before", token_hash="2", ending="x", created_at="now")
    page = await house.visit("Ben", (False, {1: "manager", second: "manager"}), "settings/1")
    address = page.get_by_label("Message address")
    await expect(address).to_have_value("https://ntfy.example/stream")
    await expect(page.get_by_text("Of the stream")).to_be_visible()
    assert await page.get_by_text("From before").count() == 0  # it reaches every project, so only the owner sees it

    slow = asyncio.Event()

    async def late(route):
        await slow.wait()
        await route.continue_()

    await page.route("**/api/live?brand=1", late)
    house.db.of(1).set_setting("live_delay", 10)
    await page.reload()
    name = page.locator("form", has_text="Posting times").get_by_label("Name", exact=True)
    await name.fill("Not saved")
    await page.get_by_label("Project", exact=True).select_option("Studio")
    await expect(name).to_have_value("Studio")
    wait = page.get_by_label("Wait after the start")
    await expect(wait).to_have_value("2")
    async with page.expect_response("**/api/live?brand=1"):
        slow.set()
    await page.wait_for_timeout(300)
    assert await wait.input_value() == "2"  # not that of the other project, whose answer comes late

    await expect(address).to_have_value("")
    assert await page.get_by_text("Of the stream").count() == 0
    await name.fill("Studio North")
    await button(page, "Weekend").click()
    await button(page.locator("form", has_text="Posting times"), "Save").click()
    await expect(page.get_by_label("Project", exact=True).locator("option:checked")).to_have_text("Studio North")
    await page.get_by_label("Tell me").select_option("all")
    await button(page.locator("form", has=address), "Save").click()
    await wait.select_option("5")
    await page.get_by_label("Name of the key").fill("Of the studio")
    await button(page, "Create key").click()
    await expect(page.get_by_role("textbox", name="New key")).to_have_value(re.compile("^cwk_"))
    async with page.expect_download():
        await button(page.get_by_role("dialog"), "I saved it").click()
        await button(page, "Download the script").click()
    assert [(brand["id"], brand["name"]) for brand in house.db.all("SELECT * FROM brands")] == [(1, "Stream"), (second, "Studio North")]
    assert {slot["brand_id"] for slot in house.db.all("SELECT brand_id FROM slots")} == {second}
    assert [(house.db.of(brand).setting("notify_on"), house.db.of(brand).setting("live_delay")) for brand in (1, second)] == [(None, 10), ("all", 5)]
    assert {key["name"] for key in house.db.all("SELECT name FROM api_keys WHERE brand_id=?", second)} == {"Of the studio", "OBS"}


async def test_the_stream_of_the_chosen_project(house):
    """While writing, the project changes with one click, and the answer about the one before may come late."""
    house.account("discord"), house.account("mastodon", house.second())
    page = await house.visit("Robin")
    slow = asyncio.Event()

    async def late(route):
        await slow.wait()
        await route.continue_()

    await page.route("**/api/live?brand=1", late)
    await page.goto("/#/compose")
    await button(page, "When I go live").click()
    settings = page.get_by_role("link", name="Connect Twitch or OBS")
    await page.get_by_label("Project", exact=True).select_option("Studio")
    await expect(settings).to_have_attribute("href", "#/settings/2")
    async with page.expect_response("**/api/live?brand=1"):
        slow.set()
    await page.wait_for_timeout(300)
    assert await settings.get_attribute("href") == "#/settings/2"  # at once, the next event would repair it
    await page.get_by_label("Project", exact=True).select_option("Stream")
    await expect(settings).to_have_attribute("href", "#/settings/1")


async def test_a_new_project(house):
    page = await house.visit("Robin", path="settings")
    await button(page, "Add a project").click()
    await page.get_by_role("dialog").get_by_label("Name").fill("Client")
    await button(page.get_by_role("dialog"), "Save").click()
    await expect(page.get_by_label("Project", exact=True).locator("option:checked")).to_have_text("Client")
    await expect(page.get_by_label("Project", exact=True)).to_be_in_viewport()
    page.once("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
    await button(page, "Delete the project").click()
    await expect(page.locator(".main h2", has_text="Stream")).to_be_visible()
    assert len(house.db.all("SELECT id FROM brands")) == 1

    house.account("discord", house.second())  # a project with accounts cannot be deleted, so there is no button for it
    await page.goto("/#/settings/2")
    await page.reload()
    await expect(page.get_by_text("first remove its accounts")).to_be_visible()
    assert await button(page, "Delete the project").count() == 0


async def test_everybody_has_a_language_of_their_own(house):
    sign_in(house.db, "Robin")
    page = await house.visit("Anna", EDITOR, "settings")
    await button(page, "Deutsch").click()
    await expect(page.get_by_role("heading", name="Einstellungen")).to_be_visible()
    assert (house.user("Anna")["language"], house.user("Robin")["language"]) == ("de", "")


# ---------------------------------------------------------------- the accounts, for whom


@pytest.mark.parametrize(("role", "locked", "buttons"), [
    (EDITOR, True, []),
    (MANAGER, True, ["Open window", "Check", "Settings", "Check", "Settings"]),
    (MANAGER, False, ["Check", "Settings", "Check", "Settings"]),
    (OWNER, False, ["Open window", "Check", "Settings", "Phone", "Check", "Settings"]),
])
async def test_what_an_account_offers(house, monkeypatch, role, locked, buttons):
    monkeypatch.setattr(Browsers, "locked", property(lambda _self: locked))
    if role is not OWNER:
        sign_in(house.db, "Robin")
    house.account("reddit"), house.account("twitch")
    page = await house.visit("Anna", role, "accounts")
    await expect(page.get_by_role("heading", name="My twitch")).to_be_visible()
    await expect(page.locator(".acc").get_by_text("Connected", exact=True)).to_have_count(2)
    assert await page.locator(".acc button").all_inner_texts() == buttons
    assert await button(page, "Add account").count() == (role is not EDITOR)
    shown = await page.locator(".main").inner_text()
    assert ("A manager of this project connects its accounts" in shown) == (role is EDITOR)
    assert ("Only the owner can open the windows" in shown) == (role is MANAGER and not locked)


async def test_a_manager_adds_accounts_to_their_own_projects(house):
    """Without a window nobody can sign in, so the account is only saved. The phone is a matter of the owner."""
    second = house.second()
    house.db.insert("brands", name="Secret", created_at="now")
    sign_in(house.db, "Robin")
    page = await house.visit("Ben", (False, {1: "editor", second: "manager"}), "accounts")
    await button(page, "Add account").click()
    sheet = page.get_by_role("dialog")
    await sheet.get_by_role("button", name="Reddit").click()
    assert await sheet.get_by_label("Project").count() == 0  # there is only one to choose
    await sheet.get_by_label("Name").fill("Ours")
    await button(sheet, "Save").click()
    await expect(page.get_by_role("heading", name="Ours")).to_be_visible()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    assert house.db.one("SELECT brand_id FROM accounts")["brand_id"] == second


async def test_pages_of_somebody_without_a_project(house):
    sign_in(house.db, "Robin")
    page = await house.visit("Dino", (False, {}))
    for path in ("plan", "compose", "media", "accounts", "post/1"):
        await page.goto(f"/#/{path}")
        await expect(page.get_by_role("heading", name="You are not in a project yet")).to_be_visible()
    assert [name.strip() for name in await page.locator(".nav a").all_inner_texts()] == ["Planner", "Settings"]
    await page.get_by_role("link", name="Settings").click()
    assert await headings(page) == ["You"]
    # The owner has just added them. The page notices by itself.
    owner = await house.visit("Mia", path="settings")
    await button(owner, "Edit Dino").click()
    await button(owner.get_by_role("group", name="Stream"), "Editor").click()
    await button(owner.get_by_role("dialog"), "Save").click()
    await expect(page.locator(".nav a")).to_have_count(5)


@pytest.mark.parametrize("role", [OWNER, MANAGER])
async def test_only_the_owner_ends_the_pause(house, role):
    sign_in(house.db, "Robin")
    house.db.set_setting("pause", True)
    page = await house.visit("Anna", role)
    await expect(page.locator(".paused")).to_contain_text("until you end the pause" if role is OWNER else "until the owner of this Castwerk ends the pause")
    assert await button(page, "End the pause").count() == (role is OWNER)


async def test_only_accounts_that_somebody_can_connect_are_counted(house):
    sign_in(house.db, "Robin")
    house.account("reddit", house.second(), status="needs_login")
    house.account("reddit", status="needs_login")
    page = await house.visit("Ben", (False, {1: "manager", 2: "editor"}), "accounts")
    await expect(page.get_by_title("Accounts to sign in to")).to_have_text("1")

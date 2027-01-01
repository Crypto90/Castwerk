# ruff: noqa: F811 - fixtures of other files are imported
"""Several people in the interface: inviting, joining, signing in, and what is there for whom. The real interface talks to the real server.

Whatever somebody sees or can press must not be refused by the server, so every test ends with a look at the answers.
"""

import asyncio
import os
import re
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from conftest import NOWHERE
from playwright.async_api import async_playwright, expect
from test_api import PASSWORD, sign_in
from test_design import interface, packages  # noqa: F401

from castwerk.app import COOKIE, Sessions, create_app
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

    async def ask(method: str, path: str, body: dict | None = None) -> None:
        """Another owner does something, on a device of their own."""
        cookies = {COOKIE: Sessions(db).create(People(db).first_owner()["id"])}
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}/api", headers={"X-Castwerk": "1"}, cookies=cookies, trust_env=False) as owner:
            reply = await owner.request(method, path, json=body)
            assert reply.status_code == 200, reply.text

    async def give(name: str, owner: bool, projects: dict) -> None:
        await ask("PUT", f"/people/{user(name)['id']}", {"name": name, "owner": owner, "projects": projects})

    def note(reply) -> None:
        asked = f"{reply.request.method} {reply.url.split('/api')[-1]} {reply.status}"
        # What was on its way while somebody signed out, lost the role or the project is refused, and nobody sees it.
        if reply.status >= 400 and not re.fullmatch(r"GET (.* 401|/checkup 403|/live\?brand=\d+ 40[34]|/brands/\d+/settings 40[34])", asked):
            problems.append(asked)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            executable_path=os.environ.get("CASTWERK_TEST_CHROMIUM") or None, env={**os.environ, **NOWHERE, "no_proxy": "castwerk.lan"},
            args=["--host-resolver-rules=MAP castwerk.lan 127.0.0.1"],
        )

        async def visit(name: str = "", role: tuple[bool, dict] = OWNER, path: str = "", host: str = "127.0.0.1", **options):
            context = await browser.new_context(base_url=f"http://{host}:{port}", **{"locale": "en-GB", **options})
            context.set_default_timeout(30_000)
            if name:
                await context.add_cookies([{"name": COOKIE, "value": sign_in(db, name, *role), "url": f"http://{host}:{port}"}])
            page = await context.new_page()
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.on("response", note)
            await page.goto(f"/#/{path}")
            return page

        yield SimpleNamespace(app=app, db=db, visit=visit, user=user, second=second, account=account, problems=problems, people=People(db), ask=ask, give=give)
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
    await expect(page.locator(".toast", has_text="Ben is removed")).to_be_visible()
    assert {*await page.locator(".toast").all_inner_texts()} <= {"Saved", "Ben is removed"}  # nobody has to be told what they did themselves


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
    await expect(sheet.get_by_text("only uses the phone from the settings when you allow it")).to_have_count(int(allow))  # it was changed above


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
    await expect(page.locator(".main").get_by_text("A manager of this project looks after")).to_have_count(int(role is EDITOR))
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
    house.db.of(1).set_setting("notify_by", house.user("Robin")["id"] + 1)  # Ben, who comes next. He does not get to see an address of the owner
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
    await expect(page.locator(".toast", has_text="The project “Client” was deleted.")).to_be_visible()
    assert {*await page.locator(".toast").all_inner_texts()} <= {"Project added", "The project “Client” was deleted."}
    assert len(house.db.all("SELECT id FROM brands")) == 1

    second = house.second()
    house.account("discord", second)  # a project with accounts cannot be deleted, so there is no button for it
    await page.goto(f"/#/settings/{second}")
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
    await expect(page.locator(".acc button")).to_have_text(buttons)
    await expect(button(page, "Add account")).to_have_count(int(role is not EDITOR))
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
    await expect(button(page, "End the pause")).to_have_count(int(role is OWNER))


async def test_only_accounts_that_somebody_can_connect_are_counted(house):
    sign_in(house.db, "Robin")
    house.account("discord", house.second(), status="needs_login")
    house.account("discord", status="needs_login")
    page = await house.visit("Ben", (False, {1: "manager", 2: "editor"}), "accounts")
    await expect(page.get_by_title("Accounts to sign in to")).to_have_text("1")


@pytest.mark.parametrize(("role", "locked", "count"), [(MANAGER, True, "2"), (MANAGER, False, "1"), (OWNER, False, "3")])
async def test_nobody_is_sent_to_an_account_that_only_the_owner_can_connect(house, monkeypatch, role, locked, count):
    """Without the container a manager gets no window, and the phone belongs to the owner in any case."""
    monkeypatch.setattr(Browsers, "locked", property(lambda _self: locked))
    sign_in(house.db, "Robin")
    for platform in ("reddit", "discord", "twitch"):
        house.account(platform, status="needs_login")
    page = await house.visit("Anna", role, "accounts")
    await expect(page.get_by_title("Accounts to sign in to")).to_have_text(count)
    phone = page.locator(".acc", has_text="My twitch")
    await expect(phone.get_by_text("The owner of this Castwerk connects one.")).to_have_count(int(role is MANAGER))


# ---------------------------------------------------------------- somebody loses a role, a project or an account while they look at it


def news(page, words: str):
    """What Castwerk says by itself."""
    return page.locator(".toast", has_text=words)


async def test_adding_an_account_ends_with_the_role(house):
    sign_in(house.db, "Robin")
    page = await house.visit("Anna", MANAGER, "accounts")
    sheet = page.get_by_role("dialog")
    await button(page, "Add account").click()
    await expect(sheet.get_by_role("button", name="Discord")).to_be_visible()
    await house.give("Anna", *EDITOR)
    await expect(sheet).to_have_count(0)
    await expect(news(page, "You are an editor in “Stream” now")).to_be_visible()
    await expect(page.get_by_text("A manager of your project connects them")).to_be_visible()

    await house.give("Anna", *MANAGER)
    await expect(button(page, "Add account")).to_be_visible()
    await expect(sheet).to_have_count(0)  # it does not come back by itself
    await button(page, "Add account").click()
    await sheet.get_by_role("button", name="Discord").click()
    await sheet.get_by_label("Name").fill("Ours")
    await house.give("Anna", False, {})
    await expect(page.get_by_role("heading", name="You are not in a project yet")).to_be_visible()
    await expect(news(page, "You are not in the project “Stream” any more")).to_be_visible()
    await expect(sheet).to_have_count(0)


async def test_the_project_of_a_new_account_is_taken_away(house):
    second = house.second()
    sign_in(house.db, "Robin")
    page = await house.visit("Anna", (False, {1: "manager", second: "manager"}), "accounts")
    await button(page, "Add account").click()
    sheet = page.get_by_role("dialog")
    await sheet.get_by_role("button", name="Reddit").click()
    await sheet.get_by_label("Name").fill("Ours")
    await sheet.get_by_label("Project").select_option("Studio")
    await house.give("Anna", *MANAGER)
    await expect(news(page, "You are not in the project “Studio” any more")).to_be_visible()
    await expect(sheet.get_by_label("Project").locator("option:checked")).to_have_text("Stream")  # it says where the account goes now
    await expect(sheet.get_by_label("Name")).to_have_value("Ours")
    await button(sheet, "Save").click()
    await expect(page.get_by_role("heading", name="Ours")).to_be_visible()
    assert house.db.one("SELECT brand_id FROM accounts")["brand_id"] == 1


@pytest.mark.parametrize("opened", ["Settings", "Open window"])
@pytest.mark.parametrize("change", ["role", "project", "moved away", "removed"])
async def test_the_sheet_of_an_account_ends_with_the_right_to_it(house, monkeypatch, opened, change):
    monkeypatch.setattr(Browsers, "locked", property(lambda _self: True))

    async def nothing(*_args) -> None:
        """There is no screen here."""

    monkeypatch.setattr(Browsers, "open_for_human", nothing)
    second = house.second()
    sign_in(house.db, "Robin")
    account = house.account("reddit")
    page = await house.visit("Anna", (False, {1: "manager", second: "editor"}), "accounts")
    if opened == "Open window":
        async with page.expect_response("**/api/accounts"):  # the page looks at the accounts again
            await button(page, opened).click()
    else:
        await button(page, opened).click()
    sheet = page.get_by_role("dialog")
    await expect(sheet.get_by_role("heading", name="My reddit")).to_be_visible()
    if change in ("role", "project"):
        await house.give("Anna", False, {second: "editor"} | ({1: "editor"} if change == "role" else {}))
        await expect(news(page, "You are an editor in “Stream” now" if change == "role" else "You are not in the project “Stream” any more")).to_be_visible()
    else:
        await house.ask(*(("DELETE", f"/accounts/{account}") if change == "removed" else ("PATCH", f"/accounts/{account}", {"brand_id": second})))
        await expect(news(page, "“My reddit” was removed or moved to another project")).to_be_visible()
    await expect(sheet).to_have_count(0)
    await expect(page.locator(".toast")).to_have_count(1)  # one reason is enough
    await house.give("Anna", False, {1: "manager", second: "manager"})
    if change != "removed":
        await expect(button(page, opened)).to_be_visible()
    await expect(sheet).to_have_count(0)


async def test_an_account_changes_while_its_settings_are_open(house):
    """What was not touched here stays as somebody else has just made it, and the sheet stays open."""
    second, third = house.second(), house.db.insert("brands", name="Club", created_at="now")
    sign_in(house.db, "Robin")
    account = house.account("reddit", options={"daily_limit": 3})
    page = await house.visit("Anna", (False, {1: "manager", second: "manager", third: "manager"}), "accounts")
    await button(page, "Settings").click()
    sheet = page.get_by_role("dialog")
    await sheet.get_by_label("Project").select_option("Club")
    await sheet.get_by_label("Minutes between two posts").fill("20")
    await house.ask("PATCH", f"/accounts/{account}", {"brand_id": second, "label": "Ours"})
    await expect(sheet.get_by_role("heading", name="Ours")).to_be_visible()
    await house.give("Anna", False, {1: "manager", second: "manager"})
    await expect(sheet.get_by_label("Project").locator("option:checked")).to_have_text("Studio")  # the chosen one is gone, so it stays where it is
    await expect(sheet.get_by_label("Name")).to_have_value("Ours")
    await button(sheet, "Save").click()
    await expect(sheet).to_have_count(0)
    [found] = house.db.all("SELECT brand_id, label, options FROM accounts")
    assert found == {"brand_id": second, "label": "Ours", "options": {"daily_limit": 3, "min_gap_minutes": 20}}


async def test_the_phone_of_an_account_is_for_owners(house):
    """The sheet names a place that is really there, and closes when somebody is no owner any more."""
    house.account("twitch")
    sign_in(house.db, "Robin"), sign_in(house.db, "Mia")
    page = await house.visit("Anna", OWNER, "accounts")
    sheet, hint = page.get_by_role("dialog"), page.get_by_text("only uses the phone from the settings when you allow it")
    await button(page, "Phone").click()
    await expect(sheet.get_by_text("The phone from the settings", exact=True)).to_be_visible()
    await page.wait_for_load_state("networkidle")
    assert await hint.count() == 0  # the others are owners, there is nothing to allow
    await house.give("Mia", *EDITOR)
    await expect(hint).to_contain_text("“Name and posting times”")
    await sheet.get_by_role("link", name="Open the settings of the project").click()
    box = page.locator("form", has=page.get_by_role("heading", name="Name and posting times"))
    await expect(box.get_by_role("switch", name="May use the phone from the settings")).to_be_visible()

    await page.goto("/#/accounts")
    await button(page, "Phone").click()
    await house.give("Anna", *MANAGER)
    await expect(news(page, "You are not an owner any more")).to_be_visible()
    await expect(sheet).to_have_count(0)
    await expect(page.locator(".toast")).to_have_count(1)


async def test_settings_that_are_only_for_managers_close(house):
    """What an editor may do as well stays, with everything that was typed."""
    sign_in(house.db, "Robin")
    page = await house.visit("Anna", MANAGER, "settings")
    await page.get_by_label("Name of the text block").fill("Tags")
    await page.get_by_label("Text", exact=True).fill("#live")
    await page.locator("form", has_text="Posting times").get_by_label("Name", exact=True).fill("Not saved")
    await button(page, "Connect Twitch").click()
    await expect(page.get_by_role("dialog")).to_be_visible()
    await house.give("Anna", *EDITOR)
    await expect(news(page, "You are an editor in “Stream” now")).to_be_visible()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    assert await headings(page) == ["You", "Stream", "Text blocks"]
    await expect(page.get_by_label("Text", exact=True)).to_have_value("#live")
    await button(page, "Add").click()
    await expect(page.locator(".main").get_by_text("#live")).to_be_visible()

    await page.reload()
    await house.give("Anna", *MANAGER)
    await page.get_by_label("Name of the key").fill("Of Anna")
    assert await page.locator(".toast").count() == 0  # nothing is lost, so nothing is said
    await button(page, "Create key").click()
    await expect(page.get_by_role("dialog").get_by_label("New key")).to_be_visible()
    await house.give("Anna", False, {})
    await expect(news(page, "You are not in the project “Stream” any more")).to_be_visible()
    assert await headings(page) == ["You"]
    assert house.db.all("SELECT id FROM api_keys") == []


async def test_a_project_is_deleted_while_somebody_looks(house):
    second = house.second()
    sign_in(house.db, "Robin")
    page = await house.visit("Anna", (False, {1: "manager", second: "manager"}), f"settings/{second}")
    name = page.locator("form", has_text="Posting times").get_by_label("Name", exact=True)
    await name.fill("Not saved")
    await house.ask("DELETE", f"/brands/{second}")
    await expect(news(page, "The project “Studio” was deleted")).to_be_visible()
    await expect(name).to_have_value("Stream")


async def test_owners_work_at_the_same_time(house):
    """One of them has the form of somebody open, the other one changes this person, deletes a project, and removes the person."""
    second = house.second()
    third = house.db.insert("brands", name="Club", created_at="now")
    sign_in(house.db, "Robin"), sign_in(house.db, "Ben", *EDITOR)
    page = await house.visit("Olga", OWNER, "settings")
    sheet = page.get_by_role("dialog")
    await button(page, "Edit Ben").click()
    await button(sheet.get_by_role("group", name="Club"), "Editor").click()
    await house.give("Ben", False, {1: "manager", second: "editor"})
    await expect(button(sheet.get_by_role("group", name="Studio"), "Editor")).to_have_attribute("aria-pressed", "true")
    await house.ask("DELETE", f"/brands/{third}")
    await expect(sheet.get_by_role("group", name="Club")).to_have_count(0)
    await sheet.get_by_label("Name").fill("Benno")
    await button(sheet, "Save").click()
    await expect(sheet).to_have_count(0)
    assert house.people.person(house.user("Benno")["id"]).roles == {1: "manager", second: "editor"}

    await button(page, "Edit Benno").click()
    await house.ask("DELETE", f"/people/{house.user('Benno')['id']}")
    await expect(news(page, "“Benno” was removed meanwhile")).to_be_visible()
    await expect(sheet).to_have_count(0)


@pytest.mark.parametrize("opened", ["Invite somebody", "Edit Ben", "Add a project"])
async def test_what_only_an_owner_may_closes(house, opened):
    sign_in(house.db, "Robin"), sign_in(house.db, "Ben", *EDITOR)
    page = await house.visit("Olga", OWNER, "settings")
    await button(page, opened).click()
    await page.get_by_role("dialog").get_by_label("Name", exact=True).fill("Clara")
    await house.give("Olga", *MANAGER)
    await expect(news(page, "You are not an owner any more")).to_be_visible()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    assert "This Castwerk" not in await headings(page)


async def test_no_link_for_a_password_that_the_container_sets(house):
    """The server refuses it, see test_people.py. Here is what the owner reads."""
    sign_in(house.db, "Robin")
    page = await house.visit("Olga", OWNER, "settings")
    refusal = {"detail": "the password is set by CASTWERK_PASSWORD, change it there"}
    await page.route("**/api/people/*/invite", lambda route: route.fulfill(status=409, json=refusal))
    await button(page, "Edit Robin").click()
    sheet = page.get_by_role("dialog")
    await button(sheet, "New link").click()
    await expect(sheet.get_by_text("CASTWERK_PASSWORD")).to_be_visible()
    await expect(sheet.get_by_role("heading", name="Robin")).to_be_visible()
    assert house.problems == [f"POST /people/{house.user('Robin')['id']}/invite 409"]
    house.problems.clear()


async def test_the_message_address_of_the_owner(house):
    """Messages of other projects may go there too, so a manager only reads whose it is."""
    sign_in(house.db)
    house.db.of(1).set_setting("notify_url", "https://ntfy.example/of-the-owner")
    page = await house.visit("Anna", MANAGER, "settings")
    note = page.get_by_text("The messages go to an address that Owner has entered.")
    await expect(note).to_be_visible()
    field = page.get_by_label("Message address")
    assert await field.input_value() == "" and "of-the-owner" not in await page.content()
    form = page.locator("form", has=page.get_by_role("heading", name="Messages"))
    await form.get_by_label("Tell me").select_option("all")
    await button(form, "Save").click()
    await expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    await expect(note).to_be_visible()
    settings = house.db.of(1)
    assert (settings.setting("notify_url"), settings.setting("notify_on")) == ("https://ntfy.example/of-the-owner", "all")


async def test_moving_an_account_with_planned_posts(house):
    """They stay behind, and nobody would know why they do not go out."""
    account, second = house.account("discord"), house.second()
    house.account("telegram")
    failed = house.account("mastodon")
    post = house.db.insert("posts", brand_id=1, status="scheduled", text="x", created_at="now", updated_at="now")
    for number, status in ((account, "queued"), (failed, "failed")):  # the post as a whole has failed, but this account still has its turn
        house.db.insert("targets", post_id=post, account_id=number, post_type="message", status=status, due_at="2100-01-01T00:00:00Z")
    note = "Posts that are planned for this account stay in the old project."
    # At first there is only one person, who has planned it. Then the author is gone, and at last there are two people.
    page = await house.visit("Anna", path="accounts")
    for author, others in (("Anna", False), (None, True), ("Anna", True)):
        if author and others:
            page = await house.visit("Robin", path="accounts")
        house.db.update("posts", post, created_by=author and house.user(author)["id"])
        await page.reload()
        for label, planned in (("My discord", True), ("My telegram", False)):
            await page.locator(".acc", has_text=label).get_by_role("button", name="Settings").click()
            sheet = page.get_by_role("dialog")
            await expect(sheet.get_by_text(note)).to_have_count(0)
            await sheet.get_by_label("Project", exact=True).select_option(str(second))
            await expect(sheet.get_by_text(note)).to_have_count(int(others and planned))
            await page.keyboard.press("Escape")


async def test_what_goes_with_a_project(house):
    second = house.second()
    sign_in(house.db)
    page = await house.visit("Anna", path=f"settings/{second}")
    asked = []

    def ask(dialog):
        asked.append(dialog.message)
        asyncio.ensure_future(dialog.dismiss())

    page.on("dialog", ask)
    await button(page, "Delete the project").click()
    assert asked == ["Delete the project Studio?\n\nAll its posts and drafts are deleted too. What is online stays online."]


async def test_the_address_goes_while_its_page_is_open(house):
    """Whoever has entered it is no manager any more. The page must not show it as if the messages still went there."""
    sign_in(house.db)
    page = await house.visit("Anna", path="settings")
    robin = sign_in(house.db, "Robin", False, MANAGER[1]) and house.user("Robin")["id"]
    settings = house.db.of(1)
    settings.set_setting("notify_url", "https://ntfy.example/robin")
    settings.set_setting("notify_by", robin)
    await page.reload()
    field = page.get_by_label("Message address")
    await expect(field).to_have_value("https://ntfy.example/robin")
    await page.locator("li, .person, article", has_text="Robin").get_by_role("button", name="Edit Robin").first.click()
    sheet = page.get_by_role("dialog")
    await sheet.get_by_text("Editor", exact=True).last.click()
    await expect(sheet.get_by_text("no longer go to an address they have entered")).to_be_visible()
    await button(sheet, "Save").click()
    await expect(field).to_have_value("")


async def test_saving_messages_brings_no_old_address_back(house):
    """Somebody else has replaced it, or its manager is gone, while this page was open and half changed."""
    robin = sign_in(house.db, "Robin", False, MANAGER[1]) and house.user("Robin")["id"]
    settings = house.db.of(1)
    settings.set_setting("notify_url", "https://ntfy.example/robin")
    settings.set_setting("notify_by", robin)
    page = await house.visit("Anna", path="settings")
    field, form = page.get_by_label("Message address"), page.locator("form", has=page.get_by_role("heading", name="Messages"))
    await expect(field).to_have_value("https://ntfy.example/robin")
    await form.get_by_label("Tell me").select_option("all")
    await house.give("Robin", False, {"1": "editor"})
    await page.wait_for_timeout(400)
    await expect(form.get_by_label("Tell me")).to_have_value("all")  # what was chosen here stays
    await button(form, "Save").click()
    await expect(field).to_have_value("")
    assert (settings.setting("notify_by"), settings.setting("notify_on")) == (robin, "all")
    await house.ask("PUT", "/brands/1/settings", {"notify_url": "https://ntfy.example/new"})
    await expect(field).to_have_value("https://ntfy.example/new")


async def test_what_is_typed_stays_while_an_answer_is_on_its_way(house):
    sign_in(house.db, "Robin", False, MANAGER[1])
    page = await house.visit("Anna", path="settings")
    field, held = page.get_by_label("Message address"), asyncio.Event()
    await expect(field).to_have_value("")

    async def slow(route):
        await held.wait()
        await route.continue_()

    await page.route("**/api/brands/1/settings", slow)
    async with page.expect_request("**/api/brands/1/settings"):
        await house.give("Robin", False, {"1": "editor"})
    await field.fill("https://ntfy.example/typed")
    async with page.expect_response("**/api/brands/1/settings"):
        held.set()
    await page.wait_for_timeout(300)
    await expect(field).to_have_value("https://ntfy.example/typed")

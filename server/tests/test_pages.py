# ruff: noqa: F811 - fixtures of other files are imported
"""The pages for writing, planning and files, as people with different roles see them: the real interface with the real server.

There are two projects, “Stream” (1) and “Studio” (2). Nothing that somebody can press here may be refused by the server.
"""

import asyncio
import json
import re
import secrets
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from playwright.async_api import expect
from test_api import sign_in
from test_design import interface, packages, save, saved  # noqa: F401
from test_design import opened as browser

from castwerk import clock
from castwerk.app import COOKIE, Sessions
from castwerk.browser import Browsers

# Besides the owner, whose page is open at first
PEOPLE = {"Max": {1: "manager"}, "Ellie": {1: "editor"}, "Bo": {1: "editor", 2: "manager"}}
A_MANAGER = "A manager of this project finishes this post."


@pytest.fixture(autouse=True)
def locked(monkeypatch):
    """As in the container, where a manager may open windows."""
    monkeypatch.setattr(Browsers, "locked", property(lambda _self: True))


@asynccontextmanager
async def office(config, interface, *names: str, **options):
    async with browser(config, interface, **options) as page:
        db, stamp = page.db, clock.iso(clock.now())
        db.update("brands", 1, name="Stream")
        db.insert("brands", name="Studio", color="#12936a", created_at=stamp)
        cookies = {"Owner": Sessions(db).create(1)} | {name: sign_in(db, name, False, PEOPLE[name]) for name in names}
        refused, asked = [], set()
        page.on("request", lambda request: any(part in request.url for part in ("/api/events", "/api/media?name=")) or asked.add(request))
        for end in ("requestfinished", "requestfailed"):
            page.on(end, asked.discard)

        def note(reply) -> None:
            """What nobody sees does not count. The page asks for a check soon after somebody has typed, and for the stream of the project.
            When that project or a file is taken away in this very moment, it is refused, and asked again as soon as the page knows more."""
            on_its_way = reply.status == 404 and re.search(r"/api/(check|live\?brand=\d+)$", reply.url)
            if reply.status >= 400 and not on_its_way:
                refused.append((reply.request.method, reply.url, reply.status))

        page.on("response", note)

        def account(platform: str, brand: int = 1, **more) -> int:
            return db.insert("accounts", brand_id=brand, platform=platform, label=f"My {platform}", created_at=stamp, status="connected", options=more)

        def post(*targets: tuple, **more) -> int:
            """`targets` are (account, post type, status, options)."""
            number = db.insert("posts", **{"brand_id": 1, "text": "Hello", "created_at": stamp, "updated_at": stamp, **more})
            for number_of, kind, status, extra in targets:
                db.insert("targets", post_id=number, account_id=number_of, post_type=kind, status=status, options=extra)
            return number

        def file(brand: int, **more) -> int:
            return db.insert("media", **{
                "name": f"of-{brand}.png", "file": secrets.token_hex(8), "kind": "image", "mime": "image/png", "width": 10, "height": 10, "size": 1, "sha256": "",
                "brand_id": brand, "created_at": stamp, **more,
            })

        async def be(name: str) -> None:
            await page.goto("about:blank")
            await page.context.add_cookies([{"name": COOKIE, "value": cookies[name], "url": "http://127.0.0.1"}])

        async def ask(method: str, path: str, body: dict | None = None) -> dict:
            """The owner does something somewhere else, while the page is open and has the answers to what it asked before."""
            while asked:
                await asyncio.sleep(0.02)
            base = page.url.split("/#")[0]
            async with httpx.AsyncClient(base_url=f"{base}/api", headers={"X-Castwerk": "1"}, cookies={COOKIE: cookies["Owner"]}, trust_env=False) as owner:
                reply = await owner.request(method, path, json=body)
                assert reply.status_code == 200, reply.text
                return reply.json()

        async def give(name: str, projects: dict) -> None:
            await ask("PUT", f"/people/{db.one('SELECT id FROM users WHERE name=?', name)['id']}", {"name": name, "projects": projects})

        async def picture(route) -> None:
            """What `file` makes exists only in the database, and an empty place is no refusal."""
            await (route.fulfill(content_type="image/png", body=b"") if route.request.method == "GET" else route.continue_())

        await page.route("**/api/media/*/*", picture)
        yield SimpleNamespace(page=page, db=db, account=account, post=post, file=file, be=be, ask=ask, give=give, refused=refused)
        assert refused == []


def region(page, name: str):
    return page.get_by_role("region", name=name)


def places(page):
    return region(page, "Where it goes").locator(".who")


def buttons(row):
    return row.get_by_role("button")


# ---------------------------------------------------------------- the composer


async def test_only_projects_of_this_person_with_their_accounts(config, interface):
    async with office(config, interface, "Ellie", "Bo") as at:
        page = at.page
        at.account("x"), at.account("bluesky", 2)
        await at.be("Ellie")
        await page.goto("/#/compose")
        await expect(places(page)).to_have_text(["XMy xX"])
        await expect(page.get_by_label("Project")).to_have_count(0)  # there is nothing to choose
        await at.be("Bo")
        await page.goto("/#/compose")
        await expect(page.get_by_label("Project").locator("option")).to_have_text(["Stream", "Studio"])
        await page.get_by_label("Project").select_option("Studio")
        await expect(places(page)).to_have_text(["BlueskyMy blueskyBluesky"])


async def test_another_project_keeps_the_files_but_not_the_accounts(config, interface):
    async with office(config, interface, "Bo") as at:
        page, x = at.page, at.account("x")
        at.account("bluesky", 2)
        number = at.post((x, "post", "draft", {}), media=[at.file(1)])
        await at.be("Bo")
        await page.goto(f"/#/compose/{number}")
        await expect(page.get_by_text("1 selected")).to_be_visible()
        await page.get_by_label("Project").select_option("Studio")
        await expect(page.get_by_text("1 selected")).to_have_count(0)
        await expect(region(page, "Content").locator(".tile img")).to_have_count(1)
        await page.get_by_role("button", name="Save as draft").click()
        await expect(page.get_by_role("dialog")).to_be_visible()
        assert at.db.one("SELECT brand_id, media FROM posts") == {"brand_id": 2, "media": [1]} and at.db.all("SELECT id FROM targets") == []


async def test_uploads_go_into_the_project_of_the_post(config, interface, samples):
    """Also those for a single account, those made with the picture editor, and those of the library."""
    async with office(config, interface) as at:
        page = at.page
        at.account("x"), at.account("bluesky", 2)
        brands = lambda: [file["brand_id"] for file in page.files()]  # noqa: E731
        await page.goto("/#/compose")
        await page.get_by_label("Project").select_option("Studio")
        content = region(page, "Content")
        await content.locator("input[type=file]").set_input_files(samples / "wide.jpg")
        await expect(content.locator(".tile")).to_have_count(1)
        await region(page, "Where it goes").get_by_role("button", name="Post or thread").click()
        details = region(page, "Details per account")
        await details.get_by_label("Different images or videos here").check()
        await page.get_by_role("dialog").get_by_role("button", name="Done").click()
        await details.locator("input[type=file]").set_input_files(samples / "tall.jpg")
        await expect(details.locator(".tile")).to_have_count(2)
        assert brands() == [2, 2]

        await content.get_by_role("button", name="Make a picture").click()
        await expect(page.get_by_label("Belongs to the project")).to_have_count(0)  # to that of the post
        await save(page)
        await saved(page).get_by_role("button", name="Use in this post").click()
        await expect(content.locator(".tile")).to_have_count(2)
        assert brands() == [2, 2, 2]

        await page.goto("/#/media")
        await expect(page.get_by_text("New files belong to the project Stream.")).to_be_visible()
        await page.get_by_label("Project").select_option("Studio")
        await expect(page.get_by_text("New files belong to the project Studio.")).to_be_visible()
        await page.locator(".drop input[type=file]").set_input_files(samples / "square.png")
        await expect(page.locator(".tile")).to_have_count(4)
        await page.get_by_role("button", name="Make a picture").click()
        await expect(page.get_by_label("Channel")).to_have_count(0)
        await save(page)
        assert brands() == [2, 2, 2, 2, 2]
        await page.keyboard.press("Escape")
        await page.get_by_label("Belongs to the project").select_option("Stream")
        await save(page)
        await saved(page).get_by_role("button", name="Use in a new post").click()
        assert brands() == [2, 2, 2, 2, 2, 1]


async def test_a_file_starts_a_post_in_its_own_project(config, interface):
    async with office(config, interface) as at:
        page = at.page
        at.account("x"), at.account("bluesky", 2), at.file(2), at.file(1)
        await page.goto("/#/media")
        await page.locator(".tile").nth(1).click()
        await page.get_by_role("button", name="Use in a new post").click()
        await expect(page.locator(".top").get_by_label("Project")).to_have_value("2")
        await page.get_by_role("button", name="Post or thread").click()
        await page.goto("/#/media")
        await page.locator(".tile").nth(0).click()
        await page.get_by_role("button", name="Use in a new post").click()
        await expect(region(page, "Content").locator(".tile")).to_have_count(2)
        await expect(page.locator(".top").get_by_label("Project")).to_have_value("2")  # it was begun already
        await expect(page.get_by_text("1 selected")).to_be_visible()


async def test_the_library_of_a_post_starts_with_its_project(config, interface):
    async with office(config, interface) as at:
        page = at.page
        at.account("x"), at.file(1), at.file(1), at.file(2)
        await page.goto("/#/compose")
        await page.get_by_role("button", name="From the library").click()
        sheet = page.get_by_role("dialog")
        await expect(sheet.locator(".tile")).to_have_count(2)
        await sheet.get_by_label("Project").select_option("All projects")
        await expect(sheet.locator(".tile")).to_have_count(3)


async def test_an_editor_does_not_turn_automatic_on(config, interface):
    """Only for an account on “I press the button”. For the others, they may choose what is less than automatic."""
    async with office(config, interface, "Ellie", "Max") as at:
        page = at.page
        accounts = {at.account("instagram", mode="assist"): False, at.account("x"): False, at.account("bluesky"): True}  # whether it posts by itself
        posts = {at.post((account, "post", "draft", {})): automatic for account, automatic in accounts.items()}
        details = region(page, "Details per account")
        for name in ("Max", "Ellie"):
            await at.be(name)
            for number, automatic in posts.items():
                await page.goto(f"/#/compose/{number}")
                await expect(details.get_by_text("How it is sent")).to_be_visible()
                field = details.get_by_label("How it is sent")
                if name == "Ellie" and not automatic:
                    await expect(details.get_by_text(A_MANAGER)).to_be_visible()
                    await expect(field).to_have_count(0)
                else:
                    await expect(field.locator("option").nth(1)).to_have_text("Automatic")
                    await expect(field.locator("option").nth(2)).to_have_text("I press the button" if name == "Max" else "Not automatic")
                    await field.select_option("assist")
                    await expect(details.get_by_text(A_MANAGER if name == "Ellie" else "One click fills everything in")).to_be_visible()


async def test_details_for_all_accounts_leave_out_automatic(config, interface):
    """Nobody has set it for the second account, so the interface must not say that a manager has."""
    async with office(config, interface, "Ellie") as at:
        page = at.page
        accounts = at.account("instagram"), at.account("instagram", mode="assist")
        number = at.post((accounts[0], "post", "draft", {"mode": "auto", "comment": "Hi"}), (accounts[1], "post", "draft", {}))
        await at.be("Ellie")
        await page.goto(f"/#/compose/{number}")
        await page.get_by_role("button", name="Use these details for all Instagram accounts").click()
        await expect(page.get_by_text("Copied to the other accounts")).to_be_visible()
        await expect(page.get_by_text("A manager has set this post")).to_have_count(0)
        await page.get_by_role("button", name="Save as draft").click()
        await expect(page.get_by_role("dialog")).to_be_visible()
        assert [row["options"] for row in at.db.all("SELECT options FROM targets ORDER BY account_id")] == [{"comment": "Hi"}, {"comment": "Hi"}]


async def test_an_editor_changes_a_post_that_a_manager_made_automatic(config, interface):
    """The server refuses “automatic” from an editor, so the post would not be saved at all. They are told what becomes of it."""
    async with office(config, interface, "Ellie") as at:
        page = at.page
        x, other = at.account("x"), at.account("bluesky")
        number = at.post((x, "post", "draft", {"mode": "auto", "text": "Mine"}), (other, "post", "draft", {"mode": "auto"}))
        await at.be("Ellie")
        await page.goto(f"/#/compose/{number}")
        await expect(page.get_by_text("A manager has set this post to go out by itself on My x. If you save it, it waits there for a manager.")).to_be_visible()
        await page.get_by_role("button", name="Save as draft").click()
        await expect(page.get_by_role("dialog")).to_be_visible()
        assert [row["options"] for row in at.db.all("SELECT options FROM targets ORDER BY account_id")] == [{"text": "Mine"}, {}]  # the other one posts by itself anyway
        await page.goto(f"/#/compose/{number}")
        await expect(page.get_by_text("1 selected").or_(page.get_by_text("2 selected"))).to_be_visible()
        await expect(page.get_by_text("A manager has set this post")).to_have_count(0)


async def test_an_account_that_gets_lost_is_mentioned(config, interface):
    """The account has moved to a project of others. Somebody who is not there cannot keep it in the post."""
    async with office(config, interface, "Ellie", "Bo") as at:
        page = at.page
        number = at.post((at.account("bluesky", 2), "post", "draft", {}), (at.account("x"), "post", "draft", {}))
        warning = page.get_by_text("This post also goes to an account of a project that you are not in.")
        await at.be("Ellie")
        await page.goto(f"/#/compose/{number}")
        await expect(page.get_by_text("1 selected")).to_be_visible()
        await expect(warning).to_be_visible()
        await at.be("Bo")
        await page.goto(f"/#/compose/{number}")
        await expect(page.get_by_text("2 selected")).to_be_visible()
        await expect(warning).to_have_count(0)


async def test_the_stream_is_that_of_the_project(config, interface):
    async with office(config, interface, "Ellie") as at:
        page = at.page
        x, other = at.account("x"), at.account("bluesky", 2)
        at.db.insert("api_keys", name="OBS", token_hash="h", ending="h", scope="live", brand_id=2, user_id=1, created_at="now", used_at="now")
        unknown = page.get_by_text("Castwerk does not know yet when you are live.")
        await page.goto("/#/compose")
        await page.get_by_role("button", name="When I go live").click()
        await expect(unknown).to_be_visible()
        await expect(page.get_by_role("link", name="Connect Twitch or OBS")).to_have_attribute("href", "#/settings/1")
        await page.get_by_label("Project").select_option("Studio")
        await expect(page.get_by_text("It goes out about")).to_be_visible()
        await expect(unknown).to_have_count(0)

        at.post((x, "post", "draft", {}), status="live", on_live="once")
        at.post((other, "post", "draft", {}), status="live", on_live="once", brand_id=2, text="Of the studio")
        await page.goto("/#/plan")
        await page.reload()
        await expect(page.locator(".line")).to_have_count(2)
        await expect(unknown).to_have_count(1)
        await page.get_by_label("Project").select_option("Studio")
        await expect(page.locator(".line")).to_have_count(1)
        await expect(unknown).to_have_count(0)
        await at.be("Ellie")
        await page.goto("/#/plan")
        await expect(page.get_by_text("A manager of this project can connect Twitch or OBS.")).to_be_visible()
        await expect(page.get_by_role("link", name="Connect Twitch or OBS")).to_have_count(0)


async def test_what_only_a_manager_can_add(config, interface):
    async with office(config, interface, "Ellie", "Max") as at:
        page = at.page
        for name, link in (("Max", 1), ("Ellie", 0)):
            await at.be(name)
            for path in ("plan", "compose"):
                await page.goto(f"/#/{path}")
                await expect(page.locator(".empty")).to_be_visible()
                await expect(page.locator(".empty").get_by_role("link", name="Add an account")).to_have_count(link)
        at.account("x")
        for name, link in (("Max", 1), ("Ellie", 0)):
            await at.be(name)
            await page.goto("/#/compose")
            await page.get_by_role("button", name="Next free slot").click()
            await expect(page.get_by_text("Stream has no posting times yet.")).to_be_visible()
            await expect(page.get_by_role("link", name="Add some")).to_have_count(link)
            await expect(page.get_by_text("A manager of this project can add some.")).to_have_count(1 - link)


# ---------------------------------------------------------------- the library and the picture editor


async def test_the_library_by_project(config, interface):
    async with office(config, interface, "Ellie") as at:
        page, tiles = at.page, at.page.locator(".tile")
        at.file(1), at.file(1, kind="video", mime="video/mp4"), at.file(2)
        await page.goto("/#/media")
        await expect(tiles).to_have_count(3)
        await page.get_by_label("Project").select_option("Studio")
        await expect(tiles).to_have_count(1)
        await page.get_by_label("Project").select_option("Stream")
        await page.get_by_role("button", name="Videos").click()
        await expect(tiles).to_have_count(1)
        await at.be("Ellie")
        await page.goto("/#/media")
        await expect(tiles).to_have_count(2)
        await expect(page.get_by_label("Project")).to_have_count(0)


async def test_a_file_of_another_project_that_a_post_uses(config, interface):
    """It is there and can be used, but not deleted or changed."""
    async with office(config, interface, "Ellie") as at:
        page = at.page
        at.file(2, name="unknown.png")
        used = at.file(2, name="flyer.png", design=json.dumps({"version": 1}))
        for account in (at.account("x"), at.account("bluesky", 2)):
            at.post((account, "post", "draft", {"media": [used]}), brand_id=1 if account == 1 else 2)
        at.file(1, name="own.png")
        await at.be("Ellie")
        await page.goto("/#/media")
        await expect(page.locator(".tile")).to_have_count(2)
        await expect(page.locator(".tile", has_text="Another project")).to_have_count(1)
        sheet = page.get_by_role("dialog")
        for name, found in (("own.png", ["Close", "Delete", "Put text on it", "Use in a new post"]), ("flyer.png", ["Close", "Use in a new post"])):
            await page.get_by_title(name).click()
            assert await buttons(sheet).evaluate_all("(all) => all.map((button) => button.ariaLabel || button.innerText)") == found
            await sheet.get_by_role("button", name="Close").click()
        await page.get_by_title("flyer.png").click()
        await expect(sheet.get_by_text("This file belongs to another project.")).to_be_visible()
        await sheet.get_by_role("button", name="Use in a new post").click()
        await expect(region(page, "Content").locator(".tile")).to_have_count(1)
        await page.get_by_role("button", name="Save as draft").click()
        await expect(page.get_by_role("dialog")).to_be_visible()
        assert at.db.one("SELECT media, brand_id FROM posts ORDER BY id DESC") == {"media": [used], "brand_id": 1}


async def test_a_changed_picture_stays_in_its_project(config, interface):
    async with office(config, interface) as at:
        page = at.page
        at.file(2, design=json.dumps({"version": 1}))
        await page.goto("/#/design/1")
        await expect(page.get_by_label("Belongs to the project")).to_have_value("2")
        await save(page)
        assert page.files()[-1]["brand_id"] == 2
        at.account("x")
        await page.goto("/#/design/1?post=&pick=&brand=1")  # it was opened for a post of the other project
        await expect(page.get_by_label("Heading")).to_be_visible()
        await expect(page.get_by_label("Belongs to the project")).to_have_count(0)
        await save(page)
        assert page.files()[-1]["brand_id"] == 1


# ---------------------------------------------------------------- the planner


async def test_who_has_written_it(config, interface):
    """In the list and in the post, but only where there is more than one person."""
    async with office(config, interface) as at:
        page = at.page
        number = at.post((at.account("bluesky"), "post", "queued", {}), status="scheduled", scheduled_at="2100-01-04T12:00:00Z", created_by=1)
        await page.goto("/#/plan")
        await page.get_by_role("button", name="List").click()
        line = page.locator(".line")
        await expect(line).to_have_count(1)
        await expect(line).not_to_contain_text("by Owner")
        await page.goto(f"/#/post/{number}")
        await expect(page.get_by_role("dialog").get_by_text("Hello")).to_be_visible()
        await expect(page.get_by_text("Written by")).to_have_count(0)
        sign_in(at.db, "Ellie", False, PEOPLE["Ellie"])
        await page.reload()
        await expect(page.get_by_text("Written by Owner")).to_be_visible()
        await expect(line).to_contain_text("by Owner")


async def test_send_now_leaves_out_what_this_person_may_not_send(config, interface):
    async with office(config, interface, "Ellie") as at:
        page, asked, texts = at.page, [], []
        x, moved = at.account("x"), at.account("bluesky", 2)
        both = at.post((x, "post", "draft", {}), (moved, "post", "draft", {}), status="live", on_live="once")
        await at.be("Ellie")
        await page.goto("/#/plan")
        await expect(page.locator(".line")).to_have_count(1)
        await expect(page.get_by_role("button", name="Send now")).to_have_count(0)
        mine = at.post((x, "post", "draft", {}), status="live", on_live="once")
        await page.reload()
        await expect(page.locator(".line")).to_have_count(2)

        async def answer(route):
            asked.append(route.request.post_data_json)
            await route.fulfill(json={"posts": 1})

        await page.route("**/api/live/now", answer)
        page.once("dialog", lambda dialog: texts.append(dialog.message) or dialog.accept())
        async with page.expect_response("**/api/live/now"):
            await page.get_by_role("button", name="Send now").click()
        assert asked == [{"posts": [mine]}] and "this post" in texts[0] and both != mine


async def test_what_waits_for_a_manager_in_the_planner(config, interface):
    async with office(config, interface, "Ellie", "Max") as at:
        page = at.page
        at.post((at.account("x"), "post", "waiting", {}), status="scheduled", scheduled_at=clock.iso(clock.now()))
        for name, status, link in (("Max", "Your turn", "Finish it"), ("Ellie", "Waiting", "Look at it")):
            await at.be(name)
            await page.goto("/#/plan")
            row = region(page, "Needs you").get_by_role("listitem")
            await expect(row.locator(".tag")).to_have_text(status)
            await expect(row.get_by_role("link")).to_have_text(link)
            await expect(row.get_by_text(A_MANAGER)).to_have_count(int(name == "Ellie"))
            await page.get_by_role("button", name="Week").click()
            await expect(page.locator(".card .tag")).to_have_text(status)


# ---------------------------------------------------------------- one post

ALL = ["It is online", "It is not online", "Skip this one", "Show log"]


@pytest.mark.parametrize(("name", "closed_off", "browser_says", "phone_says"), [
    ("Owner", False, "", ""),
    ("Max", True, "", "The owner finishes this post on the phone."),
    ("Max", False, "The owner finishes this post.", "The owner finishes this post on the phone."),
    ("Ellie", True, A_MANAGER, "The owner finishes this post on the phone."),
])
async def test_who_finishes_a_post(config, interface, monkeypatch, name, closed_off, browser_says, phone_says):
    monkeypatch.setattr(Browsers, "locked", property(lambda _self: closed_off))
    async with office(config, interface, "Ellie", "Max") as at:
        page = at.page
        accounts = at.account("x"), at.account("twitch")
        number = at.post((accounts[0], "post", "waiting", {}), (accounts[1], "story", "waiting", {}), status="scheduled", scheduled_at=clock.iso(clock.now()))
        await at.be(name)
        await page.goto(f"/#/post/{number}")
        rows = page.get_by_role("dialog").locator(".target")
        await expect(rows).to_have_count(2)
        for row, says, more in ((rows.nth(0), browser_says, []), (rows.nth(1), phone_says, ["Open the phone"])):
            expected = ALL if says else [*more, "Fill in, I press the button", *ALL]
            await expect(buttons(row)).to_have_text(expected)
            await expect(row.locator(".tag")).to_have_text("Waiting" if says else "Your turn")
            if says:
                await expect(row.locator(".note")).to_have_text(says)


async def test_what_an_editor_can_do_with_a_post(config, interface):
    async with office(config, interface, "Ellie") as at:
        page = at.page
        x = at.account("x")
        number = at.post((x, "post", "failed", {}), (x, "poll", "queued", {}), status="scheduled", scheduled_at="2100-01-04T12:00:00Z")
        await at.be("Ellie")
        await page.goto(f"/#/post/{number}")
        rows = page.get_by_role("dialog").locator(".target")
        await expect(buttons(rows.nth(0))).to_have_text(["It is online", "Post it now", "Rehearse", "Skip this one", "Show log"])
        await expect(buttons(rows.nth(1))).to_have_text(["Rehearse", "Skip this one", "Show log"])
        await buttons(rows.nth(0)).get_by_text("Show log").click()
        await expect(rows.nth(0).get_by_text("Nothing happened yet.")).to_be_visible()
        await buttons(rows.nth(1)).get_by_text("Skip this one").click()
        await expect(rows.nth(1).locator(".tag")).to_have_text("Cancelled")
        for button in ("Delete", "Duplicate"):
            await expect(page.get_by_role("dialog").get_by_role("button", name=button)).to_be_visible()


async def test_an_account_of_another_project_in_a_post(config, interface):
    async with office(config, interface, "Ellie", "Bo") as at:
        page = at.page
        moved, x = at.account("bluesky", 2), at.account("x")
        number = at.post((moved, "post", "failed", {}), (x, "post", "failed", {}), status="scheduled", scheduled_at=clock.iso(clock.now()))
        await at.be("Ellie")
        await page.goto(f"/#/post/{number}")
        rows = page.get_by_role("dialog").locator(".target")
        await expect(rows.nth(0).locator(".grow")).to_have_text("An account of another project")
        await expect(rows.nth(0)).to_contain_text("Failed")
        await expect(buttons(rows.nth(0))).to_have_count(0)
        await expect(buttons(rows.nth(1))).not_to_have_count(0)
        await at.be("Bo")
        await page.goto(f"/#/post/{number}")
        await expect(rows.nth(0)).to_contain_text("My bluesky")
        await expect(buttons(rows.nth(0))).not_to_have_count(0)


# ---------------------------------------------------------------- what others do while a page is open

GONE = "Not there any more"
NO_PROJECT = "This post has lost its project"
NEW_POST = "saving it makes a new post"


def text_of(page):
    return page.get_by_label("Text", exact=True)


async def changed_by_others(at, number: int, **more) -> None:
    """Somebody else saves the post, with the same text and accounts unless `more` says something else."""
    post = await at.ask("GET", f"/posts/{number}")
    targets = [{key: target[key] for key in ("account_id", "post_type", "options")} for target in post["targets"]]
    await at.ask("PUT", f"/posts/{number}", {"brand_id": post["brand_id"], "text": post["text"], "media": post["media"], "targets": targets, **more})


async def test_a_file_that_this_person_may_not_see_any_more(config, interface):
    """It was only there because the post used it. It has to show up, or nobody finds out why the post cannot be saved."""
    async with office(config, interface, "Ellie") as at:
        page, x = at.page, at.account("x")
        flyer, own = at.file(2), at.file(1)
        number = at.post((x, "post", "draft", {}), (at.account("bluesky"), "post", "draft", {"media": [flyer, own]}), media=[flyer])
        await at.be("Ellie")
        await page.goto(f"/#/compose/{number}")
        content, details = region(page, "Content"), region(page, "Details per account")
        await expect(content.locator(".tile img")).to_have_count(1)
        await text_of(page).fill("Of Ellie")
        await changed_by_others(at, number, media=[], targets=[{"account_id": x, "post_type": "post"}])
        await page.get_by_role("button", name="Keep mine").click()
        await expect(content.locator(".tile", has_text=GONE)).to_be_visible()
        schedule, problem = page.get_by_role("button", name="Schedule"), "a file of this post is not there any more, take it out"
        await expect(page.get_by_role("button", name=f"My x: {problem}")).to_be_visible()
        await expect(schedule).to_be_disabled()
        await content.get_by_role("button", name="Remove this file").click()
        await expect(content.locator(".tile")).to_have_count(0)
        await page.get_by_role("button", name=f"My bluesky: {problem}").click()
        await expect(details.locator(".tile")).to_have_count(2)
        await details.get_by_role("button", name="Remove this file").click()
        await expect(schedule).to_be_enabled()
        await page.get_by_role("button", name="Save as draft").click()
        await expect(page.get_by_role("dialog")).to_be_visible()
        assert at.db.one("SELECT media FROM posts")["media"] == []
        assert [row["options"] for row in at.db.all("SELECT options FROM targets ORDER BY id")] == [{}, {"media": [own]}]


async def test_a_file_that_was_deleted(config, interface):
    """In a post, in what was only typed so far, and on the page of the file."""
    async with office(config, interface) as at:
        page, file = at.page, at.file(1, name="logo.png")
        number = at.post((at.account("x"), "post", "draft", {}), media=[file])
        await page.goto(f"/#/compose/{number}")
        tile = region(page, "Content").locator(".tile")
        await expect(tile.locator("img")).to_have_count(1)
        await page.goto("/#/media")
        await page.locator(".tile").click()
        sheet = page.get_by_role("dialog")
        await expect(sheet.get_by_role("button", name="Use in a new post")).to_be_visible()
        await at.ask("DELETE", f"/media/{file}")
        await expect(page.locator(".toast", has_text="“logo.png” was removed meanwhile.")).to_be_visible()
        await expect(sheet).to_have_count(0)
        await page.goto(f"/#/compose/{number}")
        await expect(tile).to_have_text(GONE)
        await expect(page.get_by_role("button", name="My x: a file of this post is not there any more, take it out")).to_be_visible()
        await page.goto(f"/#/post/{number}")
        await expect(sheet.locator(".tile")).to_have_text(GONE)
        await expect(sheet.locator("img")).to_have_count(0)


async def test_every_file_is_there_when_there_is_no_project_to_choose(config, interface):
    """One whose project was deleted, and one of another project that a post uses. There is no choice of project to look for them with."""
    async with office(config, interface, "Ellie") as at:
        page, sheet = at.page, at.page.get_by_role("dialog")
        x, lost, own, flyer = at.account("x"), at.file(2, name="lost.png"), at.file(1, name="own.png"), at.file(2, name="flyer.png")
        at.post((x, "post", "draft", {}), media=[flyer])
        names = lambda: sheet.locator(".tile").evaluate_all("(all) => all.map((tile) => tile.title)")  # noqa: E731
        await at.be("Ellie")
        await page.goto("/#/compose")
        await page.get_by_role("button", name="From the library").click()
        await expect(sheet.locator(".tile")).to_have_count(2)
        assert await names() == ["flyer.png", "own.png"]
        await at.ask("DELETE", f"/media/{own}")
        await expect(sheet.locator(".tile")).to_have_count(1)
        await sheet.get_by_role("button", name="Done").click()
        await expect(page.get_by_role("button", name="From the library")).to_be_visible()  # the only one left is not of this project

        await at.be("Owner")
        at.file(1, name="new.png")
        await page.goto("/#/compose")
        await page.get_by_role("button", name="From the library").click()
        await expect(sheet.locator(".tile")).to_have_count(1)  # there is a choice, and it starts with the project of the post
        await at.ask("DELETE", "/brands/2")
        await expect(sheet.locator(".tile")).to_have_count(3)
        await expect(sheet.get_by_label("Project")).to_have_count(0)
        assert at.db.one("SELECT brand_id FROM media WHERE id=?", lost) == {"brand_id": None}
        await page.goto("/#/design")
        await page.get_by_role("button", name="Choose a picture").click()
        await expect(sheet.locator(".tile")).to_have_count(3)


async def test_the_chosen_project_of_the_library_is_taken_away(config, interface):
    async with office(config, interface, "Bo") as at:
        page, tiles = at.page, at.page.locator(".tile")
        at.file(1), at.file(1), at.file(2, name="studio.png")
        third = at.db.insert("brands", name="Club", created_at="now")
        await at.be("Bo")
        for left in ({1: "editor", third: "editor"}, {1: "editor"}):
            await page.goto("/#/media")
            await at.give("Bo", left | {2: "manager"})
            await page.reload()
            await page.get_by_label("Project").select_option("Studio")
            await expect(tiles).to_have_count(1)
            await tiles.click()
            await expect(page.get_by_role("dialog")).to_be_visible()
            await at.give("Bo", left)
            await expect(tiles).to_have_count(2)
            await expect(page.get_by_role("dialog")).to_have_count(0)
            await expect(page.locator(".toast")).to_have_text(["You are not in the project “Studio” any more."])  # one reason is enough
            await expect(page.get_by_label("Project").locator("option:checked")).to_have_text(["All projects"] if third in left else [])


async def test_a_picture_whose_project_is_taken_away(config, interface):
    """What is on it stays, and somebody else gets to see it only after this person has read where it goes."""
    async with office(config, interface, "Bo") as at:
        page, note = at.page, at.page.get_by_text("What you save goes into the project Stream.")
        await at.be("Bo")
        await page.goto("/#/design?brand=2")
        await page.get_by_label("Heading").fill("Of the studio")
        await expect(page.get_by_label("Belongs to the project")).to_have_value("2")
        await at.give("Bo", {1: "editor"})
        await expect(note).to_be_visible()
        await page.reload()
        await expect(note).to_be_visible()
        await expect(page.get_by_label("Heading")).to_have_value("Of the studio")
        await save(page)
        assert [file["brand_id"] for file in page.files()] == [1]
        await expect(note).to_have_count(0)


async def test_a_changed_picture_is_deleted_by_somebody_else(config, interface):
    """And the one in its background. What was typed is still there, also after a reload."""
    async with office(config, interface) as at:
        page, heading = at.page, at.page.get_by_label("Heading")
        behind = at.file(1)
        design = at.file(1, design=json.dumps({"version": 1, "picture": behind, "texts": {"heading": "Before"}}))
        await page.goto(f"/#/design/{design}")
        await expect(heading).to_have_value("Before")
        await expect(page.locator("img.behind")).to_have_count(1)
        await heading.fill("After")
        await at.ask("DELETE", f"/media/{behind}")
        await expect(page.get_by_text("The picture in the background is not there any more.")).to_be_visible()
        await expect(page.locator("img.behind")).to_have_count(0)
        await at.ask("DELETE", f"/media/{design}")
        await page.reload()
        await expect(heading).to_have_value("After")
        await save(page)
        assert [json.loads(file["design"])["texts"]["heading"] for file in page.files()] == ["After"]
        await page.goto(f"/#/design/{design}")
        await expect(page.get_by_role("heading", name="This picture no longer exists")).to_be_visible()


async def test_the_background_of_another_project(config, interface, samples):
    """Whoever sees a picture may also change a word on it."""
    async with office(config, interface, "Ellie") as at:
        page = at.page
        await page.unroute("**/api/media/*/*")
        await page.goto("/#/media")
        await page.get_by_label("Project").select_option("Studio")
        await page.locator(".drop input[type=file]").set_input_files(samples / "wide.jpg")
        await page.locator(".tile").click()
        await page.get_by_role("button", name="Put text on it").click()
        await page.get_by_label("Belongs to the project").select_option("Stream")
        await page.get_by_label("Text", exact=True).fill("Hello")
        await save(page)
        await at.be("Ellie")
        await page.goto("/#/design/2")
        await expect(page.get_by_label("Text", exact=True)).to_have_value("Hello")
        await expect(page.get_by_label("Part of the picture that is shown")).to_be_visible()
        await expect(page.locator("img.behind")).to_have_count(1)
        await expect(page.locator(".note")).to_have_count(0)
        await page.get_by_label("Text", exact=True).fill("Goodbye")
        await save(page)
        assert [(file["brand_id"], json.loads(file["design"] or "{}").get("picture")) for file in page.files()] == [(2, None), (1, 1), (1, 1)]


async def test_a_new_post_whose_project_is_taken_away(config, interface):
    """It does not go to other people without a question."""
    async with office(config, interface, "Bo") as at:
        page, project = at.page, at.page.locator(".top").get_by_label("Project")
        at.account("x"), at.account("bluesky", 2), at.file(2), at.db.insert("brands", name="Club", created_at="now")
        await at.be("Bo")
        await page.goto("/#/compose")
        await project.select_option("Studio")
        await at.give("Bo", {1: "editor", 3: "editor"})
        await expect(project).to_have_value("1")  # nothing was written yet, so there is nothing to ask
        await text_of(page).fill("For everybody")
        await at.give("Bo", PEOPLE["Bo"] | {3: "editor"})
        await expect(project.locator("option")).to_have_text(["Stream", "Studio", "Club"])
        assert await project.input_value() == "1"

        await project.select_option("Studio")
        await text_of(page).fill("Internal news")
        await page.get_by_role("button", name="Post or thread").click()
        await page.get_by_role("button", name="From the library").click()
        await page.get_by_role("dialog").locator(".tile").click()
        await page.get_by_role("dialog").get_by_role("button", name="Done").click()
        await at.give("Bo", {1: "editor", 3: "editor"})
        await expect(page.get_by_role("heading", name=NO_PROJECT)).to_be_visible()
        await expect(page.get_by_text("Internal news")).to_be_visible()
        await expect(page.locator("main button")).to_have_text(["Go on in Stream", "Go on in Club"])
        await page.goto("/#/compose?day=2100-01-04&time=12:00&brand=1")  # a free posting time in the planner
        await page.reload()
        await expect(page.get_by_role("heading", name=NO_PROJECT)).to_be_visible()
        await at.give("Bo", PEOPLE["Bo"])
        await expect(text_of(page)).to_have_value("Internal news")  # it was a mistake, and everything is as it was
        await expect(project).to_have_value("2")
        await expect(page.get_by_text("1 selected")).to_be_visible()

        await page.get_by_role("button", name="From the library").click()
        await at.give("Bo", {1: "editor"})
        await page.get_by_role("button", name="Go on in Stream").click()
        await expect(text_of(page)).to_have_value("Internal news")
        await expect(page.get_by_role("dialog")).to_have_count(0)
        await expect(places(page)).to_have_text(["XMy xX"])
        await region(page, "Content").get_by_role("button", name="Remove this file").click()
        await page.get_by_role("button", name="Save as draft").click()
        await expect(page.get_by_role("dialog").get_by_text("Internal news")).to_be_visible()
        assert at.db.one("SELECT brand_id, text, media FROM posts") == {"brand_id": 1, "text": "Internal news", "media": []}


async def test_a_post_is_deleted_while_somebody_changes_it(config, interface):
    """Or it moves to a project of others. What was typed becomes a new post, and nobody loses anything."""
    async with office(config, interface, "Ellie") as at:
        page, x = at.page, at.account("x")
        gone = page.get_by_role("heading", name="This post no longer exists")
        numbers = [at.post((x, "post", "draft", {})) for _ in range(4)]
        await at.be("Ellie")
        for number, reload in zip(numbers[:2], (False, True), strict=True):
            await page.goto(f"/#/compose/{number}")
            await text_of(page).fill(f"Of Ellie {number}")
            await (at.ask("DELETE", f"/posts/{number}") if reload else changed_by_others(at, number, brand_id=2, targets=[]))
            await expect(page.get_by_text(NEW_POST)).to_be_visible()
            if reload:
                await page.reload()
                await expect(page.get_by_text(NEW_POST)).to_be_visible()
            await expect(text_of(page)).to_have_value(f"Of Ellie {number}")
            await expect(page.get_by_text("1 selected")).to_be_visible()
            await page.get_by_role("button", name="Save as draft").click()
            await expect(page.get_by_role("dialog").get_by_text(f"Of Ellie {number}")).to_be_visible()
            assert at.db.one("SELECT id, brand_id, text FROM posts ORDER BY id DESC")["text"] == f"Of Ellie {number}"
            await page.goto(f"/#/compose/{number}")
            await expect(gone).to_be_visible()

        await page.goto(f"/#/compose/{numbers[2]}")
        await expect(text_of(page)).to_have_value("Hello")
        await at.ask("DELETE", f"/posts/{numbers[2]}")
        await expect(gone).to_be_visible()  # nothing was changed, so there is nothing to keep
        assert at.db.one("SELECT COUNT(*) AS n FROM posts")["n"] == 4  # one is gone, one has moved, two are new, one is left

        # Somebody else has changed it first, and what was typed waits for a decision.
        await page.goto(f"/#/compose/{numbers[3]}")
        await text_of(page).fill("Of Ellie, older")
        await page.goto("/#/plan")
        await changed_by_others(at, numbers[3], text="Newer")
        await expect(page.locator(".line", has_text="Newer")).to_be_visible()
        await page.goto(f"/#/compose/{numbers[3]}")
        await expect(text_of(page)).to_have_value("Newer")
        await at.ask("DELETE", f"/posts/{numbers[3]}")
        await expect(page.get_by_text(NEW_POST)).to_be_visible()
        await page.get_by_role("button", name="Use my changes instead").click()
        await expect(text_of(page)).to_have_value("Of Ellie, older")


async def test_a_post_that_shows_up_while_its_page_is_open(config, interface):
    """Its content has to be there, or saving would empty it."""
    async with office(config, interface, "Ellie") as at:
        page = at.page
        at.account("x")
        number = at.post((at.account("bluesky", 2), "post", "draft", {}), brand_id=2, text="Of the studio")
        await at.be("Ellie")
        await page.goto(f"/#/compose/{number}")
        await expect(page.get_by_role("heading", name="This post no longer exists")).to_be_visible()
        await at.give("Ellie", {1: "editor", 2: "editor"})
        await expect(text_of(page)).to_have_value("Of the studio")
        await expect(page.get_by_text("1 selected")).to_be_visible()


async def test_a_post_whose_project_is_taken_away_comes_back(config, interface):
    async with office(config, interface, "Bo") as at:
        page, number = at.page, at.post((at.account("bluesky", 2), "post", "draft", {}), brand_id=2)
        await at.be("Bo")
        await page.goto(f"/#/compose/{number}")
        await text_of(page).fill("Of Bo")
        await at.give("Bo", {1: "editor"})
        await expect(page.get_by_role("heading", name=NO_PROJECT)).to_be_visible()
        await page.reload()
        await expect(page.get_by_role("heading", name=NO_PROJECT)).to_be_visible()
        await changed_by_others(at, number, text="Of the owner")
        await at.give("Bo", {2: "editor"})
        await expect(text_of(page)).to_have_value("Of Bo")
        await page.get_by_role("button", name="Keep mine").click()  # or the server would say no, and nobody could do anything about it
        await page.get_by_role("button", name="Save as draft").click()
        await expect(page.get_by_role("dialog").get_by_text("Of Bo")).to_be_visible()
        assert at.db.all("SELECT id, text FROM posts") == [{"id": number, "text": "Of Bo"}]

        await page.goto(f"/#/compose/{number}")
        await text_of(page).fill("Of Bo, elsewhere")
        await at.give("Bo", {1: "editor"})
        await page.get_by_role("button", name="Go on in Stream").click()
        await expect(page.get_by_text(NEW_POST)).to_be_visible()
        await page.get_by_role("button", name="Save as draft").click()
        await expect(page.get_by_role("dialog").get_by_text("Of Bo, elsewhere")).to_be_visible()
        assert at.db.all("SELECT brand_id, text FROM posts") == [{"brand_id": 2, "text": "Of Bo"}, {"brand_id": 1, "text": "Of Bo, elsewhere"}]


@pytest.mark.parametrize("change", ["deleted", "moved"])
async def test_an_account_of_a_new_post_is_lost(config, interface, change):
    async with office(config, interface, "Ellie") as at:
        page, note = at.page, at.page.get_by_text("An account that you chose was removed")
        x, other = at.account("x"), at.account("bluesky")
        take = lambda account: at.ask(*(("DELETE", f"/accounts/{account}") if change == "deleted" else ("PATCH", f"/accounts/{account}", {"brand_id": 2})))  # noqa: E731
        await at.be("Ellie")
        await page.goto("/#/compose")
        await text_of(page).fill("Hello")
        await page.get_by_role("button", name="Post or thread").nth(0).click()
        await page.get_by_role("button", name="Post or thread").nth(1).click()
        await expect(page.get_by_text("2 selected")).to_be_visible()
        assert await note.count() == 0
        await take(other)
        await expect(note).to_be_visible()
        await expect(page.get_by_text("1 selected")).to_be_visible()
        await region(page, "Details per account").get_by_label("Different text here").check()
        await expect(note).to_be_visible()
        await take(x)
        await expect(page.get_by_text("This project has no accounts yet.")).to_be_visible()
        await expect(text_of(page)).to_have_value("Hello")  # what was written does not disappear behind “No accounts yet”
        await page.get_by_role("button", name="Save as draft").click()
        await expect(page.get_by_role("dialog").get_by_text("Hello")).to_be_visible()
        await page.goto("/#/compose")
        await expect(page.get_by_role("heading", name="No accounts yet")).to_be_visible()


async def test_waiting_uploads_follow_the_post(config, interface, samples):
    """Nothing gets into a project that the post has already left. The page says who can see the rest."""
    async with office(config, interface, "Bo") as at:
        page, go_on = at.page, asyncio.Event()
        at.account("x"), at.account("bluesky", 2)
        asked = []

        async def slow(route):
            asked.append(route.request.url)
            if len(asked) > 1:
                await go_on.wait()
            await route.fallback()

        await page.route("**/api/media?name=*", slow)
        await at.be("Bo")
        await page.goto("/#/compose")
        project, content = page.locator(".top").get_by_label("Project"), region(page, "Content")
        await expect(project).to_have_value("1")
        await content.locator("input[type=file]").set_input_files([samples / name for name in ("wide.jpg", "tall.jpg", "square.png")])
        await expect(content.locator(".tile")).to_have_count(1)
        await expect(page.get_by_text("Uploading tall.jpg, then 1 more file")).to_be_visible()
        visible = page.get_by_text("Everybody in the project Stream can see these files too: wide.jpg")
        assert await visible.count() == 0
        await project.select_option("Studio")
        await expect(visible).to_be_visible()
        go_on.set()
        await expect(content.locator(".tile")).to_have_count(3)
        assert [(file["name"], file["brand_id"]) for file in page.files()] == [("wide.jpg", 1), ("tall.jpg", 2), ("square.png", 2)]


async def test_an_upload_into_a_project_that_was_taken_away(config, interface, samples):
    async with office(config, interface, "Bo") as at:
        page, go_on = at.page, asyncio.Event()

        async def slow(route):
            await go_on.wait()
            await route.fallback()

        await page.route("**/api/media?name=*", slow)
        await at.be("Bo")
        await page.goto("/#/media")
        await page.get_by_label("Project").select_option("Studio")
        await page.locator(".drop input[type=file]").set_input_files(samples / "wide.jpg")
        await expect(page.get_by_text("Uploading wide.jpg")).to_be_visible()
        await at.give("Bo", {1: "editor"})
        await expect(page.get_by_label("Project")).to_have_count(0)
        go_on.set()
        await expect(page.locator(".toast", has_text="wide.jpg was not uploaded, you are not in its project any more.")).to_be_visible()
        assert page.files() == [] and at.refused.pop()[2] == 404 and at.refused == []


async def test_only_what_somebody_can_do_something_about_needs_them(config, interface):
    """Neither the list nor the number next to “Planner” counts an account that is in a project of others now."""
    async with office(config, interface, "Ellie", "Bo") as at:
        page, needs = at.page, region(at.page, "Needs you").get_by_role("listitem")
        x, moved = at.account("x"), at.account("bluesky")
        for status in ("waiting", "failed", "missed", "uncertain"):
            at.post((moved, "post", status, {}), status="scheduled", scheduled_at=clock.iso(clock.now()))
        at.post((x, "post", "failed", {}), (moved, "post", "failed", {}), status="scheduled", scheduled_at=clock.iso(clock.now()), text="Both")
        await at.be("Ellie")
        await page.goto("/#/plan")
        await expect(needs).to_have_count(6)
        await expect(page).to_have_title("(5) Planner · Castwerk")  # the one that waits needs a manager
        await at.ask("PATCH", f"/accounts/{moved}", {"brand_id": 2})
        await expect(needs).to_have_count(1)
        await expect(needs).to_contain_text("My x")
        await expect(page).to_have_title("(1) Planner · Castwerk")
        await at.be("Bo")
        await page.goto("/#/plan")
        await expect(needs).to_have_count(6)


async def test_the_window_closes_with_the_role(config, interface, monkeypatch):
    async with office(config, interface, "Max") as at:
        page, x = at.page, at.account("x")
        monkeypatch.setattr(Browsers, "sessions", {}, raising=False)
        number = at.post((x, "post", "waiting", {}), (at.account("bluesky"), "post", "waiting", {}), status="scheduled", scheduled_at=clock.iso(clock.now()))

        async def with_window(route):
            reply = await route.fetch()
            await route.fulfill(json=[{**account, "window": True} for account in await reply.json()])

        await page.route("**/api/accounts", with_window)
        await at.be("Max")
        await page.goto(f"/#/post/{number}")
        row, sheet = page.locator(".target").filter(has_text="My x"), page.get_by_role("dialog", name="My x: finish the post")
        await row.get_by_role("button", name="Open the window").click()
        await expect(sheet.get_by_role("button", name="I posted it")).to_be_visible()
        await at.give("Max", {1: "editor"})
        await expect(sheet).to_have_count(0)
        await expect(row.get_by_text(A_MANAGER)).to_be_visible()
        await at.give("Max", {1: "manager"})
        await expect(row.get_by_role("button", name="Open the window")).to_be_visible()
        await expect(sheet).to_have_count(0)  # it does not come back by itself
        for button, dialog in (("Open the window", sheet), ("It is online", page.get_by_role("dialog", name="Mark as posted"))):
            at.db.update("targets", 1, status="waiting")
            await page.reload()
            await row.get_by_role("button", name=button).click()
            await expect(dialog).to_be_visible()
            await at.ask("POST", "/targets/1/confirm", {"posted": True})  # somebody else was faster
            await expect(dialog).to_have_count(0)
            await expect(row).to_contain_text("Posted")


async def test_the_posts_of_a_deleted_project(config, interface):
    async with office(config, interface) as at:
        page = at.page
        at.account("x")
        at.post(text="Of the stream"), at.post(brand_id=2, text="Of the studio")
        await page.goto("/#/plan")
        await expect(page.locator(".line")).to_have_count(2)
        await page.get_by_label("Project").select_option("Studio")
        await expect(page.locator(".line")).to_have_count(1)
        await at.ask("DELETE", "/brands/2")
        await expect(page.locator(".line")).to_have_text(["DraftOf the stream"])


async def test_a_post_that_still_counts_for_the_limits(config, interface):
    """The server refuses this to an editor, so there is no button for it."""
    async with office(config, interface, "Ellie", "Max") as at:
        page = at.page
        number = at.post((at.account("bluesky"), "post", "done", {}))
        note = page.get_by_text("For 24 hours, only a manager can delete this post.")
        for hours, name, free in ((1, "Ellie", False), (1, "Max", True), (25, "Ellie", True)):
            at.db.run("UPDATE targets SET committed_at=?", clock.iso(clock.now() - timedelta(hours=hours)))
            await at.be(name)
            await page.goto(f"/#/post/{number}")
            sheet = page.get_by_role("dialog")
            await expect(sheet.get_by_role("button", name="Duplicate")).to_be_visible()
            await expect(sheet.get_by_role("button", name="Delete")).to_have_count(int(free))
            await expect(note).to_have_count(int(not free))


@pytest.mark.parametrize(("name", "closed_off", "platform", "says"), [
    ("Ellie", True, "instagram", "A manager of this project has to connect this account again first."), ("Ellie", False, "instagram", "The owner has to connect"),
    ("Max", False, "instagram", "The owner has to connect"), ("Max", True, "instagram", "Open the account"), ("Ellie", False, "bluesky", "A manager of this project has"),
    ("Max", False, "bluesky", "Open the account"), ("Owner", False, "instagram", "Open the account"),
    ("Max", True, "tiktok", "The owner has to connect"),  # its story goes through the phone
    ("Max", False, "instagram story", "Open the account"), ("Ellie", False, "instagram story", "A manager of this project has"),  # and this one with a key
])
async def test_who_connects_an_account_again(config, interface, monkeypatch, name, closed_off, platform, says):
    """The advice of the server is for whoever can follow it."""
    monkeypatch.setattr(Browsers, "locked", property(lambda _self: closed_off))
    async with office(config, interface, "Ellie", "Max") as at:
        account = at.account(platform.split()[0])
        at.db.update("accounts", account, status="needs_login")
        for status in ("failed", "draft", "uncertain"):  # a draft that was rehearsed
            number = at.post((account, "story" if platform in ("tiktok", "instagram story") else "post", status, {}))
            at.db.run("UPDATE targets SET error='signed out', hint='Open the account, finish what the page asks for, then try again.'")
            await at.be(name)
            await at.page.goto(f"/#/post/{number}")
            await expect(at.page.get_by_role("dialog").get_by_text("signed out")).to_be_visible()
            [hint] = await at.page.get_by_role("dialog").locator(".target p.small.muted").all_inner_texts()
            assert hint.startswith(says if status != "uncertain" else "Open the account")  # there it warns that the post may be online already


async def test_the_number_at_the_planner(config, interface):
    """What waits for a manager is on the page of an editor, but it does not wait for them."""
    async with office(config, interface, "Ellie", "Max") as at:
        at.post((at.account("instagram", mode="assist"), "post", "waiting", {}))
        at.post((at.account("bluesky"), "post", "failed", {}))
        for name, count in (("Max", "2"), ("Ellie", "1")):
            await at.be(name)
            await at.page.goto("/#/plan")
            await expect(at.page.get_by_title("Posts that need you")).to_have_text(count)


async def test_where_the_files_are(config, interface):
    async with office(config, interface, "Ellie") as at:
        await at.be("Ellie")
        await at.page.goto("/#/media")
        await expect(at.page.get_by_text("Everybody in the project can see it")).to_be_visible()
        await expect(at.page.get_by_text("on your own machine")).to_have_count(0)

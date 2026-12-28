# ruff: noqa: F811 - fixtures of other files are imported
"""The pages for writing, planning and files, as people with different roles see them: the real interface with the real server.

There are two projects, “Stream” (1) and “Studio” (2). Nothing that somebody can press here may be refused by the server.
"""

import json
import secrets
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from playwright.async_api import expect
from test_api import sign_in
from test_design import interface, packages, save, saved  # noqa: F401
from test_design import opened as browser

from castwerk import clock
from castwerk.app import COOKIE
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
        cookies = {name: sign_in(db, name, False, PEOPLE[name]) for name in names}
        refused = []
        page.on("response", lambda reply: reply.status >= 400 and refused.append((reply.request.method, reply.url, reply.status)))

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

        async def picture(route) -> None:
            """What `file` makes exists only in the database, and an empty place is no refusal."""
            await (route.fulfill(content_type="image/png", body=b"") if route.request.method == "GET" else route.continue_())

        await page.route("**/api/media/*/*", picture)
        yield SimpleNamespace(page=page, db=db, account=account, post=post, file=file, be=be, refused=refused)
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
        assert [row["options"] for row in at.db.all("SELECT options FROM targets ORDER BY account_id")] == [{"mode": "auto", "comment": "Hi"}, {"comment": "Hi"}]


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
        assert [row["options"] for row in at.db.all("SELECT options FROM targets ORDER BY account_id")] == [{"text": "Mine"}, {"mode": "auto"}]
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
        if name != "Owner":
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
        await page.goto("/#/plan")
        await expect(region(page, "Needs you").get_by_text("An account of another project:")).to_be_visible()
        await page.goto(f"/#/post/{number}")
        rows = page.get_by_role("dialog").locator(".target")
        await expect(rows.nth(0).locator(".grow")).to_have_text("An account of another project")
        await expect(rows.nth(0)).to_contain_text("Failed")
        await expect(buttons(rows.nth(0))).to_have_count(0)
        assert await buttons(rows.nth(1)).count() > 0
        await at.be("Bo")
        await page.goto(f"/#/post/{number}")
        await expect(rows.nth(0)).to_contain_text("My bluesky")
        assert await buttons(rows.nth(0)).count() > 0

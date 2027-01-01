# ruff: noqa: F811 - fixtures of other files are imported
"""What a post will look like: the preview in its window in the planner, and the same one in the editor."""

import json
import re
import shutil

import pytest
from playwright.async_api import expect
from test_design import interface, packages  # noqa: F401
from test_together import button, house  # noqa: F401

from castwerk.media import _run

WHEN = "2099-01-01T12:00:00Z"
TEXT = "First line of the text\n\nSecond line with #hashtag, me@example.com and https://example.com/page\n\n" + "And so it goes on. " * 30


@pytest.fixture
async def desk(house, config, samples):
    """`post` stores a planned post, `file` puts something into the library."""

    async def file(name: str, kind: str, width: int, height: int, duration: float = 0) -> int:
        if kind == "video":  # the browser of the tests plays no H.264
            await _run(
                "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=10", "-t", str(duration),
                "-c:v", "libvpx", "-g", "5", "-deadline", "realtime", str(config.media_dir / name),
            )
        else:
            shutil.copy(samples / "square.png", config.media_dir / name)
        return house.db.insert(
            "media", brand_id=1, file=name, name=name, kind=kind, mime="video/webm" if kind == "video" else "image/png",
            width=width, height=height, duration=duration, size=1_500_000, sha256=name, created_at="now",
        )

    def post(targets: list[tuple[int, str, dict]], media=(), **more) -> int:
        number = house.db.insert(
            "posts", **{
                "brand_id": 1, "text": TEXT, "media": json.dumps(list(media)), "status": "scheduled", "scheduled_at": WHEN,
                "created_at": "now", "updated_at": "now", **more,
            },
        )
        for account, kind, options in targets:
            house.db.insert("targets", post_id=number, account_id=account, post_type=kind, options=json.dumps(options), status="queued", due_at=WHEN)
        return number

    house.file, house.post = file, post
    return house


async def facts(sheet) -> dict[str, str]:
    rows = sheet.locator(".set > div")
    await expect(rows.first).to_be_visible()
    return {await row.locator("dt").inner_text(): await row.locator("dd").inner_text() for row in await rows.all()}


async def test_a_reel_looks_like_on_the_phone(desk):
    account, video = desk.account("instagram", handle="castwerk"), await desk.file("reel.webm", "video", 90, 160, 3)
    desk.post([(account, "reel", {"cover_at": "1.5", "threads": True})], [video], link="https://example.com/left-out")
    page = await desk.visit("Owner", path="post/1")
    sheet = page.get_by_role("dialog")
    preview = sheet.get_by_label("Preview", exact=True)
    await expect(preview).to_contain_text("castwerk")
    box = await preview.bounding_box()
    assert abs(box["width"] / box["height"] - 9 / 16) < 0.02 and box["y"] + box["height"] < 720  # all of it without scrolling
    # Until somebody plays it, it stands at the moment that was chosen as its cover. Then it starts from the beginning.
    film = preview.locator("video")
    await expect(film).to_have_js_property("currentTime", 1.5)
    await button(preview, "Play").click()
    await expect(button(preview, "Pause")).to_be_visible()
    assert await film.evaluate("(film) => film.currentTime") < 1.4
    await button(preview, "Pause").click()
    # Instagram shows one line until somebody opens the text. It takes no link there, so none is shown.
    said = preview.locator(".said")
    assert (await said.bounding_box())["height"] < 24
    await button(preview, "more").click()
    await expect(said).to_contain_text("And so it goes on.")
    assert await preview.locator(".marked").all_inner_texts() == ["#hashtag", "https://example.com/page"]
    assert "left-out" not in await preview.inner_text()
    assert await facts(sheet) == {
        "File": "90×160, 0:03, 1.5 MB", "Cover": "Second 1.5 of the video",
        "Switched on": "Also share on Threads", "Switched off": "Also share on Facebook, Label as made with AI, Also as a story",
    }
    await button(sheet, "Show the whole text").click()
    await expect(button(sheet, "Show less")).to_be_visible()


async def test_a_video_page_has_its_thumbnail_title_and_description(desk):
    account = desk.account("youtube", handle="@castwerk")
    video, picture = await desk.file("wide.webm", "video", 160, 90, 3), await desk.file("thumbnail.png", "image", 640, 640)
    options = {"cover": picture, "title": "Only for this channel", "playlist": "Looks", "tags": "one, two", "visibility": "unlisted"}
    desk.post([(account, "video", options)], [video], title="For everybody")
    page = await desk.visit("Owner", path="plan")
    await page.goto("/#/post/1")
    sheet = page.get_by_role("dialog")
    preview = sheet.get_by_label("Preview", exact=True)
    await expect(preview.locator(".headline")).to_have_text("Only for this channel")
    await expect(preview.locator(f"img[src*='/api/media/{picture}/file']")).to_be_visible()
    await expect(preview.locator(".lasts")).to_have_text("0:03")
    shown = await facts(sheet)
    assert (shown["Thumbnail"], shown["Playlist"], shown["Tags"], shown["Visibility"]) == ("thumbnail.png", "Looks", "one, two", "Unlisted: only with the link")
    assert "For everybody" not in await sheet.inner_text()
    await button(preview, "Play").click()
    await expect(preview.locator(f"img[src*='/api/media/{picture}/file']")).to_have_count(0)


async def test_every_account_has_its_own_preview(desk):
    x, reddit, foreign = desk.account("x", handle="@me"), desk.account("reddit"), desk.account("mastodon", brand=desk.second())
    square, wide = await desk.file("square.png", "image", 640, 640), await desk.file("other.png", "image", 640, 320)
    desk.post(
        [(x, "post", {"text": "One\n---\nTwo"}), (reddit, "media", {"subreddit": "castwerk", "title": "Hello", "media": [wide]}), (foreign, "post", {})],
        [square, wide], link="https://example.com",
    )
    page = await desk.visit("Ben", (False, {1: "editor"}), path="post/1")
    sheet = page.get_by_role("dialog")
    preview = sheet.get_by_label("Preview", exact=True).locator("visible=true").last
    await expect(sheet.get_by_role("tab")).to_have_count(2)  # there is nothing to show about the account of a project of others
    await expect(sheet).to_contain_text("An account of another project")
    await expect(preview.locator(".part-of")).to_have_text("Two https://example.com")
    await expect(preview).to_contain_text("1 / 2")
    await button(preview, "The next file").click()
    await expect(preview).to_contain_text("2 / 2")
    await sheet.get_by_role("tab", name="My reddit").click()
    await expect(preview).to_contain_text("r/castwerk")
    await expect(preview).to_contain_text("Hello")
    await expect(preview).not_to_contain_text("1 / 2")
    await expect(sheet.locator(".target").first).to_contain_text("My reddit")  # it stands next to its preview
    assert (await facts(sheet))["File"].startswith("640×320")


async def test_the_editor_shows_the_same(desk):
    account, picture = desk.account("facebook", handle="castwerk"), await desk.file("square.png", "image", 640, 640)
    desk.post([(account, "story", {})], [picture], text="")
    page = await desk.visit("Owner", path="compose/1")
    preview = page.get_by_label("Preview", exact=True)
    await expect(preview.locator(".blur")).to_have_count(1)  # a square picture gets the shape of a story


async def test_the_link_sticker_of_a_story(desk):
    account = desk.account("instagram", handle="castwerk")
    picture, clip = await desk.file("square.png", "image", 640, 640), await desk.file("clip.webm", "video", 90, 160, 3)
    for file, options in ((picture, {"link": "https://www.example.com/shop"}), (picture, {"link": "https://example.com", "link_text": "To the shop"}), (clip, {"link": "https://example.com"})):
        desk.post([(account, "story", options)], [file], text="")
    page = await desk.visit("Owner")
    for number, words in enumerate((["example.com"], ["To the shop"], []), 1):  # Meta has none for videos
        await page.goto(f"/#/compose/{number}")
        await expect(page.get_by_label("Preview", exact=True).locator(".by")).to_contain_text("castwerk")
        await expect(page.get_by_label("Preview", exact=True).locator(".sticker")).to_have_text(words)


@pytest.mark.parametrize("tall", [560, 1000])
async def test_all_of_the_preview_can_be_seen(desk, tall):
    """Beside a long form, also in a window that is lower than the right side of the editor."""
    account, picture = desk.account("instagram"), await desk.file("tall.png", "image", 90, 160)
    desk.post([(account, "story", {})], [picture], text="")
    page = await desk.visit("Owner", path="compose/1", viewport={"width": 1280, "height": tall})
    side, preview = page.locator(".preview-side"), page.get_by_label("Preview", exact=True)
    await expect(preview.locator("img").first).to_be_visible()
    assert (await side.bounding_box())["y"] > 20
    await page.evaluate("scrollTo(0, document.documentElement.scrollHeight - innerHeight - 150)")
    shown, whole = await preview.bounding_box(), await side.bounding_box()
    assert shown["y"] >= 0 and shown["y"] + shown["height"] <= tall
    assert (whole["y"] == 20) == (whole["height"] + 40 <= tall)


@pytest.mark.parametrize("tall", [600, 720])
async def test_moving_the_link_sticker(desk, tall):
    """With the mouse or the arrow keys, and always inside of the picture."""
    account, picture = desk.account("instagram", handle="castwerk"), await desk.file("tall.png", "image", 90, 160)
    desk.post([(account, "story", {"link": "https://example.com", "link_text": "To the shop"})], [picture], text="", updated_at=WHEN)
    page = await desk.visit("Owner", path="compose/1", viewport={"width": 1280, "height": tall})
    preview, mouse = page.get_by_label("Preview", exact=True), page.mouse
    sticker, back = preview.locator("button.sticker"), page.get_by_role("button", name="Back to the usual place")

    async def place() -> list[float]:
        frame, box = await preview.locator(".frame").bounding_box(), await sticker.bounding_box()
        assert box["x"] >= frame["x"] and box["x"] + box["width"] <= frame["x"] + frame["width"]
        return [(box[at] + box[size] / 2 - frame[at]) / frame[size] * 100 for at, size in (("x", "width"), ("y", "height"))]

    async def drag(across: float, down: float) -> list[float]:
        await sticker.scroll_into_view_if_needed()
        frame, box = await preview.locator(".frame").bounding_box(), await sticker.bounding_box()
        await mouse.move(box["x"] + 9, box["y"] + 9)
        await mouse.down()
        x, y = await place()
        await mouse.move(box["x"] + 9 + frame["width"] * (across - x) / 100, box["y"] + 9 + frame["height"] * (down - y) / 100, steps=5)
        await mouse.up()
        return await place()

    await expect(sticker).to_be_visible()
    assert await place() == pytest.approx([50, 74], abs=1) and await back.is_disabled()
    assert await drag(35, 30) == pytest.approx([35, 30], abs=1.5)
    assert await drag(51.5, 40) == pytest.approx([50, 40], abs=1)  # the middle is easy to hit
    (_, top), (right, bottom) = await drag(-50, -50), await drag(150, 150)
    assert (top, bottom) == pytest.approx((13, 87), abs=1) and right > 60
    await drag(50, 60)
    await sticker.press("ArrowUp")
    await sticker.press("Shift+ArrowDown")
    await sticker.press("ArrowRight")
    assert await place() == pytest.approx([51, 64], abs=1.5)
    await page.get_by_role("button", name="Save as draft").click()
    await expect(page).not_to_have_url(re.compile("compose"))
    (target,) = desk.db.all("SELECT options FROM targets")
    across, down = map(int, target["options"]["link_at"].split(","))
    assert across == 51 and 63 <= down <= 65

    await page.goto("/#/post/1")  # there it shows the place, and nobody can move it
    shown = page.get_by_role("dialog").get_by_label("Preview", exact=True)
    await expect(shown.locator("span.sticker")).to_have_text("To the shop")
    await expect(page.get_by_role("dialog")).not_to_contain_text("Place of the link sticker")
    await page.goto("/#/compose/1")
    await back.click()
    await expect(back).to_be_disabled()
    assert await place() == pytest.approx([50, 74], abs=1)


async def test_moving_the_link_sticker_with_a_finger(desk):
    """The page must not scroll meanwhile."""
    account, picture = desk.account("instagram"), await desk.file("tall.png", "image", 90, 160)
    desk.post([(account, "story", {"link": "https://example.com"})], [picture], text="")
    page = await desk.visit("Owner", path="compose/1", viewport={"width": 390, "height": 780}, has_touch=True, is_mobile=True)
    sticker, finger = page.locator("button.sticker"), await page.context.new_cdp_session(page)
    await sticker.scroll_into_view_if_needed()
    before, height = await sticker.bounding_box(), await page.evaluate("scrollY")
    x, y = before["x"] + before["width"] / 2, before["y"] + before["height"] / 2
    await finger.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    for part in range(1, 9):
        await finger.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x, "y": y - 15 * part}]})
    await finger.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    await expect(page.get_by_role("button", name="Back to the usual place")).to_be_enabled()
    after = await sticker.bounding_box()
    assert after["y"] - before["y"] == pytest.approx(-120, abs=6) and await page.evaluate("scrollY") == height


async def test_a_file_that_the_browser_cannot_play_has_its_picture(desk, config, samples):
    account, video = desk.account("tiktok"), await desk.file("clip.webm", "video", 90, 160, 3)
    shutil.copy(samples / "wide.jpg", config.media_dir / "clip.webm")
    (config.cache_dir / "thumb-clip.jpg").write_bytes((samples / "wide.jpg").read_bytes())
    desk.post([(account, "video", {})], [video])
    page = await desk.visit("Owner", path="post/1")
    preview = page.get_by_role("dialog").get_by_label("Preview", exact=True)
    await expect(preview.locator(f"img[src*='/api/media/{video}/thumb']")).to_be_visible()
    await expect(preview.locator("video")).to_have_count(0)
    assert await button(preview, "Play").count() == 0

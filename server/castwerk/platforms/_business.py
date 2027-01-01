"""Stories on Instagram, through Meta's Business Suite.

On a computer instagram.com offers no stories, but Meta's own page for professional accounts does. It has a sign-in of its own
in the same browser, where “Continue with Instagram” is enough: no Facebook profile and no Page is needed.

The page decides by itself which account it posts to, so its name is compared with the account that is signed in to
instagram.com. What proves a story is the answer to the request that creates it: the message on the page comes before that.
"""

from __future__ import annotations

import re
from contextlib import suppress
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Request

from ..web import Web
from ._meta import Answers, confirmed, refuse
from .base import File, Job, NeedsOtherLogin, PageChanged, Rejected, SecondSignIn, place

HOME = "https://business.facebook.com/latest/home"
COMPOSER = "https://business.facebook.com/latest/story_composer/?locale=en_US"
SIGN_IN = SecondSignIn("stories", "Sign in for stories", HOME, (("facebook.com", "c_user"),))
WAIT = 240  # seconds for the answer to a sent story, a video gets more
SHOWN, ARRIVAL, GONE = 40, 120, 60  # seconds until the page is there, until a file is seen on it, and until an edited picture is
PLACE = "50,74"  # where the link sticker goes when nobody has chosen: below the middle, where most pictures say something
HIGHEST, LOWEST = 13, 87  # above and below, Instagram shows its own things. The same numbers are in web/src/Preview.tsx.
AGAIN = "Press “Sign in for stories” at this account and choose “Continue with Instagram” there."

# The own picture in the sidebar leads to the own profile. The first one above the button for new posts belongs to that sidebar.
OWN_PROFILE = """e => {
    for (let box = e.parentElement; box; box = box.parentElement) {
        const own = box.querySelector('a[href] img[alt*="rofil"]');
        if (own) return own.closest('a').getAttribute('href');
    }
    return '';
}"""
# The address of the small picture beside the button “Edit”. Nothing further up, where the accounts have theirs.
SMALL = """e => {
    for (let box = e; box && !box.querySelector('[role=combobox]'); box = box.parentElement) {
        const small = box.querySelector('img');
        if (small) return small.src;
    }
    return '';
}"""
# The whole picture around the sticker. The first thing above it that is as tall as a phone may be wider, with the picture in its middle.
PICTURE = """e => {
    while (e && e.getBoundingClientRect().height < 300) e = e.parentElement;
    const box = e && e.getBoundingClientRect(), width = box && box.height * 9 / 16;
    return box && [box.x + (box.width - width) / 2, box.y, width, box.height, innerHeight];
}"""


async def own_name(web: Web) -> str:
    """Who is signed in to instagram.com. ``web`` shows its start page."""
    address = await (await web.find("create")).evaluate(OWN_PROFILE)
    if not (name := re.match(r"(?:https?://[^/]+)?/([\w.]+)/?(?:[?#]|$)", address, re.A)):
        raise PageChanged("could not see which Instagram account is signed in", hint="Nothing was posted. Castwerk only posts a story when it is sure about the account.")
    return name[1]


async def story(web: Web, job: Job, name: str) -> tuple[str, list[str]]:
    """Post the story as ``name``. Returns its address and what the user should know."""
    file, link, label = job.files[0], str(job.option("link") or job.link).strip(), " ".join(str(job.option("link_text")).split())
    warnings = []
    if link and file.kind != "image":
        note = "Meta offers the link sticker only for pictures, so the link was left out of this video."
        warnings.append(note) if job.option("link") else job.log(note)  # the link of the post is often meant for the other accounts
    if job.option("ai_label", False):
        warnings.append("This page has no AI label for stories. If yours needs one, add it in the app.")
    await _open(web)
    await _check_account(web, name)
    await _add(web, file, job.patience)
    if link and file.kind == "image":
        if not await _add_link(web, link, label, place(job.option("link_at", PLACE))):
            warnings.append("The link sticker could not be moved to its place. Look where it is now.")
    button = await web.enabled("story_share", job.patience, "story_failed")
    await _check_account(web, name)
    await button.click(trial=True)  # a window in front of it has to show up now and not after commit()
    answers = await _StoryAnswers(web, _creates).start()
    job.commit(warnings)
    await button.click()
    await confirmed(web, answers, _judge, "Instagram", job.patience if file.kind == "video" else WAIT)
    if file.kind == "video":
        job.log("Instagram may need some minutes until the video can be watched")
    return f"https://www.instagram.com/stories/{name}/", warnings


async def _open(web: Web) -> None:
    await web.goto(COMPOSER)
    seen = await web.first_of(["story_add", "story_login", "story_nobody"], SHOWN)
    if seen == "story_login" or re.search(str(web.table["story_signed_out_url"]), web.page.url):
        raise NeedsOtherLogin("stories need a sign-in of their own, at Meta's Business Suite", hint=AGAIN)
    if seen == "story_nobody":
        raise NeedsOtherLogin("the Business Suite does not know which Instagram account to use", hint=AGAIN)
    await web.find("story_add", 1)  # explains what the page shows instead
    await web.click_if("story_notice", 1)


async def _check_account(web: Web, name: str) -> None:
    """A browser that is signed in with Facebook may manage several accounts, and a Page may be chosen as well."""
    place = await web.find("story_place", 10)
    shown = re.sub(r"[\u200b\s]+", " ", await place.inner_text()).strip()
    networks = await place.locator("img[alt]").evaluate_all("all => all.map(one => one.alt)")
    if shown.casefold() != name.casefold() or "Facebook" in networks:
        raise NeedsOtherLogin(f"the Business Suite would share this story as “{shown}” and not as “{name}” on Instagram", hint=f"Nothing was posted. {AGAIN}")


async def _add(web: Web, file: File, patience: float) -> None:
    button = await web.find("story_add")
    async with web.page.expect_file_chooser() as chooser:  # the page only makes its file field for this click
        await button.click()
    await (await chooser.value).set_files(str(file.path), timeout=120_000)
    if await web.first_of(["story_file", "story_failed"], ARRIVAL) != "story_file":
        told = [" ".join(text.split()) for text in await web.locate("story_failed").filter(visible=True).all_inner_texts()]
        if told:
            raise Rejected(f"the site did not take a file: {told[0][:300]}")
        raise PageChanged("the file did not appear in the story")
    await web.enabled("story_share", patience, "story_failed")  # it waits until Meta has processed the file


async def _small(web: Web) -> str:
    with suppress(PlaywrightError):  # the page makes this part anew at any time
        return await web.locate("story_edit").filter(visible=True).first.evaluate(SMALL, timeout=1000)
    return ""


async def _add_link(web: Web, link: str, label: str, spot: tuple[float, float]) -> bool:
    """Returns whether the sticker is where it should be."""
    before = await _small(web)
    await web.click("story_edit")
    await web.click("story_stickers")
    await web.click("story_link_sticker")
    await web.fill("story_link", link)
    if label:
        await web.fill("story_link_text", label)
    await (await web.enabled("story_link_apply", 10)).click()
    if not await web.gone("story_link", 10):
        raise PageChanged("the page did not take the address for the link sticker", hint="Nothing was posted. Does the address work in a browser?")
    placed = await _move(web, *spot)
    await (await web.enabled("story_edit_apply", 10)).click()
    # For a moment “Share” still works with the picture as it was before. Only a new small picture shows that the sticker is part of it.
    if await web.gone("story_editor", GONE) and before:
        for _ in range(GONE * 4):
            if await _small(web) not in ("", before):
                return placed
            await web.page.wait_for_timeout(250)
    raise PageChanged("the link sticker could not be added to the picture", hint="Nothing was posted.")


async def _move(web: Web, across: float, down: float) -> bool:
    """Drag the sticker to its place. A link works anywhere, so this may fail."""
    with suppress(PlaywrightError, TypeError):  # there is no picture or no sticker to measure
        sticker, mouse = web.locate("story_sticker").filter(visible=True).last, web.page.mouse
        for _ in range(4):  # the page loses the last bit of a movement, the next one makes up for it
            left, top, width, height, window = await sticker.evaluate(PICTURE, timeout=5000)
            box = await sticker.bounding_box(timeout=5000)
            x, y, edge = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, box["width"] / 2 + width / 100
            to_x = max(left + edge, min(left + width * across / 100, left + width - edge))
            to_y = min(top + height * max(HIGHEST, min(down, LOWEST)) / 100, window - 100)  # the buttons of the editor cover the lower end
            if max(abs(to_x - x), abs(to_y - y)) < 4:
                return True
            await mouse.move(x, y)
            await mouse.down()
            await mouse.move(to_x, to_y, steps=12)
            await web.page.wait_for_timeout(100)
            await mouse.move(to_x, to_y)
            await mouse.up()
            await web.page.wait_for_timeout(400)
    return False


def _creates(request: Request) -> bool:
    return "/api/graphql" in request.url and b"BusinessComposerStoryCreationMutation" in (request.post_data_buffer or b"")


class _StoryAnswers(Answers):
    """“Your story is being shared” already stands there while the page still asks Meta, so no message confirms a story."""

    async def _visible(self, name: str) -> list[str]:
        return await super()._visible("story_refused") if name == "post_failed" else []


def _dig(found: Any, *path: str) -> Any:
    for step in path:
        found = found.get(step) if isinstance(found, dict) else None
    return found


def _judge(status: int, body: dict) -> dict | None:
    created = _dig(body, "data", "xfamily_content_create")
    items = [item for item in _dig(created, "items") or [] if item]
    general = body["errors"][0] if isinstance(body.get("errors"), list) and body["errors"] else {}
    wrong = _dig(created, "errors", "instagram_story") or general
    told = ": ".join(str(words) for words in (wrong.get("summary"), wrong.get("description")) if words) or str(wrong.get("message") or body.get("errorSummary") or "")
    if items and not wrong and status < 400:
        return items[0]
    if items:
        raise RuntimeError(f"Instagram answered with a new story and an error: {told[:300] or status}")
    if body.get("error") == 1357001:
        raise Rejected("stories need a sign-in of their own, at Meta's Business Suite", hint=AGAIN)
    refuse("Instagram", told, status)

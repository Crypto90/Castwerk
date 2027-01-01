"""Instagram: posts, carousels and reels through the website, stories through Meta's official interface (see _graph.py).

The website has no way to post a story from a computer. Until January 2027 an unofficial library did it, which pretended to
be a phone. Meta then signed people out everywhere and made them change their password, so nothing here may do that again.
"""

from __future__ import annotations

import re
from contextlib import suppress
from pathlib import Path

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator

from ..media import MediaRule
from ..web import Web, tab
from . import _graph
from ._meta import Answers, close_popups, confirmed, created_media, signed_in, typed
from ._page import length
from .base import (
    COVER,
    COVER_AT,
    Driver,
    Job,
    Option,
    PageChanged,
    Platform,
    PostType,
    Rejected,
    Result,
    answers,
    left_out,
)

HOME = "https://www.instagram.com/"
CREATED = re.compile(r"instagram\.com/api/v1/(media|web/create)/configure")
LIMIT, HASHTAGS, ALT = 2200, 5, 1000  # 30 hashtags until December 2025
WAIT = 240  # seconds for the answer to a sent post, a video gets more
COVER_SECONDS = 15  # how long the page may take for each step with a cover

# Where the website can share a post as well, by the key of the option.
ELSEWHERE = {"threads": "Threads", "facebook": "Facebook"}

EXTRAS = (
    Option("comment", "First comment", kind="textarea", max_length=2200, help="Posted right after the post, for example for hashtags."),
    Option("threads", "Also share on Threads", kind="switch", default=False, help="Leave it off if you also post to Threads with Castwerk."),
    Option(
        "facebook", "Also share on Facebook", kind="switch", default=False,
        help="On the Facebook account that is linked with Instagram. Leave it off if you also post to Facebook with Castwerk.",
    ),
    Option("ai_label", "Label as made with AI", kind="switch", default=False),
)


def measure(_post_type: str, text: str, _link: str, _options: dict) -> int:
    return length(typed(text))


def problems(post_type: str, text: str, _link: str, options: dict) -> list[str]:
    if post_type == "story":  # planned when stories still had them. Without its answers such a story makes no sense
        return ["Meta's interface has no poll stickers, plan this story anew without the poll"] if answers(options) else []
    counts = {"the text": text, "the first comment": str(options.get("comment") or "")}
    counts = {name: len(re.findall(r"#\w", words)) for name, words in counts.items()}
    return [f"Instagram takes at most {HASHTAGS} hashtags, {name} has {count}" for name, count in counts.items() if count > HASHTAGS]


PLATFORM = Platform(
    key="instagram",
    name="Instagram",
    color="#e1306c",
    method="browser",
    login_url="https://www.instagram.com/accounts/login/?hl=en",
    login_cookies=(("instagram.com", "sessionid"),),
    risk="medium",
    risk_note=(
        "Instagram's terms forbid automated access without permission. A few posts a day on your own account rarely"
        " cause trouble, but Instagram can sign you out, ask you to confirm your identity or limit the account."
    ),
    credentials=(
        Option("token", "Access token for stories", help="Only for stories, from a Meta app of your own: docs/INSTAGRAM.md shows how. Castwerk renews it by itself."),
    ),
    daily_limit=8,
    min_gap_minutes=15,
    text_length=length,
    measure=measure,
    problems=problems,
    types=(
        PostType(
            key="post",
            label="Photo or video",
            rule=MediaRule(min_count=1, max_count=1, min_aspect=4 / 5, max_aspect=1.91, max_width=1440, video_mb=300, min_seconds=3, max_seconds=900),
            max_text=LIMIT,
            options=EXTRAS,
            note="Instagram shows every video as a reel. For a vertical video choose “Reel”, so that it keeps its shape.",
        ),
        PostType(
            key="carousel",
            label="Carousel",
            rule=MediaRule(min_count=2, max_count=10, min_aspect=4 / 5, max_aspect=1.91, max_width=1440, video_mb=300, min_seconds=3, max_seconds=60),
            max_text=LIMIT,
            options=EXTRAS,
            note="Instagram crops all files to the shape of the first one.",
        ),
        PostType(
            key="reel",
            label="Reel",
            rule=MediaRule(
                kinds=("video",), min_count=1, max_count=1, min_aspect=9 / 16, max_aspect=9 / 16, target_aspect=9 / 16,
                max_width=1080, video_mb=300, min_seconds=3, max_seconds=900, still_seconds=8,
            ),
            max_text=LIMIT,
            options=(*EXTRAS, COVER, COVER_AT),
            alt_text="",
        ),
        PostType(
            key="story",
            label="Story",
            rule=MediaRule(
                min_count=1, max_count=1, min_aspect=9 / 16, max_aspect=9 / 16, target_aspect=9 / 16,
                max_width=1080, video_mb=100, min_seconds=3, max_seconds=60,
            ),
            alt_text="",
            method="token",  # there is no page to hand over, so the editor offers no assist mode
            needs_key=True,
            default_mode="auto",
            note=(
                "Goes through Meta's official interface. It needs a professional account, an access token in the settings of the account"
                " and an address where Instagram can fetch the file, docs/INSTAGRAM.md shows how. Meta offers no link stickers, polls and"
                " highlights there. Stories cannot be handed over to you: they are always sent automatically."
            ),
        ),
    ),
)


async def publish(job: Job) -> Result:
    if wrong := problems(job.post_type, job.text, job.link, job.options):
        raise Rejected(wrong[0])
    if job.post_type == "story":
        return await _story(job)
    text = typed(job.text)
    if length(text) > LIMIT:
        raise Rejected("the text is too long for Instagram")
    async with tab(job, f"{HOME}?hl=en") as web:
        await signed_in(web, "create")
        await close_popups(web)
        await _open_editor(web)
        await web.upload("file", [file.path for file in job.files])
        await _keep_shape(web, job)
        cover = job.cover
        for step in range(5):  # crop, filters or cover: the number of steps differs
            if await web.first_of(["caption", "next"], 60) == "caption":
                break
            if cover and step and await _choose_cover(web, cover):
                cover = None
            await (await web.enabled("next", job.patience, "upload_error")).click()
            await web.page.wait_for_timeout(1000)
        if text:
            await web.fill("caption", text)
        warnings = await _extras(web, job)
        if cover:
            warnings.append("The cover could not be set, so Instagram takes the beginning of the video.")
        button = await web.enabled("share", job.patience)
        answers = await Answers(web, lambda request: bool(CREATED.search(request.url))).start()
        job.commit(warnings)
        await button.click()
        # The website uploads videos only now, so this can take a while.
        seconds = job.patience if any(file.kind == "video" for file in job.files) else WAIT
        media = await confirmed(web, answers, lambda status, body: created_media("Instagram", status, body), "Instagram", seconds)
        if job.option("comment") and not await _comment(web, media, str(job.option("comment"))):
            warnings.append("The first comment could not be added.")
        kind = "reel" if len(job.files) == 1 and job.files[0].kind == "video" else "p"
        return Result(f"{HOME}{kind}/{media['code']}/" if media.get("code") else "", warnings)


async def _open_editor(web: Web) -> None:
    """The sidebar entry opens the editor directly or shows a small menu first.

    Professional accounts have no “New post”: “Post”, “Live video” and “Ad” stand in the sidebar themselves (December 2026).
    There, “Post” is the entry and not the menu, otherwise it would be clicked a second time while the editor opens.
    """
    for _ in range(2):
        await web.click("create")
        if await web.first_of(["dialog", "menu_post"], 8) == "menu_post":
            await web.click("menu_post")
        if await web.seen("dialog", 8):
            return
    await web.find("dialog", 1)


async def _keep_shape(web: Web, job: Job) -> None:
    """Without this, Instagram cuts everything to a square. The files already have an accepted shape."""
    if await web.first_of(["crop_menu", "upload_error"], 180) == "upload_error":
        raise Rejected(f"Instagram cannot use this file: {(await web.locate('upload_error').first.inner_text()).strip()[:200]}")
    await web.click("crop_menu")
    if not await web.click_if("crop_original", 5) and not (job.post_type == "reel" and await web.click_if("crop_portrait", 3)):
        raise PageChanged("could not choose the original shape, Instagram would cut the picture to a square")
    await web.page.wait_for_timeout(600)


async def _choose_cover(web: Web, cover: Path) -> bool:
    """Instagram says nothing about a file it cannot use. Only the picture on top of the video tells that it has taken one."""
    async def shown() -> str:
        preview = web.locate("cover_preview").first
        return await preview.evaluate("e => getComputedStyle(e).backgroundImage") if await preview.count() else ""

    try:
        field = await web.find("cover_file", COVER_SECONDS, visible=False)
        for _ in range(COVER_SECONDS * 2):  # until the page has drawn the beginning of the video there by itself
            if "url(" in (before := await shown()):
                break
            await web.page.wait_for_timeout(500)
        await field.set_input_files(str(cover))
        for _ in range(COVER_SECONDS * 2):
            await web.page.wait_for_timeout(500)
            if "url(" in (now := await shown()) and now != before:
                return True
    except (PageChanged, PlaywrightError):
        pass
    return False


async def _extras(web: Web, job: Job) -> list[str]:
    warnings = []
    alts = [" ".join(file.alt.split()) for file in job.files if file.kind == "image"]  # the field has one line
    if any(alts) and not await _describe(web, alts):
        warnings.append("The image descriptions could not be added.")
    elif any(len(alt) > ALT for alt in alts):
        warnings.append(f"Instagram takes {ALT} characters per description, so a longer one was cut.")
    wanted = {f"{key}_switch": bool(job.option(key, False)) for key in (*ELSEWHERE, "ai_label")}
    works, mentioned = await _switches(web, wanted)
    for key, name in ELSEWHERE.items():
        if works.get(f"{key}_switch"):
            continue
        if wanted[f"{key}_switch"]:
            warnings.append(f"“Also share on {name}” could not be switched on.")
        elif key in mentioned or f"{key}_switch" in works:
            raise PageChanged(f"could not make sure that this post stays off {name}", hint=f"The form mentions {name}, but the switch was not found or did not react.")
        else:
            job.log(f"Instagram shows no switch for {name} here, so there is nothing that could share the post")
    if not works.get("ai_label_switch"):
        if wanted["ai_label_switch"]:
            raise PageChanged("the AI label could not be switched on")
        if "ai_label_switch" in works:
            warnings.append("The AI label could not be switched off.")
    if left_out(job.text, job.link):
        warnings.append("Instagram has no links in captions, so the link was left out.")
    if job.mode == "assist" and job.option("comment"):
        job.log("Please add the first comment yourself after posting", "warning")
    return warnings


async def _describe(web: Web, alts: list[str]) -> bool:
    fields = web.locate("alt_input").filter(visible=True)
    try:
        for _ in range(2):  # the accordion often ignores the first click
            if await fields.count() or not await web.click_if("alt_menu", 3):
                break
            await web.page.wait_for_timeout(800)
        if await fields.count() != len(alts):
            return False
        for index, alt in enumerate(alts):
            await fields.nth(index).fill(alt[:ALT], timeout=5000)
        return [await field.input_value() for field in await fields.all()] == [alt[:ALT] for alt in alts]
    except PlaywrightError:
        return False


async def _switches(web: Web, wanted: dict[str, bool]) -> tuple[dict[str, bool], set[str]]:
    """Bring switches into the wanted position, also those in closed sections of the form.

    Returns for every switch that exists whether it worked, and which of the other sites the form mentions.
    """
    works, mentioned = {}, set()
    sections = web.locate("section").filter(visible=True)
    for number in range(-1, await sections.count()):
        if number >= 0 and works.keys() != wanted.keys():
            await _open_section(web, sections.nth(number))
        for name in wanted.keys() - works.keys():
            if await web.locate(name).count():
                works[name] = await _switch(web, name, wanted[name])
        mentioned |= {key for key in ELSEWHERE if await web.locate(f"{key}_row").filter(visible=True).count()}
    for name in works:  # opening a section must not have changed what was set before
        if await web.locate(name).count():
            works[name] = await _switch(web, name, wanted[name])
    return works, mentioned


async def _open_section(web: Web, section: Locator) -> None:
    async def size() -> int:
        return len("".join(await web.locate("form").all_inner_texts()))

    with suppress(PlaywrightError):
        before = await size()
        for _ in range(2):  # it often ignores the first click, or it was open already
            await section.click(timeout=5000)
            await web.page.wait_for_timeout(500)
            if await size() > before:
                return


async def _switch(web: Web, name: str, wanted: bool) -> bool:
    """Bring a switch into the wanted position. False when that did not work, or when it is not clear which one to switch on."""
    state = "e => e.checked ?? e.getAttribute('aria-checked') === 'true'"
    try:
        switches = await web.locate(name).all()
        if wanted and len(switches) > 1:
            return False
        for switch in switches:
            if await switch.evaluate(state) != wanted:
                await switch.evaluate("e => e.click()")
                await web.page.wait_for_timeout(500)
                # Accounts that share everything on Threads or Facebook are asked: only this post, or all of them from now on?
                if name != "ai_label_switch" and not wanted and await web.click_if("only_this_post", 2):
                    await web.page.wait_for_timeout(500)
        return all([await switch.evaluate(state) == wanted for switch in switches])
    except PlaywrightError:
        return False


async def _comment(web: Web, media: dict, text: str) -> bool:
    """Send the same request as the comment field of the website. The id is the public app id of instagram.com."""
    number = str(media.get("pk") or media.get("id") or "").split("_")[0]
    if not number:
        return False
    try:
        return await web.page.evaluate(
            """async ([number, text]) => {
                const token = (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || '';
                const reply = await fetch(`/api/v1/web/comments/${number}/add/`, {
                    method: 'POST', credentials: 'include', signal: AbortSignal.timeout(20000), body: new URLSearchParams({comment_text: text}),
                    headers: {'X-CSRFToken': token, 'X-IG-App-ID': '936619743392459'},
                });
                return reply.ok && (await reply.json()).status === 'ok';
            }""",
            [number, text],
        )
    except PlaywrightError:
        return False


# ---------------------------------------------------------------- stories


async def _story(job: Job) -> Result:
    if job.mode == "assist":
        raise Rejected("a story has no page on which you could press the button", hint="Set this post to automatic.")
    warnings = []
    if job.link:
        warnings.append("Meta's interface has no link stickers, so the link was left out.")
    if job.option("highlight"):
        warnings.append("Meta's interface has no highlights. Add the story to yours in the app.")
    return await _graph.story(job, warnings)


DRIVER = Driver(PLATFORM, publish, check_key=_graph.check_key, renew=_graph.renew)

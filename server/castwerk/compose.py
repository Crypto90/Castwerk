"""Checks a post before it is planned, so that problems show up in the editor and not at 3 a.m."""

from __future__ import annotations

import re
from collections.abc import Callable

from .db import Database
from .media import check
from .platforms import DRIVERS
from .platforms.base import Option, PostType, answers, cover_second, place, text_limit

NO_SECOND = "the second for the cover has to be a number, for example 2.5"


def _answers(option: Option, options: dict, length: Callable[[str], int]) -> list[str]:
    """What is wrong with the answers of a poll."""
    given, errors = answers(options), []
    if not given and not option.required:
        return []
    if len(given) < option.min_items:
        errors.append("a poll needs an answer" if option.min_items == 1 else f"a poll needs at least {option.min_items} answers")
    if len(given) > option.max_items:
        errors.append(f"a poll takes at most {option.max_items} answers here")
    if len({answer.casefold() for answer in given}) < len(given):
        errors.append("two answers of the poll are the same")
    over = {answer: length(answer) - option.max_length for answer in given}
    return errors + [f"the answer “{answer}” is {more} characters too long (limit {option.max_length})" for answer, more in over.items() if more > 0]


def _cover(db: Database, kind: PostType, options: dict, media: list[dict]) -> list[str]:
    """What is wrong with the picture that stands for the video."""
    if not kind.covered:
        return []
    if options.get("cover"):
        item = db.one("SELECT * FROM media WHERE id=?", options["cover"])
        if not item:
            return ["the cover was deleted from the media library"]
        return [] if item["kind"] == "image" else ["the cover has to be a picture"]
    try:
        second = cover_second(options)
    except ValueError:
        return [NO_SECOND]
    length = 0 if not media else media[0]["duration"] if media[0]["kind"] == "video" else kind.rule.still_seconds
    return ["the video is shorter than the second chosen for its cover"] if second and length and second >= length else []


def check_target(db: Database, post: dict, account: dict, post_type: str, options: dict) -> dict:
    """Return {"errors": [...], "notes": [...]} for one account of a post."""
    driver = DRIVERS.get(account["platform"])
    kind = driver.platform.type(post_type) if driver else None
    if not driver or not kind:
        return {"errors": ["this post type does not exist any more"], "notes": []}
    errors: list[str] = []
    notes: list[str] = []
    merged = driver.platform.options(kind, account["options"], options)
    text = options["text"] if options.get("text") is not None else post["text"]
    media = []
    for media_id in post["media"] if options.get("media") is None else options["media"]:
        item = db.one("SELECT * FROM media WHERE id=?", media_id)
        if item:
            media.append(item)
        else:
            errors.append("a file was deleted from the media library")
    details = {**merged, "media": [item["id"] for item in media]}  # some platforms put the link elsewhere when there are files
    media_errors, media_notes = check(kind.rule, media, merged.get("fit", "auto"))
    errors += media_errors + _cover(db, kind, options, media)
    notes += media_notes
    if media and merged.get("story") is True and (story := driver.platform.type("story")):
        errors += [f"as a story: {error}" for error in check(story.rule, media[:1], "auto")[0]]
    if kind.needs_text and not text.strip():
        errors.append("needs a text")
    link = options.get("link") or post["link"]
    if kind.max_text:
        limit = text_limit(kind.max_text, account["options"])
        length = driver.platform.text_length(text)
        whole = driver.platform.measure(post_type, text, link, details) if driver.platform.measure else length
        if whole > limit:
            added = " together with what is added to it, such as the link," if length <= limit else ""
            errors.append(f"the text{added} is {whole - limit} characters too long (limit {limit})")
    elif text.strip() and not kind.needs_text:
        notes.append("the text is not shown in this post type")
    if driver.platform.problems:
        errors += driver.platform.problems(post_type, text, link, details)
    alts = options.get("alt") or {}
    described = [item for item in media if str(alts.get(str(item["id"])) or "").strip()]
    if any(kind.alt_text != "all" and item["kind"] != kind.alt_text for item in described):
        notes.append(f"{driver.platform.name} takes no {'video ' if kind.alt_text else ''}descriptions here, they are left out")
    if kind.max_alt:
        used = (item for item in described if kind.alt_text in ("all", item["kind"]))
        long = [item["name"] for item in used if len(str(alts[str(item["id"])]).strip()) > kind.max_alt]
        notes += [f"{name}: the description is cut after {kind.max_alt} characters" for name in long]
    if link and not re.fullmatch(r"https?://\S+", link):
        errors.append("the link has to start with https://")
    if kind.needs_link and not link:
        errors.append("needs a link")
    if kind.needs_title and not text.strip() and not str(merged.get("title") or post["title"]).strip():
        errors.append("needs a title or a text")
    alone = any(option.key == "title" and option.required or option.kind == "answers" and answers(merged) for option in kind.options)
    if not media and not text.strip() and not link and not alone:
        errors.append("the post is empty")
    for option in driver.platform.account_options:
        if option.required and not str(account["options"].get(option.key) or "").strip():
            errors.append(f"{option.label} is missing in the settings of the account")
    for option in kind.options:
        value = merged.get(option.key)
        if value in (None, "", []) and option.key == "title":
            value = post["title"].strip()
        if option.kind == "answers":
            errors += _answers(option, merged, option.count or driver.platform.text_length)
        elif option.required and (value in (None, "", []) or isinstance(value, str) and not value.strip()):
            errors.append(f"{option.label} is missing")
        elif option.max_length and isinstance(value, str) and driver.platform.text_length(value) > option.max_length:
            errors.append(f"{option.label} is too long (limit {option.max_length})")
        elif option.choices and value not in (None, "") and value not in [choice for choice, _ in option.choices]:
            errors.append(f"{option.label}: “{value}” is not a valid choice")
        elif option.kind == "switch" and value not in (None, "") and not isinstance(value, bool):  # “false” as a text would count as yes
            errors.append(f"{option.label} has to be true or false")
        elif option.kind == "place" and value not in (None, ""):
            try:
                place(value)
            except ValueError:
                errors.append(f"{option.label} has to be two numbers from 0 to 100, for example 50,74")
    if driver.platform.method == "browser" and not kind.method and account["status"] != "connected":
        notes.append("sign in to this account first")
    method = kind.method or driver.platform.method
    if method == "token" and merged.get("mode") == "assist":
        errors.append(f"{driver.platform.name} has no button you could press, choose automatic")
    if method == "phone":
        others = db.all("SELECT options FROM accounts WHERE platform=? AND id<>?", account["platform"], account["id"])
        if any((other["options"].get("phone") or "") == (account["options"].get("phone") or "") for other in others):
            notes.append("the phone posts with the account that is signed in to the app there, make sure it is this one or give this account its own phone")
    return {"errors": list(dict.fromkeys(errors)), "notes": list(dict.fromkeys(notes))}

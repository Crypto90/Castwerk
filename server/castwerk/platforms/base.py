"""The contract between the scheduler and the platform drivers."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from ..media import MediaRule

if TYPE_CHECKING:
    from ..browser import Browsers
    from ..config import Config
    from ..phone import Phone


# ---------------------------------------------------------------- errors


class DriverError(Exception):
    """Nothing was published. ``retry`` says whether trying again can help."""

    retry = True

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class NeedsLogin(DriverError):
    """The account is signed out. Retrying is pointless until a human signs in."""

    retry = False


class NeedsOtherLogin(DriverError):
    """Some post types need a second sign-in, see ``Platform.sign_ins``. The account itself still works for all others."""

    retry = False


class NeedsHuman(DriverError):
    """A captcha, a security question or a consent screen is in the way."""

    retry = False


class Rejected(DriverError):
    """The platform said no for good (too long, forbidden, duplicate ...). Safe after commit() too."""

    retry = False


class PageChanged(DriverError):
    """An expected button or field is missing: the site was redesigned or shows something new."""

    retry = False


class StopBeforeSending(Exception):
    """Raised by commit() when the job must not press the button itself.

    In a rehearsal the page is thrown away. In assist mode the browser stays open on the filled-in page and
    the user presses the button.
    """


# ---------------------------------------------------------------- catalogue


@dataclass(frozen=True)
class Option:
    """One extra field of a post type, rendered as a form control by the web interface."""

    key: str
    label: str
    kind: str = "text"  # text | textarea | select | switch | tags | answers (of a poll) | picture (of the media library) | place (on the picture)
    help: str = ""
    default: Any = ""
    choices: tuple[tuple[str, str], ...] = ()
    required: bool = False
    max_length: int = 0  # for answers: of each one
    min_items: int = 0
    max_items: int = 0
    count: Callable[[str], int] | None = None  # how the site counts an answer, if not like the text of a post

    def public(self) -> dict:
        return {
            "key": self.key, "label": self.label, "kind": self.kind, "help": self.help, "default": self.default,
            "choices": [{"value": v, "label": n} for v, n in self.choices], "required": self.required,
            "max_length": self.max_length, "min_items": self.min_items, "max_items": self.max_items,
        }


def answers_of(most: int, length: int, least: int = 2, count: Callable[[str], int] | None = None) -> Option:
    """The answers of a poll. They have the same name on every platform, so the editor asks for them only once per post."""
    return Option("answers", "Answers", kind="answers", required=True, min_items=least, max_items=most, max_length=length, count=count)


def answers(options: dict) -> list[str]:
    """The answers as a list. A script may send them as one text with a line for each."""
    value = options.get("answers") or []
    return [line for line in (" ".join(str(line).split()) for line in (value.splitlines() if isinstance(value, str) else value)) if line]


# The picture that stands for a video before somebody plays it. These two have the same keys on every platform.
COVER = Option(
    "cover", "Cover", kind="picture",
    help="A picture from the media library. It gets the shape of the video. Without one, the site takes the beginning of the video.",
)
COVER_AT = Option(
    "cover_at", "Cover from the video", max_length=10,
    help="The second of the video to show, for example 2.5. A picture chosen above comes first.",
)


def cover_second(options: dict) -> float | None:
    """The moment of the video that becomes its cover. Raises ValueError when it is no number."""
    value = options.get("cover_at")
    text = "" if value is None else str(value).strip().replace(",", ".")
    if text and not re.fullmatch(r"\d{1,5}(\.\d*)?", text):
        raise ValueError(text)
    return float(text) if text else None


def place(value: Any) -> tuple[float, float]:
    """A spot on the picture: how far its middle is from the left and from the top, in percent. Raises ValueError when it is none."""
    numbers = re.fullmatch(r"\s*(\d{1,3}(?:\.\d{1,3})?)\s*,\s*(\d{1,3}(?:\.\d{1,3})?)\s*", str(value), re.A)
    if not numbers or max(map(float, numbers.groups())) > 100:
        raise ValueError(value)
    return float(numbers[1]), float(numbers[2])


# The platform needs a type called “story” for this. The scheduler makes the story, as a post of its own.
STORY = Option(
    "story", "Also as a story", kind="switch", default=False,
    help="Once the post is online, its first file goes out as a story too. Without a link of its own, a picture links to the post.",
)


def files_in(options: dict) -> list[int]:
    """Every file of the media library that the options of one account use."""
    return [*(options.get("media") or []), *filter(None, [options.get("cover")])]


@dataclass(frozen=True)
class PostType:
    key: str
    label: str
    rule: MediaRule
    max_text: int = 0  # 0 = this type has no text
    needs_text: bool = False
    needs_link: bool = False
    needs_title: bool = False  # a title, or a text that provides one
    options: tuple[Option, ...] = ()
    method: str = ""  # overrides the platform method: browser | token | phone
    default_mode: str = ""  # overrides the platform default: auto | assist
    note: str = ""
    alt_text: str = "image"  # which files take a description: "image", "all" or "" for none
    max_alt: int = 1000  # the longest description, a longer one is cut. 0: never
    leaves: str = ""  # what a rehearsal leaves behind on the platform, see checkup.py

    @property
    def covered(self) -> bool:
        """Whether a video gets a cover here."""
        return any(option.key == "cover" for option in self.options)

    def public(self, method: str, mode: str) -> dict:
        return {
            "key": self.key, "label": self.label, "rule": self.rule.public(), "max_text": self.max_text,
            "needs_text": self.needs_text, "needs_link": self.needs_link, "alt_text": self.alt_text, "options": [o.public() for o in self.options],
            "method": self.method or method, "default_mode": self.default_mode or mode, "note": self.note, "leaves": self.leaves,
        }


@dataclass(frozen=True)
class SecondSignIn:
    """A second page of the same company with a sign-in of its own, in the browser of the same account."""

    key: str
    label: str  # of the button that opens it
    url: str
    cookies: tuple[tuple[str, str], ...]  # like Platform.login_cookies


@dataclass(frozen=True)
class Platform:
    key: str
    name: str
    color: str
    method: str  # browser | token | phone
    types: tuple[PostType, ...]
    risk: str  # low | medium | high
    risk_note: str
    login_url: str = ""
    login_cookies: tuple[tuple[str, str], ...] = ()  # (domain suffix, cookie name): any hit means signed in
    sign_ins: tuple[SecondSignIn, ...] = ()
    credentials: tuple[Option, ...] = ()
    account_options: tuple[Option, ...] = ()
    setup_help: str = ""
    daily_limit: int = 10
    min_gap_minutes: int = 5
    default_mode: str = "auto"  # auto | assist
    text_length: Callable[[str], int] = len
    # What the platform counts in the end: (post type, text, link, options) -> length, with the link and everything else
    # that the driver adds. Driver and editor use the same function, so that a planned post does not fail at 3 a.m.
    measure: Callable[[str, str, str, dict], int] | None = None
    # Whatever else is wrong with a post: (post type, text, link, options) -> sentences for the user.
    problems: Callable[[str, str, str, dict], list[str]] | None = None

    def options(self, kind: PostType, account: dict, target: dict) -> dict:
        """The settings of the account and those of one post, which win. But only the owner of the account decides about
        what belongs to the account alone, such as the page it posts to: a post may come from a script with an API key."""
        fixed = {option.key for option in self.account_options} - {option.key for option in kind.options}
        return {
            **{key: value for key, value in account.items() if value not in (None, "")},
            **{key: value for key, value in target.items() if value not in (None, "") and key not in fixed},
        }

    def type(self, key: str) -> PostType | None:
        return next((t for t in self.types if t.key == key), None)

    def public(self) -> dict:
        return {
            "key": self.key, "name": self.name, "color": self.color, "method": self.method,
            "types": [t.public(self.method, self.default_mode) for t in self.types], "risk": self.risk, "risk_note": self.risk_note,
            "credentials": [o.public() for o in self.credentials],
            "account_options": [o.public() for o in self.account_options],
            "setup_help": self.setup_help, "daily_limit": self.daily_limit, "min_gap_minutes": self.min_gap_minutes,
            "default_mode": self.default_mode, "sign_ins": [{"key": more.key, "label": more.label} for more in self.sign_ins],
        }


def left_out(text: str, link: str) -> str:
    """The link if the text does not show it yet, else nothing. “twitch.tv/me/clip/1” does not show “twitch.tv/me”."""
    shown = link and re.search(re.escape(link.rstrip("/")) + r"/?(?![/?#&%=_~+@:.-]*[A-Za-z0-9])", text)
    return "" if shown else link


def text_limit(usual: int, options: dict) -> int:
    """An account may state its own limit: X Premium allows more, and every Mastodon server decides for itself."""
    own = str(options.get("max_text") or "").strip()
    return int(own) if own.isdigit() and int(own) else usual


# ---------------------------------------------------------------- one job


@dataclass
class File:
    """A media file that already satisfies the rule of the post type."""

    path: Path
    kind: str  # image | video | document
    alt: str = ""


@dataclass
class Result:
    url: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass
class Job:
    """Everything a driver needs to publish one target."""

    account: dict
    secrets: dict
    post_type: str
    text: str
    title: str
    link: str
    options: dict
    files: list[File]
    config: Config
    browsers: Browsers
    phone: Phone
    mode: str  # auto | assist | rehearse
    log: Callable[..., None]
    _commit: Callable[[], None]
    _uncommit: Callable[[], None]
    cover: Path | None = None  # a JPEG in the shape of the video

    def option(self, key: str, default: Any = "") -> Any:
        value = self.options.get(key)
        return default if value in (None, "") else value

    @property
    def patience(self) -> float:
        """Seconds to wait for the upload of the files: half an hour, plus what they need at about 4 Mbit/s."""
        return 1800 + sum(file.path.stat().st_size for file in self.files) / 500_000 if self.files else 60

    def commit(self, warnings: Iterable[str] = ()) -> None:
        """Call this directly before the action that makes the post public.

        From here on a failure is never retried automatically, because the post may already be online.
        A rehearsal ends here, so ``warnings`` are what the user should know by now.
        """
        if self.mode != "auto":
            for warning in warnings:
                self.log(warning, "warning")
            raise StopBeforeSending
        self._commit()

    def uncommit(self) -> None:
        """Take commit() back. Only when it is certain that the platform received nothing."""
        self._uncommit()


Publish = Callable[[Job], Awaitable[Result]]
Verify = Callable[[dict, dict], Awaitable[str]]  # (secrets, options) -> handle


ANSWER_LIMIT = 8 * 1024 * 1024
ANSWER_TIME = 60


async def ask(client: httpx.AsyncClient, method: str, address: str, **more) -> httpx.Response:
    """Like client.request, for a server that somebody has chosen: its answer may be endless, or tiny and huge once it is unpacked."""
    async with client.stream(method, address, **more) as reply:
        if len(reply.headers.get_list("content-encoding", split_commas=True)) > 1:  # packed twice, a few bytes become gigabytes in one step
            raise httpx.DecodingError("the answer is too large")
        parts, size = [], 0
        try:
            async with asyncio.timeout(ANSWER_TIME):
                async for part in reply.aiter_bytes():
                    parts.append(part)
                    if (size := size + len(part)) > ANSWER_LIMIT:
                        raise httpx.DecodingError("the answer is too large")
        except TimeoutError:
            raise httpx.ReadTimeout("the answer does not end") from None
    done = ("content-encoding", "content-length", "transfer-encoding")
    headers = [(name, value) for name, value in reply.headers.multi_items() if name not in done]
    return httpx.Response(reply.status_code, headers=headers, content=b"".join(parts), request=reply.request)


@dataclass(frozen=True)
class Driver:
    platform: Platform
    publish: Publish
    verify: Verify | None = None  # token platforms: check the credentials, return the account name

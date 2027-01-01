"""Stories for Instagram through Meta's own interface ("Instagram API with Instagram Login").

It needs a professional account and an access token from an app of one's own, see docs/INSTAGRAM.md. Meta takes no file
from us: it fetches the file from an address that the whole internet can reach, which is what handout.py is for.

Documented in https://developers.facebook.com/docs/instagram-platform/content-publishing, read in January 2027.
"""

from __future__ import annotations

import asyncio
import re

import httpx

from .base import DriverError, Job, Rejected, Result, ask

HOST, VERSION = "https://graph.instagram.com", "v27.0"
# How long to wait before each look at a file that Instagram is processing. Meta recommends one look per minute for
# five minutes. A photo is ready after seconds, so the first looks come earlier.
PAUSES = (3, 5, 10, 15, 30, 60, 60, 60, 60)
LOOKS, PAUSE = 4, 5  # at a story whose confirmation got lost

GUIDE = "docs/INSTAGRAM.md"
NEW_TOKEN = f"Make a new access token and enter it in the settings of this account. {GUIDE} shows how."
REACHABLE = "The address in CASTWERK_FILES_URL has to work from anywhere, without a password and without a list of allowed addresses."
CALM = "Open Instagram on your phone and see whether it tells you something. Wait a day before you try again."

# Meta's numbers for what went wrong, from its list of error codes: first the subcodes, then the codes.
FULL, BLOCKED, NOT_READY, NOT_FETCHED = {2207042}, {2207050, 2207051}, {2207008, 2207027}, {2207003, 2207052}
TOO_MANY = {4, 17, 32, 613}


class Unsure(DriverError):
    """Meta did not say what became of the request."""


def _refused(status: int, error: dict) -> DriverError:
    """The reason why Meta said no, in words that help."""
    code, sub = error.get("code"), error.get("error_subcode")
    text = str(error.get("error_user_msg") or error.get("message") or status)[:300]
    if sub in FULL:
        return Rejected("Instagram takes no more posts through its interface today", hint="Try again tomorrow.")
    if sub in BLOCKED or code in (25, 368):
        return Rejected(f"Instagram blocks stories for now: {text}", hint=CALM)
    if sub in NOT_READY:
        return DriverError("Instagram is not done with the file yet")
    if sub in NOT_FETCHED or code == 9004:
        return DriverError("Instagram could not fetch the file from Castwerk", hint=REACHABLE)
    if code == 190 or status == 401:
        return Rejected("the access token for stories is not valid any more", hint=NEW_TOKEN)
    if code == 10 or isinstance(code, int) and 200 <= code < 300:
        return Rejected(f"this access token may not post stories: {text}", hint=NEW_TOKEN)
    if code in TOO_MANY or status == 429:
        return DriverError("Instagram wants a break, there were too many requests")
    if code in (1, 2) or status >= 500:
        return Unsure(f"Instagram's interface is busy ({text})")
    return Rejected(f"Instagram refused the story: {text}")


async def _ask(client: httpx.AsyncClient, method: str, path: str, **more) -> dict:
    """The answer, or a DriverError: an Unsure one when the request may have done its work."""
    try:
        reply = await ask(client, method, path, **more)
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise DriverError("Instagram's interface cannot be reached") from error
    except httpx.HTTPError as error:
        raise Unsure(f"Instagram's interface did not answer ({type(error).__name__})") from error
    try:
        data = reply.json()
    except ValueError:
        data = None
    if reply.is_success and isinstance(data, dict) and "error" not in data:
        return data
    error = data.get("error") if isinstance(data, dict) else None
    if reply.is_success and not error:
        raise Unsure("Instagram's interface gave an answer that Castwerk does not understand")
    raise _refused(reply.status_code, error if isinstance(error, dict) else {"message": str(error or reply.status_code)})


def _client(token: str) -> httpx.AsyncClient:
    if not re.fullmatch(r"[!-~]+", token):  # something else was pasted
        raise Rejected("the access token for stories is not valid any more", hint=NEW_TOKEN)
    return httpx.AsyncClient(base_url=HOST, headers={"Authorization": f"Bearer {token}"}, timeout=60)


def _number(data: dict, *keys: str) -> str:
    """An id from an answer. It becomes a part of the next address, so nothing else may stand in it."""
    found = next((str(data[key]) for key in keys if data.get(key)), "")
    if not found.isdecimal():
        raise Unsure("Instagram's interface gave an answer that Castwerk does not understand")
    return found


async def _me(client: httpx.AsyncClient) -> tuple[str, str]:
    """The number and the name of the account that the token belongs to."""
    data = await _ask(client, "GET", f"/{VERSION}/me", params={"fields": "user_id,username"})
    if isinstance(data.get("data"), list) and data["data"] and isinstance(data["data"][0], dict):
        data = data["data"][0]  # some pages of the documentation show a list
    return _number(data, "user_id"), str(data.get("username") or "")


async def check_key(secrets: dict, _options: dict) -> str:
    """Whom the token belongs to."""
    async with _client(secrets["token"]) as client:
        return f"@{(await _me(client))[1]}"


async def renew(secrets: dict) -> str:
    """A token runs out after 60 days. Until then it can be exchanged for one that lasts another 60."""
    async with httpx.AsyncClient(base_url=HOST, timeout=60) as client:
        data = await _ask(client, "GET", "/refresh_access_token", params={"grant_type": "ig_refresh_token", "access_token": secrets["token"]})
    if not isinstance(data.get("access_token"), str) or not data["access_token"]:
        raise Unsure("Instagram's interface gave an answer that Castwerk does not understand")
    return data["access_token"]


async def _processed(client: httpx.AsyncClient, container: str) -> None:
    """Wait until Instagram has fetched the file and is done with it."""
    for pause in PAUSES:
        await asyncio.sleep(pause)
        try:
            data = await _ask(client, "GET", f"/{VERSION}/{container}", params={"fields": "status_code,status"})
        except Unsure:
            continue
        state, words = data.get("status_code"), str(data.get("status") or "")
        if state == "FINISHED":
            return
        if state in ("ERROR", "EXPIRED"):
            number = next((int(word) for word in words.replace(":", " ").split() if word.isdecimal() and word.startswith("2207")), 0)
            raise _refused(400, {"error_subcode": number, "message": words or state})
    raise DriverError("Instagram did not finish processing the file")


async def _published(client: httpx.AsyncClient, container: str) -> bool:
    """Whether a story is online although nobody confirmed it."""
    for _ in range(LOOKS):
        await asyncio.sleep(PAUSE)
        try:
            if (await _ask(client, "GET", f"/{VERSION}/{container}", params={"fields": "status_code"})).get("status_code") == "PUBLISHED":
                return True
        except DriverError:
            continue
    return False


async def _address(client: httpx.AsyncClient, story: dict, name: str) -> str:
    usual = f"https://www.instagram.com/stories/{name}/" if name else ""
    try:
        found = (await _ask(client, "GET", f"/{VERSION}/{_number(story, 'id')}", params={"fields": "permalink"})).get("permalink")
    except DriverError:
        return usual
    return found if isinstance(found, str) and found.startswith("https://") else usual


async def story(job: Job, warnings: list[str]) -> Result:
    token = job.secrets.get("token", "")
    if not token:
        raise Rejected("stories go through Meta's official interface, and it needs an access token", hint=NEW_TOKEN)
    if not job.handout or not job.handout.address:
        raise Rejected(
            "Instagram fetches the file of a story by itself, and there is no address yet where it can do that", hint=f"Set CASTWERK_FILES_URL. {GUIDE} shows how.",
        )
    file = job.files[0]
    async with _client(token) as client, job.handout.offered(file.path) as address:
        number, name = await _me(client)
        made = await _ask(
            client, "POST", f"/{VERSION}/{number}/media", data={"media_type": "STORIES", "video_url" if file.kind == "video" else "image_url": address},
        )
        container = _number(made, "id")
        await _processed(client, container)
        job.commit(warnings)
        try:
            online = await _ask(client, "POST", f"/{VERSION}/{number}/media_publish", data={"creation_id": container})
        except Unsure as error:
            if not await _published(client, container):
                raise RuntimeError("Instagram did not confirm the story") from error
            online = {}
        except Rejected:
            raise
        except DriverError:
            job.uncommit()
            raise
        return Result(await _address(client, online, name), warnings)

"""Stories for Instagram through Meta's own interface, against a stand-in that answers as Meta's documentation says."""

from urllib.parse import parse_qs

import httpx
import pytest
from meta_site import check

from castwerk.handout import Handout
from castwerk.platforms import _graph, instagram
from castwerk.platforms.base import DriverError, Rejected, StopBeforeSending
from castwerk.platforms.instagram import DRIVER, publish

TOKEN, ME, CONTAINER, STORY = "IGAA-secret", "17841400000000001", "17900000000000001", "18000000000000001"
V = "/v27.0"


def refusal(code: int, sub: int = 0, status: int = 400, **more) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": "(#1) no", "type": "OAuthException", "code": code, "error_subcode": sub, "fbtrace_id": "x", **more}})


class Graph:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.states = ["IN_PROGRESS", "FINISHED"]  # of the container, the last one stays
        self.said = ""  # what the container tells about an error
        self.fail: dict[str, list] = {}  # the end of a path -> what happens there instead, one after the other
        self.fetched: list[int] = []  # whether the file was there when Meta came for it
        self.handout: Handout | None = None
        self.listed = False

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        path, given = request.url.path, {**dict(request.url.params), **{key: value[0] for key, value in parse_qs(request.content.decode()).items()}}
        self.calls.append((request.method, path, given))
        assert request.url.scheme == "https" and request.url.host == "graph.instagram.com"
        if path != "/refresh_access_token":
            assert request.headers["authorization"] == f"Bearer {TOKEN}" and TOKEN not in str(request.url)  # addresses end up in logs
        for end, happens in self.fail.items():
            if path.endswith(end) and happens and (now := happens.pop(0)):
                if isinstance(now, Exception):
                    raise now
                return now
        return httpx.Response(200, json=await self.answer(request.method, path, given))

    async def answer(self, method: str, path: str, given: dict) -> dict:
        if (method, path) == ("GET", "/refresh_access_token"):
            assert given == {"grant_type": "ig_refresh_token", "access_token": TOKEN}
            return {"access_token": "IGAA-next", "token_type": "bearer", "expires_in": 5183944}
        if (method, path) == ("GET", f"{V}/me"):
            me = {"user_id": ME, "username": "castwerk", "id": "99"}
            return {"data": [me]} if self.listed else me
        if (method, path) == ("POST", f"{V}/{ME}/media"):
            address = given.get("video_url") or given["image_url"]
            async with httpx.AsyncClient(transport=httpx.ASGITransport(self.handout.app), base_url="https://files.example.org") as meta:
                self.fetched.append((await meta.get(address)).status_code)
            return {"id": CONTAINER}
        if (method, path) == ("GET", f"{V}/{CONTAINER}"):
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return {"status_code": state, "status": self.said or state, "id": CONTAINER}
        if (method, path) == ("POST", f"{V}/{ME}/media_publish"):
            assert given == {"creation_id": CONTAINER}
            return {"id": STORY}
        assert (method, path, given) == ("GET", f"{V}/{STORY}", {"fields": "permalink"})
        return {"permalink": "https://www.instagram.com/stories/castwerk/55", "id": STORY}

    def count(self, end: str) -> int:
        return sum(path.endswith(end) for _, path, _ in self.calls)


@pytest.fixture
def graph(monkeypatch):
    fake, real = Graph(), httpx.AsyncClient
    fake.handout = Handout("https://files.example.org/castwerk/", "127.0.0.1", 0)
    monkeypatch.setattr(_graph, "PAUSES", (0,) * 6)
    monkeypatch.setattr(_graph, "PAUSE", 0)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **more: real(**{"transport": httpx.MockTransport(fake), **more}))
    return fake


@pytest.fixture
def story(graph, make_job):
    def build(file, **more):
        job = make_job("instagram", "story", "", [file], secrets={"token": TOKEN}, **more)
        job.handout = graph.handout
        return job

    return build


@pytest.mark.parametrize(("name", "key"), [("tall.jpg", "image_url"), ("tall.mp4", "video_url")])
async def test_a_story(graph, story, samples, name, key):
    job = story(samples / name)
    result = await publish(job)
    assert result.url == "https://www.instagram.com/stories/castwerk/55" and not result.warnings and job.state["committed"] == 1
    made = next(given for _, path, given in graph.calls if path.endswith("/media"))
    assert made["media_type"] == "STORIES" and set(made) == {"media_type", key}
    assert made[key].startswith("https://files.example.org/castwerk/") and made[key].endswith(name[-4:])
    assert graph.fetched == [200] and not graph.handout._files  # it was there for Meta, and is gone afterwards
    assert graph.count("/media_publish") == 1


async def test_the_list_from_the_documentation(graph, story, samples):
    graph.listed = True
    assert (await publish(story(samples / "tall.jpg"))).url


async def test_a_rehearsal_goes_as_far_as_it_can(graph, story, samples):
    """Meta really fetches the file, so this also proves that the address works. Nobody sees anything of it."""
    job = story(samples / "tall.mp4", mode="rehearse")
    with pytest.raises(StopBeforeSending):
        await publish(job)
    assert graph.fetched == [200] and not graph.count("/media_publish") and not job.state["committed"] and not graph.handout._files


async def test_what_meta_does_not_offer_is_said(graph, story, samples):
    job = story(samples / "tall.jpg", link="https://twitch.tv/me", options={"highlight": "Plan"})
    warnings = (await publish(job)).warnings
    assert len(warnings) == 2 and "link stickers" in warnings[0] and "highlights" in warnings[1]


async def test_a_poll_from_before_does_not_go_out_without_its_answers(graph, story, samples):
    poll = {"question": "Na?", "answers": ["Ja", "Nein"]}
    assert "no poll stickers" in check("instagram", "story", poll, media=[1])["errors"][0]
    with pytest.raises(Rejected, match="no poll stickers"):
        await publish(story(samples / "tall.jpg", options=poll))
    assert not graph.calls


async def test_what_is_missing_is_said_before_anything_happens(graph, story, make_job, samples):
    picture = samples / "tall.jpg"
    nowhere, strange = story(picture), story(picture)
    nowhere.handout, strange.secrets = Handout("", "127.0.0.1", 0), {"token": "not a tökén"}
    for job, words in (
        (make_job("instagram", "story", "", [picture]), "needs an access token"), (nowhere, "no address yet"),
        (story(picture, mode="assist"), "no page on which"), (strange, "not valid any more"),
    ):
        with pytest.raises(Rejected, match=words):
            await publish(job)
    assert not graph.calls


@pytest.mark.parametrize(
    ("end", "answer", "kind", "words"),
    [
        ("/me", refusal(190, 463, 401), Rejected, "not valid any more"),
        ("/media", refusal(10), Rejected, "may not post stories"),
        ("/media", refusal(200), Rejected, "may not post stories"),
        ("/media", refusal(4), DriverError, "wants a break"),
        ("/media", refusal(4, 2207051, error_user_msg="We restrict certain activity"), Rejected, "blocks stories for now: We restrict"),
        ("/media", refusal(25, 2207050), Rejected, "blocks stories for now"),
        ("/media", refusal(9, 2207042), Rejected, "no more posts"),
        ("/media", refusal(9004, 2207052), DriverError, "could not fetch the file"),
        ("/media", refusal(352, 2207026, error_user_msg="Unsupported format"), Rejected, "refused the story: Unsupported format"),
        ("/media", refusal(2, 0, 500), DriverError, "busy"),
        ("/media", httpx.Response(502, text="<html>"), DriverError, "busy"),
        ("/media", httpx.Response(200, text="hm"), DriverError, "does not understand"),
        ("/media", httpx.Response(200, json={"id": "../me"}), DriverError, "does not understand"),
        ("/media", httpx.ConnectError("x"), DriverError, "cannot be reached"),
        ("/media", httpx.ReadTimeout("x"), DriverError, "did not answer"),
    ],
)
async def test_refused_before_anything_is_online(graph, story, samples, end, answer, kind, words):
    graph.fail = {end: [answer]}
    job = story(samples / "tall.jpg")
    with pytest.raises(kind, match=words) as caught:
        await publish(job)
    assert isinstance(caught.value, Rejected) == (kind is Rejected) and caught.value.retry == (kind is not Rejected)  # never NeedsLogin: reels still work
    assert not job.state["committed"] and not graph.count("/media_publish") and not graph.handout._files


@pytest.mark.parametrize(
    ("states", "said", "kind", "words"),
    [
        (["ERROR"], "Error: Media upload has failed with error code 2207026", Rejected, "2207026"),
        (["ERROR"], "Error: Media upload has failed with error code 2207052", DriverError, "could not fetch the file"),
        (["IN_PROGRESS"], "", DriverError, "did not finish"), (["EXPIRED"], "", Rejected, "EXPIRED"),
    ],
)
async def test_a_file_that_is_not_taken(graph, story, samples, states, said, kind, words):
    graph.states, graph.said = states, said
    job = story(samples / "tall.mp4")
    with pytest.raises(kind, match=words) as caught:
        await publish(job)
    assert isinstance(caught.value, Rejected) == (kind is Rejected) and not job.state["committed"] and not graph.count("/media_publish")


async def test_a_hiccup_while_it_is_processed(graph, story, samples):
    graph.fail = {f"/{CONTAINER}": [httpx.ReadTimeout("x"), refusal(2, 0, 503)]}
    assert (await publish(story(samples / "tall.mp4"))).url and graph.count("/media") == 1


@pytest.mark.parametrize("lost", [httpx.ReadTimeout("x"), refusal(1, 0, 500), httpx.Response(200, text="")])
async def test_a_lost_confirmation(graph, story, samples, lost):
    """Meta knows whether the story is online, so Castwerk asks instead of sending it twice."""
    graph.fail, graph.states = {"/media_publish": [lost]}, ["FINISHED", "FINISHED", "PUBLISHED"]
    job = story(samples / "tall.jpg")
    result = await publish(job)
    assert result.url == "https://www.instagram.com/stories/castwerk/" and job.state["committed"] == 1 and graph.count("/media_publish") == 1


async def test_nobody_knows(graph, story, samples):
    graph.fail, graph.states = {"/media_publish": [httpx.ReadTimeout("x")]}, ["FINISHED"]
    job = story(samples / "tall.jpg")
    with pytest.raises(RuntimeError, match="did not confirm"):
        await publish(job)
    assert job.state["committed"] == 1 and graph.count("/media_publish") == 1  # it may be online, so nothing sends it again


@pytest.mark.parametrize(
    ("answer", "kind", "committed"),
    [(refusal(9007, 2207027), DriverError, 0), (httpx.ConnectError("x"), DriverError, 0), (refusal(17), DriverError, 0), (refusal(9, 2207042), Rejected, 1)],
)
async def test_certainly_not_online(graph, story, samples, answer, kind, committed):
    graph.fail = {"/media_publish": [answer]}
    job = story(samples / "tall.jpg")
    with pytest.raises(kind) as caught:
        await publish(job)
    assert isinstance(caught.value, Rejected) == bool(committed) and job.state["committed"] == committed  # Rejected is safe after commit() too


async def test_an_address_that_cannot_be_asked_for(graph, story, samples):
    graph.fail = {f"/{STORY}": [refusal(100)]}
    assert (await publish(story(samples / "tall.jpg"))).url == "https://www.instagram.com/stories/castwerk/"


async def test_the_token(graph):
    assert await DRIVER.check_key({"token": TOKEN}, {}) == "@castwerk" and await DRIVER.renew({"token": TOKEN}) == "IGAA-next"
    graph.fail = {"/refresh_access_token": [refusal(190, 0, 400), httpx.Response(200, json={})]}
    with pytest.raises(Rejected, match="not valid any more"):
        await DRIVER.renew({"token": TOKEN})
    with pytest.raises(DriverError, match="does not understand"):
        await DRIVER.renew({"token": TOKEN})


def test_the_editor_wants_a_token_first():
    assert "needs an access token" in check("instagram", "story", media=[1])["errors"][0]
    assert check("instagram", "post", media=[1])["errors"] == []  # everything else does without
    assert DRIVER.verify is None  # or a token would say whether the browser is signed in


def test_nothing_pretends_to_be_a_phone():
    """Meta locked real accounts because of that library. It must not come back, not even as a part of something else."""
    from pathlib import Path

    for name in ("pyproject.toml", "requirements.txt"):
        assert "instagrapi" not in (Path(instagram.__file__).parents[2] / name).read_text()

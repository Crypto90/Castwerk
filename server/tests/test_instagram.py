import json
from pathlib import Path
from urllib.parse import parse_qs

import pytest
from meta_site import Library, Site, check

from castwerk.platforms import _business, _meta, instagram
from castwerk.platforms.base import DriverError, File, NeedsHuman, NeedsLogin, NeedsOtherLogin, PageChanged, Rejected, StopBeforeSending
from castwerk.platforms.instagram import publish

CREATE = "/api/v1/media/configure"
COMMENT = "/api/v1/web/comments/"
ONLINE = (200, {"status": "ok", "media": {"pk": "31", "id": "31_7", "code": "ABC"}})


def site(*replies, scene="", comment=(200, {"status": "ok"})):
    return Site({"https://www.instagram.com/": "instagram.html"}, {CREATE: replies or (ONLINE,), COMMENT: [comment]}, scene, ".instagram.com", [("csrftoken", "tok")])


async def test_photo_with_everything(make_job, samples):
    browsers = site(scene="popups")
    job = make_job(
        "instagram", "post", "Heute live! 🎮\n\n#gaming\nZeile @freund", [File(samples / "square.png", "image", "Ein Testbild")],
        browsers=browsers, options={"comment": "#erster & mehr"},
    )
    result = await publish(job)
    assert result.url == "https://www.instagram.com/p/ABC/" and not result.warnings
    assert job.state["committed"] == 1
    (sent,) = browsers.sent(CREATE)
    assert sent["files"] == ["square.png"] and sent["crop"] == "Original"
    assert [line.strip() for line in sent["caption"].splitlines() if line.strip()] == ["Heute live! 🎮", "#gaming", "Zeile @freund"]
    assert sent["alts"] == ["Ein Testbild"] and sent["location"] == ""
    assert not sent["threads"] and not sent["facebook"] and not sent["ai"]
    path, data = next(entry for entry in browsers.posted if entry[0].startswith(COMMENT))
    assert path == f"{COMMENT}31/add/" and parse_qs(data) == {"comment_text": ["#erster & mehr"]}


async def test_carousel_keeps_the_order(make_job, samples):
    browsers = site(scene="no-menu")
    files = [File(samples / "wide.jpg", "image", "eins"), File(samples / "wide.mp4", "video"), File(samples / "square.png", "image")]
    result = await publish(make_job("instagram", "carousel", "Drei", files, browsers=browsers, options={"threads": True, "facebook": True, "ai_label": True}))
    (sent,) = browsers.sent(CREATE)
    assert sent["files"] == ["wide.jpg", "wide.mp4", "square.png"] and sent["alts"] == ["eins", ""]
    assert sent["threads"] and sent["facebook"] and sent["ai"]
    assert result.url.endswith("/p/ABC/") and not result.warnings


async def test_sidebar_of_a_professional_account(make_job, samples):
    """It has “Post” instead of “New post”, and a second click would open a second editor on top of the first."""
    browsers = site(scene="professional")
    result = await publish(make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], browsers=browsers))
    (sent,) = browsers.sent(CREATE)
    assert sent["opened"] == 1 and sent["files"] == ["wide.jpg"]
    assert result.url.endswith("/p/ABC/") and not result.warnings


@pytest.mark.parametrize("scene", ["popups", "only-portrait"])
async def test_reel_waits_until_it_is_processed(make_job, samples, scene):
    busy = (200, 'for (;;);{"payload": {"statusCode": 202}}')
    done = (200, 'for (;;);{"payload": {"media": {"id": "31_7", "code": "REEL"}}}')
    browsers = site(busy, busy, done, scene=scene)
    job = make_job("instagram", "reel", "", [samples / "tall.mp4"], browsers=browsers)
    result = await publish(job)
    assert result.url == "https://www.instagram.com/reel/REEL/"
    assert job.state["committed"] == 1
    assert {(sent["crop"], sent["clicks"]) for sent in browsers.sent(CREATE)} == {("9:16" if scene == "only-portrait" else "Original", 1)}


async def test_never_posts_a_square_by_accident(make_job, samples):
    browsers = site(scene="only-portrait")
    with pytest.raises(PageChanged, match="square"):
        await publish(make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], browsers=browsers))
    assert not browsers.sent(CREATE)


async def test_extras_do_not_fail_the_post(make_job, samples):
    browsers = site(comment=(400, {"status": "fail"}))
    files = [File(samples / "wide.jpg", "image", "x" * 1001)]
    result = await publish(make_job("instagram", "post", "Hallo", files, browsers=browsers, options={"comment": "x"}, link="https://example.com"))
    assert result.url and len(browsers.sent(CREATE)[0]["alts"][0]) == 1000
    assert [word in warning for word, warning in zip(("description", "link", "comment"), result.warnings, strict=True)] == [True] * 3


@pytest.mark.parametrize("scene", ["", "sections"])
@pytest.mark.parametrize("options", [{"ai_label": True}, {"facebook": True}, {"threads": True}])
async def test_switches(make_job, samples, scene, options):
    """They may hide in closed sections of the form."""
    browsers = site(scene=scene)
    result = await publish(make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], browsers=browsers, options=options))
    (sent,) = browsers.sent(CREATE)
    assert (sent["ai"], sent["facebook"], sent["threads"]) == tuple(key in options for key in ("ai_label", "facebook", "threads")) and not result.warnings


@pytest.mark.parametrize("shared", [(), ("Facebook",), ("Threads", "Facebook")])
async def test_an_account_that_shares_everything_elsewhere(make_job, samples, shared):
    """The answer is only about this post. The setting of the account stays as it is."""
    browsers = site(scene="asks")
    job = make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], browsers=browsers, options={name.lower(): True for name in shared})
    result = await publish(job)
    (sent,) = browsers.sent(CREATE)
    assert sent.get("answers", {}) == {name: "Don't share this post" for name in ("Threads", "Facebook") if name not in shared} and not result.warnings
    assert (sent["threads"], sent["facebook"]) == ("Threads" in shared, "Facebook" in shared)


@pytest.mark.parametrize(
    ("scene", "options", "text"),
    [
        ("no-ai", {"ai_label": True}, "AI label"), ("stuck-threads", {}, "off Threads"), ("odd-threads", {}, "off Threads"),
        ("stuck-facebook", {}, "off Facebook"), ("odd-facebook", {}, "off Facebook"),
    ],
)
async def test_a_promise_that_cannot_be_kept_stops_the_post(make_job, samples, scene, options, text):
    browsers = site(scene=scene)
    job = make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], browsers=browsers, options=options)
    with pytest.raises(PageChanged, match=text):
        await publish(job)
    assert not browsers.sent(CREATE) and job.state["committed"] == 0


@pytest.mark.parametrize("share", [False, True])
async def test_an_account_without_facebook(make_job, samples, share):
    """The name in the caption is not a sign that the form could share the post."""
    browsers = site(scene="only-threads")
    job = make_job("instagram", "post", "Mehr auf Facebook · heute", [samples / "wide.jpg"], browsers=browsers, options={"facebook": share})
    result = await publish(job)
    assert not browsers.sent(CREATE)[0]["threads"]
    assert ["Facebook" in warning for warning in result.warnings] == [True] * share and any("no switch for Facebook" in line for line in job.lines) != share


@pytest.mark.parametrize("share", [False, True])
async def test_no_switch_for_threads(make_job, samples, share):
    """Nothing can share the post then. The words of the caption must not turn another switch into this one."""
    browsers = site(scene="no-threads")
    job = make_job("instagram", "post", "Mehr auf Threads", [samples / "wide.jpg"], browsers=browsers, options={"threads": share, "ai_label": False})
    result = await publish(job)
    assert not browsers.sent(CREATE)[0]["ai"]
    assert bool(result.warnings) == share and any("no switch for Threads" in line for line in job.lines) != share


async def test_confirmation_only_on_the_page(make_job, samples, monkeypatch):
    monkeypatch.setattr(_meta, "GRACE", 1)
    result = await publish(make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], browsers=site((200, {}))))
    assert result.url == "" and not result.warnings


async def test_no_confirmation_stays_uncertain(make_job, samples, monkeypatch):
    monkeypatch.setattr(_meta, "QUIET", 1)
    job = make_job("instagram", "post", "Your post has been shared", [samples / "wide.jpg"], browsers=site((200, {}), scene="vanish"))
    with pytest.raises(RuntimeError, match="Instagram"):
        await publish(job)
    assert job.state["committed"] == 1


async def test_the_page_asks_again_after_an_error(make_job, samples, monkeypatch):
    """The first request may have arrived all the same, so a refusal of the second one proves nothing."""
    monkeypatch.setattr(_meta, "QUIET", 8)
    files = [samples / "wide.jpg"]
    assert (await publish(make_job("instagram", "post", "Hallo", files, browsers=site((500, {}), (*ONLINE, 3), scene="again")))).url
    job = make_job("instagram", "post", "Hallo", files, browsers=site((500, {}), (400, {"message": "This is a duplicate"}), scene="again"))
    with pytest.raises(RuntimeError, match="duplicate"):
        await publish(job)
    assert job.state["committed"] == 1


def test_check_in_the_editor():
    def errors(**post):
        return check("instagram", "post", media=[1], **post)["errors"]

    assert errors(text="x" * 2200) == [] and errors(text="🎮" * 1100) == []
    assert "too long" in errors(text="🎮" * 1101)[0]
    assert "too long" in errors(options={"comment": "🎮" * 1101})[0]
    assert errors(text="#a " * 5) == []
    assert "5 hashtags" in errors(text="#a " * 6)[0]
    assert "first comment" in errors(options={"comment": "#a " * 31})[0]
    for kind, noted in (("post", False), ("reel", True)):
        notes = check("instagram", kind, {"alt": {"1": "Ein Bild"}}, media=[1])["notes"]
        assert any("descriptions" in note for note in notes) == noted


@pytest.mark.parametrize(
    ("reply", "error", "text"),
    [
        ((400, {"message": "feedback_required", "feedback_message": "We limit how often you can post", "status": "fail"}), Rejected, "We limit"),
        ((400, {"message": "checkpoint_required", "status": "fail"}), NeedsHuman, "check"),
        ((403, {"message": "login_required", "status": "fail"}), NeedsLogin, "signed out"),
        ((200, 'for (;;);{"error": 1, "errorSummary": "You are temporarily blocked"}'), Rejected, "temporarily blocked"),
        ((500, {}), RuntimeError, "500"),
        ((400, {"message": "Sorry, something went wrong", "status": "fail"}), RuntimeError, "went wrong"),
    ],
)
async def test_refused(make_job, samples, monkeypatch, reply, error, text):
    monkeypatch.setattr(_meta, "QUIET", 1)
    job = make_job("instagram", "post", "Your post could not be shared", [samples / "wide.jpg"], browsers=site(reply))
    with pytest.raises(error, match=text):
        await publish(job)
    assert job.state["committed"] == (error in (Rejected, RuntimeError))


async def test_file_refused_before_sending(make_job, samples):
    job = make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], browsers=site(scene="bad-file"))
    with pytest.raises(Rejected, match="could not be uploaded"):
        await publish(job)
    assert job.state["committed"] == 0
    with pytest.raises(Rejected, match="5 hashtags"):
        await publish(make_job("instagram", "post", "#a " * 31, [samples / "wide.jpg"], browsers=site()))


@pytest.mark.parametrize("mode", ["assist", "rehearse"])
async def test_never_sends_by_itself(make_job, samples, mode):
    browsers = site()
    job = make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], mode=mode, browsers=browsers, options={"comment": "x"})
    with pytest.raises(StopBeforeSending) as stop:
        await publish(job)
    assert stop.value.shot and not browsers.posted and job.state["committed"] == 0
    assert bool(browsers.left_open) == (mode == "assist")


async def test_signed_out_and_challenge(make_job, samples):
    files = [samples / "wide.jpg"]
    with pytest.raises(NeedsLogin):  # the login form appears under the normal address
        await publish(make_job("instagram", "post", "Hallo", files, browsers=site(scene="signed-out")))
    for address, error in (("accounts/login/", NeedsLogin), ("challenge/", NeedsHuman)):
        pages = {"https://www.instagram.com/?hl=en": f"302:https://www.instagram.com/{address}", f"https://www.instagram.com/{address}": "instagram.html"}
        with pytest.raises(error):
            await publish(make_job("instagram", "post", "Hallo", files, browsers=Site(pages)))


BUSY = (202, {"status": "fail", "message": "Transcode not finished yet."})


async def test_a_late_answer_to_the_second_request_counts(make_job, samples, monkeypatch):
    monkeypatch.setattr(_meta, "QUIET", 1.5)
    browsers = site((500, {}), (*ONLINE, 3), scene="again")
    assert (await publish(make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], browsers=browsers))).url.endswith("/p/ABC/")


async def test_a_hiccup_does_not_end_the_processing_of_a_video(make_job, samples, monkeypatch):
    monkeypatch.setattr(_meta, "QUIET", 1.5)
    browsers = site((500, {}), BUSY, BUSY, BUSY, ONLINE, scene="polls")
    assert (await publish(make_job("instagram", "reel", "Hallo", [samples / "tall.mp4"], browsers=browsers))).url and len(browsers.sent(CREATE)) == 5


async def test_never_goes_out_without_one_of_the_files(make_job, samples):
    browsers = site(scene="loses-one")
    files = [samples / name for name in ("wide.jpg", "tall.jpg", "square.png")]
    with pytest.raises(DriverError, match="tall.jpg could not be uploaded"):
        await publish(make_job("instagram", "carousel", "Hallo", files, browsers=browsers))
    assert not browsers.sent(CREATE)


async def test_the_ai_label_is_not_mixed_up_with_other_switches(make_job, samples):
    browsers = site(scene="two-ai")
    await publish(make_job("instagram", "reel", "Hallo", [samples / "tall.mp4"], browsers=browsers, options={"ai_label": True}))
    assert (browsers.sent(CREATE)[0]["ai"], browsers.sent(CREATE)[0]["voice"]) == (True, "false")
    browsers = site(scene="two-ai-labels")
    with pytest.raises(PageChanged, match="AI label"):
        await publish(make_job("instagram", "reel", "Hallo", [samples / "tall.mp4"], browsers=browsers, options={"ai_label": True}))
    assert not browsers.sent(CREATE)


async def test_a_description_with_several_lines(make_job, samples):
    browsers = site()
    result = await publish(make_job("instagram", "post", "Hallo", [File(samples / "wide.jpg", "image", "Zeile eins\nZeile zwei")], browsers=browsers))
    assert not result.warnings and browsers.sent(CREATE)[0]["alts"] == ["Zeile eins Zeile zwei"]


async def test_a_comment_that_hangs_does_not_hide_the_post(make_job, samples):
    browsers = site(comment=(200, {"status": "ok"}, 60))
    result = await publish(make_job("instagram", "post", "Hallo", [samples / "wide.jpg"], browsers=browsers, options={"comment": "x"}))
    assert result.url and "comment" in result.warnings[0]


async def test_a_reel_with_a_cover(make_job, samples):
    browsers = site()
    result = await publish(make_job("instagram", "reel", "Hallo", [samples / "tall.mp4"], cover=samples / "tall.jpg", browsers=browsers))
    (sent,) = browsers.sent(CREATE)
    assert sent["cover"] == "tall.jpg" and sent["files"] == ["tall.mp4"] and not result.warnings


@pytest.mark.parametrize("scene", ["", "no-cover"])
async def test_a_cover_that_is_not_taken_does_not_stop_the_reel(make_job, samples, tmp_path, monkeypatch, scene):
    """The page says nothing about a picture it cannot use."""
    monkeypatch.setattr(instagram, "COVER_SECONDS", 1)
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"no picture")
    browsers = site(scene=scene)
    result = await publish(make_job("instagram", "reel", "Hallo", [samples / "tall.mp4"], cover=broken, browsers=browsers))
    (sent,) = browsers.sent(CREATE)
    assert "cover" not in sent and [warning.startswith("The cover") for warning in result.warnings] == [True]


# ---------------------------------------------------------------- stories

GRAPHQL = "/api/graphql"
COMPOSER = "https://business.facebook.com/latest/story_composer/"
SHARED = (200, {"data": {"xfamily_content_create": {"items": [{"media_creation_time": 1, "media_id": "9", "media_fbid": "8"}], "errors": None}}})


def suite(*replies, scene="", page="business_story.html", front=""):
    """instagram.com and the Business Suite. ``front`` is the scene of the first one."""
    browsers = Site({"https://www.instagram.com/": "instagram.html", COMPOSER: page}, {GRAPHQL: replies or (SHARED,)}, front, ".instagram.com")
    browsers.cookies += [{"name": "scene", "value": scene, "domain": ".facebook.com", "path": "/"}] if scene else []
    return browsers


def refused(items=(), **error):
    return 200, {"data": {"xfamily_content_create": {"items": list(items), "errors": {"instagram_post": None, "instagram_story": error}}}}


def story_of(browsers) -> dict:
    (path, data), = [entry for entry in browsers.posted if entry[0].startswith(GRAPHQL)]
    return json.loads(parse_qs(data)["variables"][0])


@pytest.mark.parametrize("scene", ["", "german", "notice", "slow"])
@pytest.mark.parametrize("name", ["tall.jpg", "tall.mp4"])
async def test_story(make_job, samples, scene, name):
    browsers = suite(scene=scene)
    job = make_job("instagram", "story", "only for the other accounts", [samples / name], browsers=browsers)
    result = await publish(job)
    sent = story_of(browsers)
    assert (sent["name"], sent["clicks"], sent["link"], sent["edited"]) == (name, 1, "", False)
    assert result.url == "https://www.instagram.com/stories/castwerk/" and not result.warnings
    assert job.state["committed"] == 1


@pytest.mark.parametrize("scene", ["", "german"])
@pytest.mark.parametrize(("options", "link", "wanted"), [
    ({"link": "https://example.com/a?b=c", "link_text": "To the shop"}, "https://example.com/other", ("https://example.com/a?b=c", "To the shop")),
    ({}, "https://example.com/post", ("https://example.com/post", "")),
])
async def test_link_sticker(make_job, samples, scene, options, link, wanted):
    browsers = suite(scene=scene)
    result = await publish(make_job("instagram", "story", "", [samples / "tall.jpg"], browsers=browsers, options=options, link=link))
    sent = story_of(browsers)
    assert (sent["link"], sent["text"]) == wanted and sent["edited"] and sent["at"] == pytest.approx([50, 74], abs=1.5)  # below the middle
    assert not result.warnings


@pytest.mark.parametrize(("wanted", "got"), [
    ("25,30", (25, 30)), ("70.5, 60", (70.5, 60)),
    ("0,0", (18.7, 13)), ("100,100", (81.3, 87)),  # never over the edge, nor where Instagram shows its own things
])
async def test_the_place_of_the_sticker(make_job, samples, wanted, got):
    browsers = suite()
    result = await publish(make_job("instagram", "story", "", [samples / "tall.jpg"], browsers=browsers, options={"link_at": wanted}, link="https://example.com"))
    assert story_of(browsers)["at"] == pytest.approx(got, abs=1.5) and not result.warnings


async def test_a_sticker_that_cannot_be_moved_stays_in_the_middle(make_job, samples):
    browsers = suite(scene="fixed-sticker")
    result = await publish(make_job("instagram", "story", "", [samples / "tall.jpg"], browsers=browsers, link="https://example.com"))
    assert story_of(browsers)["link"] == "https://example.com" and story_of(browsers)["at"] is None
    assert ["could not be moved" in warning for warning in result.warnings] == [True]


async def test_what_a_video_cannot_have(make_job, samples):
    """Meta has no stickers for videos. Only who has asked for one at this account is told about it."""
    browsers = suite()
    result = await publish(make_job("instagram", "story", "", [samples / "tall.mp4"], browsers=browsers, options={"link": "https://example.com", "ai_label": True}))
    assert [word in warning for word, warning in zip(("link", "AI label"), result.warnings, strict=True)] == [True, True]
    job = make_job("instagram", "story", "", [samples / "tall.mp4"], browsers=suite(), link="https://example.com")
    assert not (await publish(job)).warnings and any("left out" in line for line in job.lines)


@pytest.mark.parametrize(("scene", "error", "says"), [
    ("other-account", NeedsOtherLogin, "as “somebody.else” and not as “castwerk”"),
    ("with-page", NeedsOtherLogin, "as “castwerk”"),
    ("nobody", NeedsOtherLogin, "which Instagram account"),
    ("login-here", NeedsOtherLogin, "sign-in of their own"),
    ("wrong-file", Rejected, "Incorrect file format"),
    ("breaks", DriverError, "could not be processed"),
    ("refuses-link", PageChanged, "stayed disabled"),
    ("editor-stays", PageChanged, "link sticker"),
    ("sticker-lost", PageChanged, "link sticker"),
])
async def test_a_story_that_stays_here(make_job, samples, monkeypatch, scene, error, says):
    monkeypatch.setattr(_business, "GONE", 3)
    browsers = suite(scene=scene)
    job = make_job("instagram", "story", "", [samples / "tall.jpg"], browsers=browsers, link="https://example.com")
    with pytest.raises(error, match=says):
        await publish(job)
    assert not browsers.posted and not job.state["committed"]


async def test_the_second_sign_in_is_missing(make_job, samples):
    """It belongs to stories alone. The account itself still works, so this is no NeedsLogin."""
    browsers = suite(page="302:https://business.facebook.com/business/loginpage/?next=x")
    browsers.pages["https://business.facebook.com/business/"] = "kofi.html"
    with pytest.raises(NeedsOtherLogin, match="sign-in of their own") as failed:
        await publish(make_job("instagram", "story", "", [samples / "tall.jpg"], browsers=browsers))
    assert not isinstance(failed.value, NeedsLogin) and not failed.value.retry and "Sign in for stories" in failed.value.hint


async def test_no_story_without_knowing_the_account(make_job, samples):
    browsers = suite(front="no-profile")
    with pytest.raises(PageChanged, match="which Instagram account"):
        await publish(make_job("instagram", "story", "", [samples / "tall.jpg"], browsers=browsers))
    browsers = suite(front="signed-out")
    with pytest.raises(NeedsLogin):
        await publish(make_job("instagram", "story", "", [samples / "tall.jpg"], browsers=browsers))


@pytest.mark.parametrize(("reply", "error", "says"), [
    (refused(summary="You can't post right now", description="You are temporarily blocked"), Rejected, "temporarily blocked"),
    (refused(summary="Something went wrong", description=None), RuntimeError, "went wrong"),
    ((200, {"errors": [{"message": "A server error occured"}], "data": {"xfamily_content_create": None}}), RuntimeError, "server error"),
    (refused([{"media_id": "9"}], summary="Late"), RuntimeError, "a new story and an error: Late"),
    ((200, {"error": 1357001}), Rejected, "sign-in of their own"),
    ((500, "oops"), RuntimeError, "error 500"),
    ((0, ""), RuntimeError, "broke off"),
])
async def test_answers_to_a_story(make_job, samples, monkeypatch, reply, error, says):
    monkeypatch.setattr(_meta, "QUIET", 1)
    browsers = suite(reply)
    job = make_job("instagram", "story", "", [samples / "tall.jpg"], browsers=browsers)
    with pytest.raises(error, match=says):
        await publish(job)
    assert len(browsers.posted) == 1 and job.state["committed"]


async def test_the_message_of_the_page_proves_no_story(make_job, samples, monkeypatch):
    """“Your story is being shared” stands there before anything was sent."""
    monkeypatch.setattr(_business, "WAIT", 2)
    monkeypatch.setattr(_meta, "GRACE", 0.5)
    with pytest.raises(RuntimeError, match="did not confirm"):
        await publish(make_job("instagram", "story", "", [samples / "tall.jpg"], browsers=suite(scene="silent")))


@pytest.mark.parametrize("mode", ["rehearse", "assist"])
async def test_a_rehearsed_story_stops_before_the_button(make_job, samples, mode):
    browsers = suite()
    with pytest.raises(StopBeforeSending):
        await publish(make_job("instagram", "story", "", [samples / "tall.jpg"], mode=mode, browsers=browsers, link="https://example.com"))
    assert not browsers.posted and [url.startswith(COMPOSER) for url in browsers.left_open] == ([True] if mode == "assist" else [])


def test_what_the_editor_says_about_a_story():
    assert check("instagram", "story", media=[1])["errors"] == []
    assert check("instagram", "story", {"link": "example.com"}, media=[1])["errors"] == ["the link has to start with https://"]
    assert check("instagram", "story", {"link_text": "x" * 26}, media=[1])["errors"] == ["Text on the link sticker is too long (limit 25)"]
    for fine in ("50,74", " 0 , 100 ", "12.5,80", "", None):
        assert check("instagram", "story", {"link_at": fine}, media=[1])["errors"] == []
    for wrong in ("50", "50,101", "-5,50", "50;74", "50,74,3", "middle", "٥٠,٧٤", 50):
        (error,) = check("instagram", "story", {"link_at": wrong}, media=[1])["errors"]
        assert error.startswith("Place of the link sticker has to be two numbers")
    assert check("instagram", "reel", {"story": True}, media=[2])["errors"] == []
    assert check("instagram", "post", {"story": "yes"}, media=[1])["errors"] == ["Also as a story has to be true or false"]


def test_a_reel_that_is_too_long_for_a_story(monkeypatch):
    clip = {**Library.one("", 2), "duration": 90}
    monkeypatch.setattr(Library, "one", staticmethod(lambda _query, _number: clip))
    assert check("instagram", "reel", media=[2])["errors"] == []
    assert check("instagram", "reel", {"story": True}, media=[2])["errors"] == ["as a story: a: longer than 60 seconds"]


def test_nothing_pretends_to_be_a_phone():
    """Meta locked real accounts because of that library. It must not come back, not even as a part of something else."""
    for name in ("pyproject.toml", "requirements.txt"):
        assert "instagrapi" not in (Path(instagram.__file__).parents[2] / name).read_text()

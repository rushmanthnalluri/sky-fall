"""Offline checks for the Windows music path. No browser or network required."""

import asyncio
import json

import pytest
from brain_host import as_brain_host

from skyfall import instant, youtube
from skyfall.act import backend
from skyfall.act.quartz import DryRunBackend
from skyfall.desktop import wire
from skyfall.desktop import playback
from test_handsfree import Monitor, approved
from test_voice_local import _fake_capture


@pytest.mark.parametrize("changed", [True, False])
def test_play_rechecks_the_watch_url_immediately_before_invoking(changed):
    from types import SimpleNamespace

    player = playback.Player.__new__(playback.Player)
    player.url = "https://www.youtube.com/watch?v=abcdefghijk"
    urls = iter([player.url, "https://example.org" if changed else player.url])
    calls = []
    player.api = SimpleNamespace(
        UIA_DocumentControlTypeId=1,
        UIA_SliderControlTypeId=2,
        UIA_ButtonControlTypeId=3,
        UIA_ValueValuePropertyId=4,
        UIA_RangeValueValuePropertyId=5,
        UIA_InvokePatternId=6,
        IUIAutomationInvokePattern=7,
    )
    player.root = object()
    doc = SimpleNamespace(CurrentIsOffscreen=False, GetCurrentPropertyValue=lambda _: next(urls))
    seek = SimpleNamespace(GetCurrentPropertyValue=lambda _: 0.0)
    pattern = SimpleNamespace(Invoke=lambda: calls.append("play"))
    button = SimpleNamespace(
        CurrentIsEnabled=True,
        CurrentIsOffscreen=False,
        CurrentName="Play (k)",
        GetCurrentPattern=lambda _: SimpleNamespace(QueryInterface=lambda _: pattern),
    )
    player.find = lambda parent, kind, name=None: {None: doc, "Seek slider": seek, "Play (k)": button}.get(name)
    player.sample(lambda: True)
    assert calls == ([] if changed else ["play"])


@pytest.mark.parametrize(
    "samples,expected,allowed",
    [
        (["started", None, 0, 1], True, [True, False, False, False]),
        ([0, 0, 0], False, [True, False, False]),
        ([1, 2], True, [True, False]),
    ],
)
def test_playback_requires_progress_and_never_retries(monkeypatch, samples, expected, allowed):
    import threading
    import time

    stop = approved().stop
    observed = []
    cancel = threading.Event()
    monkeypatch.setattr(cancel, "wait", lambda delay: None)
    monkeypatch.setattr(wire.native, "foreground", lambda: (101, None))

    class Player:
        def sample(self, can_play):
            if not samples:
                cancel.set()
                return None
            observed.append(can_play())
            return samples.pop(0)

    assert playback._poll(Player(), 101, stop, cancel, time.monotonic() + 2) is expected
    assert observed == allowed


def test_focus_change_stops_playback_before_invocation(monkeypatch):
    import threading
    import time

    windows = iter([101, 102, 102])
    monkeypatch.setattr(wire.native, "foreground", lambda: (next(windows), None))

    class Player:
        def sample(self, can_play):
            assert not can_play()

    assert not playback._poll(Player(), 101, approved().stop, threading.Event(), time.monotonic() + 2)


def page(video_id="abcdefghijk", artist=True):
    video = {
        "videoId": video_id,
        "title": {"runs": [{"text": "Here Comes the Sun (Remastered)"}]},
        "ownerText": {"runs": [{"text": "The Beatles"}]},
        "lengthText": {"simpleText": "3:05"},
        "ownerBadges": [{"metadataBadgeRenderer": {"style": "BADGE_STYLE_TYPE_VERIFIED_ARTIST"}}] if artist else [],
    }
    section = {"itemSectionRenderer": {"contents": [{"adSlotRenderer": {}}, {"videoRenderer": video}]}}
    primary = {"sectionListRenderer": {"contents": [section]}}
    data = {"contents": {"twoColumnSearchResultsRenderer": {"primaryContents": primary}}}
    return "var ytInitialData = " + json.dumps(data) + ";"


def test_official_results_only():
    query = "Here Comes the Sun"
    assert youtube.select_video(page(), query) == "https://www.youtube.com/watch?v=abcdefghijk"
    assert youtube.select_video(page(artist=False), query) is None
    assert youtube.select_video(page("x&list=test"), query) is None
    assert youtube.select_video(page(), "Another song") is None
    assert youtube.select_video("consent page", query) is None


def test_live_request_requires_a_verified_music_stream():
    data = json.loads(page().split(" = ")[1][:-1])
    primary = data["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]
    video = primary["sectionListRenderer"]["contents"][0]["itemSectionRenderer"]["contents"][1]["videoRenderer"]
    video["title"]["runs"][0]["text"] = "Live Music Radio"
    video.pop("lengthText")

    def select(query="live music"):
        return youtube.select_video("var ytInitialData = " + json.dumps(data), query)

    assert select() is None
    video["badges"] = [{"metadataBadgeRenderer": {"style": "BADGE_STYLE_TYPE_LIVE_NOW"}}]
    assert select() == "https://www.youtube.com/watch?v=abcdefghijk"
    assert select("Here Comes the Sun") is None
    video["ownerBadges"] = []
    assert select() is None


def test_requested_layout_only():
    assert (
        instant.live_music_layout("Play live music on YouTube on the right and open Antigravity on the left") == "right"
    )
    for suffix in [" and send mail", ", never mind", " and delete it"]:
        assert instant.live_music_layout("play live music on left and open antigravity on right" + suffix) is None
    assert instant.live_music_layout("play live music on left and open antigravity on left") is None
    assert wire.native.half_rect((-1601, 0, 0, 852), "left") == (-1601, 0, -801, 852)
    assert wire.native.half_rect((-1601, 0, 0, 852), "right") == (-801, 0, 0, 852)


@pytest.mark.parametrize("playing", [True, False, None])
def test_split_request_uses_two_gated_launches(monkeypatch, playing):
    from types import SimpleNamespace

    as_brain_host(monkeypatch, "windows")
    _fake_capture(monkeypatch)
    monkeypatch.setattr("skyfall.capture.backends.make_backend", lambda *_: SimpleNamespace(name="mss"))
    recorder = DryRunBackend()
    monkeypatch.setattr(backend, "live_backend", lambda: recorder)
    calls = []
    placements = []
    watch = "https://www.youtube.com/watch?v=abcdefghijk"

    async def place(token, screen, side, stop):
        placements.append((token, side))

    async def verify(token, url, stop, seconds):
        assert url == watch and token == 1 and playing is not None
        return playing

    async def resolve(url):
        assert youtube.song_query(url) == "live music"
        return watch if playing is not None else None

    async def launch(target, stop):
        calls.append(target)
        return len(calls), "chrome" if target == watch else "Antigravity"

    monkeypatch.setattr(youtube, "resolve", resolve)
    monkeypatch.setattr(wire.native, "launch", launch)
    monkeypatch.setattr(wire.native, "place_window", place)
    monkeypatch.setattr(wire.native, "check_placement", lambda token, screen, side: placements.append((token, side)))
    monkeypatch.setattr(playback, "verify", verify)
    monkeypatch.setattr("skyfall.server.session.get_provider", lambda *_: pytest.fail("unexpected planner"))
    messages = []
    s = approved(messages.append)
    s.voice_monitor = Monitor(s.stop)
    s.task = "Open YouTube and play live music on left side of my screen and on right side open anti-gravity."
    assert asyncio.run(s.run()) == 0, messages
    first = watch if playing is not None else "https://www.youtube.com/results?search_query=live+music"
    assert calls == [first, "Antigravity"] and not recorder.posted
    assert placements == [(1, "left"), (2, "right"), (1, "left")]
    assert s.result.status == ("done" if playing else "issued")
    if playing is None:
        assert any("No verified music stream" in message for message in messages)


@pytest.mark.parametrize(
    "request_text",
    [
        "Hello, can you open YouTube and play the song, Here Comes the Sun?",
        "Play Here Comes the Sun on YouTube",
    ],
)
def test_voice_to_gated_watch_link(monkeypatch, request_text):
    as_brain_host(monkeypatch, "windows")
    _fake_capture(monkeypatch)
    monkeypatch.setattr("skyfall.desktop.session.SelectedScreen.grab", lambda *a: pytest.fail("unexpected screenshot"))
    recorder = DryRunBackend()
    monkeypatch.setattr(backend, "live_backend", lambda: recorder)
    calls = []

    async def resolve(url):
        query = youtube.song_query(url)
        assert query == "Here Comes the Sun"
        return youtube.select_video(page(), query)

    async def launch(url, stop):
        calls.append(url)
        return 101, "chrome"

    monkeypatch.setattr(youtube, "resolve", resolve)
    monkeypatch.setattr(wire.native, "launch", launch)
    monkeypatch.setattr("skyfall.server.session.get_provider", lambda *_: pytest.fail("unexpected planner"))
    s = approved()
    s.voice_monitor = Monitor(s.stop)
    s.task = request_text
    assert asyncio.run(s.run()) == 0
    assert calls == ["https://www.youtube.com/watch?v=abcdefghijk"]
    assert not recorder.posted


def test_do_not_convert_cancelled_or_sensitive_commands_into_queries():
    for phrase in [
        "open YouTube and play it, never mind",
        "Play password on YouTube",
        "Play music and send mail on YouTube",
    ]:
        assert instant.youtube_request(phrase) is None


def test_match_exact_song_and_artist_despite_malformed_or_ambiguous_results():
    data = json.loads(page().split(" = ")[1][:-1])
    items = data["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]["sectionListRenderer"]["contents"][0][
        "itemSectionRenderer"
    ]["contents"]
    base = items.pop()["videoRenderer"]
    items.extend([None, {"videoRenderer": {"videoId": "aaaaaaaaaaa"}}])
    for title, artist, code in [
        ("Hello Again", "Adele", "a"),
        ("Hello (Live)", "Adele", "b"),
        ("Hello", "Lionel Richie", "c"),
        ("Adele - Hello (Official Music Video)", "Adele", "d"),
        ("Beyoncé - Halo", "Beyoncé", "e"),
    ]:
        items.append(
            {
                "videoRenderer": dict(
                    base, videoId=code * 11, title={"runs": [{"text": title}]}, ownerText={"runs": [{"text": artist}]}
                )
            }
        )
    results = "var ytInitialData=" + json.dumps(data)
    assert youtube.select_video(results, "Hello") is None
    assert youtube.select_video(results, "Hello by Adele").endswith("d" * 11)
    assert youtube.select_video(results, "Halo by Beyonce").endswith("e" * 11)
    assert youtube.select_video(results, "Hello by Someone") is None
    assert youtube.select_video("var ytInitialData = {", "Hello") is None
    items.insert(
        0,
        {
            "videoRenderer": dict(
                base,
                videoId="fffffffffff",
                title={"runs": [{"text": "Hello"}]},
                ownerText={"runs": [{"text": "Lionel Richie"}]},
            )
        },
    )
    assert youtube.select_video("var ytInitialData=" + json.dumps(data), "Hello").endswith("f" * 11)


@pytest.mark.parametrize(
    "line",
    [
        'open "https://www.youtube.com/watch?v=abcdefghijk&list=bad"',
        'open "https://www.youtube.com/results?search_query=wrong"',
        'open "https://www.youtube.com/account"',
        "press win",
    ],
)
def test_launch_only_rejects_unrelated_input(line):
    client = wire.DesktopClient(approved(), None)
    client.launch_target = "https://www.youtube.com/results?search_query=music"
    client.playback = True
    with pytest.raises(RuntimeError, match="requested launch"):
        asyncio.run(client.apply({"line": line}))


def test_live_music_accepts_verified_channel_and_natural_phrasings():
    data = json.loads(page().split(" = ")[1][:-1])
    primary = data["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]
    video = primary["sectionListRenderer"]["contents"][0]["itemSectionRenderer"]["contents"][1]["videoRenderer"]
    video["title"]["runs"][0]["text"] = "Lofi Chill Beats Radio"
    video.pop("lengthText")
    video["badges"] = [{"metadataBadgeRenderer": {"style": "BADGE_STYLE_TYPE_LIVE_NOW"}}]
    video["ownerBadges"] = [{"metadataBadgeRenderer": {"style": "BADGE_STYLE_TYPE_VERIFIED"}}]
    html = "var ytInitialData = " + json.dumps(data)
    assert youtube.select_video(html, "live music") == "https://www.youtube.com/watch?v=abcdefghijk"
    assert youtube.select_video(html, "a live music stream") == "https://www.youtube.com/watch?v=abcdefghijk"
    assert youtube.select_video(html, "Here Comes the Sun") is None

    assert (
        instant.live_music_layout("Open Antigravity on the right and play live music on YouTube on the left") == "left"
    )
    assert (
        instant.live_music_layout("Open YouTube on the left, play live music, open Antigravity on the right") == "left"
    )
    assert instant.youtube_request("Open YouTube and search for live music and play it") == (
        "https://www.youtube.com/results?search_query=live+music",
        True,
    )


def test_desktop_client_reports_post_time_before_verification_sample(monkeypatch):
    from io import BytesIO
    from types import SimpleNamespace
    from PIL import Image
    from skyfall.decide.fake import FakeDecider
    from skyfall.providers.fake import FakeProvider
    from skyfall.server.session import HEADER
    from skyfall.types import DisplayGeometry

    as_brain_host(monkeypatch, "windows")
    _fake_capture(monkeypatch)
    monkeypatch.setenv("SKYFALL_OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")

    screen = DisplayGeometry(1, 0, 0, 320, 200, 1)
    monkeypatch.setattr("skyfall.capture.displays.pick_display", lambda *a, **k: screen)
    monkeypatch.setattr("skyfall.capture.backends.make_backend", lambda *_: SimpleNamespace(name="mss"))

    clicks = []

    class FakeBackend:
        name = "sendinput"
        type_gap = 0.0
        type_limit = 1000
        max_type_chars = 1000

        def post(self, ev):
            if ev.kind == "mouse_down":
                clicks.append((ev.x, ev.y))

    monkeypatch.setattr(backend, "live_backend", lambda: FakeBackend())
    monkeypatch.setattr(wire.native, "foreground", lambda: (101, SimpleNamespace(stem="chrome")))
    monkeypatch.setattr(wire.native, "focused_control", lambda _: (101, (0, 0, 320, 200)))
    monkeypatch.setattr(wire.native, "surface_binary", lambda: "fake-surface")

    def jpeg_bytes(color):
        buf = BytesIO()
        Image.new("RGB", (320, 200), color).save(buf, "JPEG")
        return buf.getvalue()

    black_jpg = jpeg_bytes("black")
    white_jpg = jpeg_bytes("white")

    class FakeSurface:
        seq = 0

        @classmethod
        async def start(cls, *args, **kwargs):
            return cls()

        async def exchange(self, event=None):
            self.seq += 1
            # Screen starts black, flips to white ONLY right after the click, then stays white.
            payload = white_jpg if clicks else black_jpg
            meta = {"type": "media.frame.meta", "data": {"seq": self.seq, "windows": 1}}
            return [HEADER.pack(1, 0.0, self.seq) + payload, meta]

        async def close(self):
            return None

    monkeypatch.setattr(wire.native, "Surface", FakeSurface)
    planner = FakeProvider(script=['click 100 100 left\ndone "clicked"\n'])
    monkeypatch.setattr("skyfall.server.session.get_provider", lambda *_: planner)
    monkeypatch.setattr(
        "skyfall.server.session.get_decider",
        lambda *_: FakeDecider({"risk": 0, "step_done": 0.9, "needs_replan": 0.05}),
    )

    messages = []
    s = approved(messages.append)
    s.screen = screen
    s.voice_monitor = Monitor(s.stop)
    s.task = "Click the video"
    assert asyncio.run(s.run()) == 0, messages
    assert len(planner.calls) == 1
    assert s.result.status == "issued"


def test_desktop_client_computes_changed_rect_when_surface_omits_it(monkeypatch):
    from PIL import Image
    from skyfall.types import DisplayGeometry

    as_brain_host(monkeypatch, "windows")
    s = approved()
    s.screen = DisplayGeometry(1, 0, 0, 120, 80, 1)
    images = [Image.new("RGB", (120, 80), "black")]
    second = Image.new("RGB", (120, 80), "black")
    for x in range(10, 30):
        for y in range(20, 35):
            second.putpixel((x, y), (255, 255, 255))
    images.extend([images[0], second])
    it = iter(images)

    class FakeWS:
        def __init__(self):
            self.events = []

        async def send(self, payload):
            if isinstance(payload, str):
                self.events.append(json.loads(payload))

    ws = FakeWS()
    client = wire.DesktopClient(s, ws)
    client.real = False
    client.screen = s.screen
    client.source = type("Src", (), {"name": "test", "grab": lambda *a: next(it)})()
    client.executor = type("Ex", (), {"held": type("H", (), {"keys": []})()})()

    async def run():
        await client.capture()
        await client.capture()
        await client.capture()

    asyncio.run(run())
    metas = [e["data"] for e in ws.events if e["type"] == "media.frame.meta"]
    assert "changed_rect" not in metas[0]
    assert metas[1]["changed_rect"] == []
    rect = metas[2]["changed_rect"]
    assert rect and rect[0] <= 10 and rect[1] <= 20 and rect[0] + rect[2] >= 30 and rect[1] + rect[3] >= 35

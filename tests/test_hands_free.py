"""Hands-free voice workflow tests for zero-keyboard/mouse accessibility."""

import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from skyfall.audio import commands, control, local
from skyfall.desktop import catalog, window
from skyfall.runtime import engine, planner, policy


def _fake_speech(mode="wake"):
    speech = Mock(mode=mode, rate=2, last_spoken="")
    speech.ptt_active = threading.Event()
    speech.set_mode.side_effect = lambda m: setattr(speech, "mode", m)
    speech.set_rate.side_effect = lambda d: setattr(speech, "rate", max(-4, min(6, speech.rate + d))) or speech.rate
    speech.repeat.side_effect = lambda: bool(speech.last_spoken)
    return speech


def test_dictation_formatting_and_expanded_shortcuts():
    assert (
        commands.format_dictation("hello comma world period new line open paren test underscore one close paren colon ok")
        == "hello, world. (test_one): ok"
    )
    assert commands.format_dictation("how are you question mark great exclamation point") == "how are you? great!"
    assert commands.shortcut("code.exe", "copy") == "Ctrl+C"
    assert commands.shortcut("code.exe", "paste") == "Ctrl+V"
    assert commands.shortcut("code.exe", "select all") == "Ctrl+A"
    assert commands.shortcut("code.exe", "redo") == "Ctrl+Y"
    assert commands.shortcut("code.exe", "command palette") == "Ctrl+Shift+P"
    assert commands.shortcut("chrome.exe", "new tab") == "Ctrl+T"
    assert commands.shortcut("chrome.exe", "address bar") == "Ctrl+L"
    assert commands.shortcut("chrome.exe", "press control see") == "Ctrl+C"
    assert commands.shortcut("chrome.exe", "press control vee") == "Ctrl+V"
    assert commands.shortcut("chrome.exe", commands.command("skyfall press control us")) == "Ctrl+S"
    assert commands.open_target("vs code") == "visual studio code"
    assert commands.open_target("what's up") == "whatsapp"
    assert commands.open_target("files") == "file explorer"


def test_user_vs_planner_policy_preserves_all_safety_boundaries():
    edit = {"id": 1, "role": 50004, "source": "uia", "focus": True, "name": "Notes", "aid": ""}
    pw = {"id": 1, "role": 50004, "source": "uia", "focus": True, "name": "Password", "aid": "pwd"}
    addr = {"id": 1, "role": 50004, "source": "uia", "focus": True, "name": "Address bar", "aid": ""}
    scroll_args = {"x": 200, "y": 200, "dx": 0, "dy": -4}

    assert policy.decide("chrome.exe", "scroll", scroll_args, None) == "confirm"
    assert policy.decide("chrome.exe", "scroll", scroll_args, None, origin="user") == "allow"
    assert policy.decide("code.exe", "shortcut", {"chord": "Ctrl+C", "id": 1}, edit, origin="user") == "allow"
    assert policy.decide("code.exe", "shortcut", {"chord": "Ctrl+A", "id": 1}, edit, origin="user") == "allow"
    assert policy.decide("code.exe", "shortcut", {"chord": "Ctrl+W", "id": 1}, edit, origin="user") == "confirm"
    assert policy.decide("code.exe", "shortcut", {"chord": "Ctrl+V", "id": 1}, edit, origin="user") == "confirm"
    assert policy.decide("notepad.exe", "shortcut", {"chord": "Tab", "id": 1}, edit) == "allow"
    # Hard safety boundaries remain locked even for origin="user"
    assert policy.decide("powershell.exe", "shortcut", {"chord": "Ctrl+C", "id": 1}, edit, origin="user") == "deny"
    assert policy.decide("chrome.exe", "set_text", {"text": "x", "id": 1}, pw, origin="user") == "handoff"
    assert policy.decide("explorer.exe", "set_text", {"text": "C:\\", "id": 1}, addr, origin="user") == "deny"


def test_confirmation_never_self_cancels_on_noise_or_repeat(monkeypatch):
    app = QApplication.instance() or QApplication([])
    speech = _fake_speech()
    monkeypatch.setattr(control, "Speech", lambda *args: speech)
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(control, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    try:
        state = [threading.Event(), False]
        bar.voice.ask("Chrome\nDraft\nSend · invoke\n{}", state)
        assert bar.voice.pending is not None
        bar.voice.pending[2] = time.monotonic() - 1.0  # armed
        old_expiry = bar.voice.pending[3]

        # Low-confidence confirm or ambient noise keeps prompt open.
        bar.voice.execute("confirm", 0.85, time.monotonic())
        assert bar.voice.pending is not None and not state[0].is_set()
        bar.voice.execute("skyfall background chatter", 0.70, time.monotonic())
        assert bar.voice.pending is not None and not state[0].is_set()

        # Repeat reads the prompt again within the original approval window.
        bar.voice.execute("skyfall repeat", 0.90, time.monotonic())
        assert bar.voice.pending is not None and bar.voice.pending[3] == old_expiry

        # Pause/quiet keep prompt open.
        bar.voice.execute("pause", 0.95, time.monotonic())
        assert bar.voice.pending is not None and not state[0].is_set()
        bar.voice.execute("quiet", 0.95, time.monotonic())
        assert bar.voice.pending is not None and not state[0].is_set()

        # Wake-prefixed exact high-confidence confirm approves cleanly.
        bar.voice.execute("skyfall confirm", 0.96, time.monotonic())
        assert state[0].is_set() and state[1] is True and bar.voice.pending is None

        # Explicit cancel denies immediately.
        state2 = [threading.Event(), False]
        bar.voice.ask("Chrome\nDraft\nDelete · invoke\n{}", state2)
        bar.voice.execute("cancel", 0.90, time.monotonic())
        assert state2[0].is_set() and state2[1] is False and bar.voice.pending is None
    finally:
        bar.close()
        app.processEvents()


def test_continuous_mode_silence_and_hands_free_draft_loop(monkeypatch):
    app = QApplication.instance() or QApplication([])
    speech = _fake_speech()
    monkeypatch.setattr(control, "Speech", lambda *args: speech)
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(control, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    try:
        bar.setAttribute(Qt.WA_DontShowOnScreen)
        bar.show()
        bar.voice.continuous = True
        speech.say.reset_mock()

        # Unrelated ambient speech must NOT trigger spoken error spam.
        bar.voice.execute("just talking with my caregiver about dinner", 0.95, time.monotonic())
        speech.say.assert_not_called()
        assert not bar.goal.text()

        # Explicit ask/draft bypasses "open " / " then " collisions without granting consent.
        bar.voice.execute("skyfall ask open the report then summarize it", 0.90, time.monotonic())
        assert bar.goal.text() == "open the report then summarize it"
        assert not bar.cloud.isChecked()

        # send draft refuses without consent and never enables cloud.
        bar.voice.execute("skyfall send draft", 0.90, time.monotonic())
        assert not bar.cloud.isChecked() and bar.configured_planner() is None

        # clear draft, mode switches, go home, quit confirmation.
        bar.voice.execute("skyfall clear draft", 0.90, time.monotonic())
        assert not bar.goal.text()
        bar.voice.execute("skyfall use guide mode", 0.90, time.monotonic())
        assert bar.prompt_mode == "guide"
        bar.voice.execute("skyfall use run mode", 0.90, time.monotonic())
        assert bar.prompt_mode == "run"
        bar.voice.execute("skyfall go home", 0.90, time.monotonic())
        assert not bar.drawer.isVisible() and not bar.tools.isVisible()

        # quit skyfall requires confirmation when spoken (does not immediately exit).
        closed = []
        monkeypatch.setattr(bar, "close", lambda: closed.append(True))
        bar.voice.execute("skyfall quit skyfall", 0.95, time.monotonic())
        assert bar.voice.pending is not None and not closed
        bar.voice.pending[2] = time.monotonic() - 1.0
        bar.voice.execute("skyfall cancel", 0.95, time.monotonic())
        assert not closed
    finally:
        window.Bar.close(bar)
        app.processEvents()


def test_voice_window_lifecycle_readback_and_ranked_controls(monkeypatch):
    app = QApplication.instance() or QApplication([])
    speech = _fake_speech()
    b_code = {"hwnd": 11, "pid": 1, "started": 1}
    b_note = {"hwnd": 22, "pid": 2, "started": 2}
    win_map = {11: (b_code, r"C:\Apps\Code.exe"), 22: (b_note, r"C:\Apps\Notepad.exe")}
    titles = {11: "project.py - Visual Studio Code", 22: "todo.txt - Notepad"}
    iconic = {11: False, 22: True}
    state_calls = []

    monkeypatch.setattr(control, "Speech", lambda *args: speech)
    monkeypatch.setattr(control, "windows", lambda include_minimized=False: win_map if include_minimized else {11: win_map[11]})
    monkeypatch.setattr(window, "windows", lambda: {11: win_map[11]})
    monkeypatch.setattr(control, "gui", SimpleNamespace(
        GetForegroundWindow=lambda: 11,
        GetWindowText=lambda h: titles[h],
        IsIconic=lambda h: iconic[h],
    ))
    monkeypatch.setattr(catalog, "window_state", lambda b, act: state_calls.append((b["hwnd"], act)))
    monkeypatch.setattr(control, "activate", lambda b: state_calls.append((b["hwnd"], "activate")))
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)

    obs = {
        "region": [0, 0, 800, 600],
        "image": b"img",
        "nodes": [
            {"id": 1, "role": 50000, "name": "Save", "aid": "", "rect": [0, 0, 60, 30], "focus": False},
            {"id": 2, "role": 50000, "name": "Save All", "aid": "", "rect": [70, 0, 80, 30], "focus": False},
            {"id": 3, "role": 50004, "name": "Password", "aid": "pwd", "rect": [0, 40, 120, 30], "focus": True},
        ],
    }

    class _FakeSurface:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def close(self):
            pass

    class _FakeEngine:
        def __init__(self, surface, scope, approve):
            self.paused = threading.Event()
            self.origin = "planner"

        def observe(self, b):
            return obs

        def perform(self, b, o, op, args, secret=False):
            state_calls.append(("perform", self.origin, op, args))

    monkeypatch.setattr(control, "Surface", _FakeSurface)
    monkeypatch.setattr(control, "Engine", _FakeEngine)

    bar = window.Bar()
    try:
        # list windows includes minimized window with title
        bar.voice.execute("skyfall list windows", 0.90, time.monotonic())
        assert "todo.txt" in bar.status.text() and "[minimized]" in bar.status.text()

        # restore minimized window by name
        bar.voice.execute("skyfall restore notepad", 0.90, time.monotonic())
        assert (22, "restore") in state_calls

        # minimize / maximize current window
        bar.voice.execute("skyfall maximize", 0.90, time.monotonic())
        assert (11, "maximize") in state_calls

        # close window requires confirmation
        bar.voice.execute("skyfall close window code", 0.90, time.monotonic())
        assert bar.voice.pending is not None
        assert (11, "close") not in state_calls
        bar.voice.pending[2] = time.monotonic() - 1.0
        bar.voice.execute("confirm", 0.96, time.monotonic())
        assert (11, "close") in state_calls

        # read focused hides password fields
        bar.voice.execute("skyfall read focused", 0.90, time.monotonic())
        bar.worker.join(timeout=2)
        app.processEvents()
        assert "Password field hidden" in bar.status.text()

        # list controls skips password node and populates last_controls
        bar.voice.execute("skyfall list controls", 0.90, time.monotonic())
        bar.worker.join(timeout=2)
        app.processEvents()
        assert "Save" in bar.status.text() and "Password" not in bar.status.text()
        assert len(bar.voice.last_controls) == 2

        # click 1 disambiguates and runs with origin="user"
        bar.voice.execute("skyfall click one", 0.95, time.monotonic())
        bar.worker.join(timeout=2)
        app.processEvents()
        assert ("perform", "user", "invoke", {"id": 1}) in state_calls

        # speech rate & read_last_reply
        bar.sidebar.add("Model reply", "Build succeeded cleanly")
        bar.voice.execute("skyfall read reply", 0.90, time.monotonic())
        assert any("Build succeeded" in str(c) for c in speech.say.call_args_list)
        bar.voice.execute("skyfall speak slower", 0.90, time.monotonic())
        assert speech.rate == 1
    finally:
        bar.close()
        app.processEvents()


def test_speech_hush_repeat_rate_and_decoder_pause(monkeypatch):
    monkeypatch.setattr(local.threading.Thread, "start", lambda self: None)
    speech = local.Speech(Mock(), Mock(), Mock(), initial_mode="muted")
    assert speech.mode == "muted"
    speech.say("stale1", None)
    speech.say("stale2", None)
    speech.say("", None)  # shutdown sentinel must survive hush
    speech.hush(clear_queue=True)
    assert speech.interrupt.is_set()
    assert speech.queue.get_nowait() == ("", None)
    assert speech.queue.empty()
    assert not speech.repeat()
    speech.last_spoken = "Hello again"
    assert speech.repeat()
    assert speech.queue.get_nowait()[0] == "Hello again"
    assert speech.set_rate(10) == 6
    assert speech.set_rate(-20) == -4

    # Decoder keeps a mid-phrase pause of 0.6s (15 quiet frames < quiet_frames=22) open.
    fake_rec = Mock()
    fake_rec.AcceptWaveform.return_value = False
    fake_rec.FinalResult.return_value = '{"text":"sky fall open youtube","result":[{"conf":0.9}]}'
    monkeypatch.setattr(local.vosk if hasattr(local, "vosk") else __import__("vosk"), "KaldiRecognizer", lambda *a: fake_rec)
    dec = local.Decoder(object())
    assert dec.quiet_frames == 22
    loud = b"\x00\x0a" * 640
    quiet = b"\x00\x00" * 640
    assert dec.feed(loud, level=900) is None
    for _ in range(15):
        assert dec.feed(quiet, level=0) is None
    # Noise floor stays capped at 400.0
    dec2 = local.Decoder(object())
    for _ in range(500):
        dec2.feed(quiet, level=1200)
        if dec2.frames:
            dec2.reset()
    assert dec2.noise <= 400.0


def test_planner_payload_includes_state_and_redacts_secrets():
    obs = {
        "region": [0, 0, 800, 600],
        "nodes": [
            {"id": 1, "role": 50002, "name": "Dark mode", "aid": "", "rect": [0, 0, 20, 20], "focus": False, "selected": True, "enabled": True, "value": "on"},
            {"id": 2, "role": 50004, "name": "API key", "aid": "token", "rect": [0, 30, 80, 20], "focus": True, "value": "sk-fixture123456"},
            {"id": 3, "role": 50004, "name": "Notes", "aid": "txt", "rect": [0, 60, 80, 20], "focus": False, "value": "123-45-6789"},
        ],
    }
    payload = planner.user_payload("check", obs)
    controls = payload["controls"]
    assert controls[0]["selected"] is True and controls[0]["enabled"] is True and controls[0]["value"] == "on"
    assert "value" not in controls[1]
    assert "value" not in controls[2]


def test_catalog_window_state_validates_binding(monkeypatch):
    monkeypatch.setattr(catalog, "identity", lambda h: ({"hwnd": h, "pid": 99}, "app.exe"))
    with pytest.raises(RuntimeError, match="restarted"):
        catalog.window_state({"hwnd": 10, "pid": 1}, "minimize")
    assert hasattr(engine.Engine, "__init__")


@pytest.mark.parametrize("failure", [None, "Helper timed out", "Helper stopped unexpectedly", "Cancelled"])
def test_run_records_real_error_instead_of_cancelled(monkeypatch, failure):
    app = QApplication.instance() or QApplication([])
    binding = {"hwnd": 101}
    target = (binding, "Notepad.exe")
    speech = _fake_speech()
    recorded = []
    monkeypatch.setattr(control, "Speech", lambda *args: speech)
    monkeypatch.setattr(window, "windows", lambda: {101: target})
    monkeypatch.setattr(window, "activate", lambda *args: None)
    monkeypatch.setattr(window.gui, "GetForegroundWindow", lambda: 101)
    monkeypatch.setattr(window.gui, "GetWindowText", lambda _: "Draft")
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    monkeypatch.setattr(window, "guard", lambda _: None)
    monkeypatch.setattr(engine, "guard", lambda _: None)
    monkeypatch.setattr(engine, "identity", lambda _: target)
    monkeypatch.setattr(engine, "excluded", lambda _: False)

    helper = Mock(cancelled=threading.Event(), movement=None, nonce="n", seq=1)
    helper.__enter__ = Mock(return_value=helper)
    helper.__exit__ = Mock(side_effect=lambda *a: helper.cancelled.set() or False)
    helper.close.side_effect = helper.cancelled.set
    helper.mouse_moved.return_value = False
    monkeypatch.setattr(window, "Surface", lambda **kwargs: helper)
    monkeypatch.setattr(
        engine.Engine,
        "observe",
        lambda *args: {"region": [0, 0, 200, 100], "nodes": [], "image": b"img"},
    )
    def failed_plan(*_):
        if failure:
            helper.failure = None if failure == "Cancelled" else failure
            helper.cancelled.set()
        raise RuntimeError("NVIDIA image screening is temporarily unavailable.")

    monkeypatch.setattr(window.Planner, "choose", failed_plan)

    bar = window.Bar()
    bar.recorded.connect(recorded.append)
    try:
        bar.setAttribute(Qt.WA_DontShowOnScreen)
        bar.show()
        bar.vendor.setCurrentIndex(bar.vendor.findData("NVIDIA"))
        bar.cloud.setChecked(True)
        bar.goal.setText("Type hello")
        bar.start("run")
        bar.worker.join(timeout=3)
        app.processEvents()
        assert recorded
        assert recorded[0]["stop"] == (failure or "NVIDIA image screening is temporarily unavailable.")
    finally:
        bar.close()
        app.processEvents()


def test_engine_recovers_once_from_unsupported_unfocused_edit(monkeypatch):
    binding = {"hwnd": 7, "pid": 1, "started": 1}
    target = (binding, "telegram.exe")
    monkeypatch.setattr(engine, "guard", lambda _: None)
    monkeypatch.setattr(engine, "identity", lambda _: target)
    monkeypatch.setattr(engine, "excluded", lambda _: False)
    obs = {
        "region": [0, 0, 400, 200],
        "image": b"img",
        "nodes": [{"id": 1, "role": 50004, "name": "Message", "aid": "", "rect": [0, 0, 100, 30],
                   "focus": False, "source": "uia"}],
        "binding": binding,
        "session": "s",
        "seq": 1,
        "context": 1,
        "stamp": 1,
    }
    surface = Mock(cancelled=threading.Event(), movement=None, nonce="s", seq=1)
    surface.mouse_moved.return_value = False
    calls = iter([("set_text", {"id": 1, "text": "hi"}), ("set_text", {"id": 4, "text": "hi"}), ("finish", {})])
    seen_history = []

    def choose(task, _obs):
        seen_history.append(list(task["progress"]))
        return next(calls)

    eng = engine.Engine(surface, [binding], lambda _: True, Mock(choose=choose))
    fresh = dict(obs, nodes=[dict(obs["nodes"][0], id=4)])
    focused = dict(fresh, nodes=[dict(fresh["nodes"][0], focus=True)], stamp=2, context=2)
    typed = dict(focused, stamp=3, context=3)
    eng.observe = Mock(side_effect=[obs, fresh])
    surface.ask.side_effect = [obs, RuntimeError("unsupported"), {"applied": True}, focused,
                               focused, {"applied": True}, typed]
    monkeypatch.setattr("skyfall.desktop.verify.guard", lambda _: None)
    monkeypatch.setattr("skyfall.desktop.verify.settle_focus", lambda _: None)
    result = eng.run(binding, "say hi")
    assert "finished" in result.lower()
    assert seen_history[1] == [["set_text", "not dispatched", "unsupported"],
                               ["focus", "observed change", "Message"]]
    assert [(call.args[1], call.kwargs["id"]) for call in surface.ask.call_args_list if len(call.args) > 1] == [
        ("set_text", 1), ("focus", 4), ("set_text", 4)
    ]


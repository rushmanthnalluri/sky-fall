"""Headless Windows workspace and shared CLI regressions. No real input, capture or network."""

import asyncio
from dataclasses import replace
import threading
from types import SimpleNamespace

import pytest

from skyfall import cli
from skyfall.capture import backends, displays
from skyfall.config import Config, ConfigError, load_config
from skyfall.desktop.session import DEMO, Session, dictate
from skyfall.types import DisplayGeometry


@pytest.fixture(autouse=True)
def windows_host(monkeypatch):
    from brain_host import as_brain_host

    as_brain_host(monkeypatch, "windows")


@pytest.mark.parametrize(
    "key,value",
    [
        ("fps", 0),
        ("risk_threshold", float("nan")),
        ("max_seconds", float("inf")),
        ("max_edge", 0),
        ("display", -1),
        ("risk_threshold", 1.1),
        ("jpeg_quality", 101),
    ],
)
def test_invalid_config_rejected_before_capture(key, value):
    with pytest.raises(ConfigError, match=key):
        load_config(overrides={key: value})


def test_unicode_batches_respect_utf16_limits_and_crlf():
    from skyfall.act.events import HeldState, plan_events

    text = "a" * 19 + "\r\n" + "\U0001f30c" * 21
    cmd = SimpleNamespace(verb="type", args={"text": text})
    parts = [e.text for e in plan_events(cmd, None, HeldState())]
    assert "".join(parts) == text
    assert all(len(p.encode("utf-16-le")) <= 40 and not p.endswith("\r") for p in parts)


def test_bad_boolean_does_not_turn_off_confirmations(monkeypatch):
    monkeypatch.setenv("SKYFALL_CONFIRMATIONS", "treu")
    with pytest.raises(ConfigError, match="SKYFALL_CONFIRMATIONS"):
        load_config()


def test_demo_uses_real_engine_without_accessing_desktop(monkeypatch, tmp_path):
    monkeypatch.setattr(displays, "pick_display", lambda index: pytest.fail("captured a display"))
    monkeypatch.setattr(backends, "make_backend", lambda *args: pytest.fail("started capture"))
    events = []
    cfg = Config(data_dir=str(tmp_path), runs_dir=str(tmp_path), review_clicks=True, review_provider="invalid:review")
    session = Session(cfg, DEMO, "", 1, False, events.append, decider="invalid:checker")
    assert not session.cfg.review_clicks and session.cfg.stt == "off"
    assert session.cfg.decider == "local" and cfg.review_clicks
    assert asyncio.run(session.run()) == 0
    assert session.result.status == "done"
    assert any("hello from Skyfall" in line for line in events)
    assert not list(tmp_path.iterdir())


def test_guardrails(monkeypatch):
    cfg = Config(confirmations=False, risk_check="off")
    for provider, text, live in [
        (DEMO, "task", True),
        ("fake:file", "task", False),
        ("ollama:model", " ", True),
        ("ollama:", "task", True),
    ]:
        with pytest.raises(ValueError):
            Session(cfg, provider, text, 1, live, print)
    monkeypatch.setenv("SKYFALL_OLLAMA_BASE_URL", "https://example.org:8080/v1")
    session = Session(cfg, "ollama:test", "draft", 1, True, print)
    assert session.destination == "https://example.org:8080"
    assert session.cfg.confirmations and session.cfg.risk_check == "mutating"
    assert Session(Config(), "ollama:test", "draft", 1, True, print, confirmations=False).cfg.confirmations is False
    assert not asyncio.run(session.confirm(None, SimpleNamespace(reason="payment")))
    assert session.stop.stopped
    assert asyncio.run(session.run()) == 1


def test_chatgpt_uses_the_signed_in_cli_without_an_http_endpoint(monkeypatch):
    from skyfall.desktop.session import MODELS

    monkeypatch.setitem(MODELS, "ChatGPT (Codex)", "chatgpt:")
    session = Session(Config(), "chatgpt:", "draft", 1, False, print)
    assert session.destination == "OpenAI via the signed-in Codex CLI"


@pytest.mark.parametrize(
    "decider,service,host",
    [
        ("structured:vllm:safe", "VLLM", "check.example"),
        ("nemotron", "NEMOTRON", "text.example"),
        ("gemini-decision", "GEMINI", "decision.example"),
        ("jev:openrouter:typesafe/jev", "OPENROUTER", "router.example"),
        ("jev", "TYPESAFE", "jev.example"),
    ],
)
def test_disclose_only_the_active_reviewer_and_decision_origins(monkeypatch, decider, service, host):
    monkeypatch.setenv(f"SKYFALL_{service}_BASE_URL", f"https://{host}:8910/private?token=secret")
    monkeypatch.setenv("SKYFALL_LMSTUDIO_BASE_URL", "https://review.example/private#secret")
    cfg = Config(review_clicks=True, review_provider="lmstudio:review")
    session = Session(cfg, "ollama:test", "draft", 1, False, print, decider=decider)
    detail = session.model_disclosure()
    assert f"{decider} (https://{host}:8910)" in detail
    assert "lmstudio:review (https://review.example)" in detail
    assert "secret" not in detail and "private" not in detail
    session.cfg.review_clicks = False
    assert "review.example" not in session.model_disclosure()
    assert Session(cfg, DEMO, "", 1, False, print).model_disclosure() == ""


def test_selection_never_falls_back_to_another_display(monkeypatch):
    screen = DisplayGeometry(1, 0, 0, 1280, 720, 1)
    monkeypatch.setattr(displays, "list_displays", lambda: [screen])
    with pytest.raises(ValueError, match="unavailable"):
        displays.pick_display(2)
    session = Session(Config(), "ollama:test", "task", 1, False, print)
    session.select_screen(DisplayGeometry(2, 0, 0, 1280, 720, 1))
    with pytest.raises(ValueError, match="changed"):
        session.capture()


@pytest.mark.parametrize("during_grab", [True, False])
def test_screen_change_stops_capture_and_discards_frame(monkeypatch, during_grab):
    approved = DisplayGeometry(1, 0, 0, 1280, 720, 1)
    replacement = DisplayGeometry(2, 0, 0, 1280, 720, 1)
    current = [approved]
    reads = []

    def grab(display, edge):
        reads.append(display)
        current[0] = replacement
        return object()

    monkeypatch.setattr(displays, "list_displays", lambda: current)
    monkeypatch.setattr(backends, "make_backend", lambda *args: SimpleNamespace(name="test", grab=grab))
    session = Session(Config(), "ollama:test", "task", 1, False, print)
    session.select_screen(approved)
    display, source = session.capture()
    if not during_grab:
        current[0] = replacement
    with pytest.raises(ValueError, match="changed"):
        source.grab(display, 1280)
    assert session.stop.stopped
    assert reads == ([approved] if during_grab else [])


@pytest.mark.parametrize("discard", [True, False])
def test_local_draft_or_discard(discard):
    closed = []
    cancelled = threading.Event()

    async def audio(rate):
        try:
            yield b"ab", rate
        finally:
            closed.append(True)

    class Model:
        async def transcribe(self, pcm, rate):
            assert pcm == b"ab" and rate == 16000
            if discard:
                cancelled.set()
            return "  editable draft  "

    value = asyncio.run(dictate(threading.Event(), cancelled, "", sources=audio, transcriber=Model()))
    assert value == ("" if discard else "editable draft")
    assert closed


def test_bad_provider_closes_log(monkeypatch, tmp_path):
    from skyfall.telemetry import Telemetry

    closed = []
    close = Telemetry.close

    def track(self):
        close(self)
        closed.append(self.path)

    monkeypatch.setattr(Telemetry, "close", track)
    assert cli.main(["run", "--text", "hello", "--provider", "unknown:nothing", "--runs-dir", str(tmp_path)]) == 2
    assert len(closed) == 1


def test_selected_display_preview_through_provider(monkeypatch):
    """Real planner flow up to the transport, with synthetic pixels and no OS hooks."""
    import json
    import httpx
    from skyfall.providers import _http
    from skyfall.act import interrupt
    from test_voice_local import _fake_capture

    _fake_capture(monkeypatch)
    monkeypatch.setenv("SKYFALL_OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
    monitor = SimpleNamespace(error=None, idle_for=lambda: 100, stop=lambda: None)
    monkeypatch.setattr(interrupt.UserInputMonitor, "start", lambda _: monitor)
    seen = []

    def reply(request):
        seen.append(request)
        data = {"choices": [{"delta": {"content": 'say "Here is the plan"\ndone "ready"\n'}}]}
        return httpx.Response(
            200,
            content=f"data: {json.dumps(data)}\n\ndata: [DONE]\n\n".encode(),
            headers={"content-type": "text/event-stream"},
        )

    async def preview():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            monkeypatch.setattr(_http, "client", lambda base_url="": client)
            session = Session(Config(), "ollama:local-test", "describe this", 1, False, print)
            session.select_screen(displays.pick_display(1))
            assert await session.run() == 0
            assert session.result.status == "previewed"
            assert str(seen[0].url) == session.destination + "/v1/chat/completions"
            assert b"data:image/jpeg;base64," in seen[0].content
            assert b"describe this" in seen[0].content

    asyncio.run(preview())


def test_workspace_keeps_configured_safety_routes_and_local_defaults(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from skyfall.desktop import window

    monkeypatch.setattr(window, "list_displays", lambda: [DisplayGeometry(1, 0, 0, 1280, 720, 1)])
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("SKYFALL_OLLAMA_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.delenv("SKYFALL_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    app = window.QApplication.instance() or window.QApplication([])
    monkeypatch.setattr(window, "load_config", Config)
    widget = window.Workspace()
    widget.provider.setCurrentText("Ollama")
    assert widget.decision_spec() == "local"
    widget.provider.setCurrentText("OpenAI compatible")
    custom = "https://gpu.example/v1?route=team/"
    widget.endpoint.setText(custom)
    assert widget.current_config().base_url("openai-compatible") == custom
    with monkeypatch.context() as override:
        override.setenv("SKYFALL_OPENAI_COMPATIBLE_BASE_URL", "https://other.example/v1")
        with pytest.raises(ValueError, match="precedence"):
            widget.current_config()
    widget.endpoint.setText("https://gpu.example/v1")
    widget.endpoint.editingFinished.emit()
    assert widget.decision_spec() == Config().decider
    widget.endpoint.setText("http://127.0.0.1/v1")
    widget.endpoint.editingFinished.emit()
    assert widget.decision_spec() == "local"
    widget.decider.setCurrentText("openai")
    widget.provider.setCurrentText("Ollama")
    assert widget.decision_spec() == Config().decider  # explicit selection survives a change of planner
    widget.close()

    for spec in ("structured:vllm:check", "jev:openrouter:typesafe/jev-1.14", "gemini:gemini-decision-1"):
        cfg = Config(decider=spec, named=frozenset({"decider"}))
        monkeypatch.setattr(window, "load_config", lambda cfg=cfg: replace(cfg))
        widget = window.Workspace()
        widget.provider.setCurrentText("Ollama")
        assert widget.decision_spec() == spec
        widget.decider.setCurrentText("structured")
        assert widget.decision_spec() == "structured:" + widget.spec()
        widget.close()
    app.processEvents()


def test_workspace_navigation_and_run(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from skyfall.desktop import window
    from PySide6.QtCore import QEventLoop, QTimer

    monkeypatch.setattr(window, "list_displays", lambda: [DisplayGeometry(1, 0, 0, 1280, 720, 1)])
    app = window.QApplication.instance() or window.QApplication([])
    widget = window.Workspace()
    widget.show()
    app.processEvents()
    assert widget.spec() != DEMO and not widget.editor.isReadOnly()
    assert widget.mode.currentText() == widget.chip.text() == "Drive"
    assert widget.height() < 170
    assert widget.geometry().top() >= widget.screen().availableGeometry().top()
    bounds = widget.screen().availableGeometry()
    for x in (bounds.left(), bounds.right(), bounds.center().x()):
        widget.dock(widget.screen(), x)
        assert bounds.contains(widget.geometry().adjusted(16, 12, -16, -18))
    widget.chip.click()
    assert widget.panel.isVisible()
    assert widget.decider.findText("gemini-decision") >= 0
    widget.review_box.setChecked(True)
    assert widget.current_config().review_clicks
    widget.review_box.setChecked(False)
    assert not widget.confirm_box.isChecked()
    with monkeypatch.context() as cfg_ctx:
        cfg_ctx.setattr(window, "load_config", lambda: replace(Config(), confirmations=True))
        drive_bar = window.Workspace()
        assert not drive_bar.confirm_box.isChecked()
        drive_bar.close()
    widget.provider.setCurrentIndex(0)
    widget.fold()
    assert widget.spec() == DEMO
    assert widget.editor.isReadOnly() and not widget.mode.isEnabled()

    def wait():
        loop = QEventLoop()
        widget.worker.finished.connect(loop.quit)
        QTimer.singleShot(10000, loop.quit)
        loop.exec()
        assert widget.worker is None

    widget.go.click()
    wait()
    assert "Preview complete" in widget.log.toPlainText()
    widget.nav[1].click()
    assert widget.history.count() == 1
    widget.reuse.click()
    widget.custom.click()
    widget.provider.setCurrentText("Ollama")
    widget.model.setText("custom")
    widget.editor.setPlainText("draft")
    widget.mode.setCurrentIndex(1)
    assert widget.go.accessibleName() == "Review drive"
    widget.provider.setCurrentIndex(0)
    widget.provider.setCurrentText("Ollama")
    assert widget.mode.currentText() == "Drive"
    assert widget.spec() == "ollama:custom"
    assert widget.editor.toPlainText() == "draft"
    monkeypatch.setattr(window.QMessageBox, "exec", lambda box: None)
    widget.submit()
    assert widget.worker is None

    # Accept a simulated Preview and stop it through the floating control.
    widget.mode.setCurrentText("Preview")

    # No capture, model, system hotkey or physical mouse/keyboard input.
    async def fake_run(session):
        assert not session.live
        async with asyncio.timeout(3):
            while not session.stop.stopped:
                await asyncio.sleep(0.01)
        return 1

    with monkeypatch.context() as preview:
        preview.setattr(
            window.QMessageBox,
            "clickedButton",
            lambda box: next(b for b in box.buttons() if box.buttonRole(b) == box.ButtonRole.AcceptRole),
        )
        preview.setattr(Session, "run", fake_run)
        widget.submit()
        app.processEvents()
        assert widget.indicator.isVisible()
        assert widget.indicator.status.text() == "Previewing"
        assert widget.access_frame.isVisible() and widget.access_frame.state == "dry-run"
        widget.indicator.stop.click()
        wait()
        assert not widget.access_frame.isVisible()
        assert widget.state.text() == "Stopped" and not widget.indicator.isVisible()
        assert widget.mode.currentIndex() == 0
    # Default Drive skips per-click prompts (False); opting into confirm_box sends confirmations=True.
    seen_confirmations = []

    async def capture_drive_session(session):
        assert widget.access_frame.state == "drive"
        seen_confirmations.append(session.cfg.confirmations)
        session.stop.trigger("test done")
        return 1

    with monkeypatch.context() as drive_ctx:
        drive_ctx.setattr(
            window.QMessageBox,
            "clickedButton",
            lambda box: next(b for b in box.buttons() if box.buttonRole(b) == box.ButtonRole.AcceptRole),
        )
        drive_ctx.setattr(Session, "run", capture_drive_session)
        widget.provider.setCurrentText("Ollama")
        widget.mode.setCurrentIndex(1)
        widget.submit()
        app.processEvents()
        wait()
        widget.mode.setCurrentIndex(1)
        widget.confirm_box.setChecked(True)
        widget.submit()
        app.processEvents()
        wait()
    assert seen_confirmations == [False, True]
    widget.confirm_box.setChecked(False)
    widget.nav[2].click()
    monkeypatch.setattr(window.local_speech, "problem", lambda spec: None)
    monkeypatch.setattr(window, "find_spec", lambda _: True)

    async def voice(*args, **kwargs):
        return "hello"

    monkeypatch.setattr(window, "dictate", voice)
    widget.record()
    assert widget.listening.isVisible() and widget.shell.isHidden()
    widget.listening.stop.click()
    assert widget.finish.is_set()
    wait()
    assert widget.listening.isHidden() and widget.shell.isVisible()
    assert widget.editor.toPlainText() == "draft\nhello"
    widget.record()
    widget.escape()
    wait()
    assert widget.editor.toPlainText() == "draft\nhello"
    assert widget.state.text() == "Discarded"

    # Only an explicit Voice Drive grant can run successive spoken tasks.
    # The existing text draft stays separate, including after cancellation.
    dialogs = []

    async def voice_drive(session, phase):
        assert session.live and session.screen == widget_screen
        assert session.task == "Voice Drive"
        for phrase in ("scroll down", "zoom in"):
            phase("Listening")
            session("voice request: " + phrase)
            session("result: done")
        async with asyncio.timeout(3):
            while not session.stop.stopped:
                await asyncio.sleep(0.01)

    with monkeypatch.context() as handsfree:
        widget_screen = widget.display.currentData()
        handsfree.setattr(window, "drive", voice_drive)

        def inspect_dialog(box):
            from PySide6.QtGui import QPalette

            palette = box.palette()
            palette.setColor(QPalette.ColorRole.Window, "#202020")
            box.setPalette(palette)
            box.ensurePolished()
            body = box.findChild(window.QLabel, "qt_msgbox_informativelabel")
            assert box.palette().window().color().lightness() > 230
            assert body.palette().windowText().color().lightness() < 100
            assert box.defaultButton() == box.button(box.StandardButton.Cancel)
            dialogs.append(box.informativeText())

        handsfree.setattr(window.QMessageBox, "exec", inspect_dialog)
        handsfree.setenv("SKYFALL_LMSTUDIO_BASE_URL", "https://review.example/hidden")
        widget.review_box.setChecked(True)
        widget.review_model.setText("lmstudio:review")
        widget.drive.click()
        assert widget.worker is None and len(dialogs) == 1
        assert "lmstudio:review (https://review.example)" in dialogs[0] and "hidden" not in dialogs[0]
        widget.review_box.setChecked(False)
        assert "full screen" in dialogs[0] and "10 minutes" in dialogs[0]
        handsfree.setattr(
            window.QMessageBox,
            "clickedButton",
            lambda box: next(b for b in box.buttons() if box.buttonRole(b) == box.ButtonRole.AcceptRole),
        )
        widget.drive.click()
        assert widget.worker and widget.indicator.isVisible()
        widget.summon()
        wait()
        assert len(dialogs) == 2
        assert [r[1] for r in widget.records[:2]] == ["zoom in", "scroll down"]
        assert widget.editor.toPlainText() == "draft\nhello"
        assert widget.mode.currentText() == "Drive" and widget.session is None
    widget.log.setPlainText("Old plan")
    widget.editor.setPlainText("New task")
    assert widget.state.text() == "Previous activity"
    first = widget.display.currentData()
    second = DisplayGeometry(2, 1280, 0, 1280, 720, 1)
    monkeypatch.setattr(window, "list_displays", lambda: [first, second])
    widget.refresh_displays()
    widget.display.setCurrentIndex(1)
    monkeypatch.setattr(window, "list_displays", lambda: [second, first])
    widget.refresh_displays()
    assert widget.display.currentData() == second
    monkeypatch.setattr(window, "list_displays", lambda: [first])
    widget.refresh_displays()
    assert widget.display.currentIndex() == -1
    widget.clear()
    assert not widget.records
    widget.editor.setPlainText("A draft")
    widget.editor.submitted.emit()
    assert widget.worker is None  # consent dismissed
    widget.editor.setPlainText("A draft " * 50)
    app.processEvents()
    assert 31 < widget.editor.height() <= 97
    widget.close()


@pytest.mark.parametrize("accepted,expected", [(0x4002, "Ctrl+Space"), (0x4003, "Ctrl+Alt+Space"), (None, None)])
def test_summon_shortcut_respects_existing_assignments(accepted, expected):
    pytest.importorskip("PySide6")
    from skyfall.desktop.window import SummonShortcut

    registered, released = [], []

    def register(handle, ident, modifiers, key):
        registered.append((handle, ident, modifiers, key))
        return modifiers == accepted

    api = SimpleNamespace(RegisterHotKey=register, UnregisterHotKey=lambda h, k: released.append(k))
    target = SimpleNamespace(setToolTip=lambda text: None, setText=lambda text: None)
    shortcut = SummonShortcut(SimpleNamespace(hide_bar=target, badge=target, shortcut_hint=target), api)
    assert shortcut.name == expected
    assert registered[0] == (None, shortcut.ident, 0x4002, 0x20)
    assert len(registered) == (1 if accepted == 0x4002 else 2)
    shortcut.release()
    shortcut.release()
    assert released == ([shortcut.ident] if accepted else [])


def test_relaunch_contacts_existing_bar(monkeypatch):
    """Use a unique local server without sending anything to the user's app."""
    from uuid import uuid4

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtNetwork import QLocalServer
    from skyfall.desktop import window

    app = window.QApplication.instance() or window.QApplication([])
    name = f"skyfall-test-{uuid4().hex}"
    server = QLocalServer()
    assert not window.existing_bar(name)
    assert server.listen(name)
    try:
        assert window.existing_bar(name)
        app.processEvents()
        assert server.hasPendingConnections() or server.waitForNewConnection(1000)
        server.nextPendingConnection().close()
    finally:
        server.close()


def test_native_shortcut_dispatches_once_and_ignores_other_ids(monkeypatch):
    import ctypes
    from ctypes.wintypes import MSG

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from skyfall.desktop import window

    app = window.QApplication.instance() or window.QApplication([])
    calls = []
    api = SimpleNamespace(RegisterHotKey=lambda *args: True, UnregisterHotKey=lambda *args: None)
    target = SimpleNamespace(setToolTip=lambda text: None, setText=lambda text: None)
    bar = SimpleNamespace(hide_bar=target, badge=target, shortcut_hint=target, summon=lambda: calls.append(1))
    shortcut = window.SummonShortcut(bar, api)
    msg = MSG()
    msg.message = 0x0312
    msg.wParam = shortcut.ident + 1
    assert shortcut.nativeEventFilter(b"windows_dispatcher_MSG", ctypes.addressof(msg)) == (False, 0)
    msg.wParam = shortcut.ident
    assert shortcut.nativeEventFilter(b"windows_dispatcher_MSG", ctypes.addressof(msg)) == (True, 0)
    app.processEvents()
    assert calls == [1]
    shortcut.release()


def test_drive_confirmations_toggle_skips_click_prompts_but_keeps_close_and_deny(monkeypatch):
    from brain_host import as_brain_host
    from skyfall.act import backend
    from skyfall.act.quartz import DryRunBackend
    from skyfall.desktop import wire
    from skyfall.providers.fake import FakeProvider
    from test_handsfree import SCREEN, Monitor
    from test_voice_local import _fake_capture

    as_brain_host(monkeypatch, "windows")
    _fake_capture(monkeypatch)
    monkeypatch.setenv("SKYFALL_OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(wire.native, "foreground", lambda: (101, None))
    monkeypatch.setattr(wire, "WindowsFrontApp", lambda: SimpleNamespace(front_pid=lambda: 101))
    monkeypatch.setattr(wire, "bring_to_front", lambda *_: True)

    def run_task(script, confirmations, task="Open Chrome and send hello to Bob"):
        recorder = DryRunBackend()
        prompts = []
        monkeypatch.setattr(backend, "live_backend", lambda: recorder)
        monkeypatch.setattr("skyfall.server.session.get_provider", lambda *_: FakeProvider(script=[script]))

        async def ask(summary):
            prompts.append(summary)
            return False

        s = Session(
            Config(),
            "ollama:test",
            task,
            1,
            True,
            lambda *_: None,
            mode="drive",
            decider="local",
            prompt=ask,
            confirmations=confirmations,
        )
        s.select_screen(SCREEN)
        s.voice_monitor = Monitor(s.stop)
        code = asyncio.run(s.run())
        return code, prompts, recorder.posted

    # Default confirmations=True with local decider prompts on pixel click in a send task.
    _, default_prompts, default_posted = run_task('click 150 100\ndone "sent"\n', None)
    assert len(default_prompts) == 1
    assert not [e for e in default_posted if e.kind == "mouse_down"]

    # confirmations=False executes pixel clicks without asking permission, even in send tasks.
    code, off_prompts, off_posted = run_task('click 150 100\ndone "sent"\n', False)
    assert code == 0 and off_prompts == []
    assert any(e.kind == "mouse_down" for e in off_posted)

    # confirmations=False still asks on Quit/Close chords like Alt+F4.
    code_close, close_prompts, close_posted = run_task('press alt+f4\ndone "closed"\n', False, task="Close the window")
    assert code_close != 0 and len(close_prompts) == 1
    assert not [e for e in close_posted if e.kind == "key"]


def test_voice_preferences_restore_installed_models_only(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from skyfall.desktop import window

    app = window.QApplication.instance() or window.QApplication([])
    saved = {}
    widget = window.Workspace()
    widget.store = SimpleNamespace(add=lambda key, value: saved.update({key: [value]}), read=saved.get)
    try:
        widget.speech.setCurrentIndex(widget.speech.findData("whisper:turbo"))
        widget.voice_language.setCurrentIndex(widget.voice_language.findData("te"))
        widget.save_voice()
        assert saved == {"voice": [{"model": "whisper:turbo", "language": "te"}]}
        widget.speech.setCurrentIndex(0)
        widget.voice_language.setCurrentIndex(0)
        monkeypatch.setattr(window.local_speech, "installed", lambda _: False)
        widget.restore_voice()
        assert widget.speech.currentIndex() == 0
        assert widget.voice_language.currentData() == "te"
        monkeypatch.setattr(window.local_speech, "installed", lambda _: True)
        widget.restore_voice()
        assert widget.speech.currentData() == "whisper:turbo"
    finally:
        widget.close()
        app.processEvents()

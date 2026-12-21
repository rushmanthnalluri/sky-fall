"""Offline first-run and rendering checks. Can also run with QT_QPA_PLATFORM=windows."""

import ctypes
import json
import os
import threading
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
from PySide6.QtCore import QPoint, QRect, QSettings, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QLineEdit, QPushButton, QSystemTrayIcon

from skyfall.audio import control
from skyfall.desktop import window
from skyfall.runtime import engine as runtime


def settle():
    for _ in range(5):
        QApplication.processEvents()


def snap(widget, name):
    settle()
    image = widget.grab()
    assert not image.isNull()
    if folder := os.getenv("SKYFALL_RENDER_DIR"):
        target = Path(folder)
        target.mkdir(parents=True, exist_ok=True)
        assert image.save(str(target / (name + ".png")))


def click(widget):
    assert widget.isVisible() and widget.isEnabled()
    QTest.mouseClick(widget, Qt.LeftButton, pos=QPoint(8, widget.height() // 2))
    settle()


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    binding = {"hwnd": 101}
    target = (binding, "Notepad.exe")
    monkeypatch.setattr(window, "QSettings", lambda *_: QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    monkeypatch.setattr(window, "windows", lambda: {101: target})
    for provider in ("OPENAI", "ANTHROPIC", "GEMINI"):
        monkeypatch.delenv(provider + "_API_KEY", raising=False)
    monkeypatch.setattr(window, "vault", Mock(side_effect=OSError("No saved key")))
    monkeypatch.setattr(control, "windows", window.windows)
    monkeypatch.setattr(window.gui, "GetWindowText", lambda _: "Draft")
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "guard", lambda _: None)
    monkeypatch.setattr(runtime, "guard", window.guard)
    monkeypatch.setattr(runtime, "identity", lambda _: target)
    monkeypatch.setattr(runtime, "excluded", lambda _: False)
    helper = MagicMock(cancelled=threading.Event())
    helper.__enter__.return_value = helper
    helper.mouse_moved.return_value = False
    helper.close.side_effect = helper.cancelled.set
    monkeypatch.setattr(window, "Surface", lambda **kwargs: helper)
    monkeypatch.setattr(runtime.Engine, "observe", lambda *args: {
        "region": [0, 0, 400, 250], "nodes": [], "image": b"fixture"
    })
    bars = []

    def launch():
        bar = window.Bar()
        bars.append(bar)
        for widget in (bar, bar.pointer, bar.sidebar):
            widget.setAttribute(Qt.WA_DontShowOnScreen)
        bar.show()
        settle()
        return bar

    try:
        yield launch, binding, helper
    finally:
        for bar in bars:
            bar.close()
        app.processEvents()


@pytest.mark.parametrize(("provider", "default", "credential"), [
    ("Gemini", "gemini-3.1-flash-lite", "Gemini"),
    ("OpenAI", "gpt-5.4-mini", "OpenAI"),
    ("OpenAI Responses", "gpt-5.4-mini", "OpenAI"),
    ("Anthropic", "claude-haiku-4-5-20251001", "Anthropic"),
    ("NVIDIA", "nvidia/nemotron-3.5-super-vl-120b-a12b", "NVIDIA"),
])
def test_first_run_key_only(desktop, monkeypatch, provider, default, credential):
    launch, _, helper = desktop
    bar = launch()
    assert bar.access.isVisible() and not bar.drawer.isVisible()
    bar.goal.setText("Check the draft")
    click(bar.run_btn)
    assert bar.drawer.isVisible() and bar.goal.text() == "Check the draft"
    bar.vendor.setFocus()
    for _ in range(bar.vendor.findData(provider)):
        QTest.keyClick(bar.vendor, Qt.Key_Down)
    assert bar.vendor.currentData() == provider
    assert not bar.model.isVisible() and bar.model.text() == default
    click(bar.cloud)
    click(bar.done_btn)
    assert "No saved key" in bar.status.text() and not bar.cloud.isChecked()
    assert bar.drawer.isVisible()
    key = "fixture-only-not-a-real-key"
    saved = {}
    monkeypatch.setattr(
        window,
        "vault",
        lambda name, value=None: saved.__setitem__(name, value) if value is not None else saved[name],
    )
    masked = []

    def enter_key():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QInputDialog):
            field = dialog.findChild(QLineEdit)
            masked.append(field.echoMode() == QLineEdit.Password)
            QTest.keyClicks(field, key)
            dialog.accept()

    QTimer.singleShot(60, enter_key)
    click(bar.key_btn)
    assert masked == [True]
    assert saved == {"model/" + credential: key}
    assert key not in bar.sidebar.view.toPlainText()
    assert not bar.cloud.isChecked() and bar.configured_planner() is None
    snap(bar, "setup-" + credential)
    click(bar.cloud)
    click(bar.done_btn)
    assert bar.goal.isVisible() and bar.goal.text() == "Check the draft"
    planner = bar.configured_planner()
    assert (planner.provider, planner.model) == (provider, default)
    helper.ask.assert_not_called()
    assert not bar.busy()
    bar.close()
    again = launch()
    assert again.vendor.currentData() == provider and not again.cloud.isChecked()
    click(again.access)
    click(again.advanced)
    assert again.model.isVisible()
    again.model.setText("custom")
    click(again.cloud)
    click(again.advanced)
    assert not again.cloud.isChecked() and again.model.text() == default


@pytest.mark.parametrize("response", ["finish", "reply"])
def test_first_launch_to_local_model(desktop, response):
    launch, _, _ = desktop
    requests = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, result):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())

        def do_GET(self):
            requests.append((self.path, self.headers.get("Authorization"), self.headers.get("Content-Length")))
            self.respond({"data": [{"id": "local-test"}]})

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, self.headers.get("Authorization"), data))
            release.wait(5)
            args = {"text": "The draft is open.\nReview the title, then press Ctrl+S to save."}
            fn = {"name": response, "arguments": json.dumps(args) if response == "reply" else "{}"}
            self.respond({"choices": [{"message": {"tool_calls": [{"function": fn}]}}]})

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            bar = launch()
            snap(bar, "welcome")
            assert not bar.cloud.isChecked()
            click(bar.try_local)
            assert "Notepad" in bar.status.text()
            click(bar.access)
            assert bar.drawer.isVisible() and bar.section == 0
            bar.vendor.setFocus()
            QTest.keyClick(bar.vendor, Qt.Key_Home)
            for _ in range(bar.vendor.findData("Ollama")):
                QTest.keyClick(bar.vendor, Qt.Key_Down)
            assert bar.find_models.isVisible() and not bar.port.isVisible()
            click(bar.advanced)
            bar.port.setValue(server.server_port)
            click(bar.find_models)
            for _ in range(200):
                if bar.choices.isVisible():
                    break
                QTest.qWait(10)
            assert bar.choices.isVisible()
            QTest.keyClick(bar.choices, Qt.Key_Down)
            assert bar.model.text() == "local-test"
            assert requests == [("/v1/models", None, None)]
            assert not bar.cloud.isChecked() and bar.configured_planner() is None
            click(bar.controls_only)
            click(bar.cloud)
            snap(bar, "local-model")
            click(bar.done_btn)
            QTest.keyClicks(bar.goal, "Check my draft")
            QTest.keyClick(bar.goal, Qt.Key_Return)
            assert bar.compact.isVisible()
            for _ in range(200):
                if len(requests) == 2:
                    break
                QTest.qWait(10)
            assert len(requests) == 2, bar.status.text()
            bar.sync_controls()
            snap(bar, "working")
            assert bar.compact.halt.isVisible()
            path, auth, data = requests[-1]
            assert path == "/v1/chat/completions" and auth is None
            assert data["model"] == "local-test" and "image_url" not in json.dumps(data)
            assert any(t["function"]["name"] == "reply" for t in data["tools"])
            release.set()
            for _ in range(300):
                if not bar.busy():
                    break
                QTest.qWait(10)
            settle()
            assert not bar.busy()
            bar.sync_controls()
            if response == "reply":
                assert bar.sidebar.isVisible() and bar.compact.isVisible()
                transcript = bar.sidebar.view.toPlainText()
                assert "Check my draft" in transcript and "Review the title" in transcript
                assert "Model reply" in transcript and "Planning" in transcript
                assert "Review the title" not in str(bar.voice.speech.say.call_args_list)
                snap(bar.sidebar, "conversation")
                click(bar.sidebar.dismiss)
                assert not bar.sidebar.isVisible()
                bar.compact.orb.customContextMenuRequested.emit(QPoint())
                assert bar.sidebar.isVisible()
                click(bar.sidebar.clear_btn)
                assert not bar.sidebar.view.toPlainText()
            else:
                assert "Planner finished" in bar.status.text(), bar.status.text()
            bar.close()
            second = launch()
            assert not second.cloud.isChecked() and second.configured_planner() is None
            assert not second.sidebar.entries
        finally:
            release.set()
            server.shutdown()
            thread.join(2)


def test_sidebar_stop_private_draft_and_literal_text(desktop):
    launch, binding, helper = desktop
    bar = launch()
    bar.goal.setText("unsent private draft")
    bar.instructions.setText("session instructions")
    bar.status.setText("Heard · private input")
    click(bar.side_btn)
    assert not bar.sidebar.view.toPlainText()
    bar.voice.received.emit("skyfall hide conversation", 1.0, 2)
    assert not bar.sidebar.isVisible()
    bar.voice.received.emit("skyfall show conversation", 1.0, 3)
    assert bar.sidebar.isVisible()
    bar.sidebar.add("Model reply", "<img src=never> & literal")
    assert "<img src=never>" in bar.sidebar.view.toPlainText()
    bar.worker = Mock()
    bar.worker.is_alive.return_value = True
    bar.surface = helper
    bar.engine = runtime.Engine(helper, [binding], Mock())
    bar.sync_controls()
    click(bar.sidebar.stop_btn)
    helper.close.assert_called_once()
    assert helper.cancelled.is_set()
    assert not bar.cloud.isChecked()
    assert "Stopped" in bar.sidebar.view.toPlainText()


@pytest.mark.parametrize("reason", ["update", "stop", "mouse", "access"])
def test_stale_sidebar_text_does_not_open(desktop, reason):
    launch, binding, helper = desktop
    bar = launch()
    bar.engine = engine = runtime.Engine(helper, [binding], Mock())
    bar.cloud.setChecked(True)
    result = Future()
    request = (engine, binding, [0, 0, 800, 600], "reply", {"text": "stale reply"})
    if reason == "update":
        engine.updates.put("new request")
    elif reason == "stop":
        helper.cancelled.set()
    elif reason == "access":
        bar.cloud.setChecked(False)
    else:
        helper.mouse_moved.return_value = True
    bar.render_overlay(result, request)
    assert isinstance(result.exception(), RuntimeError)
    assert not bar.sidebar.isVisible() and not bar.sidebar.entries
    helper.ask.assert_not_called()


def test_shortcut_toggle_and_registration_failure(desktop, monkeypatch):
    launch, _, _ = desktop
    bar = launch()
    user = Mock()
    monkeypatch.setattr(window.ctypes.windll, "user32", user)
    bar.register_shortcut(1)
    assert bar.hotkey == "Ctrl+Shift+Space"
    message = window.MSG(message=0x0312, wParam=window.HOTKEY_ID)
    for compact in (True, False):
        assert bar.nativeEvent(b"windows_generic_MSG", ctypes.addressof(message)) == (True, 0)
        assert bar.compact.isVisible() is compact
    user.RegisterHotKey.return_value = False
    bar.register_shortcut(2)
    user.UnregisterHotKey.assert_called_once()
    assert bar.hotkey == "Off" and "unavailable" in bar.status.text()


def test_natural_voice_draft_needs_explicit_send(desktop, monkeypatch):
    launch, _, helper = desktop
    bar = launch()
    bar.home()
    monkeypatch.setattr(control.gui, "GetForegroundWindow", lambda: int(bar.winId()))
    start = Mock()
    monkeypatch.setattr(bar, "start", start)
    bar.voice.received.emit("summarize the document", 1, 2)
    assert not bar.goal.text()
    bar.voice.held.emit("summarize the document", .9, 3)
    assert bar.goal.text() == "summarize the document"
    assert "Connect AI" in bar.status.text()
    assert not bar.cloud.isChecked()
    bar.voice.held.emit("rewrite my notes", .9, 4)
    assert bar.goal.text() == "summarize the document"
    bar.goal.clear()
    bar.vendor.setCurrentIndex(bar.vendor.findData("NVIDIA"))
    bar.cloud.setChecked(True)
    bar.collapse()
    bar.voice.received.emit("sky fall explain this screen", .92, 5)
    assert bar.goal.isVisible() and bar.goal.text() == "explain this screen"
    assert "Enter" in bar.status.text()
    start.assert_not_called()
    helper.ask.assert_not_called()
    QTest.keyClick(bar.goal, Qt.Key_Return)
    start.assert_called_once_with("run")
    bar.goal.clear()
    bar.voice.continuous = True
    bar.voice.received.emit("private conversation", .98, 6)
    assert not bar.goal.text()
    bar.voice.held.emit("help", .95, 7)
    assert bar.examples.isVisible() and not bar.goal.text()


def test_hold_to_talk_in_wake_mode(desktop):
    launch, _, helper = desktop
    bar = launch()
    bar.home()
    speech = bar.voice.speech
    speech.level = 78
    bar.sync_controls()
    assert bar.meter.isVisible() and bar.meter.value() == 78
    assert bar.talk_btn.isVisible()
    QTest.mousePress(bar.talk_btn, Qt.LeftButton)
    speech.set_ptt.assert_called_with(True)
    QTest.mouseRelease(bar.talk_btn, Qt.LeftButton)
    speech.set_ptt.assert_called_with(False)
    bar.voice.received.emit("help", 1, 1)
    assert not bar.examples.isVisible()
    for text in ("", "help"):
        bar.voice.held.emit(text, .25, 2)
        assert "Didn't catch" in bar.status.text() and not bar.examples.isVisible()
    bar.voice.held.emit("help", .99, 3)
    assert bar.examples.isVisible() and speech.mode == "wake"
    bar.home()
    speech.mode = "muted"
    bar.sync_controls()
    bar.voice.held.emit("help", 1, 4)
    assert not bar.examples.isVisible() and not bar.talk_btn.isVisible() and bar.meter.value() == 0
    assert not bar.cloud.isChecked()
    helper.ask.assert_not_called()


def test_voice_help_and_visible_help_work_without_access(desktop):
    launch, _, helper = desktop
    bar = launch()
    bar.finish("Starting voice · Wait for the greeting to finish.")
    bar.voice.speech.say.assert_not_called()
    click(bar.more_btn)
    click(bar.help_btn)
    assert bar.examples.isVisible()
    click(bar.welcome.findChild(QPushButton, "close"))
    click(bar.minimize)
    bar.voice.received.emit("skyfall help", 0.3, 1)
    assert bar.compact.isVisible()
    bar.voice.received.emit("skyfall help", 0.95, 2)
    snap(bar, "help")
    assert bar.examples.isVisible() and "List windows" in bar.examples.text()
    assert "Skyfall list windows" in bar.voice.speech.say.call_args.args[0]
    assert not bar.cloud.isChecked()
    helper.ask.assert_not_called()


def test_intro_navigation_and_error_recovery(desktop):
    launch, _, _ = desktop
    bar = launch()
    click(bar.welcome.findChild(QPushButton, "close"))
    bar.finish("Listening locally. Say Skyfall help.")
    snap(bar, "expanded")
    # Offscreen Qt uses a square fallback glyph per character on Windows.
    if QApplication.platformName() == "windows":
        assert bar.goal.width() > bar.goal.fontMetrics().horizontalAdvance(bar.goal.placeholderText())
    click(bar.minimize)
    snap(bar, "compact")
    click(bar.compact.orb)
    QTest.keyClick(bar.goal, Qt.Key_Return)
    snap(bar, "error")
    assert "Describe" in bar.status.text()
    click(bar.more_btn)
    snap(bar,"tools")
    click(bar.ink_btn)
    snap(bar, "ink")
    assert bar.draw_btn.isVisible()
    click(bar.back_btn)
    click(bar.target_badge)
    assert bar.targets.isVisible()
    bar.close()
    second = launch()
    assert not second.welcome.isVisible()
    click(second.more_btn)
    click(second.voice_btn)
    assert second.listening.isVisible()
    click(next(b for b in second.findChildren(QPushButton) if b.text() == "Show getting started"))
    assert second.welcome.isVisible()


def test_credential_status_and_detect_never_leak_or_grant_access(desktop, monkeypatch):
    from skyfall.desktop import setup

    launch, _, helper = desktop
    secret = "AIzaSyFixtureSecretNeverShow1234567890"
    nv_wrong = "nvapi-fixture-wrong-prefix-never-show"
    assert setup.credential_status("Gemini", "model/Gemini", "GEMINI_API_KEY", lambda _: "bad", session_key=True) == "session"
    assert setup.credential_status("Gemini", "model/Gemini", "GEMINI_API_KEY", lambda _: secret) == "ready_saved"
    assert setup.credential_status("Gemini", "model/Gemini", "GEMINI_API_KEY", lambda _: nv_wrong) == "mismatch"
    assert setup.credential_status("Gemini", "model/Gemini", "GEMINI_API_KEY", lambda _: "has spaces") == "invalid"
    assert setup.credential_status("Gemini", "model/Gemini", "GEMINI_API_KEY", lambda _: "") == "missing"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    not_found = window.pywintypes.error(1168, "CredRead", "not found")
    assert setup.credential_status("Gemini", "model/Gemini", "GEMINI_API_KEY", Mock(side_effect=not_found)) == "ready_env"
    assert setup.credential_status("Gemini", "model/Gemini", "GEMINI_API_KEY", Mock(side_effect=OSError("locked"))) == "unavailable"

    monkeypatch.setattr(window, "vault", Mock(return_value=nv_wrong))
    monkeypatch.setenv("NVIDIA_API_KEY", nv_wrong)
    bar = launch()
    bar.saved_keys.clear()
    bar.detect_credentials()
    assert bar.key_states["Gemini"] == "mismatch"
    assert not bar.saved_keys
    assert not bar.cloud.isChecked() and bar.configured_planner() is None
    click(bar.access)
    bar.vendor.setCurrentIndex(bar.vendor.findData("Gemini"))
    assert "Wrong key" in bar.key_btn.text()
    assert bar.remove_key_btn.isVisible()
    for text in (bar.provider_hint.text(), bar.key_btn.text(), bar.status.text(), bar.sidebar.view.toPlainText()):
        assert nv_wrong not in text and secret not in text
    helper.ask.assert_not_called()


def test_saved_keys_mismatch_and_env_mismatch_blocked(desktop, monkeypatch):
    launch, _, helper = desktop
    stored = {"model/Gemini": "nvapi-fixture-wrong"}
    monkeypatch.setattr(window, "vault", lambda name, val=None: stored.__setitem__(name, val) if val is not None else stored[name])
    bar = launch()
    click(bar.access)
    bar.vendor.setCurrentIndex(bar.vendor.findData("Gemini"))
    click(bar.cloud)
    click(bar.done_btn)
    assert not bar.cloud.isChecked()
    assert "model/Gemini" not in bar.saved_keys
    assert bar.key_states["Gemini"] == "mismatch"
    assert bar.remove_key_btn.isVisible()
    assert "another service" in bar.status.text()

    stored["model/Gemini"] = "fixture-valid-gemini-key"
    click(bar.cloud)
    click(bar.done_btn)
    assert "model/Gemini" in bar.saved_keys
    assert bar.configured_planner().provider == "Gemini"

    bar.close()
    monkeypatch.setattr(window, "vault", Mock(side_effect=window.pywintypes.error(1168, "CredRead", "not found")))
    monkeypatch.setenv("GEMINI_API_KEY", "nvapi-fixture-env-wrong")
    second = launch()
    click(second.access)
    second.vendor.setCurrentIndex(second.vendor.findData("Gemini"))
    click(second.cloud)
    assert not second.cloud.isChecked()
    assert "another service" in second.status.text()
    second.cloud.setChecked(True)
    second.complete_setup()
    assert not second.cloud.isChecked()
    assert second.configured_planner() is None
    helper.ask.assert_not_called()


def test_minimal_two_band_idle_and_collapsed_advanced(desktop):
    launch, _, _ = desktop
    bar = launch()
    click(bar.welcome.findChild(QPushButton, "close"))
    bar.finish("Listening locally. Say Skyfall help.")
    settle()
    assert not bar.status_row.isVisible()
    assert not bar.review_each.isChecked()
    assert bar.badge._state == "idle"
    bar.voice.speech.level = 65
    bar.sync_controls()
    assert bar.badge._state == "listening"
    assert bar.meter.value() == 65
    bar.voice.paused = True
    bar.sync_controls()
    assert bar.badge._state == "paused"
    bar.voice.paused = False
    bar.status.setText("Check failed", error=True)
    settle()
    assert bar.status_row.isVisible()
    bar.sync_controls()
    assert bar.badge._state == "error"
    bar.status.setText("Listening locally. Say Skyfall help.")
    settle()
    assert not bar.status_row.isVisible()
    bar.guide.mark([0, 0], [30, 30, 120, 50], "invoke")
    settle()
    assert bar.status_row.isVisible()
    bar.clear_btn.click()
    settle()
    assert not bar.status_row.isVisible()

    click(bar.access)
    assert not bar.advanced_box.isVisible()
    assert not bar.review_each.isChecked()
    assert not hasattr(bar, "catalog_btn")
    assert not hasattr(bar, "probe_btn")
    assert not hasattr(bar, "mic_test")
    click(bar.advanced)
    assert bar.advanced_box.isVisible()

    bar.collapse()
    settle()
    assert bar.compact.orb.isVisible()
    assert bar.width() < 300


@pytest.mark.parametrize("choice", ["reject", "mask", "revoke"])
def test_review_before_send(desktop, monkeypatch, choice):
    import io

    from PIL import Image

    launch, _, helper = desktop
    bar = launch()
    bar.vendor.setCurrentIndex(bar.vendor.findData("Gemini"))
    bar.review_each.setChecked(True)
    bar.cloud.setChecked(True)
    image = io.BytesIO()
    Image.new("RGB", (400, 200), "white").save(image, "JPEG")
    obs = {"region": [0,0,400,200], "image": image.getvalue(),
             "nodes":[{"id":1,"role":50004,"focus":True,"name":"fixture-private","value":"draft-value",
                       "rect":[0,0,400,200]}]}
    monkeypatch.setattr(runtime.Engine, "observe", lambda *args: obs)
    choose = Mock(return_value=("finish", {}))
    monkeypatch.setattr(window.Planner, "choose", choose)
    bar.goal.setText("Test preview")
    bar.start("run")
    for _ in range(100):
        if bar.review_panel:
            break
        QTest.qWait(10)
    panel = bar.review_panel
    assert panel and "fixture-private" in panel.details.toPlainText()
    choose.assert_not_called()
    if choice == "mask":
        canvas = panel.canvas
        center = canvas.rect().center()
        QTest.mousePress(canvas, Qt.LeftButton, pos=center-QPoint(50,50))
        QTest.mouseRelease(canvas, Qt.LeftButton, pos=center+QPoint(50,50))
        assert "fixture-private" not in panel.details.toPlainText()
        assert "draft-value" not in panel.details.toPlainText()
        snap(panel, "review")
        click(panel.send)
    elif choice == "reject":
        panel.reject()
    else:
        bar.cloud.setChecked(False)
        panel.send.click()
        assert bar.engine.paused.is_set()
        assert bar.review_panel is None
        choose.assert_not_called()
        bar.stop()
    for _ in range(200):
        if not bar.busy():
            break
        QTest.qWait(10)
    assert not bar.busy()
    if choice == "mask":
        choose.assert_called_once()
        outgoing = choose.call_args.args[1]
        masked = Image.open(io.BytesIO(outgoing["image"]))
        assert masked.getpixel((200,100)) == (0,0,0)
        assert outgoing["nodes"][0]["name"] == ""
        assert obs["nodes"][0]["name"] == "fixture-private"
    else:
        choose.assert_not_called()
    helper.ask.assert_not_called()
    settle()
    assert "fixture-private" not in json.dumps(bar.history.entries)
    assert "Test preview" not in json.dumps(bar.history.entries)


def test_practice_lifecycle(desktop, monkeypatch, tmp_path):
    from skyfall.desktop.practice import GREETING

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    launch, _, helper = desktop
    bar = launch()
    bar.open_practice()
    p = bar.practice
    t = p.target
    click(p.preview_btn)
    assert not p.plan.isEnabled()
    QTest.qWait(260)
    click(p.plan)
    assert not p.approve.isEnabled()
    click(p.cancel)
    assert not t.field.text()
    click(p.preview_btn)
    click(p.plan)
    click(p.reject)
    assert not t.field.text() and t.focusWidget() is not t.field
    click(p.preview_btn)
    click(p.plan)
    t.move(t.x()+10, t.y())
    click(p.approve)
    assert not t.field.text() and p.run is None
    click(p.preview_btn)
    click(p.plan)
    click(p.pause)
    assert not p.approve.isEnabled()
    click(p.plan)
    click(p.plan)
    click(p.approve)
    assert p.focused and not t.field.text(), p.message.text()
    click(p.plan)
    snap(p, "practice")
    click(p.approve)
    p.commit()
    assert t.field.text() == GREETING and not t.saved, p.message.text()
    snap(t, "verified-field")
    p.tabs.setCurrentIndex(2)
    p.compare.setChecked(True)
    snap(p, "artifacts")
    p.history.format.setCurrentIndex(1)
    data = p.history.preview.toPlainText()
    assert GREETING not in data
    assert json.loads(data)["steps"][-1]["verification"] == "Passed"
    assert len(list(tmp_path.rglob("*.json"))) >= 4
    assert not list(tmp_path.rglob("*.png"))
    assert not bar.cloud.isChecked()
    helper.ask.assert_not_called()
    p.close()


def test_practice_stale_gemini_result(desktop, monkeypatch, tmp_path):
    from skyfall.runtime import gemini

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    launch, _, _ = desktop
    bar = launch()
    bar.cloud.setChecked(True)
    bar.open_practice()
    p = bar.practice
    p.online.setChecked(True)
    click(p.cancel)
    click(p.preview_btn)
    old = p.generation
    bar.cloud.setChecked(False)
    QTest.qWait(250)
    assert not p.plan.isEnabled() and p.binding is None
    p.received(old, gemini.Step(action="click", target="field", x=.5, y=.5,
                               expected_change="Focus", reason="Test"), "")
    assert not p.run and not p.approve.isEnabled() and not p.target.field.text()
    p.close()


def test_nvidia_practice_uses_two_approved_steps(desktop, monkeypatch, tmp_path):
    import io
    import time

    from skyfall.desktop.practice import GREETING
    from skyfall.runtime import planner

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(window, "vault", Mock(return_value="fixture"))
    requests = []

    def respond(request, timeout):
        body = json.loads(request.data)
        requests.append(body)
        assert body["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
        assert body["messages"][1]["content"][1]["type"] == "image_url"
        op, args = ("focus", {"id": 1}) if len(requests) == 1 else ("set_text", {"id": 1, "text": GREETING})
        reply = {"choices": [{"message": {"tool_calls": [{
            "function": {"name": op, "arguments": json.dumps(args)}
        }]}}]}
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *args: Mock(open=respond))
    launch, _, helper = desktop
    bar = launch()
    bar.vendor.setCurrentIndex(bar.vendor.findData("NVIDIA"))
    bar.cloud.setChecked(True)
    bar.open_practice()
    p = bar.practice
    p.online.setChecked(True)
    click(p.cancel)
    click(p.preview_btn)
    QTest.qWait(260)
    for index in range(2):
        click(p.plan)
        for _ in range(500):
            if p.approve.isEnabled():
                break
            QTest.qWait(10)
            time.sleep(0.001)
        assert p.approve.isEnabled(), p.message.text()
        assert not p.target.field.text()
        click(p.approve)
        if index == 0:
            assert p.focused and not p.target.saved
    assert p.target.field.text() == GREETING and not p.target.saved
    assert "Passed" in p.message.text() and len(requests) == 2
    assert [step["verification"] for step in p.history.entries[p.last_id]["steps"]][-1] == "Passed"
    helper.ask.assert_not_called()
    p.close()


def test_interface_uses_valid_font_sizes(desktop, monkeypatch):
    from PySide6.QtCore import qInstallMessageHandler

    from skyfall.desktop.annotations import Note

    messages = []
    previous = qInstallMessageHandler(lambda kind, context, text: messages.append(text))
    try:
        launch, _, _ = desktop
        bar = launch()
        bar.settings()
        bar.sidebar.add("Skyfall", "A sample reply")
        bar.sidebar.add("Progress", "Step 1")
        note = Note("Sample", size=32)
        note.grab()
        note.close()
        bar.grab()
    finally:
        qInstallMessageHandler(previous)
    assert not [message for message in messages if "QFont::setPointSize" in message]


@pytest.mark.parametrize("size", [None, (430, 365), (390, 440)])
def test_destination_is_readable(desktop, monkeypatch, size):
    launch, _, _ = desktop
    bar = launch()
    if size:
        screen = Mock()
        screen.availableGeometry.return_value = QRect(0, 0, *size)
        monkeypatch.setattr(bar, "screen", lambda: screen)
    click(bar.access)
    bar.vendor.setCurrentIndex(bar.vendor.findData("Hosted compatible"))
    url = "https://models.example.test/v1/chat/completions"
    bar.endpoint.setText(url)
    bar.model.setText("open-model")
    bar.status.setText("Review access before starting a task.")
    snap(bar, "settings" if not size else f"settings-{size[0]}")
    if size:
        assert bar.height() <= size[1] and bar.width() <= size[0]
    for extra in ("", "W" * 190):
        full_url = url.replace("/v1/", f"/v1{extra}/")
        bar.endpoint.setText(full_url)
        settle()
        disclosure = bar.destination
        assert full_url in disclosure.text()
        assert "masked window images" in disclosure.text()
        assert disclosure.document().size().height() <= disclosure.viewport().height()
        assert disclosure.verticalScrollBar().maximum() == 0
        assert disclosure.horizontalScrollBar().maximum() == 0
        assert disclosure.geometry().bottom() < bar.cloud.y()
        if QApplication.platformName() == "windows":
            assert bar.cloud.width() >= bar.cloud.sizeHint().width()
        assert bar.cloud.mapTo(bar.pages[0], bar.cloud.rect().bottomLeft()).y() < bar.done_btn.y()
        bar.resize(bar.width(), min(350, bar.height()))
        settle()
        bar.scroll.ensureWidgetVisible(bar.cloud, 0, 10)
        settle()
        rect = QRect(bar.cloud.mapTo(bar.scroll.viewport(), QPoint()), bar.cloud.size())
        assert bar.scroll.viewport().rect().contains(rect)
        if extra:
            snap(bar, "long-consent-" + str(bar.width()))
        assert not bar.cloud.isChecked()
        click(bar.cloud)
        assert bar.cloud.isChecked()
    click(bar.advanced)
    click(bar.controls_only)
    assert not bar.cloud.isChecked() and "no images" in bar.destination.text()


def test_cursor_is_visual_and_superseded_events_are_dropped(desktop):
    launch, binding, helper = desktop
    bar = launch()
    bar.engine = engine = runtime.Engine(helper, [binding], Mock())
    bar.surface = helper
    before = QCursor.pos()
    bar.indicated.emit(engine, binding, 0, (230, 180))
    snap(bar.pointer, "cursor")
    assert bar.pointer.isVisible()
    assert bar.pointer.windowFlags() & Qt.WindowTransparentForInput
    assert bar.pointer.windowFlags() & Qt.WindowDoesNotAcceptFocus
    assert QCursor.pos() == before
    helper.ask.assert_not_called()
    engine.updates.put("different target")
    bar.sync_controls()
    assert not bar.pointer.isVisible()
    engine.steering.begin()
    bar.indicated.emit(engine, binding, 0, (220, 150))
    assert not bar.pointer.isVisible()
    helper.mouse_moved.return_value = True
    bar.indicated.emit(engine, binding, 1, (220, 150))
    assert engine.paused.is_set() and not bar.pointer.isVisible()
    helper.mouse_moved.return_value = False
    engine.paused.clear()
    engine.steering.begin()
    bar.indicated.emit(engine, binding, 2, (220, 150))
    assert bar.pointer.isVisible()
    bar.stop()
    bar.indicated.emit(engine, binding, 2, (220, 150))
    assert not bar.pointer.isVisible()


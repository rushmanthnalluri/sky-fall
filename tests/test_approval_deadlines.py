"""Exercise approval timing without sleeping, speaking or sending desktop input."""

import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from skyfall.audio import commands, control
from skyfall.desktop import window


@pytest.fixture
def session(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = SimpleNamespace(now=100.0)
    clock.monotonic = lambda: clock.now
    for module in (commands, control, window):
        monkeypatch.setattr(module, "time", clock)
    monkeypatch.setattr(control, "QTimer", Mock())
    monkeypatch.setattr(control, "exclude_from_capture", lambda _: None)
    monkeypatch.setattr(control, "Speech", lambda *_: Mock(mode="wake"))
    bar = SimpleNamespace(worker=None, done=Mock(), status=Mock(), finish=Mock(), close=Mock())
    bar.voice = control.Control(bar)
    try:
        yield bar, clock
    finally:
        bar.voice.answer(False)
        app.processEvents()


def approve_button(voice):
    return next(b for b in voice.pending[1].findChildren(QPushButton) if b.text() == "Approve")


@pytest.mark.parametrize("reply", ["repeat", "read details"])
def test_repeat_replays_prompt_without_moving_deadline(session, reply):
    bar, clock = session
    state = [threading.Event(), False]
    bar.voice.ask("Editor\nDraft\nSend", state)
    clock.now += 25
    bar.voice.execute(reply, 1.0, clock.now)
    assert bar.voice.speech.say.call_count == 2
    assert bar.voice.pending[3] == 130.0
    clock.now += 5
    bar.voice.execute("repeat", 1.0, clock.now)
    assert bar.voice.pending is None and state[0].is_set() and not state[1]
    assert bar.voice.speech.say.call_count == 2


def test_late_button_does_not_quit_while_timer_is_queued(session):
    bar, clock = session
    bar.voice.execute("skyfall quit skyfall", 1.0, clock.now)
    clock.now += 30
    approve_button(bar.voice).click()
    assert bar.voice.pending is None
    bar.close.assert_not_called()


def test_old_button_and_timer_cannot_resolve_new_request(session):
    bar, _ = session
    bar.voice.ask("First", [threading.Event(), False])
    tick = control.QTimer.singleShot.call_args.args[-1]
    button = approve_button(bar.voice)
    bar.voice.answer(False)
    state = [threading.Event(), False]
    bar.voice.ask("Second", state)
    tick()
    button.click()
    assert not state[0].is_set()
    approve_button(bar.voice).click()
    assert state[0].is_set() and state[1]


def test_countdown_uses_elapsed_time_and_denies_on_expiry(session):
    bar, clock = session
    state = [threading.Event(), False]
    bar.voice.ask("Editor", state)
    heading = bar.voice.pending[1].findChild(QLabel, "heading")
    assert "(30 s)" in heading.text()
    clock.now += 24.5
    control.QTimer.singleShot.call_args.args[-1]()
    assert "(6 s)" in heading.text()
    clock.now += 5.5
    control.QTimer.singleShot.call_args.args[-1]()
    assert state[0].is_set() and not state[1] and bar.voice.pending is None


@pytest.mark.parametrize("delivery_delay", [20, 31])
def test_worker_deadline_includes_queued_delivery(session, delivery_delay):
    bar, clock = session

    def deliver(*args):
        clock.now += delivery_delay
        window.Bar.confirm(bar, *args)
        if bar.voice.pending:
            assert bar.voice.pending[3] == 130.0
            approve_button(bar.voice).click()

    bar.consent = SimpleNamespace(emit=deliver)
    assert window.Bar.approve(bar, "Editor\nDraft\nSend") is (delivery_delay < 30)
    assert bar.voice.speech.say.call_count == int(delivery_delay < 30)

"""Run the voice command workers against synthetic windows and controls."""

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from skyfall.audio import control


@pytest.fixture
def desktop(monkeypatch):
    binding = {"hwnd": 10, "pid": 42, "started": 100}
    node = {"id": 1, "name": "Save", "role": 50000, "aid": "save", "rect": [10, 20, 30, 40]}
    screen = SimpleNamespace(binding=binding, title="Draft", nodes=[node])
    engine = Mock(paused=threading.Event())
    engine.observe.side_effect = lambda b: {"nodes": screen.nodes}
    monkeypatch.setattr(control, "Engine", lambda *_: engine)
    monkeypatch.setattr(control, "Surface", MagicMock)
    monkeypatch.setattr(control, "Speech", lambda *_: Mock(mode="wake"))
    monkeypatch.setattr(control, "windows", lambda: {binding["hwnd"]: (binding, "editor.exe")})
    monkeypatch.setattr(control, "gui", SimpleNamespace(
        GetForegroundWindow=lambda: binding["hwnd"], GetWindowText=lambda _: screen.title,
    ))
    bar = SimpleNamespace(worker=None, status=Mock(), done=Mock(), approve=Mock())
    voice = control.Control(bar)

    def say(command):
        bar.done.reset_mock()
        voice.execute("skyfall " + command, 1.0, 0)
        bar.worker.join(timeout=2)
        assert not bar.worker.is_alive()
        bar.done.emit.assert_called_once()
        return bar.done.emit.call_args.args[0]

    screen.say = say
    screen.perform = engine.perform
    screen.observe = engine.observe
    return screen


@pytest.mark.parametrize("prompt", ["list controls", "click save"])
@pytest.mark.parametrize("change", ["window", "restart", "title", "position", "sensitive"])
def test_numbered_click_rechecks_the_displayed_choice(desktop, prompt, change):
    if prompt == "click save":
        desktop.nodes[0]["name"] = "Save document"
        desktop.nodes.append(dict(desktop.nodes[0], id=2, name="Save copy"))
    assert "1 Save" in desktop.say(prompt)
    if change == "window":
        desktop.binding["hwnd"] += 1
    elif change == "restart":
        desktop.binding["started"] += 1
    elif change == "title":
        desktop.title = "Other document"
    elif change == "position":
        desktop.nodes[0]["rect"][0] += 20
    else:
        desktop.nodes[0]["password"] = True
    assert "list controls" in desktop.say("click one").lower()
    desktop.perform.assert_not_called()
    assert "list controls" in desktop.say("click two").lower()
    desktop.perform.assert_not_called()


def test_ambiguous_labels_only_offer_readable_announced_choices(desktop):
    desktop.nodes = [dict(desktop.nodes[0], id=i, name=f"Save item {i}") for i in range(1, 8)]
    desktop.nodes[0]["password"] = True
    prompt = desktop.say("click save")
    assert "Save item 1" not in prompt
    assert "1 Save item 2" in prompt and "5 Save item 6" in prompt
    assert "list controls" in desktop.say("click six").lower()
    desktop.perform.assert_not_called()
    assert desktop.say("click one") == "Action verified"
    assert desktop.perform.call_args.args[2:4] == ("invoke", {"id": 2})


def test_failed_refresh_discards_previous_numbers(desktop):
    assert "1 Save" in desktop.say("list controls")
    desktop.observe.side_effect = [RuntimeError("Window unavailable"), {"nodes": desktop.nodes}]
    assert "Window unavailable" in desktop.say("list controls")
    assert "list controls" in desktop.say("click one").lower()
    desktop.perform.assert_not_called()


def test_ten_long_labels_fit_in_readback_and_resolve_against_fresh_nodes(desktop):
    desktop.nodes = [dict(desktop.nodes[0], id=i, name=f"Document {i} " + "x" * 40) for i in range(1, 11)]
    readback = desktop.say("list controls")
    assert "10 Document 10" in readback and len(readback) <= 280
    desktop.nodes = [dict(node, focus=True) for node in desktop.nodes]
    assert desktop.say("click ten") == "Action verified"
    assert desktop.perform.call_args.args[2:4] == ("invoke", {"id": 10})

import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import win32event
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from skyfall.audio import control
from skyfall.desktop import window
from skyfall.runtime import engine as runtime
from skyfall.runtime.engine import Steering
from skyfall.runtime.surface import Surface


@pytest.mark.parametrize("source", ["voice", "keyboard", "resume", "guarded_resume", "mouse_resume"])
def test_run_to_orb_and_replan(monkeypatch, source):
    app = QApplication.instance() or QApplication([])
    binding = {"hwnd": 1}
    target = (binding, "test.exe")
    ready, release = threading.Event(), threading.Event()
    planner = Mock()
    requests = []

    def choose(task, obs):
        requests.append(task["request"])
        if len(requests) == 1:
            ready.set()
            assert release.wait(5)
            return "invoke", {"id": 1}
        return "finish", {}

    planner.choose = choose
    helper = Mock(cancelled=threading.Event())
    movement = win32event.CreateEvent(None, False, False, None)
    helper.movement = movement
    helper.mouse_moved = lambda: Surface.mouse_moved(helper)
    helper.__enter__ = Mock(return_value=helper)
    helper.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(window, "Surface", lambda **kwargs: helper)
    monkeypatch.setattr(window, "Planner", lambda *args, **kwargs: planner)
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    monkeypatch.setattr(window.Bar, "selected", lambda self: [target])
    monkeypatch.setattr(runtime, "guard", lambda b: None)
    monkeypatch.setattr(runtime, "identity", lambda h: target)
    monkeypatch.setattr(runtime, "excluded", lambda app: False)
    monkeypatch.setattr(runtime.Engine, "observe", lambda self, b: {"nodes": []})
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    bar = window.Bar()
    try:
        bar.show()
        bar.speed.setCurrentText("Fast")
        bar.instructions.setText("Prefer keyboard")
        bar.goal.setText("first request")
        bar.run_btn.click()
        assert "allow cloud" in bar.status.text() and not requests
        # Exercise the original session-consent run while the UI thread is blocked.
        bar.review_each.setChecked(False)
        bar.cloud.setChecked(True)
        bar.run_btn.click()
        assert ready.wait(2)
        app.processEvents()
        assert bar.compact.isVisible() and bar.compact.halt.isVisible()
        if source == "mouse_resume":
            win32event.SetEvent(movement)
            bar.sync_controls()
            assert bar.voice.paused and bar.engine.paused.is_set()
            assert "Mouse takeover" in bar.status.text()
            assert bar.compact.isVisible()
        bar.compact.orb.click()
        assert bar.engine.paused.is_set()
        QTest.keyClicks(bar.goal, "new direction")
        assert bar.resume_btn.isVisible() and bar.voice.paused
        if source == "guarded_resume":
            bar.cloud.setChecked(False)
            bar.voice.handle("skyfall resume", 1, 0)
            assert "Allow cloud" in bar.status.text() and bar.engine.paused.is_set()
            assert bar.goal.text() == "new direction" and bar.resume_btn.isVisible()
            bar.cloud.setChecked(True)
            approval = [threading.Event(), False]
            bar.voice.ask("Test\nWindow\nAction", approval)
            bar.voice.handle("skyfall resume", 1, 0)
            assert "approval" in bar.status.text()
            assert not approval[0].is_set() and bar.voice.pending
            assert bar.engine.paused.is_set() and bar.voice.paused
            assert bar.goal.text() == "new direction" and bar.resume_btn.isVisible()
            bar.voice.answer(False)
        if source.endswith("resume"):
            bar.voice.handle("skyfall resume", 1, 0)
            assert not bar.voice.paused and not bar.engine.paused.is_set()
            assert not bar.goal.text()
            assert bar.resume_btn.isHidden() and bar.compact.isVisible()
            assert not bar.engine.updates.pending
        else:
            bar.cloud.setChecked(False)
            bar.run_btn.click()
            assert "Allow cloud" in bar.status.text() and bar.engine.paused.is_set()
            bar.cloud.setChecked(True)
            if source == "keyboard":
                QTest.keyClick(bar.goal, Qt.Key_Return)
            else:
                bar.voice.execute("skyfall update new direction", 1, 0)
        release.set()
        bar.worker.join(2)
        app.processEvents()
        bar.sync_controls()
        assert not bar.busy() and not bar.compact.halt.isVisible()
        assert len(requests) == 2 and "Prefer keyboard" in requests[0]
        if source.endswith("resume"):
            assert requests[1] == requests[0]
        else:
            assert "new direction" in requests[1]
        assert "Planner finished" in bar.status.text()
        helper.ask.assert_not_called()
    finally:
        release.set()
        bar.stop()
        if bar.worker:
            bar.worker.join(2)
        bar.close()
        app.processEvents()


@pytest.mark.parametrize("mode", ["guide", "local", "replay"])
def test_other_modes_keep_voice_pause_resume(monkeypatch, mode):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    try:
        bar.show()
        bar.worker = SimpleNamespace(is_alive=lambda: True)
        bar.engine = SimpleNamespace(paused=threading.Event())
        bar.task_mode = mode
        bar.goal.setText("keep this draft")
        bar.voice.handle("skyfall pause", 1, 0)
        assert bar.voice.paused and bar.engine.paused.is_set()
        bar.voice.handle("skyfall resume", 1, 0)
        assert not bar.voice.paused and not bar.engine.paused.is_set()
        assert bar.goal.text() == "keep this draft" and bar.shell.isVisible()
        assert bar.status.text() == "Resumed"
    finally:
        bar.close()
        app.processEvents()


def test_bar_startup_and_controls(monkeypatch):
    app = QApplication.instance() or QApplication([])
    speech = Mock(mode="wake")
    speech.set_mode.side_effect = lambda mode: setattr(speech, "mode", mode)
    monkeypatch.setattr(control, "Speech", lambda *args: speech)
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(control, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    try:
        bar.show()
        app.processEvents()
        assert bar.shell.isVisible() and bar.poll_timer.isActive()
        assert bar.status.text().startswith("Starting")
        bar.goal.returnPressed.emit()
        assert "Describe" in bar.status.text()
        bar.goal.setText("list windows")
        bar.more_btn.click()
        bar.local_btn.click()
        bar.run_btn.click()
        assert bar.status.text() == "No windows"
        assert not bar.cloud.isChecked()
        bar.mic_btn.click()
        assert speech.mode == "muted"
        bar.mic_btn.click()
        assert speech.mode == "wake"
        bar.settings()
        assert bar.drawer.isVisible() and bar.speed.currentText() == "Balanced"
        bar.collapse()
        app.processEvents()
        assert bar.compact.orb.isVisible() and not bar.shell.isVisible()
        assert bar.width() < 300
        bar.compact.orb.click()
        assert bar.shell.isVisible()
        bar.guide.mark([0, 0], [30, 30, 120, 50], "invoke")
        assert bar.clear_btn.isVisible()
        bar.clear_btn.click()
        assert not bar.guide.isVisible()
        steering = Steering()
        bar.engine = SimpleNamespace(paused=steering, updates=steering)
        bar.worker = SimpleNamespace(is_alive=lambda: True)
        bar.task_mode = "run"
        bar.cloud.setChecked(True)
        bar.goal.setText("change course")
        bar.goal.textEdited.emit(bar.goal.text())
        assert steering.is_set()
        bar.run_btn.click()
        assert steering.begin() == (True, ["change course"])
        assert bar.compact.halt.isVisible()
        bar.compact.halt.click()
        assert bar.status.text() == "Stopped"
    finally:
        bar.close()
        app.processEvents()


def test_draw_pin_hover_remove_and_clear(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    marks = bar.annotations
    layer = marks.placement
    try:
        bar.show()
        QTest.mouseClick(bar.draw_btn, Qt.LeftButton)
        app.processEvents()
        assert layer.isVisible()
        QTest.mousePress(layer, Qt.LeftButton, pos=QPoint(40, 60))
        QTest.mouseMove(layer, QPoint(95, 120))
        QTest.mouseRelease(layer, Qt.LeftButton, pos=QPoint(170, 70))
        app.processEvents()
        assert not layer.isVisible()
        (stroke,) = marks.items
        assert stroke.isVisible() and stroke.windowFlags() & Qt.WindowTransparentForInput
        assert len(stroke.points) >= 3
        assert stroke.grab().toImage().pixelColor(stroke.points[1]).alpha() > 0
        bar.goal.setText("Check <amount> before submitting")
        QTest.mouseClick(bar.note_btn, Qt.LeftButton)
        QTest.mouseClick(layer, Qt.LeftButton, pos=QPoint(300, 210))
        app.processEvents()
        note = marks.items[1]
        assert note.isVisible() and note.text() == bar.goal.text()
        assert note.textFormat() == Qt.PlainText
        assert note.windowFlags() & Qt.WindowTransparentForInput
        bar.guide.mark([0, 0], [10, 10, 22, 22], "click")
        bar.guide.timer.timeout.emit()
        assert note.isVisible() and stroke.isVisible()
        marks.hover(stroke.geometry().center())
        assert marks.close.isVisible()
        marks.hover(marks.close.geometry().center())
        QTest.mouseClick(marks.close, Qt.LeftButton)
        assert marks.items == [note] and not stroke.isVisible()
        bar.collapse()
        bar.expand()
        assert note.isVisible()
        bar.voice.handle("skyfall clear annotations", 1, 0)
        assert not marks.items and not marks.close.isVisible()
        assert not marks.timer.isActive() and not bar.clear_btn.isVisible()
        bar.voice.handle("skyfall draw", 1, 0)
        assert layer.isVisible()
        QTest.keyClick(layer, Qt.Key_Escape)
        assert not layer.isVisible() and not marks.items
        bar.voice.handle("skyfall pin note review", 1, 0)
        QTest.mouseClick(layer, Qt.RightButton)
        assert not layer.isVisible() and not marks.items
    finally:
        bar.close()
        app.processEvents()


@pytest.mark.parametrize("style", ["Pen", "Marker"])
@pytest.mark.parametrize("length,eraser", [(60, 12), (2, 4)])
def test_restyle_fragment_widens_without_restoring_gap_or_sibling(monkeypatch, style, length, eraser):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    marks = bar.annotations
    binding = {"hwnd": 1}
    region = [0, 0, 450, 300]

    def alpha(item, x, y):
        local = item.mapFromGlobal(QPoint(x, y))
        return item.grab().toImage().pixelColor(local).alpha() if item.rect().contains(local) else 0

    try:
        bar.show()
        marks.render(
            binding,
            region,
            "draw_stroke",
            {"points": [{"x": 60, "y": 100}, {"x": 260, "y": 100}], "width": 2},
        )
        marks.render(
            binding,
            region,
            "erase_path",
            {"points": [{"x": 160, "y": 100 - length}, {"x": 160, "y": 100 + length}], "width": eraser},
        )
        left, right = marks.items
        original = right.geometry()
        assert alpha(left, 95, 107) == 0
        bar.ink_style.setCurrentText(style)
        bar.ink_width.setCurrentText("24 px")
        bar.select_btn.click()
        QTest.mouseClick(marks.placement, Qt.LeftButton, pos=QPoint(95, 100))
        app.processEvents()
        assert alpha(left, 95, 107) > 0 and left.hit(QPoint(95, 107))
        assert alpha(left, 52, 100) > 0 and left.hit(QPoint(52, 100))
        assert alpha(left, 49, 111) == 0 and not left.hit(QPoint(49, 111))
        assert alpha(left, 95, 116) == 0
        assert all(alpha(left, x, y) == 0 for x in range(161 - eraser // 2, 180) for y in (93, 100, 107))
        assert all(not left.hit(QPoint(x, y)) for x in (160, 164, 168) for y in (93, 100, 107))
        assert right.geometry() == original and alpha(right, 215, 107) == 0
        assert marks.generated == {right: binding}
        marks.render(binding, region, "clear_annotations", {})
        assert marks.items == [left] and left.isVisible()
        assert not left.hit(QPoint(165, 100))
    finally:
        bar.close()
        app.processEvents()


@pytest.mark.parametrize("style", ["Pen", "Marker"])
def test_widen_partially_erased_dot(monkeypatch, style):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    marks = bar.annotations

    def painted(item, pos):
        local = item.mapFromGlobal(pos)
        return item.rect().contains(local) and item.grab().toImage().pixelColor(local).alpha() > 0

    try:
        bar.show()
        bar.ink_width.setCurrentText("8 px")
        bar.draw_btn.click()
        QTest.mouseClick(marks.placement, Qt.LeftButton, pos=QPoint(160, 120))
        (original,) = marks.items
        assert len(original.points) == 1
        bar.ink_width.setCurrentText("4 px")
        bar.erase_btn.click()
        QTest.mousePress(marks.placement, Qt.LeftButton, pos=QPoint(160, 115))
        QTest.mouseRelease(marks.placement, Qt.LeftButton, pos=QPoint(160, 125))
        left, right = marks.items
        assert not painted(left, QPoint(151, 120))
        assert painted(right, QPoint(163, 120))
        before = right.geometry()
        bar.ink_style.setCurrentText(style)
        bar.ink_width.setCurrentText("24 px")
        bar.select_btn.click()
        QTest.mouseClick(marks.placement, Qt.LeftButton, pos=QPoint(157, 120))
        app.processEvents()
        assert painted(left, QPoint(151, 120)) and left.hit(QPoint(151, 120))
        for point in (QPoint(160, 120), QPoint(160, 111), QPoint(163, 120), QPoint(169, 120)):
            assert not painted(left, point) and not left.hit(point)
        assert right.geometry() == before and not marks.generated
        assert painted(right, QPoint(163, 120))
        assert not painted(right, QPoint(169, 120))
        bar.voice.handle("skyfall clear assistant marks", 1, 0)
        assert marks.items == [left, right]
    finally:
        bar.close()
        app.processEvents()


def test_manual_group_and_independent_sweep_fragments(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    marks = bar.annotations
    layer = marks.placement

    def drag(start, end):
        QTest.mousePress(layer, Qt.LeftButton, pos=start)
        QTest.mouseMove(layer, (start + end) / 2)
        QTest.mouseRelease(layer, Qt.LeftButton, pos=end)
        app.processEvents()

    try:
        bar.show()
        bar.draw_btn.click()
        drag(QPoint(60, 100), QPoint(260, 100))
        bar.ink_width.setCurrentText("16 px")
        bar.erase_btn.click()
        drag(QPoint(160, 50), QPoint(160, 150))
        left, right = marks.items
        assert not marks.generated and not layer.isVisible()
        original = right.geometry()
        bar.select_btn.click()
        drag(QPoint(90, 100), QPoint(90, 140))
        assert right.geometry() == original and left.hit(QPoint(90, 140))
        bar.group_btn.click()
        drag(QPoint(40, 70), QPoint(290, 170))
        assert marks.selection == [left, right] and layer.isVisible()
        drag(QPoint(100, 115), QPoint(120, 135))
        assert not marks.selection and not layer.isVisible()
        assert right.geometry() == original.translated(20, 20) and left.hit(QPoint(110, 160))
        bar.group_btn.click()
        drag(QPoint(45, 70), QPoint(320, 190))
        corner = layer.group_box.bottomRight()
        previous = left.width()
        drag(corner, corner + QPoint(80, 30))
        assert left.width() > previous and right.width() > original.width()
        bar.group_btn.click()
        drag(QPoint(1, 1), QPoint(450, 300))
        QTest.keyClick(layer, Qt.Key_Escape)
        assert not marks.selection and not layer.isVisible()
        bar.erase_btn.click()
        QTest.mouseClick(layer, Qt.LeftButton, pos=left.geometry().center())
        assert marks.items == [right]
    finally:
        bar.close()
        app.processEvents()


def test_marker_restyle_move_edit_erase_and_clear_scopes(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    marks = bar.annotations
    layer = marks.placement
    try:
        bar.show()
        bar.ink_style.setCurrentText("Marker")
        bar.ink_style.activated.emit(1)
        bar.ink_color.setCurrentText("Red")
        bar.draw_btn.click()
        QTest.mousePress(layer, Qt.LeftButton, pos=QPoint(70, 150))
        QTest.mouseRelease(layer, Qt.LeftButton, pos=QPoint(210, 150))
        stroke = marks.items[0]
        assert stroke.ink == ("red", 16, "marker")
        pixel = stroke.grab().toImage().pixelColor(stroke.rect().center())
        assert 0 < pixel.alpha() < 200 and pixel.red() > pixel.blue()
        bar.ink_style.setCurrentText("Pen")
        bar.ink_width.setCurrentText("8 px")
        bar.ink_color.setCurrentText("Green")
        bar.select_btn.click()
        QTest.mouseClick(layer, Qt.LeftButton, pos=QPoint(130, 150))
        assert stroke.ink == ("green", 8, "pen")
        before = stroke.pos()
        bar.select_btn.click()
        QTest.mousePress(layer, Qt.LeftButton, pos=QPoint(130, 150))
        QTest.mouseRelease(layer, Qt.LeftButton, pos=QPoint(150, 190))
        assert stroke.pos() == before + QPoint(20, 40)
        bar.erase_btn.click()
        QTest.mouseClick(layer, Qt.LeftButton, pos=QPoint(150, 190))
        assert not marks.items
        bar.goal.setText("manual")
        bar.note_btn.click()
        QTest.mouseClick(layer, Qt.LeftButton, pos=QPoint(70, 100))
        note = marks.items[0]
        monkeypatch.setattr(window.QInputDialog, "getText", lambda *args, **kwargs: ("edited", True))
        bar.select_btn.click()
        QTest.mouseClick(layer, Qt.LeftButton, pos=QPoint(80, 110))
        assert note.text() == "edited" and note.color == "green"
        for hwnd in (1, 2):
            marks.render(
                {"hwnd": hwnd}, [0, 0, 400, 400], "place_label", {"x": 220, "y": 200, "text": "one"}
            )
        marks.render({"hwnd": 1}, [0, 0, 400, 400], "clear_annotations", {})
        assert len(marks.items) == 2 and list(marks.generated.values()) == [{"hwnd": 2}]
        bar.voice.handle("skyfall clear assistant marks", 1, 0)
        assert marks.items == [note]
        bar.guide.mark([0, 0], [60, 60, 40, 40], "click")
        bar.clear_btn.click()
        assert not marks.items and not bar.guide.isVisible()
    finally:
        bar.close()
        app.processEvents()


@pytest.mark.parametrize("signal", ["enter", "click"])
@pytest.mark.parametrize(
    "case, message",
    [
        ("empty", "Enter an update"),
        ("local", "Only a running cloud task"),
        ("disabled", "Allow cloud access"),
        ("pending", "Resolve the approval"),
        ("starting", "Only a running cloud task"),
    ],
)
def test_busy_submissions_and_recovery(monkeypatch, signal, case, message):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    bar = window.Bar()
    steering = Steering()
    engine = SimpleNamespace(paused=steering, updates=steering)
    try:
        bar.show()
        bar.worker = SimpleNamespace(is_alive=lambda: True)
        bar.engine = None if case == "starting" else engine
        bar.task_mode = "local" if case == "local" else "run"
        bar.cloud.setChecked(case != "disabled")
        bar.goal.setFocus()
        bar.sync_controls()
        app.processEvents()
        draft = "   " if case == "empty" else "new direction"
        QTest.keyClicks(bar.goal, draft)
        if case == "pending":
            bar.voice.pending = object()

        def submit():
            if signal == "enter":
                QTest.keyClick(bar.goal, Qt.Key_Return)
            else:
                QTest.mouseClick(bar.run_btn, Qt.LeftButton)
            app.processEvents()

        submit()
        assert bar.status.isVisible() and message in bar.status.text()
        assert bar.goal.text() == draft
        assert not steering.pending
        if case in ("local", "starting"):
            assert not steering.is_set()
        else:
            assert steering.is_set() and bar.resume_btn.isVisible()
        bar.voice.pending = None
        bar.cloud.setChecked(True)
        bar.task_mode = "run"
        bar.engine = engine
        if case == "empty":
            bar.resume_btn.click()
            assert steering.begin() == (True, [])
        else:
            submit()
            assert steering.begin() == (True, [draft])
        assert not bar.voice.paused and not bar.goal.text()
        assert bar.compact.isVisible() and not bar.resume_btn.isVisible()
    finally:
        bar.voice.pending = None
        bar.close()
        app.processEvents()

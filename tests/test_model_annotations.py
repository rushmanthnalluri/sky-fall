import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, Mock

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from skyfall.audio import control
from skyfall.desktop import window
from skyfall.desktop.annotations import Annotations, Note, Stroke
from skyfall.desktop.overlay import Guide
from skyfall.runtime import engine, planner


@pytest.mark.parametrize("text", ["Review <total> & tax", "Skyfall ·  Keep this"])
def test_exact_label_edit_and_ownership(monkeypatch, text):
    app = QApplication.instance() or QApplication([])
    marks = Annotations(Guide())
    binding = {"hwnd": 7}
    region = [0, 0, 600, 500]
    manual = Note(text)
    try:
        manual.move(10, 280)
        marks.add(manual)
        marks.render(binding, region, "place_label", {"x": 50, "y": 50, "text": text})
        label = marks.items[-1]
        app.processEvents()
        assert label.text() == text == manual.text()
        assert label.grab().toImage() == manual.grab().toImage()
        assert label in marks.generated and manual not in marks.generated
        edit = Mock(side_effect=[("", False), ("Edited · " + text, True)])
        monkeypatch.setattr(window.QInputDialog, "getText", edit)
        for accepted in (False, True):
            marks.begin(label.screen(), mode="select")
            pos = marks.placement.mapFromGlobal(label.geometry().center())
            QTest.mouseClick(marks.placement, Qt.LeftButton, pos=pos)
            assert edit.call_args.kwargs["text"] == text
            assert (label in marks.generated) is not accepted
        assert label.text() == "Edited · " + text
        marks.render(binding, region, "place_label", {"x": 10, "y": 150, "text": text})
        marks.render(binding, region, "clear_annotations", {})
        assert marks.items == [manual, label] and manual.text() == text
        marks.render(binding, region, "clear_annotations", {"scope": "screen"})
        assert not marks.items
    finally:
        marks.clear()
        app.processEvents()


def test_independent_text_and_card_colors():
    app = QApplication.instance() or QApplication([])
    marks = Annotations(Guide())
    try:
        args = {"x": 25, "y": 50, "text": "Test", "size": 30, "text_color": "white", "background_color": "black"}
        planner.validate("place_label", args)
        marks.render({"hwnd": 1}, [0, 0, 550, 400], "place_label", args)
        app.processEvents()
        card = marks.items[0]
        image = card.grab().toImage()
        assert image.pixelColor(8, 12).name() == "#141414"
        assert any(image.pixelColor(x, y).name() == "#ffffff"
                   for x in range(8, image.width()-8) for y in range(8, image.height()-8))
        with pytest.raises(ValueError):
            planner.validate("place_label", dict(args, text_color="url(invalid)"))
    finally:
        marks.clear()
        app.processEvents()


def test_label_background_and_size_render():
    app = QApplication.instance() or QApplication([])
    marks = Annotations(Guide())
    try:
        for bg, size in [(True, 15), (False, 32)]:
            args = {"x": 25, "y": 50, "text": "Label", "size": size, "background": bg, "color": "red"}
            planner.validate("place_label", args)
            marks.render({"hwnd": 1}, [0, 0, 550, 400], "place_label", args)
        app.processEvents()
        card, text = marks.items
        assert card.grab().toImage().pixelColor(8, 12).alpha() > 0
        pixels = text.grab().toImage()
        assert pixels.pixelColor(8, 12).alpha() == 0
        assert text.font().pointSizeF() > card.font().pointSizeF() > 0
        assert any(
            pixels.pixelColor(x, y).alpha() > 0
            for x in range(pixels.width())
            for y in range(pixels.height())
        )
    finally:
        marks.clear()
        app.processEvents()


def test_sweep_splits_visible_ink_and_transform_keeps_gap():
    app = QApplication.instance() or QApplication([])
    marks = Annotations(Guide())
    binding = {"hwnd": 1}
    region = [0, 0, 500, 400]

    def run(op, **args):
        planner.validate(op, args)
        return marks.render(binding, region, op, args)

    def points(*xy):
        return [{"x": x, "y": y} for x, y in xy]

    def alpha(item, x, y):
        image = item.grab().toImage()
        local = item.mapFromGlobal(QPoint(x, y))
        if not item.rect().contains(local):
            return 0
        return image.pixelColor(local).alpha()

    try:
        run("draw_stroke", points=points((60, 100), (260, 100)))
        stroke = marks.items[0]
        app.processEvents()
        assert alpha(stroke, 160, 100) > 0
        run("erase_path", points=points((160, 60), (160, 140)), width=20)
        left, right = marks.items
        assert all(
            alpha(piece, 160, 100) == 0 and not piece.hit(QPoint(160, 100)) for piece in (left, right)
        )
        assert alpha(left, 80, 100) > 0 and alpha(right, 230, 100) > 0
        run("place_label", x=50, y=160, text="Note")
        note = marks.items[2]
        assert run(
            "select_outline", points=points((10, 20), (490, 20), (490, 385), (10, 385), (10, 20))
        ) == {"selected": 3}
        original = [w.geometry() for w in marks.items]
        with pytest.raises(RuntimeError):
            run("transform_selection", dx=0, dy=240, width_percent=100, height_percent=100)
        assert [w.geometry() for w in marks.items] == original
        with pytest.raises(RuntimeError):
            marks.render({"hwnd": 2}, region, "transform_selection", {})
        assert run("transform_selection", dx=20, dy=30, width_percent=125, height_percent=100) == {
            "transformed": 3
        }
        assert not marks.selection
        assert all(alpha(piece, 208, 130) == 0 for piece in (left, right))
        assert alpha(left, 120, 130) > 0 and alpha(right, 300, 130) > 0
        assert note.width() > original[2].width()
        assert run("erase_path", points=points((90, 195), (130, 210)), width=10) == {"erased": 1}
        assert marks.items == [left, right]
        before = right.geometry()
        assert run(
            "select_outline", points=points((40, 100), (200, 100), (200, 160), (40, 160), (40, 100))
        ) == {"selected": 1}
        run("transform_selection", dx=0, dy=30, width_percent=100, height_percent=100, color="purple")
        assert left.ink[0] == "purple" and right.ink[0] == "blue" and right.geometry() == before
        run("erase_path", points=points((20, 130), (440, 130)), width=24)
        assert marks.items == [left]
        run("erase_path", points=points((20, 160), (440, 160)), width=24)
        assert not marks.items
    finally:
        marks.clear()
        app.processEvents()


@pytest.mark.parametrize("interrupt", ["queued", "update", "stop", "movement"])
@pytest.mark.parametrize(
    "op,args",
    [
        ("draw_stroke", {"points": [{"x": 20, "y": 30}, {"x": 90, "y": 110}]}),
        ("place_label", {"x": 40, "y": 50, "text": "stale"}),
        ("clear_annotations", {}),
        ("clear_annotations", {"scope": "screen"}),
        ("erase_path", {"points": [{"x": 20, "y": 10}, {"x": 80, "y": 90}]}),
        (
            "select_outline",
            {"points": [{"x": x, "y": y} for x, y in [(0, 0), (200, 0), (200, 200), (0, 0)]]},
        ),
        ("transform_selection", {"dx": 3, "dy": 0, "width_percent": 120, "height_percent": 100}),
    ],
)
def test_queued_overlay_superseded_before_commit(monkeypatch, interrupt, op, args):
    app = QApplication.instance() or QApplication([])
    binding = {"hwnd": 123}
    region = [10, 10, 400, 300]
    moved = threading.Event()
    helper = Mock(cancelled=threading.Event(), mouse_moved=moved.is_set)
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    monkeypatch.setattr(engine, "identity", lambda h: (binding, "fixture.exe"))
    monkeypatch.setattr(engine, "excluded", lambda app: False)
    bar = window.Bar()
    worker = bar.engine = engine.Engine(helper, [binding], Mock())
    queued = threading.Event()
    bar.overlay_request.connect(lambda *_: queued.set(), Qt.DirectConnection)
    marks = bar.annotations
    marks.render(binding, region, "place_label", {"x": 30, "y": 40, "text": "keep"})
    original = marks.items.copy()
    render = Mock(wraps=marks.render)
    monkeypatch.setattr(marks, "render", render)

    def guard(_binding):
        # The GUI has passed its early check. Interrupt before it can paint.
        if interrupt == "movement":
            moved.set()
        elif interrupt == "stop":
            helper.cancelled.set()
        elif interrupt == "update":
            worker.updates.put("changed during foreground validation")

    monkeypatch.setattr(window, "guard", guard)
    try:
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(bar.annotate, worker, binding, region, op, args)
            assert queued.wait(2) and not result.done()
            assert not worker.steering.lock.locked()
            if interrupt == "queued":
                worker.updates.put("changed while waiting for Qt")
            app.processEvents()
            with pytest.raises(RuntimeError if interrupt == "stop" else engine.Replan):
                result.result(timeout=2)
        render.assert_not_called()
        assert marks.items == original and original[0].isVisible()
        helper.ask.assert_not_called()
    finally:
        bar.close()
        app.processEvents()


@pytest.mark.parametrize("provider", ["Gemini", "OpenAI"])
@pytest.mark.parametrize("mode", ["guide", "run"])
@pytest.mark.parametrize("scope", ["assistant", "screen"])
def test_provider_calls_render_and_clear_marks(monkeypatch, provider, mode, scope):
    app = QApplication.instance() or QApplication([])
    binding = {"hwnd": 123}
    target = binding, "fixture.exe"
    helper = MagicMock()
    helper.__enter__.return_value = helper
    helper.cancelled.is_set.return_value = False
    helper.mouse_moved.return_value = False
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window, "Surface", lambda **kwargs: helper)
    monkeypatch.setattr(window, "windows", dict)
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    monkeypatch.setattr(window.Bar, "selected", lambda self: [target])
    monkeypatch.setattr(window, "guard", lambda b: None)
    monkeypatch.setattr(engine, "guard", lambda b: None)
    monkeypatch.setattr(engine, "identity", lambda h: target)
    monkeypatch.setattr(engine, "excluded", lambda app: False)
    from PIL import Image

    image = io.BytesIO()
    Image.new("RGB", (500, 350), "orange").save(image, "JPEG")
    monkeypatch.setattr(
        engine.Engine,
        "observe",
        lambda self, b: {"region": [50, 60, 500, 350], "image": image.getvalue(), "nodes": []},
    )
    monkeypatch.setattr(window, "vault", Mock(return_value="test-only"))
    monkeypatch.setattr(planner, "vault", Mock(return_value="test-only"))
    perform = Mock(side_effect=AssertionError("Unexpected desktop input"))
    monkeypatch.setattr(engine.Engine, "perform", perform)
    monkeypatch.setenv(provider.upper() + "_API_KEY", "test-only")
    stroke = {"points": [{"x": 20, "y": 30}, {"x": 65, "y": 90}, {"x": 120, "y": 70}]}
    label = {"x": 140, "y": 130, "text": "Review <total>"}
    if scope == "screen":
        stroke.update(color="green", width=16, style="marker")
        label.update(color="purple", size=20, background=False)
    calls = iter(
        [
            ("draw_stroke", stroke),
            ("place_label", label),
            ("list_annotations", {}),
            ("erase_path", {"points": [{"x": 65, "y": 5}, {"x": 65, "y": 120}], "width": 14}),
            (
                "select_outline",
                {"points": [{"x": x, "y": y} for x, y in [(1, 1), (495, 1), (495, 345), (1, 345), (1, 1)]]},
            ),
            (
                "transform_selection",
                {"dx": 20, "dy": 10, "width_percent": 80, "height_percent": 75, "color": "red"},
            ),
            ("clear_annotations", {"scope": scope}),
            ("finish", {}),
        ]
    )
    received = []

    def respond(request, timeout):
        payload = json.loads(request.data)
        if provider == "Gemini":
            tools = payload["tools"][0]["functionDeclarations"]
            prompt = payload["contents"][0]["parts"][0]["text"]
        else:
            tools = [tool["function"] for tool in payload["tools"]]
            prompt = payload["messages"][1]["content"][0]["text"]
        assert set(planner.ANNOTATIONS) <= {t["name"] for t in tools}
        key = "parametersJsonSchema" if provider == "Gemini" else "parameters"
        fields = next(t for t in tools if t["name"] == "draw_stroke")[key]["properties"]
        assert fields["points"]["items"]["required"] == ["x", "y"]
        received.append(json.loads(prompt)["goal"])
        op, args = next(calls)
        if provider == "Gemini":
            part = {"functionCall": {"name": op, "args": args}}
            response = {"candidates": [{"content": {"parts": [part]}}]}
        else:
            call = {"function": {"name": op, "arguments": json.dumps(args)}}
            response = {"choices": [{"message": {"tool_calls": [call]}}]}
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *args: Mock(open=respond))
    bar = window.Bar()
    snapshots = []
    marks = bar.annotations
    render = marks.render

    def capture(*args):
        feedback = render(*args)
        snapshots.append(
            [
                (
                    type(w),
                    w.geometry(),
                    w.text() if isinstance(w, Note) else "",
                    bool(w.windowFlags() & Qt.WindowTransparentForInput),
                    w.ink if isinstance(w, Stroke) else w.color,
                    (w.font_size, w.background) if isinstance(w, Note) else None,
                )
                for w in marks.items
            ]
        )
        return feedback

    monkeypatch.setattr(marks, "render", capture)
    try:
        bar.show()
        bar.goal.setText("manual note")
        bar.note_btn.click()
        QTest.mouseClick(marks.placement, Qt.LeftButton, pos=QPoint(10, 220))
        manual = marks.items[0]
        bar.vendor.setCurrentIndex(bar.vendor.findData(provider))
        bar.model.setText("fixture-model")
        bar.speed.setCurrentText("Fast")
        bar.review_each.setChecked(provider == "Gemini")
        bar.cloud.setChecked(True)
        bar.goal.setText(
            "Draw, label, then clear "
            + ("all marks on this screen" if scope == "screen" else "assistant marks")
        )
        bar.start(mode)
        deadline = time.monotonic() + 4
        reviews = 0
        while bar.busy() and time.monotonic() < deadline:
            QTest.qWait(10)
            if bar.review_panel:
                assert "Draw, label" in bar.review_panel.details.toPlainText()
                bar.review_panel.send.click()
                reviews += 1
        app.processEvents()
        assert reviews == (len(received) if provider == "Gemini" else 0)
        assert not bar.busy() and "Planner finished" in bar.status.text(), bar.status.text()
        assert [len(items) for items in snapshots] == [2, 3, 3, 4, 4, 4, 0 if scope == "screen" else 1]
        assert snapshots[0][1][0] is Stroke
        scale = bar.screen().devicePixelRatio()
        width = round(stroke.get("width", 4) / scale)
        pad = width // 2 + 3
        assert snapshots[0][1][1].topLeft() == QPoint(round(70 / scale) - pad, round(90 / scale) - pad)
        assert snapshots[0][1][4] == (stroke.get("color", "blue"), width, stroke.get("style", "pen"))
        assert snapshots[1][2][4] == label.get("color", "yellow")
        assert (
            snapshots[1][2][5] == (round(20 / scale), False)
            if scope == "screen"
            else snapshots[1][2][5] == (15, True)
        )
        assert snapshots[1][2][1].topLeft() == QPoint(round(190 / scale), round(190 / scale))
        assert snapshots[1][2][2] == label["text"]
        assert all(item[3] for item in snapshots[1])
        if scope == "screen":
            assert not marks.items
        else:
            assert marks.items == [manual] and manual.isVisible()
        assert not marks.placement.isVisible()
        assert received[-1]["mode"] == mode
        progress = received[-1]["progress"]
        assert {step[0] for step in progress} == set(planner.ANNOTATIONS)
        assert [m["kind"] for m in progress[2][-1]] == ["stroke", "label"]
        assert progress[3][-1] == {"erased": 1}
        assert progress[4][-1] == {"selected": 3}
        assert progress[5][-1] == {"transformed": 3}
        assert snapshots[5][1][4][0] == "red"
        assert snapshots[5][3][4] == "red"
        assert snapshots[5][3][1].width() < snapshots[1][2][1].width()
        assert snapshots[5][1][1].left() > snapshots[1][1][1].left()
        assert snapshots[5][0] == snapshots[0][0]
        helper.ask.assert_not_called()
        perform.assert_not_called()
    finally:
        bar.close()
        app.processEvents()


@pytest.mark.parametrize(
    "op,args",
    [
        ("draw_stroke", {"points": [{"x": 0, "y": 1}]}),
        ("draw_stroke", {"points": [{"x": 0, "y": 1}] * 129}),
        ("draw_stroke", {"points": [{"x": True, "y": 1}] * 2}),
        ("draw_stroke", {"points": [{"x": 1, "y": 1, "button": "left"}] * 2}),
        ("place_label", {"x": -1, "y": 10, "text": "outside"}),
        ("place_label", {"x": 2, "y": 10, "text": "a" * 241}),
        ("place_label", {"x": 2, "y": 10, "text": "a\nclick"}),
        ("clear_annotations", {"all": True}),
        ("clear_annotations", {"scope": "everywhere"}),
        ("place_label", {"x": 0, "y": 1, "text": "x", "background": 1}),
        ("place_label", {"x": 0, "y": 1, "text": "x", "size": 65}),
        ("place_label", {"x": 0, "y": 1, "text": "x", "size": True}),
        ("select_outline", {"points": [{"x": x, "y": y} for x, y in [(0, 0), (20, 0), (20, 20)]]}),
        ("select_outline", {"points": [{"x": x, "y": 0} for x in (0, 10, 20, 0)]}),
        ("erase_path", {"points": [{"x": 0, "y": 1}, {"x": 20, "y": 1}], "width": 97}),
        ("transform_selection", {"dx": 0, "dy": 0, "width_percent": 401, "height_percent": 100}),
        ("transform_selection", {"dx": False, "dy": 0, "width_percent": 100, "height_percent": 100}),
        ("draw_stroke", {"points": [{"x": 1, "y": 1}] * 2, "width": 25}),
        ("draw_stroke", {"points": [{"x": 1, "y": 1}] * 2, "style": "unknown"}),
        ("place_label", {"x": 0, "y": 0, "text": "text", "color": "bad"}),
    ],
)
def test_invalid_annotations(op, args):
    with pytest.raises(ValueError):
        planner.validate(op, args)

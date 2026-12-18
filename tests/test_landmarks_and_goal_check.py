"""Offline tests for Set-of-Mark landmarks, drift invalidation, save-check, and area capture."""

from __future__ import annotations

import asyncio
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from skyfall.brain.goal_check import requires_save, visible_save_status
from skyfall.capture.landmarks import annotate_landmarks
from skyfall.desktop import session as desktop_session
from skyfall.desktop import wire
from skyfall.desktop.wire import map_widget_rect_to_display
from skyfall.elements import ElementStore
from skyfall.types import DisplayGeometry, Frame
from test_brain import DISPLAY, make


def _ui_frame_jpeg(width=640, height=360) -> bytes:
    img = Image.new("RGB", (width, height), "#f4f6fa")
    draw = ImageDraw.Draw(img)
    # Three distinct labeled controls with high-contrast text runs inside.
    for (x0, y0, x1, y1), fill, label in [
        ((40, 60, 180, 96), "#1b4d89", "Save Changes"),
        ((260, 60, 410, 96), "#2d6a4f", "Export File"),
        ((40, 180, 210, 216), "#7c2d12", "Open Settings"),
    ]:
        draw.rectangle((x0, y0, x1, y1), fill=fill)
        draw.text((x0 + 14, y0 + 12), label, fill="#ffffff")
    buf = BytesIO()
    img.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def test_landmarks_detect_buttons_preserve_size_and_skip_blank():
    raw = _ui_frame_jpeg()
    result = annotate_landmarks(raw, outline=True)
    assert result is not None
    assert len(result.points) >= 2
    assert (result.width, result.height) == (640, 360)
    with Image.open(BytesIO(result.jpeg)) as im:
        assert im.size == (640, 360)
    assert result.resolve(1) == (result.points[0].x, result.points[0].y)
    assert result.resolve(999) is None
    assert "[01] @(" in result.summary()

    # Pure-Pillow fallback without NumPy produces identical landmark coordinates.
    from skyfall.capture import landmarks as lm_mod

    orig_np = lm_mod.np
    lm_mod.np = None
    try:
        pillow_only = annotate_landmarks(raw)
        assert pillow_only is not None and pillow_only.points == result.points
    finally:
        lm_mod.np = orig_np

    blank_buf = BytesIO()
    Image.new("RGB", (320, 200), "#10141c").save(blank_buf, "JPEG")
    assert annotate_landmarks(blank_buf.getvalue()) is None


def test_brain_turn_uses_landmarks_when_enabled_and_skips_if_held():
    raw = _ui_frame_jpeg()
    captured_contexts = []
    captured_images = []
    brain, provider, _, _ = make('done "clicked"\n', use_landmarks=True, verify_done=False)
    orig_stream = provider.stream

    async def recording_stream(messages, images=(), max_tokens=600):
        captured_contexts.append(messages[-1].content)
        captured_images.append(list(images))
        async for chunk in orig_stream(messages, images=images, max_tokens=max_tokens):
            yield chunk

    provider.stream = recording_stream
    brain.ring.push(Frame(raw, 640, 360, brain.clock.now(), seq=5, display=DISPLAY))
    result = asyncio.run(brain.run("Click the first control"))
    assert result.status == "done"
    assert "Visual landmarks" in captured_contexts[0]
    assert captured_images[0][-1].jpeg != raw


def test_replan_watch_interrupts_on_foreground_and_display_drift():
    brain, _, _, _ = make('done "ok"\n')
    brain.task = "click Send"
    brain._plan_app = "com.example.mail"
    base = Frame(b"\xff\xd8base", 1280, 720, 0.5, seq=1, display=DISPLAY, changed=False)
    brain.ring.push(base, seq=1)

    front = ["com.example.mail"]

    async def fake_front():
        return front[0]

    brain.front_bundle = fake_front

    async def watch_front_drift():
        brain._last_dispatch_t = None
        req_t = brain.clock.now()
        task = asyncio.create_task(brain._replan_watch(req_t))
        await asyncio.sleep(0.05)
        front[0] = "com.other.terminal"
        await asyncio.wait_for(task, timeout=2.0)

    asyncio.run(watch_front_drift())
    assert brain.interrupted.is_set()
    assert any("Foreground app changed" in line for line in brain.feedback)

    # Display/size drift aborts even if frame pixels didn't mark changed=True.
    brain2, _, _, _ = make('done "ok"\n')
    brain2.task = "type note"
    brain2.ring.push(Frame(b"\xff\xd8a", 1280, 720, 0.5, seq=1, display=DISPLAY, meta={"display": 1}), seq=1)

    async def watch_display_drift():
        brain2._last_dispatch_t = None
        req_t = brain2.clock.now()
        task = asyncio.create_task(brain2._replan_watch(req_t))
        await asyncio.sleep(0.05)
        f2 = Frame(b"\xff\xd8b", 1920, 1080, req_t + 0.1, seq=2, display=DISPLAY, changed=False, meta={"display": 2})
        brain2.ring.push(f2, seq=2)
        await asyncio.wait_for(task, timeout=2.0)

    asyncio.run(watch_display_drift())
    assert brain2.interrupted.is_set()
    assert any("Display or active window changed" in line for line in brain2.feedback)


def test_goal_check_blocks_done_when_unsaved_then_allows_once_saved():
    assert requires_save("Save the report before closing")
    assert requires_save("Export draft to PDF")
    assert not requires_save("Scroll down twice")
    assert visible_save_status(["* report.txt — Modified"]) == "unsaved"
    assert visible_save_status(["All changes saved"]) == "saved"
    assert visible_save_status(["Close", "Settings"]) == "unknown"

    brain, provider, _, _ = make(
        'click 10 10\ndone "saved"\n', dry_run=False, verify_done=False, goal_check=True, max_turns=3
    )
    brain.elements = ElementStore()
    brain.elements.receive(
        {
            "table": "e1",
            "frame_seq": 1,
            "frame": [1280, 831],
            "elements": [
                {"n": 1, "role": "AXWindow", "title": "* notes.txt — Unsaved", "x": 0, "y": 0, "w": 600, "h": 40}
            ],
        }
    )

    turn_calls = [0]

    async def scripted_stream(messages, images=(), max_tokens=600):
        turn_calls[0] += 1
        if turn_calls[0] == 1:
            yield 'click 10 10\ndone "finished"\n'
        else:
            # Save succeeds before turn 2 finishes.
            brain.elements.receive(
                {
                    "table": "e2",
                    "frame_seq": 2,
                    "frame": [1280, 831],
                    "elements": [
                        {"n": 1, "role": "AXWindow", "title": "notes.txt — Saved", "x": 0, "y": 0, "w": 600, "h": 40}
                    ],
                }
            )
            yield 'done "verified saved"\n'

    provider.stream = scripted_stream
    result = asyncio.run(brain.run("Save the notes file"))
    assert result.status == "done"
    assert turn_calls[0] == 2


def test_area_mapping_crop_geometry_and_qt_picker(monkeypatch):
    screen = DisplayGeometry(1, 100, 50, 1000, 500, 1)
    assert map_widget_rect_to_display(10, 10, 20, 20, 500, 250, screen) is None
    # Dragging bottom-right to top-left normalizes cleanly on HiDPI/logical scaling.
    rect = map_widget_rect_to_display(300, 200, 100, 50, 500, 250, screen)
    assert rect == (300, 150, 400, 300)

    # Full display image 1000x500 -> crop (300, 150, 400, 300).
    img = Image.new("RGB", (1000, 500), "#102030")
    draw = ImageDraw.Draw(img)
    draw.rectangle((300, 150, 699, 449), fill="#dc2626")
    buf = BytesIO()
    img.save(buf, "JPEG", quality=95)
    cropped_bytes, geom = wire.crop_frame_to_area(buf.getvalue(), screen, rect)
    assert geom == DisplayGeometry(1, 300.0, 150.0, 400.0, 300.0, 1)
    with Image.open(BytesIO(cropped_bytes)) as cropped:
        assert cropped.size == (400, 300)
        r, g, b = cropped.getpixel((200, 150))
        assert r > 180 and g < 60

    with pytest.raises(ValueError, match="32x32"):
        desktop_session.Session(desktop_session.Config(), "fake:demo", "hi", 1, False, print, area=(0, 0, 10, 10))

    # Qt offscreen smoke if PySide6 is installed in this environment.
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from skyfall.desktop.overlay import AreaPicker

    if QApplication.instance() is None:
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    picker = AreaPicker()
    cancelled = []
    picker.cancelled.connect(lambda: cancelled.append(True))
    picker.cancel()
    app.processEvents()
    assert cancelled == [True]

"""Local postconditions. Only an acknowledgement or refusal crosses the wire."""

from dataclasses import dataclass
from hashlib import blake2s
from io import BytesIO

from PIL import Image


class Unchanged(RuntimeError):
    """A postcondition needs a fresh plan and confirmation."""


class Transition(Unchanged):
    """A click or shortcut moved to a new foreground window."""


@dataclass(frozen=True)
class Checkpoint:
    window: int
    focus: int
    rect: tuple
    element: tuple
    value: bytes | None
    pixels: bytes
    crop: tuple

    def changed(self, new, verb):
        if new.window != self.window:
            if new.window and verb in ("click", "double", "press"):
                raise Transition("The foreground window changed. Review the next step.")
            raise RuntimeError("The foreground window changed. Stopped before the next command.")
        if verb == "type":
            if new.focus != self.focus or new.element != self.element:
                raise RuntimeError("The field changed while typing. Check the app before retrying.")
            if self.value is not None:
                return new.value is not None and self.value != new.value
        return (self.focus, self.rect, self.element, self.value, self.pixels) != (
            new.focus,
            new.rect,
            new.element,
            new.value,
            new.pixels,
        )


def _point_crop(x: int, y: int, frame) -> tuple[int, int, int, int]:
    return (max(x - 100, 0), max(y - 50, 0), min(x + 100, frame.width), min(y + 50, frame.height))


def _rect_crop(
    rect, screen, frame, focus: int, window: int
) -> tuple[tuple[int, int, int, int] | None, tuple[int, int] | None]:
    rx0 = max(rect[0], screen.x)
    ry0 = max(rect[1], screen.y)
    rx1 = min(rect[2], screen.x + screen.width_pt)
    ry1 = min(rect[3], screen.y + screen.height_pt)
    if rx1 <= rx0 or ry1 <= ry0:
        return None, None
    if focus and (window >> 32) == focus and (rx1 - rx0 > 240 or ry1 - ry0 > 120):
        px0 = max(0, min(frame.width - 1, int((rx0 - screen.x) * frame.width / screen.width_pt)))
        py0 = max(0, min(frame.height - 1, int((ry0 - screen.y) * frame.height / screen.height_pt)))
        px1 = max(px0 + 1, min(frame.width, int((rx1 - screen.x) * frame.width / screen.width_pt)))
        py1 = max(py0 + 1, min(frame.height, int((ry1 - screen.y) * frame.height / screen.height_pt)))
        return (px0, py0, px1, py1), None
    cx = int((rx0 + rx1 - 2 * screen.x) * frame.width / (2 * screen.width_pt))
    cy = int((ry0 + ry1 - 2 * screen.y) * frame.height / (2 * screen.height_pt))
    return None, (cx, cy)


def checkpoint(frame, item, window, focus, rect, table, crop=None):
    point = item.get("target")
    node = next((e for e in (table or {}).get("elements", []) if e.get("n") == item.get("element", {}).get("n")), {})
    identity = tuple(node.get(k) for k in ("id", "role", "x", "y", "w", "h"))
    value = node.get("value")
    if value is not None:
        value = blake2s(value.encode()).digest()
    if crop is None:
        if point:
            x, y = point["x"], point["y"]
            if not (0 <= x < frame.width and 0 <= y < frame.height):
                raise RuntimeError("Target is outside the shared display.")
            if rect and not item.get("element") and focus and (window >> 32) == focus:
                crop, _ = _rect_crop(rect, frame.display, frame, focus, window)
            if crop is None:
                crop = _point_crop(x, y, frame)
        elif rect:
            crop, center = _rect_crop(rect, frame.display, frame, focus, window)
            if crop is None:
                if center is None:
                    raise RuntimeError("Target is outside the shared display.")
                crop = _point_crop(center[0], center[1], frame)
        else:
            raise RuntimeError("Cannot identify the focused control. No input sent.")
    with Image.open(BytesIO(frame.jpeg)) as im:
        size = (128, 64) if (crop[2] - crop[0] > 240 or crop[3] - crop[1] > 120) else (64, 32)
        area = im.crop(crop).convert("L").resize(size)
        digest = blake2s(area.tobytes()).digest()
    return Checkpoint(window, focus, rect, identity, value, digest, crop)

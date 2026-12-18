"""Input-transparent annotations and a separate, explicit approval surface."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import atan2, cos, pi, sin
import os
import sys
import threading
import time
import re

from PySide6.QtCore import Qt, QTimer, QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QTextDocument
from PySide6.QtWidgets import QApplication, QWidget, QPushButton, QLabel, QHBoxLayout

from ..draw import strip_links
from .wire import map_widget_rect_to_display


@dataclass
class Approval:
    text: str
    ready: threading.Event = field(default_factory=threading.Event)
    expires: float = field(default_factory=lambda: time.monotonic() + 30)
    allow: bool = False

    def decide(self, yes=False):
        if not self.ready.is_set():
            self.allow = yes is True and time.monotonic() < self.expires
            self.ready.set()


FLAGS = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.WindowDoesNotAcceptFocus
)


class Pill(QWidget):
    def __init__(self):
        super().__init__(None, FLAGS)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet(
            "QWidget {background:#15181f;color:white;font:14px 'Segoe UI'} QPushButton {background:#343945;border-radius:12px;padding:8px 12px} QPushButton#yes {background:#c9ebff;color:#0f2635}"
        )
        row = QHBoxLayout(self)
        self.text = QLabel()
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setWordWrap(True)
        self.text.setFixedWidth(315)
        row.addWidget(self.text)
        self.cancel = QPushButton("Cancel")
        self.now = QPushButton("Now")
        self.now.setObjectName("yes")
        for item in (self.cancel, self.now):
            item.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            item.setAutoDefault(False)
            row.addWidget(item)
        self.cancel.clicked.connect(lambda: self.finish(False))
        self.now.clicked.connect(lambda: self.finish(True))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.request = None

    def show_request(self, request):
        self.finish(False)
        if request.ready.is_set():
            return
        self.request = request
        self.now.setEnabled(False)
        self.tick()
        if not self.request:
            return
        self.adjustSize()
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        x = max(area.left() + 8, min(area.center().x() - self.width() // 2, area.right() - self.width() - 8))
        self.move(x, area.top() + 120)
        self.show()
        self.timer.start(150)

    def tick(self):
        r = self.request
        if r is None or r.ready.is_set() or time.monotonic() >= r.expires:
            self.finish(False)
            return
        seconds = r.expires - time.monotonic()
        self.now.setEnabled(seconds < 29.4)
        self.text.setText(r.text[:260] + ("…" if len(r.text) > 260 else ""))
        self.cancel.setText(f"Cancel  {int(seconds) + 1}s")

    def finish(self, yes):
        self.timer.stop()
        if self.request:
            self.request.decide(yes is True and self.now.isEnabled())
        self.request = None
        self.hide()

    def closeEvent(self, e):
        self.finish(False)
        e.accept()


def project(a, frame, origin, scale):
    d = frame.display
    sx, sy = d.width_pt / frame.width / scale, d.height_pt / frame.height / scale
    out = dict(a)
    for k in ("x", "x1", "x2", "y", "y1", "y2"):
        if k in a:
            out[k] = (
                (d.x - origin[0]) / scale + a[k] * sx if k.startswith("x") else (d.y - origin[1]) / scale + a[k] * sy
            )
    for k in ("w", "h", "r"):
        if k in a:
            out[k] = a[k] * (sy if k == "h" else sx)
    if "points" in a:
        out["points"] = [
            ((d.x - origin[0]) / scale + px * sx, (d.y - origin[1]) / scale + py * sy) for px, py in a["points"]
        ]
    if "moves" in a:
        out["moves"] = [(dx * sx, dy * sy) for dx, dy in a["moves"]]
    return out


def _resolve_element(verb, args, frame):
    el = args.get("element")
    if not verb.startswith("el_") or not isinstance(el, dict):
        return verb, args
    base = "point_at" if verb == "el_point" else verb[3:]
    out = {k: v for k, v in args.items() if k not in ("element", "el", "table")}
    cx, cy = el["x"] + el["w"] / 2, el["y"] + el["h"] / 2
    if base in ("box", "highlight", "ellipse"):
        out.update(x=el["x"], y=el["y"], w=el["w"], h=el["h"])
    elif base in ("circle", "step", "point_at"):
        out.update(x=cx, y=cy, r=max(14, min(el["w"], el["h"]) // 2 + 4))
    elif base == "arrow":
        x1 = cx - 56 if cx >= 70 else min(frame.width - 1, cx + 56)
        y1 = cy - 56 if cy >= 70 else min(frame.height - 1, cy + 56)
        out.update(x1=max(0, x1), y1=max(0, y1), x2=cx, y2=cy)
    elif base in ("label", "card", "answer"):
        out.update(x=el["x"], y=min(frame.height - 20, el["y"] + el["h"] + 8))
    return base, out


def _intersects(args, rect):
    x, y = args.get("x"), args.get("y")
    if x is None or y is None:
        x1, y1 = args.get("x1"), args.get("y1")
        if x1 is None or y1 is None:
            return False
        x2, y2 = args.get("x2", x1), args.get("y2", y1)
        return not (
            max(x1, x2) < rect[0]
            or min(x1, x2) > rect[0] + rect[2]
            or max(y1, y2) < rect[1]
            or min(y1, y2) > rect[1] + rect[3]
        )
    w, h = args.get("w", args.get("r", 20) * 2), args.get("h", args.get("r", 20) * 2)
    return not (x + w < rect[0] or x > rect[0] + rect[2] or y + h < rect[1] or y > rect[1] + rect[3])


def _screen_for_geometry(screen):
    if screen is None:
        return QApplication.primaryScreen()
    return next(
        (
            q
            for q in QApplication.screens()
            if abs(q.geometry().x() - screen.x) < 2 and abs(q.geometry().y() - screen.y) < 2
        ),
        None,
    )


class AreaPicker(QWidget):
    """Translucent full-display rubber-band selector for scoped screen sharing."""

    picked = Signal(object)
    cancelled = Signal()

    def __init__(self):
        super().__init__(
            None,
            Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._target_screen = None
        self._origin = None
        self._current = None
        self._hint = "Drag a screen area (at least 32x32 px) · Esc to cancel"

    def open_for(self, screen):
        self._target_screen = screen
        self._origin = None
        self._current = None
        self._hint = "Drag a screen area (at least 32x32 px) · Esc to cancel"
        output = _screen_for_geometry(screen)
        if output is None:
            screens = QApplication.screens()
            idx = getattr(screen, "display_id", 1) - 1
            output = screens[idx] if 0 <= idx < len(screens) else QApplication.primaryScreen()
        if output is not None:
            self.setGeometry(output.geometry())
        self.show()
        self.raise_()
        self.activateWindow()

    def cancel(self):
        self._origin = None
        self._current = None
        self.hide()
        self.cancelled.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancel()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position()
            self._current = event.position()
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self.cancel()

    def mouseMoveEvent(self, event):
        if self._origin is not None:
            self._current = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None:
            end = event.position()
            rect = map_widget_rect_to_display(
                self._origin.x(),
                self._origin.y(),
                end.x(),
                end.y(),
                self.width(),
                self.height(),
                self._target_screen,
            )
            self._origin = None
            self._current = None
            if rect is None:
                self._hint = "Select at least 32x32 px · Drag again or press Esc"
                self.update()
                return
            self.hide()
            self.picked.emit(rect)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setClipRect(self.rect())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(15, 22, 36, 95))
        if self._origin is not None and self._current is not None:
            x0 = min(self._origin.x(), self._current.x())
            y0 = min(self._origin.y(), self._current.y())
            w = abs(self._current.x() - self._origin.x())
            h = abs(self._current.y() - self._origin.y())
            box = QRectF(x0, y0, w, h)
            p.setBrush(QColor(116, 196, 255, 40))
            p.setPen(QPen(QColor("#74c4ff"), 2))
            p.drawRect(box)
            mapped = map_widget_rect_to_display(
                self._origin.x(),
                self._origin.y(),
                self._current.x(),
                self._current.y(),
                self.width(),
                self.height(),
                self._target_screen,
            )
            if mapped is not None:
                tag = f"{mapped[2]} × {mapped[3]}"
                p.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
                p.setPen(QColor("#f7faff"))
                p.drawText(QRectF(x0 + 6, max(4.0, y0 - 22), 140, 20), tag)
        p.setFont(QFont("Segoe UI", 11))
        banner = QRectF(max(12.0, self.width() / 2 - 210), 18, min(420.0, self.width() - 24), 34)
        p.setBrush(QColor(21, 24, 31, 225))
        p.setPen(QPen(QColor("#74c4ff"), 1))
        p.drawRoundedRect(banner, 10, 10)
        p.setPen(QColor("#f7faff"))
        p.drawText(banner, Qt.AlignmentFlag.AlignCenter, self._hint)
        p.end()


class Overlay(QWidget):
    def __init__(self):
        super().__init__(None, FLAGS | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.marks = []
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._expire)

    def clear(self):
        self.timer.stop()
        self.marks.clear()
        self.hide()

    def _expire(self):
        self.marks = [(v, a) for v, a in self.marks if a.get("keep")]
        if not self.marks:
            self.clear()
        else:
            self.timer.stop()
            self.update()

    def add(self, command, frame, screen):
        if command.verb == "clear":
            self.clear()
            return
        output = _screen_for_geometry(screen)
        if not output:
            return
        self.setGeometry(output.geometry())
        verb, resolved = _resolve_element(command.verb, command.args, frame)
        origin = (output.geometry().x(), output.geometry().y()) if screen is None else (screen.x, screen.y)
        args = project(resolved, frame, origin, output.devicePixelRatio())
        if verb == "erase":
            if mark_id := args.get("id"):
                self.marks = [(v, a) for v, a in self.marks if a.get("id") != mark_id]
            elif all(k in args for k in ("x", "y", "w", "h")):
                box = (args["x"], args["y"], args["w"], args["h"])
                self.marks = [(v, a) for v, a in self.marks if not _intersects(a, box)]
            if not self.marks:
                self.clear()
            else:
                self.update()
            return
        if mark_id := args.get("id"):
            self.marks = [(v, a) for v, a in self.marks if a.get("id") != mark_id]
        self.marks = (self.marks + [(verb, args)])[-24:]
        self.show()
        self.update()
        if not args.get("keep"):
            self.timer.start(15000 if verb == "answer" else 7000)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setClipRect(self.rect())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(QFont("Segoe UI", 11))
        for verb, a in self.marks:
            p.save()
            x, y = a.get("x", 20), a.get("y", 100)
            color = QColor(a.get("color", "#2679ff"))
            if not color.isValid():
                color = QColor("#2679ff")
            width = max(1, min(24, int(a.get("width", 14 if verb == "marker" else 3))))
            p.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            if verb in ("box", "highlight", "ellipse"):
                rect = QRectF(x, y, a["w"], a["h"])
                if verb == "ellipse":
                    p.drawEllipse(rect)
                else:
                    p.drawRoundedRect(rect, 8, 8)
            elif verb in ("circle", "step", "point_at"):
                r = a.get("r", 16)
                if verb == "step":
                    p.setBrush(color)
                elif verb == "point_at":
                    fill = QColor(color)
                    fill.setAlpha(45)
                    p.setBrush(fill)
                p.drawEllipse(QPointF(x, y), r, r)
                if verb == "point_at":
                    p.setBrush(color)
                    p.drawEllipse(QPointF(x, y), 4, 4)
                if verb == "step":
                    p.setPen(Qt.GlobalColor.white)
                    p.drawText(QRectF(x - r, y - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, str(a["n"]))
            elif verb in ("arrow", "line"):
                start, end = QPointF(a["x1"], a["y1"]), QPointF(a["x2"], a["y2"])
                p.drawLine(start, end)
                if verb == "arrow":
                    angle = atan2(end.y() - start.y(), end.x() - start.x())
                    for side in (-0.5, 0.5):
                        p.drawLine(end, end - QPointF(16 * cos(angle + side), 16 * sin(angle + side)))
            elif verb == "stroke" and a.get("points"):
                pts = a["points"]
                path = QPainterPath(QPointF(pts[0][0], pts[0][1]))
                for px, py in pts[1:]:
                    path.lineTo(px, py)
                p.drawPath(path)
            elif verb in ("pen", "marker") and a.get("moves"):
                if verb == "marker":
                    mark_color = QColor(color)
                    mark_color.setAlpha(96)
                    p.setPen(
                        QPen(
                            mark_color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
                        )
                    )
                cx, cy = float(x), float(y)
                path = QPainterPath(QPointF(cx, cy))
                for dx, dy in a["moves"]:
                    cx += dx
                    cy += dy
                    path.lineTo(cx, cy)
                p.drawPath(path)
            caption = a.get("text") or a.get("label")
            if caption:
                text = strip_links(str(caption))
                doc = QTextDocument()
                doc.setDefaultFont(p.font())
                doc.setDefaultStyleSheet("body {color:#101a2c;}")
                if verb == "answer":
                    doc.setMarkdown(
                        re.sub(r"[<>!]", "", text),
                        QTextDocument.MarkdownFeature.MarkdownDialectGitHub
                        | QTextDocument.MarkdownFeature.MarkdownNoHTML,
                    )
                else:
                    doc.setPlainText(text)
                doc.setTextWidth(min(440, max(100, self.width() - 56), doc.idealWidth() + 8))
                w, h = doc.size().width() + 24, min(doc.size().height() + 18, self.height() - 28)
                x = max(8, min(x, self.width() - w - 8))
                y = max(8, min(y, self.height() - h - 8))
                p.setBrush(QColor("#f7faff"))
                p.setPen(QPen(color, 2))
                p.drawRoundedRect(QRectF(x, y, w, h), 12, 12)
                p.translate(x + 12, y + 9)
                doc.drawContents(p, QRectF(0, 0, w - 24, h - 18))
            p.restore()
        p.end()


WDA_EXCLUDEFROMCAPTURE = 0x00000011


def exclude_from_capture(widget: QWidget) -> None:
    """Keep Skyfall overlays hidden from screen capture on Windows 10/11."""
    if sys.platform != "win32" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return
    try:
        import ctypes

        hwnd = int(widget.winId())
        if hwnd:
            ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass  # capture exclusion unavailable on this Windows handle or environment


ACCESS_PALETTES = {
    "drive": ("#38bdf8", "#3b82f6", "#6366f1"),
    "working": ("#38bdf8", "#3b82f6", "#6366f1"),
    "listening": ("#2dd4bf", "#38bdf8", "#0ea5e9"),
    "paused": ("#f59e0b", "#fbbf24", "#f97316"),
    "background": ("#6366f1", "#8b5cf6", "#a855f7"),
    "guide": ("#60a5fa", "#38bdf8", "#818cf8"),
    "dry-run": ("#60a5fa", "#38bdf8", "#818cf8"),
}


class ScreenAccessFrame(QWidget):
    """Click-through ambient edge glow indicating active computer/screen access."""

    def __init__(self):
        super().__init__(None, FLAGS | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.state = "drive"
        self._active = False
        self._phase = 0.0
        self._area_box = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def _resolve_output(self, screen):
        output = _screen_for_geometry(screen)
        if output is not None:
            return output
        screens = QApplication.screens()
        idx = getattr(screen, "display_id", 1) - 1
        return screens[idx] if 0 <= idx < len(screens) else QApplication.primaryScreen()

    @staticmethod
    def _map_area(area, screen, widget_w: int, widget_h: int) -> QRectF | None:
        if (
            area is None
            or screen is None
            or widget_w <= 0
            or widget_h <= 0
            or screen.width_pt <= 0
            or screen.height_pt <= 0
        ):
            return None
        ax = max(0.0, min(float(widget_w - 2), (area[0] - screen.x) * widget_w / screen.width_pt))
        ay = max(0.0, min(float(widget_h - 2), (area[1] - screen.y) * widget_h / screen.height_pt))
        ar = max(ax + 2.0, min(float(widget_w), (area[0] + area[2] - screen.x) * widget_w / screen.width_pt))
        ab = max(ay + 2.0, min(float(widget_h), (area[1] + area[3] - screen.y) * widget_h / screen.height_pt))
        return QRectF(ax, ay, ar - ax, ab - ay)

    def start(self, screen, *, state="drive", area=None):
        output = self._resolve_output(screen)
        if output is None:
            return
        self.setGeometry(output.geometry())
        self.state = state if state in ACCESS_PALETTES else "drive"
        self._area_box = self._map_area(area, screen, self.width(), self.height())
        self._phase = 0.0
        self._active = True
        self.show()
        exclude_from_capture(self)
        self._timer.start(80)
        self.update()

    def set_state(self, state: str):
        normalized = state if state in ACCESS_PALETTES else "drive"
        if normalized != self.state:
            self.state = normalized
            if self._active:
                self.update()

    def stop(self):
        self._active = False
        self._area_box = None
        self._timer.stop()
        self.hide()

    def _tick(self):
        if not self._active:
            self._timer.stop()
            return
        self._phase = (self._phase + 0.035) % 1.0
        self.update()

    def closeEvent(self, event):
        self.stop()
        event.accept()

    def paintEvent(self, event):
        if not self._active or self.width() <= 2 or self.height() <= 2:
            return
        p = QPainter(self)
        bounds = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        p.setClipRect(bounds)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = self._area_box.intersected(bounds) if self._area_box is not None else bounds
        if box.width() < 4 or box.height() < 4:
            p.end()
            return
        pulse = 0.72 + 0.28 * sin(self._phase * 2.0 * pi)
        c1, c2, c3 = (QColor(h) for h in ACCESS_PALETTES.get(self.state, ACCESS_PALETTES["drive"]))
        edge_alpha = int(160 * pulse)
        mid_alpha = int(52 * pulse)
        band = min(18.0, box.width() / 6.0, box.height() / 6.0)
        x0, y0, x1, y1 = box.left(), box.top(), box.right(), box.bottom()
        # Four inward linear-gradient edge bands stay strictly within widget bounds.
        edges = [
            (QRectF(x0, y0, box.width(), band), (x0, y0), (x0, y0 + band), c1),
            (QRectF(x0, y1 - band, box.width(), band), (x0, y1), (x0, y1 - band), c3),
            (QRectF(x0, y0, band, box.height()), (x0, y0), (x0 + band, y0), c2),
            (QRectF(x1 - band, y0, band, box.height()), (x1, y0), (x1 - band, y0), c2),
        ]
        p.setPen(Qt.PenStyle.NoPen)
        for rect, start_pt, end_pt, tint in edges:
            grad = QLinearGradient(*start_pt, *end_pt)
            outer = QColor(tint)
            outer.setAlpha(edge_alpha)
            mid = QColor(c2)
            mid.setAlpha(mid_alpha)
            zero = QColor(tint)
            zero.setAlpha(0)
            grad.setColorAt(0.0, outer)
            grad.setColorAt(0.45, mid)
            grad.setColorAt(1.0, zero)
            p.fillRect(rect, grad)
        sweep_x = x0 + box.width() * (0.5 + 0.5 * cos(self._phase * 2.0 * pi))
        ring = QLinearGradient(x0, y0, x1, y1)
        c1_edge, c2_edge, c3_edge = QColor(c1), QColor(c2), QColor(c3)
        c1_edge.setAlpha(int(230 * pulse))
        c2_edge.setAlpha(int(245 * pulse))
        c3_edge.setAlpha(int(230 * pulse))
        mid_stop = max(0.05, min(0.95, (sweep_x - x0) / max(1.0, box.width())))
        ring.setColorAt(0.0, c1_edge)
        ring.setColorAt(mid_stop, c2_edge)
        ring.setColorAt(1.0, c3_edge)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(ring, 2.0))
        p.drawRect(box.adjusted(1.0, 1.0, -1.0, -1.0))
        p.end()

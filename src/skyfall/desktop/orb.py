"""Custom-painted luminous liquid orb widget, icon renderer, and voice level meter."""

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QProgressBar, QPushButton

_STATES = ("idle", "listening", "thinking", "paused", "error")

_PALETTES = {
    "idle": {
        "hi": "#fff1d4",
        "mid": "#ff9c3b",
        "deep": "#e85609",
        "edge": "#9e2d00",
        "glow": "#ff8426",
        "bounce": "#ffd08a",
        "caustic_a": "#ffe0a3",
        "caustic_b": "#ff6814",
        "spark": "#fffaf2",
        "ring": "#ff9d42",
    },
    "muted": {
        "hi": "#f2e5d4",
        "mid": "#b58c6b",
        "deep": "#6d4d3a",
        "edge": "#3c2b22",
        "glow": "#9e7b62",
        "bounce": "#d4b59a",
        "caustic_a": "#ceb098",
        "caustic_b": "#7d5840",
        "spark": "#efe6dc",
        "ring": "#a68268",
    },
    "listening": {
        "hi": "#fff6de",
        "mid": "#ffaa44",
        "deep": "#f25e0c",
        "edge": "#a82f00",
        "glow": "#ff9d3b",
        "bounce": "#ffe2a8",
        "caustic_a": "#ffe8b5",
        "caustic_b": "#ff7a18",
        "spark": "#fffdf7",
        "ring": "#ffb054",
    },
    "thinking": {
        "hi": "#fff4df",
        "mid": "#ffa048",
        "deep": "#dc4a0c",
        "edge": "#842100",
        "glow": "#ff9338",
        "bounce": "#ffd294",
        "caustic_a": "#ffd496",
        "caustic_b": "#ff5a1c",
        "spark": "#fffaf2",
        "ring": "#ffb366",
    },
    "paused": {
        "hi": "#f5eadb",
        "mid": "#c99864",
        "deep": "#7e5332",
        "edge": "#472e1e",
        "glow": "#b38758",
        "bounce": "#dfc09d",
        "caustic_a": "#d6b58f",
        "caustic_b": "#8f5e36",
        "spark": "#f6eee4",
        "ring": "#c2996d",
    },
    "error": {
        "hi": "#ffe5d6",
        "mid": "#ff6b3d",
        "deep": "#c92a14",
        "edge": "#6e1108",
        "glow": "#ff5630",
        "bounce": "#ffb08a",
        "caustic_a": "#ff9a76",
        "caustic_b": "#b32412",
        "spark": "#fff5f0",
        "ring": "#ff6e4a",
    },
}


def _rgba(hex_color: str, alpha: float) -> QColor:
    color = QColor(hex_color)
    color.setAlphaF(max(0.0, min(1.0, alpha)))
    return color


def _spark_path(cx: float, cy: float, outer: float, inner: float) -> QPainterPath:
    """Build a crisp symmetrical curved 4-point luminous star."""
    path = QPainterPath()
    path.moveTo(cx, cy - outer)
    path.quadTo(cx + inner, cy - inner, cx + outer, cy)
    path.quadTo(cx + inner, cy + inner, cx, cy + outer)
    path.quadTo(cx - inner, cy + inner, cx - outer, cy)
    path.quadTo(cx - inner, cy - inner, cx, cy - outer)
    path.closeSubpath()
    return path


def paint_orb(
    painter: QPainter,
    size: float,
    *,
    core_ratio: float = 0.64,
    state: str = "idle",
    level: float = 0.0,
    muted: bool = False,
    phase: float = 0.0,
    focused: bool = False,
    is_icon: bool = False,
) -> None:
    """Render the layered luminous orb strictly within a (size x size) square."""
    painter.save()
    painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform, True)

    state_key = state if state in _STATES else "idle"
    palette_key = "muted" if (muted and state_key != "error") else state_key
    pal = _PALETTES[palette_key]

    lvl = max(0.0, min(1.0, float(level) / 100.0)) if isinstance(level, (int, float)) else 0.0
    if isinstance(level, bool) or not math.isfinite(lvl):
        lvl = 0.0

    # Offset phase so the very first frame (phase=0.0) renders lush and luminous.
    breath = 0.5 + 0.5 * math.sin(phase * 1.9 + 0.65)
    pulse = 0.5 + 0.5 * math.sin(phase * 4.2 + 0.75)

    cx = cy = size / 2.0
    half = size / 2.0
    max_r = max(1.0, half - 0.5)
    base_r = half * core_ratio

    scale = 1.0
    if not is_icon and not muted:
        if state_key == "idle":
            scale += 0.025 * breath
        elif state_key == "listening":
            scale += 0.02 * breath + 0.06 * lvl
        elif state_key == "thinking":
            scale += 0.03 * breath
        elif state_key == "error":
            scale += 0.032 * pulse
    core_r = min(max_r - (1.0 if not is_icon and size >= 28 else 0.5), base_r * scale)
    core_r = max(2.0, core_r)

    # 1. Outer feathered radial halo clamped strictly inside widget bounds.
    halo_alpha = 0.42 + 0.14 * breath
    if muted and state_key != "error":
        halo_alpha = 0.22
    elif state_key == "paused":
        halo_alpha = 0.26
    elif state_key == "listening":
        halo_alpha = 0.48 + 0.28 * lvl
    elif state_key == "error":
        halo_alpha = 0.34 + 0.26 * pulse
    elif state_key == "thinking":
        halo_alpha = 0.46 + 0.16 * breath

    halo = QRadialGradient(QPointF(cx, cy), max_r)
    core_stop = max(0.05, min(0.75, (core_r * 0.82) / max_r))
    mid_stop = min(0.92, core_stop + (1.0 - core_stop) * 0.42)
    halo.setColorAt(0.0, _rgba(pal["glow"], halo_alpha))
    halo.setColorAt(core_stop, _rgba(pal["glow"], halo_alpha * 0.72))
    halo.setColorAt(mid_stop, _rgba(pal["glow"], halo_alpha * 0.24))
    halo.setColorAt(1.0, _rgba(pal["glow"], 0.0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(halo)
    painter.drawEllipse(QPointF(cx, cy), max_r, max_r)

    # 2. State-reactive ring (for full widgets, skipped for tiny icons/badges).
    if not is_icon and size >= 28:
        room = max(1.0, (half - 1.5) - core_r)
        if state_key == "listening" and not muted:
            for idx, spread in enumerate((0.28, 0.62)):
                amp = 0.18 + 0.82 * lvl
                ring_r = min(half - 1.3, core_r + room * min(1.0, spread + 0.24 * lvl + 0.08 * breath))
                ring_a = (0.58 - idx * 0.22) * amp
                pen = QPen(_rgba(pal["ring"], ring_a), max(1.0, (1.5 - idx * 0.35)))
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)
        elif state_key == "thinking":
            ring_r = min(half - 1.6, core_r + room * 0.48)
            base_pen = QPen(_rgba(pal["ring"], 0.20 if not muted else 0.14), 1.2)
            painter.setPen(base_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

            arc_pen = QPen(_rgba(pal["hi"], 0.88 if not muted else 0.55), 1.8)
            arc_pen.setCapStyle(Qt.RoundCap)
            painter.setPen(arc_pen)
            rect = QRectF(cx - ring_r, cy - ring_r, ring_r * 2.0, ring_r * 2.0)
            start_deg = (35.0 + phase * 155.0) % 360.0
            painter.drawArc(rect, int(start_deg * 16), 112 * 16)
        elif state_key == "paused":
            ring_r = min(half - 1.6, core_r + room * 0.44)
            pen = QPen(_rgba(pal["ring"], 0.48), 1.25)
            pen.setStyle(Qt.DashLine)
            pen.setDashPattern([3.2, 3.8])
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)
        elif state_key == "error":
            ring_r = min(half - 1.4, core_r + room * (0.28 + 0.38 * pulse))
            pen = QPen(_rgba(pal["ring"], 0.38 + 0.48 * pulse), 1.6)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)
        elif not muted:
            ring_r = min(half - 1.6, core_r + room * (0.30 + 0.16 * breath))
            pen = QPen(_rgba(pal["ring"], 0.18 + 0.22 * breath), 1.15)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)
        else:
            ring_r = min(half - 1.6, core_r + room * 0.34)
            pen = QPen(_rgba(pal["ring"], 0.16), 1.0)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

    # 3. Sculpted sphere with soft off-center gradient.
    sphere_path = QPainterPath()
    sphere_path.addEllipse(QPointF(cx, cy), core_r, core_r)

    focal = QPointF(cx - core_r * 0.24, cy - core_r * 0.30)
    core_grad = QRadialGradient(QPointF(cx - core_r * 0.08, cy - core_r * 0.10), core_r * 1.24, focal)
    core_grad.setColorAt(0.0, QColor(pal["hi"]))
    core_grad.setColorAt(0.32, QColor(pal["mid"]))
    core_grad.setColorAt(0.74, QColor(pal["deep"]))
    core_grad.setColorAt(1.0, QColor(pal["edge"]))
    painter.setPen(Qt.NoPen)
    painter.setBrush(core_grad)
    painter.drawPath(sphere_path)

    # Internal caustic lobes, warm bounce crescent, and upper-left specular highlight.
    painter.save()
    painter.setClipPath(sphere_path)

    drift_speed = 1.6 if state_key == "thinking" else (1.1 if state_key == "listening" else 0.72)
    lobe1_x = cx + core_r * (0.30 * math.cos(phase * drift_speed + 0.8))
    lobe1_y = cy + core_r * (0.24 * math.sin(phase * drift_speed * 0.85 + 0.5))
    lobe1 = QRadialGradient(QPointF(lobe1_x, lobe1_y), core_r * 0.72)
    lobe1.setColorAt(0.0, _rgba(pal["caustic_a"], 0.42 if not muted else 0.24))
    lobe1.setColorAt(0.55, _rgba(pal["caustic_a"], 0.12 if not muted else 0.07))
    lobe1.setColorAt(1.0, _rgba(pal["caustic_a"], 0.0))
    painter.setBrush(lobe1)
    painter.drawEllipse(QPointF(lobe1_x, lobe1_y), core_r * 0.72, core_r * 0.72)

    lobe2_x = cx - core_r * (0.28 * math.sin(phase * drift_speed * 0.9 + 1.2))
    lobe2_y = cy + core_r * (0.32 * math.cos(phase * drift_speed * 0.75 + 0.3))
    lobe2 = QRadialGradient(QPointF(lobe2_x, lobe2_y), core_r * 0.68)
    lobe2.setColorAt(0.0, _rgba(pal["caustic_b"], 0.46 if not muted else 0.28))
    lobe2.setColorAt(0.6, _rgba(pal["caustic_b"], 0.14 if not muted else 0.08))
    lobe2.setColorAt(1.0, _rgba(pal["caustic_b"], 0.0))
    painter.setBrush(lobe2)
    painter.drawEllipse(QPointF(lobe2_x, lobe2_y), core_r * 0.68, core_r * 0.68)

    # Warm lower-right bounce crescent.
    bounce_c = QPointF(cx + core_r * 0.24, cy + core_r * 0.46)
    bounce_grad = QRadialGradient(bounce_c, core_r * 0.68)
    bounce_grad.setColorAt(0.0, _rgba(pal["bounce"], 0.50 if not muted else 0.26))
    bounce_grad.setColorAt(0.5, _rgba(pal["bounce"], 0.14 if not muted else 0.08))
    bounce_grad.setColorAt(1.0, _rgba(pal["bounce"], 0.0))
    painter.setBrush(bounce_grad)
    painter.drawEllipse(bounce_c, core_r * 0.68, core_r * 0.56)

    # Feathered upper-left specular highlight.
    painter.save()
    painter.translate(cx - core_r * 0.26, cy - core_r * 0.38)
    painter.rotate(-28.0)
    spec_rx = core_r * 0.46
    spec_ry = core_r * 0.26
    spec_grad = QRadialGradient(QPointF(0.0, -spec_ry * 0.2), spec_rx)
    spec_grad.setColorAt(0.0, _rgba("#ffffff", 0.68 if not muted else 0.42))
    spec_grad.setColorAt(0.55, _rgba("#fff8ea", 0.24 if not muted else 0.14))
    spec_grad.setColorAt(1.0, _rgba("#ffffff", 0.0))
    painter.setBrush(spec_grad)
    painter.drawEllipse(QPointF(0.0, 0.0), spec_rx, spec_ry)
    painter.restore()

    painter.restore()

    # 4. Diagonal glass rim stroke.
    rim_grad = QLinearGradient(
        QPointF(cx - core_r * 0.85, cy - core_r * 0.85),
        QPointF(cx + core_r * 0.85, cy + core_r * 0.85),
    )
    rim_grad.setColorAt(0.0, _rgba("#ffffff", 0.84 if not muted else 0.52))
    rim_grad.setColorAt(0.32, _rgba("#ffffff", 0.14))
    rim_grad.setColorAt(0.68, _rgba(pal["glow"], 0.0))
    rim_grad.setColorAt(1.0, _rgba(pal["bounce"], 0.62 if not muted else 0.34))
    rim_w = max(0.85, min(1.8, core_r * 0.062))
    painter.setPen(QPen(rim_grad, rim_w))
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(QPointF(cx, cy), core_r - rim_w * 0.35, core_r - rim_w * 0.35)

    # 5. Crisp centered curved 4-point luminous spark.
    spark_scale = 1.0 + (0.045 * breath if not is_icon and not muted and state_key != "paused" else 0.0)
    if state_key == "listening" and not muted and not is_icon:
        spark_scale += 0.08 * lvl
    spark_outer = core_r * (0.50 if is_icon else 0.44) * spark_scale
    spark_inner = spark_outer * 0.24

    spark_glow = QRadialGradient(QPointF(cx, cy), spark_outer * 1.15)
    spark_glow.setColorAt(0.0, _rgba(pal["spark"], 0.46 if not muted else 0.24))
    spark_glow.setColorAt(1.0, _rgba(pal["spark"], 0.0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(spark_glow)
    painter.drawEllipse(QPointF(cx, cy), spark_outer * 1.15, spark_outer * 1.15)

    spark_alpha = 0.96 if (not muted or state_key == "error") else 0.78
    if state_key == "paused":
        spark_alpha = 0.80
    painter.setBrush(_rgba(pal["spark"], spark_alpha))
    painter.drawPath(_spark_path(cx, cy, spark_outer, spark_inner))

    # 6. Thin keyboard focus ring only when focused & interactive.
    if focused:
        focus_r = max(2.0, half - 1.5)
        painter.setPen(QPen(QColor("#ffa352"), 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), focus_r, focus_r)

    painter.restore()


def render_orb_icon() -> QIcon:
    """Paint the shared orb routine into a crisp multi-resolution QIcon."""
    result = QIcon()
    for px in (16, 24, 32, 48, 64, 128):
        pixmap = QPixmap(px, px)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        paint_orb(
            painter,
            float(px),
            core_ratio=0.76,
            state="idle",
            level=0.0,
            muted=False,
            phase=0.0,
            focused=False,
            is_icon=True,
        )
        painter.end()
        result.addPixmap(pixmap)
    return result


class OrbWidget(QPushButton):
    """Animated luminous liquid-glass orb button with zero font usage."""

    def __init__(self, size=72, core_ratio=0.64, interactive=True, parent=None):
        super().__init__(parent)
        self._size = size
        self._core_ratio = core_ratio
        self._interactive = bool(interactive)
        self._state = "idle"
        self._level = 0.0
        self._muted = False
        self._phase = 0.0
        self._last_tick = None

        self.setObjectName("orb")
        self.setFlat(True)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor if self._interactive else Qt.ArrowCursor)
        self.setFocusPolicy(Qt.TabFocus if self._interactive else Qt.NoFocus)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._advance)

    def _should_animate(self) -> bool:
        return self._interactive or self._state in ("listening", "thinking", "error")

    def _sync_timer(self) -> None:
        if self.isVisible() and self._should_animate():
            if not self._timer.isActive():
                self._last_tick = time.monotonic()
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()
            self._last_tick = None

    def set_state(self, state: str, *, level: int = 0, muted: bool = False) -> None:
        norm_state = state if state in _STATES else "idle"
        if isinstance(level, (int, float)) and not isinstance(level, bool) and math.isfinite(level):
            norm_level = max(0.0, min(100.0, float(level)))
        else:
            norm_level = 0.0
        norm_muted = bool(muted)

        changed = (norm_state, norm_level, norm_muted) != (self._state, self._level, self._muted)
        if not changed and not self._should_animate():
            return
        self._state = norm_state
        self._level = norm_level
        self._muted = norm_muted
        self._sync_timer()
        if changed:
            self.update()

    def _advance(self) -> None:
        now = time.monotonic()
        delta = 0.033 if self._last_tick is None else max(0.0, min(0.1, now - self._last_tick))
        self._last_tick = now
        self._phase += delta
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        self._last_tick = None
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._timer.stop()
        self._last_tick = None
        super().closeEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        paint_orb(
            painter,
            float(min(self.width(), self.height())),
            core_ratio=self._core_ratio,
            state=self._state,
            level=self._level,
            muted=self._muted,
            phase=self._phase,
            focused=self.hasFocus() and self._interactive,
            is_icon=False,
        )
        painter.end()


class LevelMeter(QProgressBar):
    """Compact 5-bar capsule input level meter."""

    _WEIGHTS = (0.45, 0.78, 1.0, 0.78, 0.45)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("meter")
        self.setRange(0, 100)
        self.setValue(0)
        self.setTextVisible(False)
        self.setFixedSize(26, 16)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        bar_w = 3.0
        gap = 2.5
        count = len(self._WEIGHTS)
        total_w = count * bar_w + (count - 1) * gap
        x0 = (self.width() - total_w) / 2.0
        cy = self.height() / 2.0
        val = max(0, min(100, self.value()))

        if val == 0:
            painter.setBrush(QColor(255, 255, 255, 61))
            for idx in range(count):
                x = x0 + idx * (bar_w + gap)
                painter.drawRoundedRect(QRectF(x, cy - bar_w / 2.0, bar_w, bar_w), bar_w / 2.0, bar_w / 2.0)
        else:
            norm = val / 100.0
            max_h = max(3.0, self.height() - 2.0)
            grad = QLinearGradient(QPointF(0.0, cy + max_h / 2.0), QPointF(0.0, cy - max_h / 2.0))
            grad.setColorAt(0.0, QColor("#ff8e30"))
            grad.setColorAt(1.0, QColor("#ffc078"))
            painter.setBrush(grad)
            for idx, weight in enumerate(self._WEIGHTS):
                h = max(bar_w, min(max_h, bar_w + (max_h - bar_w) * norm * weight))
                x = x0 + idx * (bar_w + gap)
                painter.drawRoundedRect(QRectF(x, cy - h / 2.0, bar_w, h), bar_w / 2.0, bar_w / 2.0)

        painter.end()

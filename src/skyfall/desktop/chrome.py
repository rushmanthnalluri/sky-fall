"""Line icons drawn at high resolution for the Windows floating bar."""

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QTextEdit

try:
    from PySide6.QtGui import QAccessible, QAccessibleValueChangeEvent
except ImportError:
    QAccessible = QAccessibleValueChangeEvent = None

PATHS = {
    "more": "M5 12h.7m6 0h.7m6 0h.7",
    "back": "M20 12H4m7-7-7 7 7 7",
    "apps": "M3 5h18v14H3z M3 9h18",
    "steps": "M4 5h16v14H4z M10 9l5 3-5 3z",
    "guide": "M3 3l17 7-8 2-2 8z M14 14l6 6",
    "help": "M12 2a10 10 0 1 1 0 20a10 10 0 0 1 0-20 M9 9a3 3 0 1 1 4 3q-1 .5-1 2 M12 17v.2",
    "terminal": "M4 6l6 6-6 6 M12 18h8",
    "sidebar": "M3 6q0-2 2-2h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2z M14 4v16",
    "mic": "M9 6a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0z M5 11a7 7 0 0 0 14 0 M12 18v3",
    "muted": "M9 5a3 3 0 0 1 6 1v5 M5 11a7 7 0 0 0 11 6 M12 18v3 M3 3l18 18",
    "send": "M12 20V4 M5 11l7-7 7 7",
    "close": "M6 6l12 12 M18 6L6 18",
    "collapse": "M5 12h14",
    "settings": "M3 7h4m5 0h9M3 17h10m5 0h3 M7 7a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0"
                " M13 17a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0",
    "ink": "M4 16L17 3l4 4-13 13-5 1z M14 6l4 4 M4 16l4 4",
    "stop": "M8 8h8v8H8z",
}


_DOT_COLORS = {
    "ready": "#34d399",
    "warning": "#ffb05c",
    "mismatch": "#ffb05c",
    "invalid": "#ffb05c",
    "missing": "#6e6e7a",
    "local": "#ff9a45",
}


@lru_cache
def icon(name, color=None):
    stroke_color = (
        color if color is not None else ("#1a0d00" if name == "send" else ("#141416" if name == "stop" else "#e8e8ed"))
    )
    fill = stroke_color if name == "stop" else "none"
    stroke = "2.2" if name in ("send", "back", "close", "collapse") else "1.9"
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<path d="{PATHS[name]}" fill="{fill}" stroke="{stroke_color}" stroke-width="{stroke}" '
        'stroke-linejoin="round" stroke-linecap="round"/></svg>'
    )
    image = QPixmap(72, 72)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    return QIcon(image)


@lru_cache
def status_dot(state):
    hex_color = _DOT_COLORS.get(state, _DOT_COLORS["missing"])
    image = QPixmap(20, 20)
    image.fill(Qt.transparent)
    image.setDevicePixelRatio(2.0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    halo = QColor(hex_color)
    halo.setAlpha(64)
    painter.setBrush(halo)
    painter.drawEllipse(QRectF(0.75, 0.75, 8.5, 8.5))
    painter.setBrush(QColor(hex_color))
    painter.drawEllipse(QRectF(2.0, 2.0, 6.0, 6.0))
    painter.end()
    return QIcon(image)


def action(name, label, slot, size=30, icon_size=16):
    button = QPushButton()
    button.setObjectName(name)
    button.setAccessibleName(label)
    button.setToolTip(label)
    button.setFixedSize(size, size)
    button.setIconSize(QSize(icon_size, icon_size))
    button.setIcon(icon(name))
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(slot)
    return button


class Disclosure(QTextEdit):
    """Wrap long URLs as plain text. Only the outer panel scrolls."""

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setAccessibleName("Destination and shared data")

    def text(self):
        return self.toPlainText()

    def setText(self, text):
        self.setPlainText(text)
        self.reflow(self.viewport().width())

    def reflow(self, width):
        self.document().setTextWidth(max(1, width))
        height = int(self.document().size().height()) + 2
        if self.height() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow(self.viewport().width())


class Status(QLabel):
    changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.is_warning = False
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setText("Starting offline speech…")

    def setText(self, text, *, error=False):
        warning = bool(error or text.startswith(("Speech unavailable", "Stopped ·", "Paused ·", "Mouse takeover")))
        self.is_warning = warning
        target = "warning" if warning else "status"
        if self.objectName() != target:
            self.setObjectName(target)
            self.style().unpolish(self)
            self.style().polish(self)
        super().setText(text)
        if QAccessible is not None and QAccessibleValueChangeEvent is not None:
            try:
                QAccessible.updateAccessibility(QAccessibleValueChangeEvent(self, text))
            except (TypeError, RuntimeError):
                pass
        self.changed.emit(text)


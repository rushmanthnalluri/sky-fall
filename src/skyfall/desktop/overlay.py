import ctypes

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QLabel


def exclude_from_capture(widget):
    try:
        hwnd = int(widget.winId())
        if hwnd:
            ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), 0x11)
    except (AttributeError, OSError, RuntimeError):
        return


class AssistantCursor(QLabel):
    """Transient, non-interactive pointer on the opposite side of a normal mouse arrow."""

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(96, 63)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.hide)
        self.owner = None

    def mark(self, x, y):
        for screen in QGuiApplication.screens():
            area = screen.geometry()
            scale = screen.devicePixelRatio()
            tip = QPoint(area.x() + round((x - area.x()) / scale),
                         area.y() + round((y - area.y()) / scale))
            if area.contains(tip):
                self.flip_x = tip.x() - area.x() < self.width()
                self.flip_y = area.bottom() - tip.y() < self.height()
                self.move(tip.x() - (14 if self.flip_x else 82), tip.y() - (50 if self.flip_y else 13))
                exclude_from_capture(self)
                self.show()
                self.update()
                self.timer.start(1050)
                return
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.save()
        if self.flip_x:
            painter.translate(96, 0)
            painter.scale(-1, 1)
        if self.flip_y:
            painter.translate(0, 63)
            painter.scale(1, -1)
        glow = QRadialGradient(82, 13, 13)
        glow.setColorAt(0.0, QColor(255, 140, 46, 125))
        glow.setColorAt(0.5, QColor(255, 122, 26, 44))
        glow.setColorAt(1.0, QColor(255, 110, 16, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QPoint(82, 13), 13, 13)
        arrow = QLinearGradient(82, 13, 56, 38)
        arrow.setColorAt(0.0, QColor("#ffb15c"))
        arrow.setColorAt(1.0, QColor("#ff6c10"))
        painter.setBrush(arrow)
        painter.setPen(QPen(QColor("#fff5e8"), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolygon(QPolygonF([QPoint(82, 13), QPoint(72, 38), QPoint(68, 26), QPoint(56, 22)]))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 34))
        painter.drawRoundedRect(QRectF(0, 36, 62, 26), 13, 13)
        painter.setBrush(QColor(0, 0, 0, 68))
        painter.drawRoundedRect(QRectF(1, 37, 60, 24), 12, 12)
        painter.setPen(QPen(QColor(255, 148, 68, 150), 1.0))
        painter.setBrush(QColor(18, 18, 22, 238))
        painter.drawRoundedRect(QRectF(1, 35, 60, 24), 12, 12)
        painter.restore()
        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPointSizeF(8.5)
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#ffb066"))
        painter.drawText(QRectF(35 if self.flip_x else 1, 4 if self.flip_y else 35, 60, 24),
                         Qt.AlignCenter, "Skyfall")
        painter.end()


class Guide(QLabel):
    visibility = Signal(bool)

    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.hide)
        self.setStyleSheet(
            "border:2px solid rgba(255,138,46,0.92); background:rgba(255,126,31,0.12); border-radius:12px"
        )
        self.caption = QLabel(self)
        self.caption.setTextFormat(Qt.PlainText)
        self.caption.setStyleSheet(
            "background:rgba(18,18,22,238); color:#ffbe85; border:1px solid rgba(255,148,68,0.55);"
            " border-radius:10px; padding:1px 9px; font-size:8.5pt;"
        )

    def hideEvent(self, event):
        self.timer.stop()
        self.visibility.emit(False)
        super().hideEvent(event)

    def showEvent(self, event):
        exclude_from_capture(self)
        super().showEvent(event)

    def mark(self, region, rect, op):
        x, y, w, h = rect
        scale = self.devicePixelRatioF()
        self.setGeometry(
            round((region[0] + x) / scale),
            round((region[1] + y) / scale),
            max(16, round(w / scale)),
            max(16, round(h / scale)),
        )
        self.caption.setText(op.replace("_", " ").capitalize())
        self.caption.adjustSize()
        self.caption.setVisible(self.width() >= self.caption.width()+8 and self.height() >= 34)
        self.caption.move(4, 4)
        self.show()
        exclude_from_capture(self)
        self.visibility.emit(True)
        self.timer.start(6500)

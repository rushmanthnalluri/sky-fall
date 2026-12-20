import ctypes

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QPolygonF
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
        self.setFixedSize(84, 52)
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
                self.move(tip.x() - (2 if self.flip_x else 82), tip.y() - (50 if self.flip_y else 2))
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
            painter.translate(84, 0)
            painter.scale(-1, 1)
        if self.flip_y:
            painter.translate(0, 52)
            painter.scale(1, -1)
        painter.setBrush(QColor("#ff7e1f"))
        painter.setPen(QPen(QColor("#fff7ef"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolygon(QPolygonF([QPoint(82, 2), QPoint(72, 27), QPoint(68, 15), QPoint(56, 11)]))
        painter.setPen(QPen(QColor(255, 255, 255, 190), 1.0))
        painter.setBrush(QColor("#18181b"))
        painter.drawRoundedRect(QRectF(1, 24, 60, 24), 12, 12)
        painter.restore()
        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPointSizeF(8.5)
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#ffb066"))
        painter.drawText(QRectF(23 if self.flip_x else 1, 4 if self.flip_y else 24, 60, 24),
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
        self.setStyleSheet("border:2px solid #ff8533; background:rgba(255,133,51,38); border-radius:10px")
        self.caption = QLabel(self)
        self.caption.setTextFormat(Qt.PlainText)
        self.caption.setStyleSheet(
            "background:#18181b; color:#ffbc80; border:1px solid #ff8533; border-radius:9px; padding:2px 8px; font-size:8.5pt;"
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
        self.move(int(region[0] + x), int(region[1] + y))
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

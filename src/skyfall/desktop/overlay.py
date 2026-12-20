import ctypes

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel


def exclude_from_capture(widget):
    try:
        hwnd = int(widget.winId())
        if hwnd:
            ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), 0x11)
    except (AttributeError, OSError, RuntimeError):
        return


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
        self.setStyleSheet("border:3px solid #288aff; background:rgba(55,152,255,40); border-radius:8px")
        self.caption = QLabel(self)
        self.caption.setTextFormat(Qt.PlainText)
        self.caption.setStyleSheet("background:#1256ce; color:white; border:none; border-radius:10px; padding:3px 9px")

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

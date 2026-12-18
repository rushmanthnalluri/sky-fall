import ctypes

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel


def exclude_from_capture(widget):
    try:
        hwnd = int(widget.winId())
        if hwnd:
            ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), 0x11)
    except Exception:  # noqa: BLE001 -- unsupported headless/nested window handles degrade silently
        pass


class Guide(QLabel):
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
        self.setStyleSheet(
            "border: 3px solid #00deb8; color: #062c2a; background: rgba(66,237,206,64); font-weight:bold; border-radius: 6px; padding: 2px 6px;"
        )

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
        self.setText(op)
        self.show()
        exclude_from_capture(self)
        QTimer.singleShot(6500, self.hide)

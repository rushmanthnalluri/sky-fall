"""Review the exact user payload before sending a frame to a model."""

import json
import time

from PySide6.QtCore import QBuffer, QIODevice, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from skyfall.runtime.planner import user_payload


class Canvas(QLabel):
    masked = Signal()

    def __init__(self, image):
        super().__init__()
        self.start = None
        self.data = image
        self.original = QImage.fromData(image)
        self.original.setDevicePixelRatio(1)
        if self.original.isNull():
            raise ValueError("Cannot display this capture")
        self.setCursor(Qt.CrossCursor)
        self.setAlignment(Qt.AlignCenter)
        self.draw()

    def draw(self):
        self.setPixmap(
            QPixmap.fromImage(self.original).scaled(460, 205, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.start = e.position().toPoint()

    def mouseReleaseEvent(self, e):
        if self.start is None:
            return
        region = QRect(self.start, e.position().toPoint()).normalized()
        self.start = None
        pix = self.pixmap()
        area = QRect(QPoint(), pix.size())
        area.moveCenter(self.rect().center())
        region = region.intersected(area)
        if region.isEmpty():
            return
        region.translate(-area.topLeft())
        sx, sy = self.original.width() / area.width(), self.original.height() / area.height()
        painter = QPainter(self.original)
        painter.fillRect(
            int(region.left() * sx) - 4,
            int(region.top() * sy) - 4,
            int(region.width() * sx) + 9,
            int(region.height() * sy) + 9,
            QColor("black"),
        )
        painter.end()
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        if not self.original.save(buf, "JPEG", 95):
            self.data = None
        else:
            self.data = bytes(buf.data())
            self.original = QImage.fromData(self.data)
            self.draw()
        self.masked.emit()


class Review(QDialog):
    def __init__(self, bar, ticket):
        super().__init__(bar, Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("Skyfall · Review before sharing")
        self.setStyleSheet(bar.styleSheet() + "QDialog,QPlainTextEdit{background:#141417;}")
        self.ticket = ticket
        self.bar = bar
        planner = ticket["engine"].planner
        self.obs = ticket["obs"]
        layout = QVBoxLayout(self)
        heading = QLabel(f"{planner.provider} · {planner.model}\n{planner.endpoint}")
        heading.setTextFormat(Qt.PlainText)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        self.canvas = None
        self.labels = QCheckBox("Include control labels")
        self.labels.setChecked(True)
        self.labels.toggled.connect(self.refresh)
        if not planner.controls_only and self.obs["image"]:
            layout.addWidget(QLabel("Drag over private areas to black them out and omit labels."))
            self.canvas = Canvas(self.obs["image"])
            self.canvas.masked.connect(self.masked)
            layout.addWidget(self.canvas)
        else:
            layout.addWidget(QLabel("Controls only · No screenshot will be sent."))
        layout.addWidget(self.labels)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        layout.addWidget(self.details)
        row = QHBoxLayout()
        layout.addLayout(row)
        for title, fn in (("Stop", self.reject), ("Pause", self.pause), ("Send once", self.accept)):
            button = QPushButton(title)
            button.setAutoDefault(False)
            if title == "Send once":
                button.setObjectName("primary")
                self.send = button
            button.clicked.connect(fn)
            row.addWidget(button)
        self.refresh()
        self.resize(510, min(565, self.screen().availableGeometry().height()))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)
        self.timer.start(100)
        self.finished.connect(self.resolve)

    def pause(self):
        self.ticket["engine"].paused.set()
        self.reject()

    def check(self):
        t = self.ticket
        if (
            t["event"].is_set()
            or time.monotonic() >= t["until"]
            or t["engine"] is not self.bar.engine
            or not self.bar.cloud.isChecked()
            or t["engine"].surface.cancelled.is_set()
            or t["engine"].steering.revision != t["revision"]
        ):
            self.reject()

    def masked(self):
        self.labels.setChecked(False)
        self.labels.setEnabled(False)
        self.refresh()

    def refresh(self):
        nodes = self.obs["nodes"]
        if not self.labels.isChecked():
            nodes = [dict(n, name="", value=None) for n in nodes]
        self.outgoing = dict(self.obs, nodes=nodes, image=self.canvas.data if self.canvas else None)
        self.send.setEnabled(self.canvas is None or bool(self.canvas.data))
        self.details.setPlainText(
            json.dumps(user_payload(self.ticket["task"], self.outgoing), ensure_ascii=False, indent=2)
        )

    def resolve(self, result):
        self.timer.stop()
        t = self.ticket
        if (
            result == QDialog.Accepted
            and self.send.isEnabled()
            and self.bar.cloud.isChecked()
            and t["engine"] is self.bar.engine
            and time.monotonic() < t["until"]
        ):
            t["out"] = self.outgoing
        t["event"].set()
        self.bar.review_panel = None
        self.deleteLater()

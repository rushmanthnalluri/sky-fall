"""Session-only text view. No browser, links, clipboard writes or automatic replay."""

from collections import deque

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout

from .chrome import action
from .overlay import exclude_from_capture


class Sidebar(QFrame):
    def __init__(self, bar):
        super().__init__(bar, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Skyfall conversation")
        self.entries = deque(maxlen=64)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame()
        panel.setObjectName("panel")
        outer.addWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        header = QHBoxLayout()
        title = QLabel("Conversation")
        title.setObjectName("heading")
        header.addWidget(title, 1)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setObjectName("link")
        self.clear_btn.clicked.connect(self.clear)
        header.addWidget(self.clear_btn)
        self.dismiss = action("close", "Hide conversation", self.hide)
        header.addWidget(self.dismiss)
        layout.addLayout(header)
        self.view = QTextEdit()
        self.view.setReadOnly(True)
        self.view.setUndoRedoEnabled(False)
        self.view.setAcceptRichText(False)
        self.view.setAccessibleName("Task messages")
        self.view.setPlaceholderText("Your requests, progress and replies will appear here.")
        self.view.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self.view, 1)
        self.stop_btn = QPushButton("Stop task")
        self.stop_btn.setObjectName("stop")
        self.stop_btn.clicked.connect(bar.stop)
        layout.addWidget(self.stop_btn)
        footer = QLabel("This session only  ·  Cleared on exit")
        footer.setObjectName("muted")
        layout.addWidget(footer)

    def open(self):
        area = self.parentWidget().screen().availableGeometry().adjusted(12, 12, -12, -12)
        width = min(340, area.width())
        height = min(580, area.height())
        y = area.top()
        bar = self.parentWidget().geometry()
        if bar.right() >= area.right() - width and bar.bottom() + 200 < area.bottom():
            y = bar.bottom() + 8
            height = min(height, area.bottom() - y + 1)
        self.setGeometry(area.right() - width + 1, y, width, height)
        exclude_from_capture(self)
        self.show()
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.open()

    def clear(self):
        self.entries.clear()
        self.view.clear()

    def status(self, text):
        if text.startswith((
            "Starting", "Listening locally", "Heard ·", "Saved to Windows Credential",
            "Looking for models on", "Select a model below", "Review the data below",
            "Reply in the conversation sidebar.", "Running · Escape",
            "Send a task to try your model.", "Saved key selected.", "Environment key selected.",
            "Session key selected.", "Check the task and app", "Draft only.",
            "Review access before starting", "Paused · Enter to update",
            "Kept your existing draft", "Return to the task box",
        )):
            return
        self.add("Progress" if text.startswith(("Planning ·", "Step ")) else "Skyfall", text)

    def add(self, role, text):
        entry = (role, text[:8192])
        if self.entries and self.entries[-1] == entry:
            return
        scroll = self.view.verticalScrollBar()
        previous = scroll.value()
        follow = previous >= scroll.maximum() - 2
        self.entries.append(entry)
        self.view.clear()
        cursor = QTextCursor(self.view.document())
        for i, (speaker, body) in enumerate(self.entries):
            block = QTextBlockFormat()
            block.setTopMargin(16 if i else 0)
            if i:
                cursor.insertBlock(block)
            heading = QTextCharFormat()
            heading.setForeground(QColor("#ff9645" if speaker in ("Skyfall", "Model reply") else "#9f9fa9"))
            heading.setFontWeight(QFont.DemiBold)
            heading.setFontPointSize(8.5)
            cursor.insertText(speaker, heading)
            block.setTopMargin(3)
            cursor.insertBlock(block)
            message = QTextCharFormat()
            message.setForeground(QColor("#9f9fa9" if speaker == "Progress" else "#f3f3f6"))
            message.setFontPointSize(9.25 if speaker == "Progress" else 10.5)
            cursor.insertText(body, message)
        scroll.setValue(scroll.maximum() if follow else previous)


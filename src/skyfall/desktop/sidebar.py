"""Session-only text view. No browser, links, clipboard writes or automatic replay."""

from collections import deque

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout

from .chrome import action
from .orb import OrbWidget
from .overlay import exclude_from_capture


def _divider():
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


class Sidebar(QFrame):
    def __init__(self, bar):
        super().__init__(bar, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Skyfall conversation")
        self.entries = deque(maxlen=64)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        panel = QFrame()
        panel.setObjectName("panel")
        outer.addWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(8)
        self.badge = OrbWidget(size=20, core_ratio=0.72, interactive=False)
        header.addWidget(self.badge)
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
        layout.addWidget(_divider())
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
        layout.addWidget(_divider())
        footer = QLabel("Session only · Cleared on exit")
        footer.setObjectName("muted")
        layout.addWidget(footer)

    def open(self):
        area = self.parentWidget().screen().availableGeometry().adjusted(12, 12, -12, -12)
        width = min(368, area.width())
        height = min(620, area.height())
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
            head_fmt = QTextBlockFormat()
            body_fmt = QTextBlockFormat()
            head_char = QTextCharFormat()
            body_char = QTextCharFormat()
            if speaker == "You":
                head_fmt.setTopMargin(14 if i else 0)
                head_fmt.setBottomMargin(2)
                head_fmt.setLeftMargin(44)
                head_fmt.setRightMargin(4)
                head_fmt.setAlignment(Qt.AlignRight)
                head_char.setForeground(QColor("#a8a8b6"))
                head_char.setFontWeight(QFont.DemiBold)
                head_char.setFontPointSize(8.25)

                body_fmt.setTopMargin(2)
                body_fmt.setBottomMargin(4)
                body_fmt.setLeftMargin(44)
                body_fmt.setRightMargin(4)
                body_fmt.setAlignment(Qt.AlignRight)
                body_char.setForeground(QColor("#f5f5f8"))
                body_char.setFontPointSize(9.5)
            elif speaker in ("Skyfall", "Model reply"):
                head_fmt.setTopMargin(14 if i else 0)
                head_fmt.setBottomMargin(2)
                head_fmt.setAlignment(Qt.AlignLeft)
                head_char.setForeground(QColor("#ff9f4e"))
                head_char.setFontWeight(QFont.DemiBold)
                head_char.setFontPointSize(8.5)

                body_fmt.setTopMargin(2)
                body_fmt.setBottomMargin(2)
                body_fmt.setRightMargin(8)
                body_fmt.setAlignment(Qt.AlignLeft)
                body_char.setForeground(QColor("#f5f5f8"))
                body_char.setFontPointSize(9.75)
            else:
                head_fmt.setTopMargin(10 if i else 0)
                head_fmt.setBottomMargin(1)
                head_fmt.setAlignment(Qt.AlignLeft)
                head_char.setForeground(QColor("#8e8e9c"))
                head_char.setFontWeight(QFont.DemiBold)
                head_char.setFontPointSize(8.0)

                body_fmt.setTopMargin(1)
                body_fmt.setBottomMargin(2)
                body_fmt.setAlignment(Qt.AlignLeft)
                body_char.setForeground(QColor("#8e8e9c"))
                body_char.setFontPointSize(8.5)

            if i:
                cursor.insertBlock(head_fmt)
            else:
                cursor.setBlockFormat(head_fmt)
            cursor.insertText(speaker, head_char)
            cursor.insertBlock(body_fmt)
            cursor.insertText(body, body_char)
        scroll.setValue(scroll.maximum() if follow else previous)


"""Native Qt workspace. All capture, speech, and inference run off the UI thread."""

from __future__ import annotations

import asyncio
import threading
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QRectF, QSignalBlocker, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QIcon, QPainter, QPixmap, QShortcut
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QInputDialog,
    QLayout,
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import cli
from ..audio import local_speech
from ..capture.displays import list_displays
from ..config import normalize_base_url, split_spec
from ..safety import egress
from ..safety.gate import TypedLine
from . import native
from .overlay import Approval, AreaPicker, Overlay, Pill, ScreenAccessFrame
from .store import configuration as load_config, save_key, Store
from ..redact import redact
from .handsfree import drive
from .session import DEMO, MODELS, VOICE_MODEL, Session, dictate

ASSETS = Path(__file__).parent
ICONS = {
    "down": "M5 9l7 7 7-7",
    "up": "M5 15l7-7 7 7",
    "send": "M12 20V4m-7 7 7-7 7 7",
    "close": "M6 6l12 12M6 18 18 6",
    "square": "M6 6h12v12H6Z",
    "mic": "M9 5a3 3 0 1 1 6 0v7a3 3 0 1 1-6 0ZM5 11a7 7 0 1 0 14 0M12 18v4m-3 0h6",
    "arrow": "M5 12h14m-6-6 6 6-6 6",
}


def icon(name, color="#31578c"):
    fill = color if name == "square" else "none"
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path stroke="{color}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" fill="{fill}" d="{ICONS[name]}"/></svg>'
    image = QPixmap(48, 48)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return QIcon(image)


def label(text, style="muted"):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(style)
    item.setWordWrap(True)
    return item


def button(text, action, symbol="", style=""):
    item = QPushButton(text)
    item.setObjectName(style)
    if symbol:
        item.setIcon(icon(symbol, "white" if style in ("primary", "round") else "#30333a"))
        item.setIconSize(QSize(19, 19))
    item.setCursor(Qt.CursorShape.PointingHandCursor)
    item.clicked.connect(action)
    return item


def row(parent, *widgets):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    parent.addLayout(layout)
    for w in widgets:
        if w is None:
            layout.addStretch()
        else:
            layout.addWidget(w)
    return layout


class Worker(QThread):
    message = Signal(str)
    phase = Signal(str)
    approval = Signal(object)
    mark = Signal(object, object, object)

    def __init__(self, work):
        super().__init__()
        self.work = work
        self.error = ""
        self.value = None

    def run(self):
        try:
            self.value = self.work()
        except Exception as exc:
            self.error = (redact(str(exc)) or type(exc).__name__)[:360]


class Prompt(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, event):
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submitted.emit()
        else:
            super().keyPressEvent(event)


def glass(name, parent=None):
    frame = QFrame(parent)
    frame.setObjectName(name)
    return frame


def tool(text, action, symbol, style="bare", size=32):
    item = button("", action, symbol, style)
    item.setAccessibleName(text)
    item.setToolTip(text)
    item.setFixedSize(size, size)
    if symbol == "square":
        item.setIconSize(QSize(15, 15))
    return item


def orb():
    return QIcon(str(ASSETS / "orb.svg"))


class Floating(QWidget):
    """An anchored surface. Resizing never moves the top of the bar."""

    def setup_surface(self):
        self.setObjectName("root")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Skyfall")
        self.setWindowIcon(orb())
        self.setStyleSheet((ASSETS / "style.qss").read_text(encoding="utf-8").replace("@assets", ASSETS.as_posix()))
        self.outer = QVBoxLayout(self)
        self.outer.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        self.outer.setContentsMargins(16, 12, 16, 18)
        self.outer.setSpacing(7)
        self.outer.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.drag = None

    def paintEvent(self, event):
        # A QGraphicsDropShadowEffect expands Qt's layered-window dirty rectangle
        # past the backing store during resize. Draw inside the surface instead.
        super().paintEvent(event)
        if not self.isWindow():
            return
        painter = QPainter(self)
        painter.setClipRect(self.rect())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        bounds = QRectF(self.rect())
        for frame in self.findChildren(QFrame, options=Qt.FindChildOption.FindDirectChildrenOnly):
            radius = {"shell": 28, "panel": 20, "capsule": 16}.get(frame.objectName())
            if radius is None or frame.isHidden():
                continue
            for d in range(10, 0, -1):
                painter.setBrush(QColor(15, 25, 50, 11 - d))
                rect = QRectF(frame.geometry().adjusted(-d, 3 - d, d, 3 + d)).intersected(bounds)
                if not rect.isEmpty():
                    painter.drawRoundedRect(rect, radius + d, radius + d)
        painter.end()

    def dock(self, screen=None, origin=None):
        self.outer.activate()
        area = (screen or self.screen()).availableGeometry()
        x = area.center().x() if origin is None else origin
        self.move(max(area.left() - 6, min(x - self.width() // 2, area.right() - self.width() + 6)), area.top() + 2)

    def mousePressEvent(self, event):
        if not self.isWindow():
            event.ignore()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if not self.isWindow():
            event.ignore()
            return
        if self.drag is not None:
            self.move(event.globalPosition().toPoint() - self.drag)

    def mouseReleaseEvent(self, event):
        if not self.isWindow():
            event.ignore()
            return
        if self.drag is not None:
            self.drag = None
            screen = QApplication.screenAt(event.globalPosition().toPoint()) or self.screen()
            area = screen.availableGeometry()
            fraction = (event.globalPosition().x() - area.left()) / area.width()
            self.dock(screen, area.left() if fraction < 0.33 else area.right() if fraction > 0.67 else None)


class Indicator(Floating):
    """Keep Stop reachable without activating the workspace over the target app."""

    def __init__(self, cancel, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.Widget
            if parent is not None
            else Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setup_surface()
        self.outer.setSpacing(0)
        if parent is not None:
            self.outer.setContentsMargins(0, 0, 0, 0)
        self.symbol = QLabel()
        self.symbol.setPixmap(orb().pixmap(52, 52))
        self.outer.addWidget(self.symbol, 0, Qt.AlignmentFlag.AlignHCenter)
        pill = glass("capsule")
        controls = QHBoxLayout(pill)
        controls.setContentsMargins(12, 4, 5, 4)
        self.status = label("Listening", "status")
        self.status.setWordWrap(False)
        controls.addWidget(self.status)
        self.stop = tool("Stop task", cancel, "square", "round", 24)
        controls.addWidget(self.stop)
        self.outer.addWidget(pill)


class Workspace(Floating):
    def __init__(self):
        super().__init__(
            None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setup_surface()
        self.pill = Pill()
        self.overlay = Overlay()
        self.access_frame = ScreenAccessFrame()
        self.area_picker = AreaPicker()
        self.area = None
        self.area_picker.picked.connect(self.set_area)
        self.area_picker.cancelled.connect(self.area_cancelled)
        self.store = Store()
        self.typed_line = TypedLine()
        self.indicator = Indicator(self.cancel)
        self.listening = Indicator(self.record, self)
        self.outer.addWidget(self.listening, 0, Qt.AlignmentFlag.AlignHCenter)
        self.listening.hide()
        self.worker = None
        self.closing = False
        self.session = None
        self.records = []
        self.draft = ""
        self.default = "Ollama"
        self.listening_task = None
        self.pages = QStackedWidget()
        self.nav = []
        self.build_task()
        self.panel = glass("panel")
        panel = QVBoxLayout(self.panel)
        panel.setContentsMargins(14, 12, 14, 14)
        panel.setSpacing(8)
        for i, name in enumerate(["Controls", "History", "Voice setup", "Privacy"]):
            nav = button(name, lambda checked=False, i=i: self.show_page(i), style="nav")
            nav.setCheckable(True)
            self.nav.append(nav)
        row(panel, *self.nav, None, tool("Hide controls", self.fold, "up"))
        panel.addWidget(self.pages)
        self.build_controls()
        self.build_history()
        self.build_voice()
        self.build_privacy()
        self.privacy_error = ""
        if self.saved_settings_available():
            self.restore_privacy()
            self.restore_history()
        else:
            self.remember.setEnabled(False)
        if QApplication.platformName() == "windows":
            self.restore_voice()
            self.speech.activated.connect(self.save_voice)
            self.voice_language.activated.connect(self.save_voice)
        self.panel.setFixedWidth(510)
        self.outer.addWidget(self.panel)
        self.panel.hide()
        self.provider_changed()
        self.use_model()
        self.log.textChanged.connect(self.sync_log)
        QShortcut("Ctrl+Return", self, activated=self.submit)
        QShortcut("Ctrl+M", self, activated=self.record)
        QShortcut("Ctrl+D", self, activated=self.record)
        QShortcut("Ctrl+Shift+D", self, activated=self.start_drive)
        QShortcut("Ctrl+H", self, activated=lambda: self.show_page(1))
        QShortcut("Escape", self, activated=self.escape)
        self.dock(QApplication.screenAt(QCursor.pos()))
        self.editor.setFocus()

    def page(self):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        pane = QWidget()
        pane.setObjectName("page")
        area.setWidget(pane)
        self.pages.addWidget(area)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(4, 2, 4, 3)
        layout.setSpacing(8)
        return layout

    def fold(self):
        self.panel.hide()
        self.sync_log()
        self.chip.setChecked(False)
        self.editor.setFocus()

    def toggle_controls(self):
        if self.panel.isHidden():
            self.show_page(0)
        else:
            self.fold()

    def show_page(self, i):
        if self.worker:
            return
        self.pages.setCurrentIndex(i)
        for idx, nav in enumerate(self.nav):
            nav.setChecked(idx == i)
        if i == 2:
            self.voice_status()
        if i == 0:
            self.refresh_displays()
            self.refresh_apps()
        self.pages.setFixedHeight(
            min([438, 324, 345, 310][i], max(125, self.screen().availableGeometry().height() - 255))
        )
        self.panel.show()
        self.result_box.hide()
        self.chip.setChecked(True)

    def escape(self):
        if self.worker:
            self.cancel()
        elif self.panel.isVisible():
            self.fold()
        elif self.result_box.isVisible():
            self.log.clear()
        else:
            self.showMinimized()

    def restore_bar(self):
        if self.worker and self.operation in ("task", "handsfree"):
            self.indicator.raise_()
            return
        self.showNormal()
        self.dock(QApplication.screenAt(QCursor.pos()))
        self.raise_()
        self.activateWindow()
        self.editor.setFocus()

    def summon(self):
        if QApplication.activeModalWidget() is not None:
            QApplication.activeModalWidget().raise_()
            return
        if self.worker:
            if self.operation == "voice":
                self.record()
            elif self.operation in ("handsfree", "task"):
                self.cancel()
            else:
                self.restore_bar()
            return
        if self.isActiveWindow() and not self.isMinimized():
            self.showMinimized()
        else:
            self.restore_bar()

    def sync_log(self):
        self.result_box.setVisible(bool(self.log.toPlainText()) and self.panel.isHidden() and self.listening.isHidden())

    def build_task(self):
        self.shell = shell = glass("shell")
        shell.setMinimumHeight(58)
        shell.setFixedWidth(510)
        bar = QHBoxLayout(shell)
        bar.setContentsMargins(9, 9, 9, 9)
        bar.setSpacing(7)
        self.badge = tool("Skyfall controls", self.toggle_controls, "", size=38)
        self.badge.setIcon(orb())
        self.badge.setIconSize(QSize(38, 38))
        self.editor = Prompt()
        self.editor.setObjectName("prompt")
        self.editor.setTabChangesFocus(True)
        self.editor.setAccessibleName("Task draft")
        self.editor.setPlaceholderText("Ask Skyfall anything")
        self.editor.setFixedHeight(31)
        self.editor.document().setDocumentMargin(4)
        self.editor.submitted.connect(self.submit)
        self.editor.textChanged.connect(self.fit_prompt)
        self.editor.document().documentLayout().documentSizeChanged.connect(self.fit_prompt)
        self.chip = button("Drive", self.toggle_controls, "down", "chip")
        self.chip.setCheckable(True)
        self.chip.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.chip.setIconSize(QSize(14, 14))
        self.mic = tool("Dictate a draft (Ctrl+D)", self.record, "mic")
        self.go = tool("Send task (Enter)", self.submit, "send", "round", 34)
        self.stop = tool("Stop", self.cancel, "square", "round", 34)
        self.stop.hide()
        self.hide_bar = tool("Minimize Skyfall", self.showMinimized, "close", size=28)
        for widget in [self.badge, self.editor, self.chip, self.mic, self.go, self.stop, self.hide_bar]:
            bar.addWidget(widget, 1 if widget is self.editor else 0)
        self.outer.addWidget(shell)
        self.info = glass("capsule")
        info = QHBoxLayout(self.info)
        info.setContentsMargins(13, 2, 8, 2)
        info.setSpacing(6)
        self.provider_hint = label("", "status")
        self.provider_hint.setWordWrap(False)
        self.drive = button("Voice Drive", self.start_drive, "mic", "link")
        self.drive.setToolTip("Act on each spoken request after a pause (Ctrl+Shift+D)")
        self.drive.setIconSize(QSize(16, 16))
        self.demo_button = button("Try demo", self.try_demo, style="link")
        self.custom = button("Use my own task", self.use_model, style="link")
        info.addWidget(self.provider_hint)
        info.addWidget(self.drive)
        info.addWidget(self.demo_button)
        info.addWidget(self.custom)
        self.outer.addWidget(self.info, 0, Qt.AlignmentFlag.AlignHCenter)
        self.result_box = glass("panel")
        self.result_box.setFixedWidth(510)
        result = QVBoxLayout(self.result_box)
        result.setContentsMargins(17, 8, 12, 12)
        self.state = label("Ready", "status")
        self.state.setWordWrap(False)
        row(
            result,
            self.state,
            None,
            button("Copy", self.copy_result, style="link"),
            button("History", lambda: self.show_page(1), style="link"),
            tool("Dismiss activity", lambda: self.log.clear(), "close", size=26),
        )
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setAccessibleName("Current activity")
        self.log.setMaximumBlockCount(300)
        self.log.setFixedHeight(94)
        result.addWidget(self.log)
        self.outer.addWidget(self.result_box)
        self.result_box.hide()

    def copy_result(self):
        QApplication.clipboard().setText(self.log.toPlainText())

    def try_demo(self):
        if not self.worker:
            self.provider.setCurrentIndex(0)
            self.submit()

    def fit_prompt(self):
        lines = self.editor.document().lineCount()
        self.editor.setFixedHeight(31 + min(3, max(0, lines - 1)) * 22)

    def build_controls(self):
        pane = self.page()
        self.provider = QComboBox()
        self.provider.setAccessibleName("Provider")
        self.provider.addItems(MODELS.keys())
        self.model = QLineEdit()
        self.model.setAccessibleName("Model ID")
        self.model.setPlaceholderText("Model ID")
        self.mode = QComboBox()
        self.mode.setAccessibleName("Control mode")
        self.mode.addItems(["Preview", "Drive", "Background", "Guide"])
        self.mode.setCurrentText("Drive")
        self.target = QComboBox()
        self.target.setAccessibleName("App to share")
        self.target.setMinimumContentsLength(12)
        self.target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.target.addItem("Entire display", None)
        self.target.currentIndexChanged.connect(self.mode_changed)
        self.decider = QComboBox()
        self.decider.setAccessibleName("Decision model")
        self.decider.addItems(["local", "structured", "openai", "gemini-decision", "jev", "nemotron"])
        self.decider.setToolTip(
            "Safety classifier: 'local' checks keywords blindly; 'structured', 'openai', or 'gemini-decision' inspect the screenshot."
        )
        self.confirm_box = QCheckBox("Confirm risky steps")
        self.confirm_box.setChecked(False)
        self.confirm_box.setToolTip(
            "Ask Cancel/Now before sending, deleting, paying, passwords, or unknown clicks under local safety."
        )
        self.endpoint = QLineEdit()
        self.endpoint.setPlaceholderText("OpenAI compatible endpoint URL")
        self.endpoint.setAccessibleName("Custom endpoint")
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret.setPlaceholderText("API key in Credential Manager")
        self.secret.setAccessibleName("API key")
        self.key_notice = label("", "status")
        self.display = QComboBox()
        self.display.setAccessibleName("Screen to share")
        self.display.setMinimumContentsLength(8)
        self.display.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.refresh_displays()
        self.area_button = button("Select area", self.pick_area)
        self.area_button.setToolTip("Share and act within a chosen rectangle on the selected display")
        self.clear_area_button = button("Full screen", lambda: self.set_area(None), style="link")
        self.clear_area_button.hide()
        self.local_ocr_box = QCheckBox("Local OCR labels")
        self.local_ocr_box.setToolTip("Click or mark quoted screen labels locally without calling a cloud model")
        self.landmarks_box = QCheckBox("Visual landmarks")
        self.landmarks_box.setToolTip("Number candidate screen controls before planner turns")
        self.review_box = QCheckBox("Review clicks")
        self.review_box.setToolTip("Require a blind second opinion for pixel clicks. Disagreement stops the task.")
        self.review_model = QLineEdit()
        self.review_model.setAccessibleName("Click review provider and model")
        self.review_model.setPlaceholderText("Reviewer · provider:model (blank uses planner)")
        self.review_model.hide()
        self.review_box.toggled.connect(self.review_model.setVisible)
        self.goal_check_box = QCheckBox("Save check")
        self.goal_check_box.setToolTip("Check accessibility text and, if enabled, local OCR for unsaved changes")
        row(pane, label("Model", "heading"), None, self.provider)
        pane.addWidget(self.model)
        pane.addWidget(self.endpoint)
        row(pane, label("Share"), self.target, button("Refresh", self.refresh_apps, style="link"), None, self.display)
        row(pane, label("Area"), None, self.area_button, self.clear_area_button)
        row(pane, label("Safety model"), self.decider, None, self.confirm_box)
        row(pane, self.local_ocr_box, self.landmarks_box, self.goal_check_box, self.review_box)
        pane.addWidget(self.review_model)
        row(
            pane,
            self.secret,
            button("Save key", self.store_key),
            button("Remove", lambda: self.store_key(clear=True), style="link"),
        )
        pane.addWidget(self.key_notice)
        row(pane, self.mode, None, button("Done", self.fold, style="primary"))
        self.scope = label("")
        pane.addWidget(self.scope)
        self.shortcut_hint = label("Shift+Enter for a new line")
        self.shortcut_hint.setWordWrap(False)
        row(
            pane,
            self.shortcut_hint,
            None,
            button("Quit Skyfall", self.close, style="link"),
        )
        pane.addStretch()

        self.provider.currentTextChanged.connect(self.provider_changed)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self._demo = False
        self.models = dict(MODELS)
        self.auto_decider = True
        try:
            cfg = load_config()
            self.local_ocr_box.setChecked(cfg.local_ocr)
            self.landmarks_box.setChecked(cfg.use_landmarks)
            self.goal_check_box.setChecked(cfg.goal_check)
            self.review_box.setChecked(cfg.review_clicks)
            self.review_model.setText(cfg.review_provider)
            if "decider" in cfg.named:
                # Preserve the entire spec. In particular, "structured" alone
                # would use the planner, and "jev" alone would bypass OpenRouter.
                self.auto_decider = False
                idx = self.decider.findText(cfg.decider)
                if idx < 0:
                    vendor = split_spec(cfg.decider)[0]
                    self.decider.addItem(f"Configured · {vendor}", cfg.decider)
                    idx = self.decider.count() - 1
                self.decider.setCurrentIndex(idx)
            configured = cfg.provider
            # If the default provider has no key, offer an already configured
            # vision model. Sharing still requires explicit endpoint consent.
            if not cli._vendor_has_key(cfg, configured):
                for candidate in ("Gemini", "OpenAI", "Anthropic", "OpenRouter"):
                    if cli._vendor_has_key(cfg, MODELS[candidate]):
                        self.default = candidate
                        break
            for name, spec in MODELS.items():
                if spec != DEMO and split_spec(spec)[0] == split_spec(configured)[0]:
                    self.models[name] = configured
                    if cli._vendor_has_key(cfg, configured):
                        self.default = name
        except ValueError as exc:
            self.log.setPlainText(redact(str(exc)))
        self.decider.activated.connect(self.choose_decider)
        self.decider.currentIndexChanged.connect(self.choose_decider)
        self.endpoint.editingFinished.connect(self.refresh_default_decider)
        self.previous = ""
        self.editor.textChanged.connect(self.mark_previous)
        self.model.textChanged.connect(self.mark_previous)
        self.display.currentIndexChanged.connect(lambda: self.set_area(None))
        self.display.currentIndexChanged.connect(self.mark_previous)
        self.display.currentIndexChanged.connect(self.mode_changed)
        self.mode.currentIndexChanged.connect(self.mark_previous)

    def pick_area(self):
        if self.worker:
            return
        screen = self.display.currentData()
        if screen is None:
            self.refresh_displays()
            screen = self.display.currentData()
        if screen is None:
            self.state.setText("No display")
            return
        self.fold()
        self.hide()
        self.state.setText("Drag an area · Esc cancels")
        self.area_picker.open_for(screen)

    def set_area(self, rect):
        self.area = tuple(int(v) for v in rect) if rect is not None else None
        if self.area is None:
            self.area_button.setText("Select area")
            self.clear_area_button.hide()
        else:
            self.area_button.setText(f"Area {self.area[2]}×{self.area[3]}")
            self.clear_area_button.show()
        if self.isHidden():
            self.restore_bar()
            self.state.setText(f"Area {self.area[2]}×{self.area[3]}" if self.area else "Ready")
        if hasattr(self, "_demo"):
            self.mode_changed()

    def area_cancelled(self):
        if self.isHidden():
            self.restore_bar()
        self.state.setText("Ready")

    def mark_previous(self):
        if not self.worker and self.log.toPlainText():
            self.state.setText("Previous activity")

    def refresh_apps(self):
        chosen = self.target.currentData()
        try:
            choices = native.apps()
        except Exception:
            choices = []
        self.target.blockSignals(True)
        self.target.clear()
        self.target.addItem("Entire display", None)
        for app in choices:
            self.target.addItem(f"{app.name} · {app.pid}", app)
        if chosen:
            self.target.setCurrentIndex(next((i + 1 for i, v in enumerate(choices) if v == chosen), -1))
            self.target.setPlaceholderText("Reselect app")
        self.target.blockSignals(False)
        self.mode_changed()

    def current_config(self):
        cfg = load_config()
        if self.provider.currentText() == "OpenAI compatible" and self.endpoint.text().strip():
            cfg.base_urls["openai-compatible"] = self.endpoint.text().strip()
            if cfg.base_url("openai-compatible") != normalize_base_url(self.endpoint.text().strip()):
                raise ValueError("The configured environment endpoint takes precedence.")
        if hasattr(self, "local_ocr_box"):
            cfg.local_ocr = self.local_ocr_box.isChecked()
            cfg.use_landmarks = self.landmarks_box.isChecked()
            cfg.goal_check = self.goal_check_box.isChecked()
            cfg.review_clicks = self.review_box.isChecked()
            cfg.review_provider = self.review_model.text().strip()
        return cfg

    def store_key(self, *, clear=False):
        try:
            cfg = self.current_config()
            vendor = split_spec(self.spec())[0]
            if not clear and not self.secret.text().strip():
                self.key_notice.setText("Enter an API key first.")
                return
            save_key(cfg, vendor, "" if clear else self.secret.text().strip())
            self.key_notice.setText("Removed." if clear else "Saved to Windows Credential Manager.")
        except Exception:
            self.key_notice.setText("Check the provider, endpoint and Windows credentials.")
        finally:
            self.secret.clear()

    def refresh_displays(self):
        previous = self.display.currentData()
        had_selection = self.display.count() > 0
        self.display.blockSignals(True)
        self.display.clear()
        try:
            for i, screen in enumerate(list_displays(), 1):
                self.display.addItem(f"Display {i}", screen)
                self.display.setItemData(
                    i - 1, f"{int(screen.width_pt)} × {int(screen.height_pt)}", Qt.ItemDataRole.ToolTipRole
                )
        except Exception:
            pass  # display enumeration may fail transiently on headless/locked desktops; fallback below handles empty list
        if not self.display.count():
            self.display.addItem("No displays")
        elif had_selection:
            self.display.setPlaceholderText("Select display")
            match = next((i for i in range(self.display.count()) if self.display.itemData(i) == previous), -1)
            self.display.setCurrentIndex(match)
        self.display.blockSignals(False)
        if hasattr(self, "_demo"):
            self.mode_changed()

    def choose_decider(self):
        self.auto_decider = False

    def refresh_default_decider(self, cfg=None):
        """Recheck locality when the UI overrides the planner from load_config."""
        if not self.auto_decider or self._demo:
            return
        try:
            cfg = cfg or self.current_config()
            local = egress.is_local("provider", self.spec(), cfg)
            default = "local" if local or cfg.decider == "local" else "openai"
        except ValueError:
            # An incomplete endpoint is validated again before sharing.
            default = "local"
        with QSignalBlocker(self.decider):
            self.decider.setCurrentText(default)

    def decision_spec(self):
        configured = self.decider.currentData()
        if configured:
            return configured
        choice = self.decider.currentText()
        if choice == "structured":
            return "structured:" + self.spec()
        if choice == "openai":
            return cli.DEFAULT_PING_MODELS["openai"]
        return choice

    def provider_changed(self):
        if self.previous and not self._demo:
            self.models[self.previous] = self.spec()
        if not self._demo:
            self.draft = self.editor.toPlainText()
        self.previous = self.provider.currentText()
        self.secret.clear()
        self.key_notice.clear()
        self.endpoint.setVisible(self.previous == "OpenAI compatible")
        spec = self.models[self.previous]
        self._demo = spec == DEMO
        self.log.clear()
        self.state.setText("Ready")
        self.mode.setVisible(not self._demo)
        self.mode.setEnabled(not self._demo)
        self.model.setVisible(not self._demo)
        self.display.setVisible(not self._demo)
        self.model.setText(split_spec(spec)[1])
        self.refresh_default_decider()
        self.editor.setReadOnly(self._demo)
        self.editor.setPlainText("Type hello on a sample screen" if self._demo else self.draft)
        self.custom.setVisible(self._demo)
        self.demo_button.setVisible(not self._demo)
        self.drive.setVisible(not self._demo)
        self.mic.setVisible(not self._demo)
        self.mode_changed()

    def mode_changed(self):
        if self._demo:
            tip, action = "Scripted example. No screen capture, network requests or real clicks.", "Run demo"
        elif self.mode.currentIndex() == 2:
            tip, action = "Share a single app. Only its supported controls receive input.", "Review background"
        elif self.mode.currentIndex() == 3:
            tip, action = "Show instructions on the screen without sending input.", "Show guide"
        elif self.mode.currentIndex():
            tip, action = (
                "Shares the entire selected display and can control your PC. Press Esc twice to stop.",
                "Review drive",
            )
        else:
            tip, action = (
                "Shares the entire selected display with your model. No mouse or keyboard input.",
                "Preview task",
            )
        if self.target.currentData() and self.mode.currentIndex() == 0:
            tip = "Share the selected app and preview the plan without posting input."
        single_app = bool(self.target.currentData())
        if hasattr(self, "area_button"):
            self.area_button.setVisible(not self._demo)
            self.area_button.setEnabled(not self._demo and not single_app)
            self.clear_area_button.setVisible(bool(self.area) and not self._demo and not single_app)
            self.local_ocr_box.setVisible(not self._demo)
            self.landmarks_box.setVisible(not self._demo)
            self.goal_check_box.setVisible(not self._demo)
            self.review_box.setVisible(not self._demo)
            self.review_model.setVisible(not self._demo and self.review_box.isChecked())
            self.confirm_box.setVisible(not self._demo)
        self.scope.setText(tip)
        self.go.setToolTip(action + " (Enter)")
        self.go.setAccessibleName(action)
        self.chip.setText("Demo" if self._demo else self.mode.currentText())
        scope_label = self.display.currentText() or "Select display"
        if self.area and not single_app:
            scope_label += f" ({self.area[2]}×{self.area[3]})"
        self.provider_hint.setText(
            "Offline · Sample screen" if self._demo else f"{self.provider.currentText()}  ·  {scope_label}"
        )
        self.chip.setToolTip(tip)

    def spec(self):
        return (
            DEMO if self._demo else split_spec(MODELS[self.provider.currentText()])[0] + ":" + self.model.text().strip()
        )

    def use_model(self):
        self.provider.setCurrentText(self.default)
        self.fold()
        self.editor.setFocus()

    def build_history(self):
        pane = self.page()
        row(pane, label("History", "title"), None, button("Clear history", self.clear))
        self.remember = QCheckBox("Remember up to 20 tasks on this Windows account")
        pane.addWidget(self.remember)
        self.remember.toggled.connect(self.toggle_history)
        self.forget_pending = False
        self.history_notice = label("", "status")
        self.history_notice.hide()
        pane.addWidget(self.history_notice)
        self.history = QComboBox()
        self.history.setAccessibleName("Recent tasks")
        self.history.setMinimumContentsLength(15)
        self.history.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        pane.addWidget(self.history)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFixedHeight(66)
        self.details.setAccessibleName("Run details")
        self.details.setPlaceholderText("Run a task to see its activity here.")
        pane.addWidget(self.details)
        self.reuse = button("Reuse task", self.recall, "arrow")
        self.reuse.setEnabled(False)
        self.teach_button = button("Record routine", self.teach)
        self.save_button = button("Finish", lambda: self.finish.set())
        self.save_button.hide()
        row(pane, self.teach_button, self.save_button, None, self.reuse)
        self.routine_list = QComboBox()
        self.routine_list.setAccessibleName("Recorded routines")
        self.routine_list.setMinimumContentsLength(12)
        self.routine_list.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        row(pane, self.routine_list, button("Replay", self.replay), button("Clear routines", self.clear_routines))
        self.history.currentIndexChanged.connect(self.view_record)

    def teach(self):
        from .teach import record

        target = self.target.currentData()
        screen = self.display.currentData()
        if self.worker or not target or not screen:
            self.details.setPlainText("Choose a display and one app under Controls first.")
            return
        try:
            privacy = self.privacy_policy()
        except ValueError as exc:
            self.details.setPlainText(str(exc))
            return
        name, ok = QInputDialog.getText(
            self,
            "Record routine",
            "Record clicks and public fields (Search, City, Category and similar) in "
            + target.name
            + " for up to 60 seconds. Only control labels and placeholders are saved. Choose a routine name.",
        )
        if not ok or not name.strip():
            return
        self.teach_button.hide()
        self.save_button.show()
        self.details.setPlainText(
            "Recording " + target.name + " locally. Click named controls, then Finish. Stop discards this recording."
        )
        self.begin(
            "teach",
            lambda: asyncio.run(record(screen, target, name.strip(), self.discard, self.finish, privacy=privacy)),
        )

    def clear_routines(self):
        if (
            not self.worker
            and QMessageBox.question(
                self,
                "Clear routines",
                "Delete all saved routines?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            == QMessageBox.StandardButton.Yes
        ):
            try:
                self.store.clear("routine")
            except Exception:
                self.details.setPlainText("Could not delete saved routines. Check database access and try again.")
                return
            self.routine_list.clear()

    def replay(self):
        from .teach import materialize

        entry = self.routine_list.currentData()
        target = self.target.currentData()
        if self.worker or not entry:
            return
        if not target or target.name != entry["plan"]["target"] or self.mode.currentIndex() not in (0, 2) or self._demo:
            self.details.setPlainText(
                "Select " + entry["plan"]["target"] + " and Preview or Background under Controls."
            )
            return
        term = []
        fields = [step for step in entry["plan"]["steps"] if "word" in step]
        for index, field in enumerate(fields, 1):
            value, ok = QInputDialog.getText(
                self,
                f"Routine input {index} of {len(fields)}",
                f"{field['label']} · Public text only (up to 96 characters)",
            )
            if not ok:
                return
            term.append(value)
        try:
            recipe = materialize(entry, term)
        except ValueError as exc:
            self.details.setPlainText(str(exc))
            return
        self.editor.setPlainText("run " + entry["name"])
        self.submit(recipe=recipe, controls=entry["controls"])

    def view_record(self, index):
        self.details.setPlainText(self.records[index][2] if index >= 0 else "")
        self.reuse.setEnabled(index >= 0)

    @staticmethod
    def saved_settings_available():
        import sys

        return sys.platform == "win32" and QApplication.platformName() == "windows"

    def restore_history(self):
        try:
            for entry in self.store.read("routine"):
                self.routine_list.addItem(entry["name"], entry)
        except Exception:
            self.details.setPlainText("Could not read saved routines.")
        try:
            preference = self.store.read("remember")
            if preference and preference[0] is True:
                records = self.store.read("history")
                if not all(
                    isinstance(item, list) and len(item) == 4 and all(isinstance(v, str) for v in item)
                    for item in records
                ):
                    raise ValueError("Invalid history")
                with QSignalBlocker(self.remember):
                    self.remember.setChecked(True)
                self.records = [tuple(item) for item in records]
                for name, task, _, _ in self.records:
                    self.history.addItem(f"{name}  ·  {task[:65]}")
        except Exception:
            self.forget_pending = True
            self.history_warning("Could not read saved history. Choose Clear history to reset saved tasks and opt out.")

    def history_warning(self, message):
        self.history_notice.setText(message)
        self.history_notice.setVisible(bool(message))

    def toggle_history(self, enabled):
        try:
            if enabled:
                self.store.add("remember", True, replace=True)
            else:
                self.store.clear("remember", "history")
        except Exception:
            if enabled:
                with QSignalBlocker(self.remember):
                    self.remember.setChecked(False)
                self.history_warning("Could not enable saved history. New tasks stay in memory.")
            else:
                self.forget_pending = True
                self.history_warning(
                    "Saving paused for this session. History may return on restart. Choose Clear history to retry."
                )
            return
        self.forget_pending = False
        self.history_warning("")

    def clear(self):
        self.records.clear()
        self.history.clear()
        self.details.clear()
        self.log.clear()
        if self.saved_settings_available():
            try:
                if self.forget_pending:
                    self.store.clear("remember", "history")
                else:
                    self.store.clear("history")
            except Exception:
                self.history_warning(
                    "Cleared this window only. Saved history may remain. Choose Clear history to retry."
                )
                return
        self.forget_pending = False
        self.history_warning("")
        self.state.setText("Ready")

    def recall(self):
        name, task, _, spec = self.records[self.history.currentIndex()]
        self.provider.setCurrentText(name)
        self.model.setText(split_spec(spec)[1])
        self.refresh_default_decider()
        if not self._demo:
            self.editor.setPlainText(task)
        self.fold()

    def restore_voice(self):
        try:
            saved = self.store.read("voice")
            if not saved:
                return
            choice = saved[0]
            index = self.speech.findData(choice.get("model"))
            if index >= 0 and local_speech.installed(self.speech.itemData(index)):
                self.speech.setCurrentIndex(index)
            language = self.voice_language.findData(choice.get("language"))
            if language >= 0:
                self.voice_language.setCurrentIndex(language)
        except Exception:
            self.state.setText("Could not load speech preferences")

    def save_voice(self):
        try:
            self.store.add("voice", dict(model=self.speech.currentData(), language=self.voice_language.currentData()))
        except Exception:
            self.state.setText("Speech preferences apply until restart")

    def build_voice(self):
        pane = self.page()
        pane.addWidget(label("Voice controls", "title"))
        pane.addWidget(
            label(
                "Choose the language you speak for more accurate commands. Use the mic to edit names before sending. Voice Drive accepts pause, change task to, resume and stop."
            )
        )
        pane.addSpacing(4)
        self.speech = QComboBox()
        self.speech.setAccessibleName("Local speech model")
        for title, spec in [
            ("Whisper Small", VOICE_MODEL),
            ("Whisper Turbo", "whisper:turbo"),
            ("Parakeet v3", "parakeet:v3"),
            ("Canary 180M Flash", "canary:180m-flash"),
        ]:
            self.speech.addItem(title, spec)
        if local_speech.installed("whisper:turbo"):
            self.speech.setCurrentIndex(self.speech.findData("whisper:turbo"))
        self.speech.currentIndexChanged.connect(self.voice_status)
        self.voice_language = QComboBox()
        self.voice_language.setAccessibleName("Speech recognition language")
        for title, code in [
            ("English", "en"),
            ("Auto detect", ""),
            ("Hindi", "hi"),
            ("Telugu", "te"),
            ("Tamil", "ta"),
            ("Kannada", "kn"),
            ("Malayalam", "ml"),
            ("Spanish", "es"),
        ]:
            self.voice_language.addItem(title, code)
        from ..audio.stt import normalize_language

        try:
            configured = load_config().stt_language
            if configured:
                code = normalize_language(configured)
                if self.voice_language.findData(code) < 0:
                    self.voice_language.addItem(code, code)
                self.voice_language.setCurrentIndex(self.voice_language.findData(code))
        except ValueError:
            pass  # keep default language item when saved stt_language is unrecognized
        row(pane, self.speech, self.voice_language)
        self.voice_info = label("")
        pane.addWidget(self.voice_info)
        self.install = button("Download model", self.install_voice, style="primary")
        self.cancel_install = button("Cancel", self.cancel)
        self.cancel_install.hide()
        row(pane, self.install, self.cancel_install, None)
        self.voice_log = label("")
        pane.addWidget(self.voice_log)
        self.instructions = QPlainTextEdit()
        self.instructions.setReadOnly(True)
        self.instructions.setAccessibleName("Install voice dependencies")
        self.instructions.setPlainText(
            '# In the Skyfall folder, with the environment active\npython -m pip install -e ".[desktop,voice,local-stt]"'
        )
        self.instructions.setFixedHeight(78)
        pane.addWidget(self.instructions)
        pane.addStretch()

    def build_privacy(self):
        pane = self.page()
        pane.addWidget(label("Privacy firewall", "title"))
        pane.addWidget(
            label(
                "Skyfall masks UI Automation password fields before JPEG encoding. Sharing stops if an excluded app is visible."
            )
        )
        pane.addWidget(label("Never-share apps (exe names, comma-separated)", "heading"))
        self.never_share = QLineEdit()
        self.never_share.setAccessibleName("Never-share apps")
        self.never_share.setPlaceholderText("1password, keepassxc")
        pane.addWidget(self.never_share)
        pane.addWidget(label("Pinned redact regions (x,y,w,h;...)", "heading"))
        self.redact_rects = QLineEdit()
        self.redact_rects.setAccessibleName("Pinned redact regions")
        self.redact_rects.setPlaceholderText("120,120,250,100")
        pane.addWidget(self.redact_rects)
        self.scan_secrets = QCheckBox("Mask sk-, ghp_, AIza, bearer tokens, and card numbers via UIA")
        pane.addWidget(self.scan_secrets)
        self.privacy_notice = label("", "status")
        pane.addWidget(self.privacy_notice)
        row(
            pane,
            button("Save rules", self.save_privacy, style="primary"),
            button("Clear rules", lambda: self.save_privacy(clear=True), style="link"),
            None,
        )
        pane.addStretch()

    def restore_privacy(self):
        try:
            saved = self.store.read("privacy")
            if saved:
                policy = saved[0]
                apps, regions, scan = policy["apps"], policy["regions"], policy["scan"]
                if not isinstance(apps, str) or not isinstance(regions, str) or not isinstance(scan, bool):
                    raise ValueError("Invalid saved rules")
                native.parse_firewall(regions, apps, scan)
                self.never_share.setText(apps)
                self.redact_rects.setText(regions)
                self.scan_secrets.setChecked(scan)
        except Exception:
            self.privacy_error = (
                "Could not load privacy rules. Sharing is paused. In Privacy, save new rules or choose Clear rules."
            )
            self.privacy_notice.setText(self.privacy_error)

    def privacy_policy(self):
        if self.privacy_error:
            raise ValueError(self.privacy_error)
        return native.parse_firewall(
            self.redact_rects.text(),
            self.never_share.text(),
            self.scan_secrets.isChecked(),
        )

    def save_privacy(self, *, clear=False):
        apps = self.never_share.text().strip()
        regions = self.redact_rects.text().strip()
        scan = self.scan_secrets.isChecked()
        try:
            policy = {} if clear else native.parse_firewall(regions, apps, scan)
        except ValueError as exc:
            self.privacy_notice.setText(str(exc))
            return
        if self.privacy_error and not clear and not policy:
            self.privacy_notice.setText(self.privacy_error)
            return
        if self.saved_settings_available():
            try:
                if policy:
                    self.store.add("privacy", {"apps": apps, "regions": regions, "scan": scan}, replace=True)
                else:
                    self.store.clear("privacy")
            except Exception:
                self.privacy_notice.setText(
                    self.privacy_error or "Could not update saved rules. Current fields apply only to this session."
                )
                return
        if clear:
            self.never_share.clear()
            self.redact_rects.clear()
            self.scan_secrets.setChecked(False)
        self.privacy_error = ""
        self.privacy_notice.setText("Cleared." if clear else "Privacy firewall rules applied.")

    def voice_status(self):
        ready = (
            local_speech.python_supported()
            and local_speech.runtime_available()
            and find_spec("sounddevice") is not None
        )
        self.instructions.setVisible(not ready)
        self.install.setEnabled(ready)
        if not ready:
            tip = "Use Python 3.12 or 3.13. Run this command in the Skyfall checkout, then restart the app."
        elif local_speech.installed(self.speech.currentData()):
            tip = "Ready. Ctrl+D dictates a draft. Ctrl+Shift+D starts Voice Drive. Say “stop” while listening or press Esc twice at any time."
        else:
            size = sum(item[1] for item in local_speech.MODELS[self.speech.currentData()].files.values())
            tip = f"Download {size / 1e6:.0f} MB from Hugging Face. Skyfall verifies each model file."
        self.voice_info.setText(tip)
        self.install.setText(
            "Dictate a draft" if ready and local_speech.installed(self.speech.currentData()) else "Download model"
        )

    def install_voice(self):
        if self.worker:
            return
        if local_speech.installed(self.speech.currentData()):
            self.fold()
            self.record()
            return

        def progress(fraction):
            if self.discard.is_set():
                raise RuntimeError("Download cancelled.")
            self.worker.message.emit(f"Downloading  {fraction:.0%}")

        self.voice_log.setText("Connecting…")
        model = self.speech.currentData()
        self.begin("install", lambda: local_speech.install(model, progress))

    def record(self):
        if self.worker:
            if self.operation == "voice":
                self.finish.set()
                self.mic.setEnabled(False)
                self.state.setText("Transcribing…")
                self.listening.status.setText("Transcribing…")
                self.listening.stop.setEnabled(False)
            return
        if local_speech.problem(self.speech.currentData()) or find_spec("sounddevice") is None:
            self.show_page(2)
            return
        self.fold()
        if self._demo:
            self.use_model()
        self.state.setText("Listening · up to 60 seconds")
        self.listening.status.setText("Listening")
        self.listening.stop.setAccessibleName("Finish dictation")
        self.listening.stop.setToolTip("Finish dictation")
        center = self.geometry().center().x()
        self.listening.stop.setEnabled(True)
        self.listening.show()
        model = self.speech.currentData()
        language = self.voice_language.currentData()
        self.begin(
            "voice",
            lambda: asyncio.run(dictate(self.finish, self.discard, language, voice_model=model)),
        )
        self.dock(self.screen(), center)

    def start_drive(self):
        if self.worker:
            return
        if self._demo:
            self.use_model()
        if local_speech.problem(self.speech.currentData()) or find_spec("sounddevice") is None:
            self.show_page(2)
            return
        self.submit(handsfree=True)

    async def request_approval(self, text):
        session = self.session
        prompt_text = f"{text}\nSay yes to allow or cancel to stop." if getattr(session, "voice_stop", False) else text
        request = Approval(prompt_text)
        if session is not None:
            session.resolve_approval = request.decide
        self.worker.approval.emit(request)
        try:
            while not request.ready.is_set() and not session.stop.stopped:
                await asyncio.sleep(0.05)
            return request.allow and not session.stop.stopped
        finally:
            if session is not None and getattr(session, "resolve_approval", None) == request.decide:
                session.resolve_approval = None
            request.decide(False)

    def submit(self, *, handsfree=False, recipe=None, controls=None):
        if self.worker or (handsfree and self._demo):
            return
        self.fold()
        if not handsfree and not self._demo and not self.editor.toPlainText().strip():
            self.editor.setFocus()
            self.show_page(0)
            return
        try:
            mode = "drive" if handsfree else ("dry-run", "drive", "background", "guide")[self.mode.currentIndex()]
            if self._demo:
                mode = "dry-run"
            target = None if self._demo else self.target.currentData()
            if not self._demo and self.target.currentIndex() < 0:
                raise ValueError("The selected app closed. Choose an app or the entire display again.")
            if target and mode == "drive":
                raise ValueError("Select Background for a single app or Entire display for Drive.")
            cfg = load_config() if recipe else self.current_config()
            decider = "local"
            if not self._demo and not recipe:
                self.refresh_default_decider(cfg)
                decider = self.decision_spec()
                if split_spec(decider)[0] in {"gemini", "gemini-decision"} and not cli._vendor_has_key(cfg, decider):
                    raise ValueError("Save a Gemini key in Controls or choose the local safety model.")
            privacy = self.privacy_policy() if not self._demo else {}
            area = None if (self._demo or target) else self.area
            confirmations = self.confirm_box.isChecked() if not self._demo else True
            session = Session(
                cfg,
                self.spec(),
                "Voice Drive" if handsfree else self.editor.toPlainText(),
                self.display.currentIndex() + 1,
                mode in ("drive", "background"),
                self.activity,
                mode=mode,
                target=target,
                decider=decider,
                prompt=self.request_approval,
                draw=lambda c, f: self.worker.mark.emit(c, f, session.screen),
                typed_line=self.typed_line,
                privacy=privacy,
                area=area,
                recipe=recipe,
                confirmations=confirmations,
            )
            session.controls = controls
            session.voice_stop = handsfree
            session.voice_model = self.speech.currentData()
            if handsfree:
                session.cfg.stt_language = self.voice_language.currentData()
            self.overlay.clear()
            if not session.demo:
                screen = self.display.currentData()
                if screen is None:
                    self.refresh_displays()
                    raise ValueError("Check your display connection and try again.")
                session.select_screen(screen)
                if session.live and not confirmations:
                    detail = (
                        "Drive controls the pointer and keyboard directly without per-click confirmations "
                        "(close shortcuts and blocked commands still ask or stop). Press Esc twice to stop."
                    )
                elif session.live and decider == "local":
                    detail = (
                        "Drive can move the pointer and type. Press Esc twice to stop. Under local safety, "
                        "unknown pixel clicks in send/reply/delete/pay tasks ask Cancel / Now while Confirm risky steps is checked."
                    )
                else:
                    detail = (
                        "Drive can move the pointer and type. Press Esc twice to stop. Finish protected steps yourself."
                        if session.live
                        else "Preview never posts mouse or keyboard input."
                    )
                if mode == "background":
                    detail = "Background can operate controls inside the selected app. Press Esc twice to stop."
                if mode == "guide":
                    detail = "Guide draws on-screen instructions and never posts input."
                box = QMessageBox(self)
                box.setOption(QMessageBox.Option.DontUseNativeDialog)
                box.setWindowTitle("Authorize Drive" if session.live else "Share your screen?")
                box.setTextFormat(Qt.TextFormat.PlainText)
                dims = f"{area[2]} × {area[3]}" if area else f"{int(screen.width_pt)} × {int(screen.height_pt)}"
                target_label = target.name if target else ("Selected area" if area else self.display.currentText())
                box.setText(
                    f"Send your task and frames of {target_label} ({dims}) to {session.destination} for {session.cfg.provider}?"
                )
                if handsfree:
                    box.setWindowTitle("Start Voice Drive?")
                    box.setText(
                        f"Let Skyfall click and type after each spoken request on {self.display.currentText()}?"
                    )
                    detail = (
                        f"Requests and {'selected area' if area else 'full screen'} images can go to "
                        f"{session.destination} ({session.cfg.provider}).\n\n"
                        "Speech is transcribed locally. Nearby voices can trigger actions. "
                        + (
                            "Skyfall acts without per-click prompts. Answer close prompts with yes or cancel."
                            if not confirmations
                            else "Confirm risky steps is on. Answer prompts with yes or cancel."
                        )
                        + "\n\nSay “pause” or “resume” to control a task. Say “change task to” followed by a new request. "
                        "Sessions end after 10 minutes or 60 seconds of silence.\n\n"
                        "To stop, say “stop”, press Esc twice or click Stop."
                    )
                if recipe:
                    box.setWindowTitle("Local routine")
                    box.setText(f"{self.mode.currentText()} · {recipe['name']} in {target_label}?")
                    detail += (
                        " Skyfall uses local controls only. If matching fails, replay stops without contacting a model."
                    )
                disclosure = session.model_disclosure().strip()
                box.setInformativeText(
                    "\n\n".join(filter(None, (detail, disclosure, "Skyfall minimizes during capture.")))
                )
                box.setStandardButtons(QMessageBox.StandardButton.Cancel)
                allow = QPushButton(
                    "Start Voice Drive"
                    if handsfree
                    else "Continue locally"
                    if recipe
                    else "Share and " + self.mode.currentText().lower()
                )
                allow.setObjectName("authorize")
                box.addButton(allow, QMessageBox.ButtonRole.AcceptRole)
                box.setDefaultButton(QMessageBox.StandardButton.Cancel)
                box.exec()
                if box.clickedButton() != allow:
                    return
                self.indicator.status.setText(
                    "Starting Voice Drive"
                    if handsfree
                    else {"drive": "Driving", "background": "Background", "guide": "Guiding"}.get(
                        session.mode, "Previewing"
                    )
                )
                self.indicator.stop.setAccessibleName("Stop task")
                self.indicator.stop.setToolTip("Stop task")
                self.indicator.dock(self.screen(), self.geometry().center().x())
                self.showMinimized()
                self.access_frame.start(screen, state="listening" if handsfree else session.mode, area=area)
                self.indicator.show()
            self.session = session
            self.log.clear()
            self.step = 0
            self.state.setText("Running")
            if handsfree:
                self.listening_task = None
                self.begin("handsfree", lambda: asyncio.run(drive(session, self.worker.phase.emit)))
            else:
                self.begin("task", lambda: asyncio.run(session.run()))
        except Exception as exc:
            self.state.setText("Check setup")
            self.log.setPlainText(redact(str(exc)))

    def activity(self, line):
        self.worker.message.emit(line)

    def show_phase(self, text):
        if self.operation != "handsfree" or not self.worker or self.discard.is_set():
            return
        center = self.indicator.geometry().center().x()
        self.indicator.status.setText(f"Voice Drive · {text}")
        self.indicator.dock(self.indicator.screen(), center)
        self.state.setText(text)
        low = text.casefold()
        self.access_frame.set_state(
            "paused"
            if "paused" in low
            else "listening"
            if any(w in low for w in ("listening", "hearing", "answer"))
            else "working"
        )

    def show_message(self, line):
        if self.operation == "handsfree" and line.startswith("voice request: "):
            self.save_voice_task()
            self.listening_task = line.removeprefix("voice request: ")
            self.step = 0
            self.log.setPlainText(self.listening_task)
        elif self.operation == "install":
            self.voice_log.setText(line)
        elif line.startswith(
            (
                "cmd ",
                "result:",
                "provider error:",
                "capture unavailable:",
                "provider unavailable:",
                "decider unavailable:",
                "refusing --live",
                "warning:",
                "say:",
                "  DENIED",
                "  REFUSED",
                "  PAUSED",
                "  SKIPPED",
                "  why:",
            )
        ):
            if line.startswith("cmd "):
                _, _, command = line[4:].partition("  ")
                if command.startswith(("say ", "done ")):
                    return
                self.step += 1
                if self._demo:
                    command = {
                        "move 640 360": "Move to the center of the sample screen",
                        "click 640 360": "Click the sample screen",
                        'type "hello from Skyfall"': "Type “hello from Skyfall”",
                    }.get(command, command)
                line = f"{self.step}.    {command}"
            elif line.startswith("say: ") and self._demo:
                return
            elif line.startswith("say: "):
                line = line[5:].strip('"')
            elif line.startswith("result: done") and self._demo:
                line = "Preview complete. Nothing was sent to your apps."
            if self.session and not self.session.demo and line.startswith(f"{self.step}."):
                label_mode = (
                    "Voice Drive"
                    if self.operation == "handsfree"
                    else {"drive": "Driving", "background": "Background", "guide": "Guiding"}.get(
                        self.session.mode, "Previewing"
                    )
                )
                self.indicator.status.setText(f"{label_mode} · Step {self.step}")
                self.indicator.dock(self.indicator.screen(), self.indicator.geometry().center().x())
            self.log.appendPlainText(line.strip())

    def begin(self, operation, work):
        self.operation = operation
        for item in (self.chip, self.badge, self.demo_button, self.drive, self.hide_bar):
            item.setEnabled(False)
        if operation == "voice":
            self.shell.hide()
            self.info.hide()
            self.result_box.hide()
        self.discard, self.finish = threading.Event(), threading.Event()
        self.worker = Worker(work)
        self.worker.message.connect(self.show_message)
        self.worker.phase.connect(self.show_phase)
        self.worker.approval.connect(self.pill.show_request)
        self.worker.mark.connect(self.overlay.add)
        self.worker.finished.connect(self.complete)
        for widget in [
            *self.nav,
            self.provider,
            self.model,
            self.mode,
            self.target,
            self.decider,
            self.confirm_box,
            self.endpoint,
            self.secret,
            self.speech,
            self.voice_language,
            self.display,
            self.area_button,
            self.clear_area_button,
            self.local_ocr_box,
            self.landmarks_box,
            self.goal_check_box,
            self.review_box,
            self.review_model,
            self.custom,
            self.install,
            self.editor,
            self.teach_button,
            self.routine_list,
            self.reuse,
            self.never_share,
            self.redact_rects,
            self.scan_secrets,
        ]:
            widget.setEnabled(False)
        self.mic.setEnabled(operation == "voice")
        self.go.hide()
        self.stop.show()
        self.cancel_install.show()
        self.worker.start()

    def cancel(self):
        if self.worker:
            self.discard.set()
            if self.operation == "voice":
                self.listening.status.setText("Discarding…")
                self.listening.stop.setEnabled(False)
            if self.session:
                self.session.stop.trigger("Stopped by user")
                self.indicator.status.setText("Stopping…")
            self.state.setText("Stopping…")

    def save_voice_task(self):
        if self.listening_task:
            self.save_task(self.listening_task)
            self.listening_task = None

    def save_task(self, task):
        self.records.insert(0, (self.previous, task, self.log.toPlainText(), self.session.cfg.provider))
        if self.remember.isChecked() and not self._demo:
            try:
                if not self.store.add("history", self.records[0]):
                    with QSignalBlocker(self.remember):
                        self.remember.setChecked(False)
                    self.history_warning("Saved history was turned off. New tasks stay in memory.")
            except Exception:
                self.log.appendPlainText("Could not save encrypted history.")
        self.history.insertItem(0, f"{datetime.now():%H:%M}  ·  {self.previous}  ·  {task[:65]}")
        if len(self.records) > 20:
            self.records.pop()
            self.history.removeItem(20)
        self.history.setCurrentIndex(0)
        self.view_record(0)

    def complete(self):
        worker = self.worker
        worker.wait()
        self.worker = None
        worker.deleteLater()
        for widget in [
            *self.nav,
            self.provider,
            self.model,
            self.mode,
            self.target,
            self.decider,
            self.confirm_box,
            self.endpoint,
            self.secret,
            self.speech,
            self.voice_language,
            self.display,
            self.area_button,
            self.clear_area_button,
            self.local_ocr_box,
            self.landmarks_box,
            self.goal_check_box,
            self.review_box,
            self.review_model,
            self.custom,
            self.editor,
            self.mic,
            self.teach_button,
            self.routine_list,
            self.never_share,
            self.redact_rects,
            self.scan_secrets,
        ]:
            widget.setEnabled(True)
        self.area_button.setEnabled(not self._demo and self.target.currentData() is None)
        self.clear_area_button.setVisible(bool(self.area) and not self._demo and self.target.currentData() is None)
        self.reuse.setEnabled(self.history.currentIndex() >= 0)
        self.mode.setEnabled(not self._demo)
        self.go.show()
        self.stop.hide()
        self.cancel_install.hide()
        for item in (self.chip, self.badge, self.demo_button, self.drive, self.hide_bar):
            item.setEnabled(True)
        self.pill.finish(False)
        self.access_frame.stop()
        self.indicator.hide()
        self.indicator.stop.setEnabled(True)
        if self.operation == "voice":
            center = self.geometry().center().x()
            self.listening.hide()
            self.shell.show()
            self.info.show()
            self.sync_log()
            self.dock(self.screen(), center)
        if self.operation == "teach":
            self.teach_button.show()
            self.save_button.hide()
            self.state.setText("Ready")
            self.details.setPlainText(worker.error or "Recording discarded.")
            if worker.value and not self.discard.is_set():
                entry = worker.value
                summary = "\n".join(f"{s['action']} · {s['label']}" for s in entry["plan"]["steps"])
                if (
                    QMessageBox.question(
                        self,
                        "Save recording?",
                        "Review all captured steps before saving.\n" + summary,
                        QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel,
                        QMessageBox.StandardButton.Cancel,
                    )
                    == QMessageBox.StandardButton.Save
                ):
                    try:
                        self.store.add("routine", entry)
                        self.routine_list.insertItem(0, entry["name"], entry)
                        self.routine_list.setCurrentIndex(0)
                        self.details.setPlainText(summary)
                    except Exception:
                        self.details.setPlainText("Could not encrypt recording.")
        elif self.operation == "install":
            self.voice_log.setText(worker.error or "Download verified.")
            self.state.setText("Ready")
            self.voice_status()
        elif self.operation == "voice":
            if worker.value and not self.discard.is_set():
                self.editor.appendPlainText(worker.value)
                self.editor.setFocus()
            if worker.error:
                self.log.setPlainText(worker.error)
            self.state.setText(
                "Discarded"
                if self.discard.is_set()
                else "Voice error"
                if worker.error
                else "Draft ready"
                if worker.value
                else "No speech detected"
            )
        else:
            session = self.session
            if worker.error:
                self.log.appendPlainText(worker.error)
            if session.stop.stopped:
                self.log.appendPlainText(redact(session.stop.reason or "Stopped"))
            result = session.result
            self.state.setText(
                "Stopped"
                if session.stop.stopped
                else result.status.replace("_", " ").capitalize()
                if result
                else "Run failed"
            )
            if self.operation == "handsfree":
                self.save_voice_task()
                self.state.setText("Voice Drive ended")
            else:
                self.save_task(session.task)
            self.session = None
            self.mode_changed()
            if not session.demo:
                self.refresh_displays()
                self.showNormal()
                self.activateWindow()
        if self.closing:
            self.close()

    def closeEvent(self, event):
        if self.worker:
            self.closing = True
            self.cancel()
            event.ignore()
        else:
            self.pill.close()
            self.access_frame.close()
            self.overlay.close()
            self.area_picker.close()
            self.indicator.close()
            event.accept()


class SummonShortcut(QAbstractNativeEventFilter):
    """Register only a shortcut. The OS retains any existing assignment."""

    ident = 0x5346

    def __init__(self, window, api=None):
        super().__init__()
        if api is None:
            import ctypes

            api = ctypes.windll.user32
        self.api = api
        self.window = window
        self.name = None
        for modifiers, name in [(0x4002, "Ctrl+Space"), (0x4003, "Ctrl+Alt+Space")]:
            if self.api.RegisterHotKey(None, self.ident, modifiers, 0x20):
                self.name = name
                break
        hint = (
            f"Show or hide Skyfall with {self.name}"
            if self.name
            else "Global shortcuts in use. Use the taskbar to restore Skyfall."
        )
        self.window.shortcut_hint.setText(f"{self.name} to open Skyfall" if self.name else "Restore from the taskbar")
        self.window.hide_bar.setToolTip(hint)
        self.window.badge.setToolTip("Skyfall controls · " + hint)

    def nativeEventFilter(self, event_type, message):
        if self.name and bytes(event_type) in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            from ctypes.wintypes import MSG

            msg = MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam == self.ident:
                QTimer.singleShot(0, self.window.summon)
                return True, 0
        return False, 0

    def release(self):
        if self.name:
            self.api.UnregisterHotKey(None, self.ident)
            self.name = None


def existing_bar(name):
    from PySide6.QtNetwork import QLocalSocket

    client = QLocalSocket()
    client.connectToServer(name)
    if not client.waitForConnected(500):
        return False
    client.disconnectFromServer()
    return True


def tray_icon(window, shortcut):
    tray = QSystemTrayIcon(orb(), window)
    hint = shortcut.name or "Click to open"
    tray.setToolTip(f"Skyfall · {hint}")
    menu = QMenu(window)
    menu.addAction(f"Show Skyfall   {hint}", window.restore_bar)
    menu.addAction("Stop", window.cancel)
    menu.addSeparator()
    menu.addAction("Quit Skyfall", window.close)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: window.restore_bar() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
    )
    tray.show()
    return tray


def main():
    import os
    from PySide6.QtNetwork import QLocalServer

    app = QApplication([])
    app.setStyle("Fusion")
    # Relaunching the shortcut should recall the owner of Ctrl+Space, not
    # leave a second window with a different key binding.
    name = "skyfall-bar-" + os.environ.get("USERNAME", "desktop")
    if existing_bar(name):
        return 0
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    window = Workspace()

    def restore():
        while server.hasPendingConnections():
            peer = server.nextPendingConnection()
            peer.disconnectFromServer()
            peer.deleteLater()
        window.restore_bar()

    server.newConnection.connect(restore)
    server.listen(name)
    shortcut = SummonShortcut(window)
    app.installNativeEventFilter(shortcut)
    tray = tray_icon(window, shortcut)
    try:
        window.show()
        return app.exec()
    finally:
        tray.hide()
        server.close()
        app.removeNativeEventFilter(shortcut)
        shortcut.release()

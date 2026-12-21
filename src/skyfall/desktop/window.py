import contextlib
import ctypes
import os
import sys
import textwrap
import threading
import time
from concurrent.futures import Future
from ctypes.wintypes import MSG
from pathlib import Path

import pywintypes
from PySide6.QtCore import QEvent, QSettings, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from skyfall.desktop.verify import guard
from skyfall.runtime.engine import Engine
from skyfall.runtime.hosted import HOSTED, HostedEndpoint
from skyfall.runtime.planner import Planner
from skyfall.runtime.providers import PROVIDERS
from skyfall.runtime.surface import Surface, gui, identity, windows
from skyfall.workflows.recorder import Recorder
from skyfall.workflows.steps import record

from .annotations import Annotations
from .catalog import activate, discover, launch
from .chrome import Disclosure, Status, action, icon, status_dot
from .compact import Compact
from .orb import LevelMeter, OrbWidget, render_orb_icon
from .overlay import AssistantCursor, Guide, exclude_from_capture
from .setup import ENV_VARS, PRESETS, SHORT_NAMES, check_key, credential_status, key_mismatch, local_models
from .sidebar import Sidebar
from .store import delete as vault_delete
from .store import directory, load, save, vault

ASSETS = Path(__file__).resolve().parent
HOTKEY_ID = 0x5346
SHORTCUTS = {
    "Off": None,
    "Ctrl+Shift+Space": (6, 0x20),
    "Ctrl+Alt+S": (3, 0x53),
    "Ctrl+Alt+Space": (3, 0x20),
    "Alt+Shift+S": (5, 0x53),
}
QUIET_STATUSES = (
    "",
    "Starting offline speech…",
    "Listening locally. Say Skyfall help.",
    "Push-to-Talk ready · Hold Ctrl+Space or Talk",
    "Microphone muted · Click the microphone to resume",
)
LOCAL_COMMANDS = (
    "list windows",
    "help",
    "list workflows",
    "practice",
    "open practice",
    "clear screen",
    "show conversation",
    "hide conversation",
)


def _stylesheet():
    qss_path = ASSETS / "style.qss"
    qss = qss_path.read_text(encoding="utf-8") if qss_path.is_file() else ""
    qss = qss.replace("@assets/", ASSETS.as_posix().rstrip("/") + "/")
    return qss


class Bar(QWidget):
    done = Signal(str)
    progress = Signal(str)
    showGuide = Signal(object, object, str)
    overlay_request = Signal(object, object)
    indicated = Signal(object, object, int, object)
    inventory = Signal(int, object)
    review_request = Signal(object)
    recorded = Signal(object)
    consent = Signal(str, object)

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setObjectName("root")
        self.setWindowTitle("Skyfall")
        self.setWindowIcon(render_orb_icon())
        self.task_mode = None
        self.setStyleSheet(_stylesheet())
        self.sidebar = Sidebar(self)
        self.sidebar.stop_btn.hide()

        self.guide = Guide()
        self.pointer = AssistantCursor()
        self.indicated.connect(self.show_pointer)
        self.annotations = Annotations(self.guide)
        self.overlay_request.connect(self.render_overlay)
        self.showGuide.connect(self.guide.mark)
        self.done.connect(self.finish)
        self.consent.connect(self.confirm)
        self.steps = None
        self.recorder = None
        self.worker = None
        self.surface = None
        self.engine = None
        self._drag_offset = None
        self._last_fg = 0
        self._auto_target = None
        self.hotkey = "Off"
        self.practice = None
        self._history = None
        self.recorded.connect(self.record_run)
        self.review_panel = None
        self.review_request.connect(self.show_review)
        self.session_key = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        self.shell = QFrame()
        self.shell.setObjectName("shell")
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidget(self.shell)
        outer.addWidget(self.scroll)
        self.compact = Compact(self)
        outer.addWidget(self.compact)
        layout = QVBoxLayout(self.shell)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        def row(parent_layout, *items):
            r = QHBoxLayout()
            r.setSpacing(6)
            for i in items:
                r.addWidget(i)
            parent_layout.addLayout(r)
            return r

        def button(label, fn, name=None):
            b = QPushButton(label)
            if name:
                b.setObjectName(name)
            b.clicked.connect(lambda: self.safe(fn))
            return b

        self.shell.setFixedWidth(480)
        header = QHBoxLayout()
        header.setSpacing(6)
        self.badge = OrbWidget(size=26, core_ratio=0.72, interactive=False)
        self.back_btn = action("back", "Back to Skyfall", self.home)
        self.back_btn.hide()
        self.title = QLabel("Skyfall")
        self.title.setObjectName("brand")
        self.target_badge = QPushButton()
        self.target_badge.setObjectName("target")
        self.target_badge.clicked.connect(lambda: self.open_page(1))
        self.access = QPushButton()
        self.access.setObjectName("connect")
        self.access.clicked.connect(self.settings)
        self.side_btn = action("sidebar", "Conversation and task history", self.sidebar.toggle)
        self.more_btn = action("more", "Tools and settings", self.toggle_drawer)
        self.minimize = action("collapse", "Minimize to orb", self.collapse)
        for item in (self.badge, self.back_btn, self.title, self.target_badge):
            header.addWidget(item)
        header.addStretch()
        for item in (self.access, self.side_btn, self.more_btn, self.minimize):
            header.addWidget(item)
        layout.addLayout(header)

        self.goal = QLineEdit()
        self.goal.setPlaceholderText("How can I help?")
        self.goal.setObjectName("goal")
        self.goal.setAccessibleName("Task or local command")
        self.goal.returnPressed.connect(self.submit)
        self.goal.textEdited.connect(self.edit_update)
        self.goal.installEventFilter(self)
        self.meter = LevelMeter()
        self.meter.setObjectName("meter")
        self.meter.setAccessibleName("Microphone input level")
        self.talk_btn = QPushButton("Talk")
        self.talk_btn.setObjectName("talk")
        self.talk_btn.setAccessibleName("Hold to talk")
        self.talk_btn.setFixedHeight(28)
        self.talk_btn.setToolTip("Hold to talk · Say “help” without the wake word, then release")
        self.talk_btn.pressed.connect(self.hold_voice)
        self.talk_btn.released.connect(lambda: self.voice.speech.set_ptt(False))
        self.talk_btn.installEventFilter(self)
        self.mic_btn = action("mic", "Mute microphone", self.toggle_mute, size=28, icon_size=16)
        self.run_btn = action("send", "Run", self.submit, size=34, icon_size=16)
        self.composer = composer = QFrame()
        composer.setObjectName("composer")
        composer.setProperty("focused", "false")
        composer.setFixedHeight(48)
        field = QHBoxLayout(composer)
        field.setContentsMargins(12, 4, 7, 4)
        field.setSpacing(6)
        field.addWidget(self.goal, 1)
        field.addWidget(self.meter)
        field.addWidget(self.talk_btn)
        field.addWidget(self.mic_btn)
        field.addWidget(self.run_btn)
        layout.addWidget(composer)

        def option(label, symbol, fn, name="option"):
            choice = QPushButton(label)
            choice.setObjectName(name)
            choice.setIcon(icon(symbol))
            choice.clicked.connect(fn)
            return choice

        def section_label(text):
            item = QLabel(text)
            item.setObjectName("sectionLabel")
            return item

        def divider():
            line = QFrame()
            line.setObjectName("divider")
            line.setFrameShape(QFrame.NoFrame)
            return line

        self.tools = QFrame()
        self.tools.setObjectName("toolsCard")
        menu = QVBoxLayout(self.tools)
        menu.setContentsMargins(6, 6, 6, 6)
        menu.setSpacing(2)
        self.guide_btn = option("Show me where to click", "guide", lambda: self.use_prompt("guide"))
        self.ink_btn = option("Draw or add a note", "ink", lambda: self.open_page(3))
        self.apps_btn = option("Choose an app", "apps", lambda: self.open_page(1))
        self.steps_btn = option("Saved steps", "steps", lambda: self.open_page(4))
        self.voice_btn = option("Preferences", "settings", lambda: self.open_page(2))
        self.help_btn = option("Help", "help", self.show_help)
        menu.addWidget(section_label("ACTIONS"))
        for item in (self.guide_btn, self.ink_btn):
            menu.addWidget(item)
        menu.addWidget(divider())
        menu.addWidget(section_label("WORKSPACE"))
        for item in (self.apps_btn, self.steps_btn, self.voice_btn, self.help_btn):
            menu.addWidget(item)
        menu.addWidget(divider())
        menu.addWidget(option("Quit Skyfall", "close", self.close, "dangerOption"))
        layout.addWidget(self.tools)
        self.tools.hide()
        self.prompt_mode = "run"
        self.mode_btn = QPushButton()
        self.mode_btn.setObjectName("link")
        self.mode_btn.clicked.connect(lambda: self.use_prompt("run"))
        self.mode_btn.hide()
        layout.addWidget(self.mode_btn)
        self.resume_btn = QPushButton("Discard edit and resume original task")
        self.resume_btn.clicked.connect(self.resume_original)
        self.resume_btn.hide()
        layout.addWidget(self.resume_btn)
        self.clear_btn = QPushButton("Clear screen")
        self.clear_btn.setObjectName("link")
        self.clear_btn.clicked.connect(lambda: self.annotations.clear_screen(self.screen()))
        self.clear_btn.hide()
        self.annotations.changed.connect(self._on_annotations_changed)
        self.draw_btn = button("Draw", self.draw, "chip")
        self.note_btn = button("Pin note", self.note, "chip")
        self.note_btn.setToolTip("Use the text field as a note, then click where to place it")
        self.erase_btn = button("Eraser", lambda: self.place_annotation("", "erase"), "chip")
        self.select_btn = button("Select", lambda: self.place_annotation("", "select"), "chip")
        self.select_btn.setToolTip("Drag to move · Click to edit a note or apply the current pen to a stroke")
        self.group_btn = button("Group", lambda: self.place_annotation("", "group"), "chip")
        self.group_btn.setToolTip("Box marks, then drag inside to move or drag the orange corner to resize")
        self.erase_btn.setToolTip("Click to remove a mark or drag to erase using the width in Settings")
        self.cloud = QCheckBox()
        self.hosted_grant = None
        self.destination = Disclosure()
        self.destination.hide()
        self.cloud.toggled.connect(self.cloud_changed)
        self.cloud.toggled.connect(self.update_access)
        self.status = Status()
        self.status.changed.connect(self.sidebar.status)
        self.status.changed.connect(lambda _: self._sync_status_row())
        self.stop_btn = button("Stop", self.stop, "stop")
        self.stop_btn.setToolTip("Stop task or cancel placement")
        self.stop_btn.hide()
        self.status_row = QWidget()
        status_lay = QHBoxLayout(self.status_row)
        status_lay.setContentsMargins(2, 0, 2, 0)
        status_lay.setSpacing(6)
        status_lay.addWidget(self.status, 1)
        status_lay.addWidget(self.clear_btn)
        status_lay.addWidget(self.stop_btn)
        layout.addWidget(self.status_row)
        self.status_row.hide()
        self.progress.connect(self.show_progress)
        self.annotations.error.connect(lambda text: self.status.setText(text, error=True))

        self.preferences = QSettings("Skyfall", "Desktop")
        self.welcome = QFrame()
        self.welcome.setObjectName("welcome")
        intro = QVBoxLayout(self.welcome)
        intro.setContentsMargins(12, 9, 12, 9)
        intro.setSpacing(6)
        self.intro_title = QLabel("Quick start")
        self.intro_title.setObjectName("heading")
        row(intro, self.intro_title).addWidget(action("close", "Dismiss introduction", self.dismiss_intro, size=26, icon_size=14))
        self.hint = QLabel("Add an API key once to work across any app, or try a command offline.")
        self.hint.setWordWrap(True)
        self.hint.setObjectName("muted")
        intro.addWidget(self.hint)
        self.examples = QLabel(
            "Say “Skyfall” followed by a command\n"
            "• List windows, switch to Chrome, open Excel\n"
            "• Scroll down, click Draft, press control S\n"
            "• Draw, pin note Call back, clear screen\n"
            "• List workflows, show conversation, hide conversation\n\n"
            "Say “pause”, “resume” or “stop” during a task. Hold Talk to skip the wake word."
        )
        self.examples.setWordWrap(True)
        self.examples.hide()
        intro.addWidget(self.examples)
        self.welcome_ai = button("Connect AI", self.settings, "chip")
        self.try_local = button("List open apps", lambda: self.voice.execute("list windows", 1, 0, typed=True), "chip")
        row(intro, self.welcome_ai, self.try_local).addStretch()
        layout.addWidget(self.welcome)
        self.welcome.setVisible(not self.preferences.value("introDismissed", False, type=bool))

        self.drawer = QFrame()
        drawer_layout = QVBoxLayout(self.drawer)
        drawer_layout.setContentsMargins(0, 0, 0, 0)
        drawer_layout.setSpacing(0)
        self.drawer.hide()
        self.section = None
        self.sections = ("Connect AI", "Choose an app", "Preferences", "Draw on screen", "Saved steps")
        pages = []
        for _ in self.sections:
            page = QWidget()
            page.setObjectName("page")
            drawer_layout.addWidget(page)
            page.setVisible(not pages)
            column = QVBoxLayout(page)
            column.setContentsMargins(2, 10, 2, 2)
            column.setSpacing(9)
            pages.append(column)
        self.pages = [column.parentWidget() for column in pages]
        model_page, targets_page, voice_page, dlay, steps_page = pages
        dlay.addWidget(QLabel("Draw over your screen or type a note above to place it."))
        row(dlay, self.draw_btn, self.note_btn, self.select_btn, self.group_btn, self.erase_btn)
        dlay.addWidget(QLabel("Drawing style and eraser width"))

        self.ink_style = QComboBox()
        self.ink_style.addItems(["Pen", "Marker"])
        self.ink_style.setAccessibleName("Drawing tool")
        self.ink_color = QComboBox()
        self.ink_color.addItems(["Blue", "Red", "Green", "Yellow", "Purple"])
        self.ink_color.setAccessibleName("Drawing color")
        self.ink_width = QComboBox()
        self.ink_width.addItems(["2 px", "4 px", "8 px", "16 px", "24 px"])
        self.ink_width.setAccessibleName("Drawing and eraser width")
        self.ink_width.setCurrentIndex(1)
        self.ink_style.activated.connect(lambda i: self.ink_width.setCurrentIndex(3 if i else 1))
        clear_generated = QPushButton("Clear assistant marks")
        clear_generated.clicked.connect(lambda: self.annotations.clear_screen(self.screen(), assistant_only=True))
        row(dlay, self.ink_style, self.ink_color, self.ink_width)
        dlay.addWidget(clear_generated)
        dlay = targets_page

        win_label = QLabel("Choose windows or use the active app automatically.")
        win_label.setObjectName("muted")
        dlay.addWidget(win_label)
        self.targets = QListWidget()
        self.targets.setAccessibleName("Open windows")
        self.targets.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.targets.setFixedHeight(92)
        self.targets.itemSelectionChanged.connect(self._update_target_badge)
        dlay.addWidget(self.targets)
        row(
            dlay,
            button("Refresh", self.refresh),
            button("Open app", self.open_app),
            button("Tile left", lambda: self.start("left")),
            button("Tile right", lambda: self.start("right")),
        )
        dlay.addWidget(button("Use active window", self.targets.clearSelection))
        dlay = model_page
        def label(text, name="muted"):
            widget = QLabel(text)
            widget.setWordWrap(True)
            widget.setTextFormat(Qt.PlainText)
            widget.setObjectName(name)
            return widget

        dlay.addWidget(label("AI provider", "heading"))
        self.vendor = QComboBox()
        for name, (title, _model_title, _, _) in PRESETS.items():
            self.vendor.addItem(title, name)
        for name in ("Ollama", "LM Studio", "Local compatible", HOSTED):
            title = "Custom HTTPS service" if name == HOSTED else name + " · Local"
            self.vendor.addItem(title, name)
        self.vendor.setAccessibleName("AI service")
        dlay.addWidget(self.vendor)

        self.model = QLineEdit()
        self.model.setPlaceholderText("Model ID")
        self.model.setAccessibleName("Model ID")
        self.model.setMaxLength(256)
        self.key_btn = button("Add API key…", self.key, "key")
        self.remove_key_btn = button("Remove", self.remove_key, "link")
        self.remove_key_btn.setToolTip("Delete the saved key from Windows Credential Manager")
        self.remove_key_btn.hide()
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setPrefix("Port ")
        self.port.setAccessibleName("Local server port")
        self.port.setToolTip("Server on this PC at 127.0.0.1")
        self.lookup = 0
        self.find_models = button("Find local models", self.list_models)
        self.find_models.setToolTip("Request only the model list from the selected 127.0.0.1 port")
        self.choices = QComboBox()
        self.choices.setAccessibleName("Available local models")
        self.choices.activated.connect(self.select_model)
        self.inventory.connect(self.show_models)
        self.endpoint = QLineEdit()
        self.endpoint.setPlaceholderText("https://host.example/v1/chat/completions")
        self.endpoint.setAccessibleName("Hosted Chat Completions HTTPS URL")
        self.provider_hint = label("")
        dlay.addWidget(self.provider_hint)
        dlay.addWidget(self.endpoint)
        row(dlay, self.key_btn, self.remove_key_btn).setStretch(0, 1)
        dlay.addWidget(self.find_models)
        dlay.addWidget(self.choices)
        self.model_row = self.model
        dlay.addWidget(self.model)

        consent = QFrame()
        consent.setObjectName("welcome")
        review = QVBoxLayout(consent)
        review.setContentsMargins(12, 10, 12, 10)
        review.setSpacing(6)
        self.controls_only = QCheckBox("Exclude screenshots and mouse actions")
        self.controls_only.setToolTip("Disables drawing and coordinate-based mouse tools for the model")
        self.details = label("")
        review.addWidget(self.details)
        review.addWidget(self.destination)
        review.addWidget(self.cloud)
        dlay.addWidget(consent)
        self.done_btn = QPushButton("Use Gemini")
        self.done_btn.setObjectName("primary")
        self.done_btn.clicked.connect(self.complete_setup)
        dlay.addWidget(self.done_btn)

        self.advanced = QPushButton("Advanced")
        self.advanced.setObjectName("link")
        self.advanced.setCheckable(True)
        self.advanced.toggled.connect(self.toggle_custom_model)
        row(dlay, self.advanced).addStretch()
        self.advanced_box = QFrame()
        self.advanced_box.setObjectName("advancedBox")
        adv = QVBoxLayout(self.advanced_box)
        adv.setContentsMargins(10, 8, 10, 8)
        adv.setSpacing(6)
        adv.addWidget(self.port)
        self.review_each = QCheckBox("Review each step before sending")
        self.review_each.setToolTip("Off by default · Optional step-by-step payload inspection")
        adv.addWidget(self.controls_only)
        adv.addWidget(self.review_each)
        dlay.addWidget(self.advanced_box)
        self.advanced_box.hide()

        dlay = voice_page
        def pref_row(text, widget):
            r = QHBoxLayout()
            r.setSpacing(10)
            lbl = QLabel(text)
            lbl.setMinimumWidth(148)
            lbl.setBuddy(widget)
            r.addWidget(lbl)
            r.addWidget(widget, 1)
            dlay.addLayout(r)

        self.listening = QComboBox()
        self.listening.addItems(["After “Skyfall”", "Push-to-Talk", "Muted"])
        self.listening.setAccessibleName("When to listen")
        self.listening.activated.connect(lambda i: self.set_mic(("wake", "ptt", "muted")[i]))
        self.speed = QComboBox()
        self.speed.addItems(["Deliberate", "Balanced", "Fast"])
        self.speed.setAccessibleName("Action speed")
        self.speed.setCurrentIndex(1)
        self.speed.currentIndexChanged.connect(lambda i: self.preferences.setValue("speed", i))
        pref_row("When to listen", self.listening)
        pref_row("Action speed", self.speed)
        self.shortcut = QComboBox()
        self.shortcut.addItems(list(SHORTCUTS))
        self.shortcut.setAccessibleName("Open or minimize Skyfall")
        self.shortcut.activated.connect(self.register_shortcut)
        pref_row("Global shortcut", self.shortcut)
        self.voice_only = QCheckBox("Voice-only mode (ignore pointer jitter)")
        self.voice_only.setToolTip("Keep tasks running when an eye-tracker or head-mouse moves the pointer")
        self.voice_only.toggled.connect(lambda checked: self.preferences.setValue("voiceOnly", checked))
        dlay.addWidget(self.voice_only)
        self.instructions = QLineEdit()
        self.instructions.setPlaceholderText("Custom instructions for AI tasks · this session only")
        self.instructions.setAccessibleName("Custom instructions for AI tasks")
        self.instructions.setMaxLength(1000)
        dlay.addWidget(self.instructions)
        help_btn = QPushButton("Show getting started")
        help_btn.clicked.connect(self.show_intro)
        dlay.addWidget(help_btn)
        dlay = steps_page
        dlay.addWidget(label("Record the actions you take in an app, then replay the saved steps later."))
        self.rec = button("Record", self.toggle)
        row(
            dlay,
            self.rec,
            button("Add control", self.add),
            button("Replay", self.replay),
        )
        layout.addWidget(self.drawer)

        self.refresh()
        from skyfall.audio.control import Control

        saved_mic = self.preferences.value("micMode", "wake")
        self.voice = Control(self)
        saved_controls = self.preferences.value("controlsOnly", False, type=bool)
        self.profiles = {name: (item[2], None, saved_controls) for name, item in PRESETS.items()}
        self.saved_keys = set()
        self.key_states = {}
        if saved_mic in ("wake", "ptt", "muted"):
            self.voice.speech.mode = saved_mic
        self.voice_only.setChecked(self.preferences.value("voiceOnly", False, type=bool))
        saved_speed = self.preferences.value("speed", 1, type=int)
        if 0 <= saved_speed <= 2:
            self.speed.setCurrentIndex(saved_speed)
        preferred = self.preferences.value("provider", "Gemini")
        if preferred in PRESETS:
            self.vendor.setCurrentIndex(self.vendor.findData(preferred))
        self.active_provider = None
        self.vendor.currentIndexChanged.connect(lambda: self.configure_provider(self.vendor.currentData()))
        self.model.textChanged.connect(self.reset_consent)
        self.endpoint.textChanged.connect(self.reset_consent)
        self.port.valueChanged.connect(self.reset_consent)
        self.port.valueChanged.connect(self.reset_models)
        self.controls_only.toggled.connect(self._controls_only_changed)
        self.review_each.toggled.connect(self.reset_consent)
        self.detect_credentials()
        self.configure_provider(self.vendor.currentData())
        saved_hotkey = self.preferences.value("shortcut", "Off")
        if saved_hotkey in SHORTCUTS and saved_hotkey != "Off":
            idx = self.shortcut.findText(saved_hotkey)
            if idx >= 0:
                self.register_shortcut(idx)

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._track_active)
        self.poll_timer.timeout.connect(self.sync_controls)
        self.poll_timer.start(200)
        self._track_active()
        self.sync_controls()
        self.shell.installEventFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._ensure_focus_visible)
        self.fit()

    def register_shortcut(self, index):
        name = self.shortcut.itemText(index)
        if self.hotkey == name:
            return
        hwnd = ctypes.c_void_p(int(self.winId()))
        system = ctypes.windll.user32
        if self.hotkey != "Off":
            system.UnregisterHotKey(hwnd, HOTKEY_ID)
        if keys := SHORTCUTS[name]:
            modifiers, key = keys
            if not system.RegisterHotKey(hwnd, HOTKEY_ID, modifiers | 0x4000, key):
                name = "Off"
                self.status.setText("Shortcut unavailable. Choose another shortcut.", error=True)
        self.hotkey = name
        self.shortcut.setCurrentText(name)
        self.preferences.setValue("shortcut", name)

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG" and getattr(self, "hotkey", "Off") != "Off":
            msg = MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam == HOTKEY_ID:
                if self.scroll.isHidden():
                    self.expand()
                else:
                    self.collapse()
                return True, 0
        return super().nativeEvent(event_type, message)

    def _on_annotations_changed(self, visible):
        self.clear_btn.setVisible(visible)
        self._sync_status_row()

    def _sync_status_row(self):
        show = (
            self.section is not None
            or self.status.is_warning
            or self.status.text() not in QUIET_STATUSES
            or not self.clear_btn.isHidden()
            or not self.stop_btn.isHidden()
        )
        self.status_row.setVisible(show)

    def _controls_only_changed(self):
        self.preferences.setValue("controlsOnly", self.controls_only.isChecked())
        self.reset_consent()

    def _refresh_vendor_dot(self, name=None):
        for i in range(self.vendor.count()):
            item_name = self.vendor.itemData(i)
            if name is not None and item_name != name:
                continue
            st = getattr(self, "key_states", {}).get(item_name, "missing")
            dot = "local" if PROVIDERS[item_name].port else (
                "ready" if st in ("session", "ready_saved", "ready_env") else (
                    "warning" if st in ("mismatch", "invalid", "unavailable") else "missing"
                )
            )
            self.vendor.setItemIcon(i, status_dot(dot))

    def detect_credentials(self):
        """Zero-network local check populating UI-only status badges; never mutates saved_keys."""
        self.key_states = {}
        for i in range(self.vendor.count()):
            name = self.vendor.itemData(i)
            provider = PROVIDERS[name]
            if provider.port:
                self.key_states[name] = "local"
                continue
            if name == HOSTED:
                self.key_states[name] = "missing"
                continue
            target = "model/" + provider.credential if provider.credential else None
            env_var = ENV_VARS.get(name)
            self.key_states[name] = credential_status(
                name, target, env_var, vault, session_key=(name == "Gemini" and bool(self.session_key))
            )
        self._refresh_vendor_dot()
        self.update_access()

    def header_mode(self, panel):
        self.goal.setPlaceholderText("Type a note to place…" if self.section == 3 else {
            "local": "Try “list windows”",
            "guide": "What should I show you?",
            "run": "How can I help?",
        }[self.prompt_mode])
        self.run_btn.setVisible(self.section != 3)
        self.back_btn.setVisible(panel)
        self.badge.setVisible(not panel)
        self.access.setVisible(not panel)
        self.more_btn.setVisible(not panel)
        self.composer.setVisible(not panel or self.section == 3)
        self.target_badge.setVisible(not panel)
        self.mode_btn.setVisible(not panel and self.prompt_mode != "run")
        self.show_mic_input(self.voice.speech.mode)
        self._sync_status_row()

    def reset_panels(self):
        self.section = None
        self.drawer.hide()
        self.tools.hide()
        self.header_mode(False)
        self.title.setText("Skyfall")
        self.scroll.verticalScrollBar().setValue(0)

    def _say(self, text):
        if hasattr(self, "voice") and hasattr(getattr(self.voice, "speech", None), "say"):
            self.voice.speech.say(text)

    def _ensure_focus_visible(self, _old, new):
        if new is not None and not self.scroll.isHidden() and self.shell.isAncestorOf(new):
            self.scroll.ensureWidgetVisible(new)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self.tools.isVisible() or self.drawer.isVisible():
                self.home()
            else:
                self.collapse()
            event.accept()
            return
        super().keyPressEvent(event)

    def home(self):
        self.reset_panels()
        self.welcome.hide()
        self.fit()
        self.goal.setFocus()

    def show_home(self):
        if self.scroll.isHidden():
            self.expand()
        self.home()

    def set_prompt_mode(self, mode):
        if mode not in ("run", "guide", "local"):
            self.status.setText("Choose run, guide, or local mode.", error=True)
            return False
        self.use_prompt(mode)
        return True

    def clear_draft(self):
        self.goal.clear()
        self.status.setText("Draft cleared")

    def send_draft(self):
        if self.busy():
            msg = "Task active. Say stop before sending a new draft."
            self.status.setText(msg)
            self._say(msg)
            return False
        text = self.goal.text().strip()
        if not text:
            msg = "Draft is empty. Dictate or type a task first."
            self.status.setText(msg, error=True)
            self._say(msg)
            return False
        local = (
            self.section == 3
            or self.prompt_mode == "local"
            or text.casefold() in LOCAL_COMMANDS
            or text.casefold().startswith("open ")
        )
        if not local and not self.cloud.isChecked():
            msg = (
                "Allow local server access before sending."
                if PROVIDERS[self.vendor.currentData()].port
                else "Connect AI and allow cloud access before sending."
            )
            self.status.setText(msg, error=True)
            self._say(msg)
            return False
        self.submit()
        return True

    def read_last_reply(self):
        for role, body in reversed(self.sidebar.entries):
            if role == "Model reply" and body.strip():
                text = body.strip()
                self._say(text)
                return text
        self.status.setText("No reply yet.")
        self._say("No reply yet.")
        return ""

    def use_prompt(self, mode):
        self.prompt_mode = mode
        self.mode_btn.setText({"guide": "Show me how  ×", "local": "Offline command  ×", "run": ""}[mode])
        self._update_target_badge()
        self.home()

    def show_help(self):
        if self.scroll.isHidden():
            self.expand()
        self.show_intro(True)

    @property
    def history(self):
        from .artifacts import Artifacts

        if self._history is None:
            self._history = Artifacts()
        return self._history

    def record_run(self, run):
        self.history.record(run)

    def open_practice(self):
        from .practice import Practice

        self.home()
        if self.practice is None:
            self.practice = Practice(self)
        self.practice.show()
        self.practice.raise_()
        self.practice.activateWindow()

    def show_intro(self, examples=False):
        self.reset_panels()
        self.examples.setVisible(examples)
        self.intro_title.setText("How to use Skyfall" if examples else "Ready to try it?")
        self.welcome.show()
        self.fit()
        self.scroll.ensureWidgetVisible(self.welcome)

    def dismiss_intro(self):
        self.examples.hide()
        self.preferences.setValue("introDismissed", True)
        self.welcome.hide()
        self.fit()

    def open_page(self, index):
        self.tools.hide()
        self.welcome.hide()
        self.section = index
        self.header_mode(True)
        self.title.setText(self.sections[index])
        for i, page in enumerate(self.pages):
            page.setVisible(i == index)
        self.drawer.show()
        if index == 0:
            self.detect_credentials()
            self.configure_provider(self.vendor.currentData())
        elif index == 1:
            self.refresh()
        self.fit()
        self.scroll.verticalScrollBar().setValue(0)

    def update_access(self):
        name = self.vendor.currentData()
        connected = self.cloud.isChecked()
        ready = any(
            st in ("session", "ready_saved", "ready_env") for st in getattr(self, "key_states", {}).values()
        )
        short = SHORT_NAMES.get(name, name)
        if connected:
            text = f"● {short}"
            acc = f"AI connected: {short}. Open provider settings"
            self.access.setProperty("connected", "true")
            self.access.setProperty("ready", "false")
        elif ready:
            text = "● Ready"
            acc = "AI key ready. Open provider settings"
            self.access.setProperty("connected", "false")
            self.access.setProperty("ready", "true")
        else:
            text = "Connect AI"
            acc = "Connect AI"
            self.access.setProperty("connected", "false")
            self.access.setProperty("ready", "false")
        self.access.setText(text)
        self.access.setAccessibleName(acc)
        if hasattr(self, "welcome_ai"):
            self.welcome_ai.setText("Connect AI · Ready" if ready and not connected else "Connect AI")
        self.access.style().unpolish(self.access)
        self.access.style().polish(self.access)
        self.access.setToolTip("Choose a provider or change sharing access")

    def settings(self):
        if self.scroll.isHidden():
            self.expand()
        self.open_page(0)

    def eventFilter(self, watched, event):
        if watched is self.goal and event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            focused = "true" if event.type() == QEvent.FocusIn else "false"
            if self.composer.property("focused") != focused:
                self.composer.setProperty("focused", focused)
                self.composer.style().unpolish(self.composer)
                self.composer.style().polish(self.composer)
        if watched is self.talk_btn and event.type() == QEvent.Hide and hasattr(self, "voice"):
            self.voice.speech.set_ptt(False)
        if watched is self.shell and event.type() == QEvent.LayoutRequest and self.scroll.isVisible():
            self.fit()
        return super().eventFilter(watched, event)

    def fit(self):
        area = self.screen().availableGeometry()
        center = self.geometry().center().x()
        if self.scroll.isHidden():
            self.adjustSize()
        else:
            width = min(480, max(360, area.width() - 30))
            if self.shell.width() != width:
                self.shell.setFixedWidth(width)
            if not self.destination.isHidden():
                self.destination.reflow(self.destination.viewport().width())
            self.shell.layout().activate()
            height = max(self.shell.minimumSizeHint().height(), self.shell.heightForWidth(width))
            self.shell.resize(width, height)
            gutter = self.scroll.verticalScrollBar().sizeHint().width() if height + 12 > area.height() else 0
            self.resize(min(area.width(), width + gutter + 12), min(area.height(), height + 12))
            self._update_target_badge()
        self.move(max(area.left(), min(center - self.width() // 2, area.right() - self.width() + 1)),
                  max(area.top(), min(self.y(), area.bottom() - self.height() + 1)))

    def collapse(self):
        self.reset_panels()
        self.welcome.hide()
        self.scroll.hide()
        self.compact.show()
        self.sync_controls()
        self.fit()

    def expand(self):
        if self.compact.isVisible():
            self.edit_update()
        self.compact.hide()
        self.scroll.show()
        self.scroll.verticalScrollBar().setValue(0)
        self.fit()
        self.activateWindow()
        self.goal.setFocus()

    def busy(self):
        return bool(self.worker and self.worker.is_alive())

    def show_mic_input(self, mode):
        visible = mode != "muted" and self.section is None
        self.talk_btn.setVisible(visible)
        self.meter.setVisible(visible)
        level = getattr(self.voice.speech, "level", 0)
        self.meter.setValue(level if visible and isinstance(level, int) else 0)

    def _orb_state(self, mode, level):
        if self.status.is_warning and not self.voice.paused and not self.busy():
            return "error"
        if self.voice.paused or (self.engine and self.engine.paused.is_set()):
            return "paused"
        if self.busy() or self.voice.pending:
            return "thinking"
        speech = self.voice.speech
        ptt = getattr(getattr(speech, "ptt_active", None), "is_set", lambda: False)() is True
        speaking = getattr(speech, "speaking", False) is True
        if mode != "muted" and (ptt or self.voice.continuous or speaking or (isinstance(level, int) and level >= 12)):
            return "listening"
        return "idle"

    def sync_controls(self):
        if self.pointer.isVisible() and self.pointer.owner:
            owner, revision = self.pointer.owner
            if owner is not self.engine or owner.paused.is_set() or owner.steering.revision != revision:
                self.pointer.hide()
        mode = getattr(self.voice.speech, "mode", "wake")
        self.listening.setCurrentIndex(("wake", "ptt", "muted").index(mode))
        label = "Continuous" if self.voice.continuous else ("Wake" if mode == "wake" else self.listening.currentText())
        mic_action = "Restore microphone" if mode == "muted" else "Mute microphone"
        self.mic_btn.setAccessibleName(mic_action)
        self.mic_btn.setToolTip(f"{mic_action} · {label}")
        self.mic_btn.setIcon(icon("muted" if mode == "muted" else "mic", "#ff8c6b" if mode == "muted" else None))
        self.show_mic_input(mode)
        level = getattr(self.voice.speech, "level", 0)
        level = level if isinstance(level, int) and mode != "muted" else 0
        state = self._orb_state(mode, level)
        self.badge.set_state(state, level=level, muted=(mode == "muted"))
        active = self.busy()
        self.sidebar.stop_btn.setVisible(active)
        self.lock_provider(active)
        if (active and self.task_mode == "run" and self.engine
                and not self.voice.paused and self.engine.paused.is_set()):
            self.voice.paused = True
            msg = "Paused — you took control. Say resume or stop."
            self.status.setText(msg)
            self._say(msg)
        self.resume_btn.setVisible(bool(active and self.task_mode == "run" and self.voice.paused))
        submit = "Update" if active and self.task_mode == "run" else self.prompt_mode.capitalize()
        self.run_btn.setToolTip(submit + " · Enter")
        self.run_btn.setAccessibleName(submit)
        self.stop_btn.setVisible(bool(active or self.recorder or self.voice.pending))
        self._sync_status_row()
        if not self.compact.isHidden():
            self.compact.refresh(active, label, state=state, level=level, muted=(mode == "muted"))

    def show_progress(self, message):
        if self.busy() and not self.voice.pending and not self.voice.paused:
            self.status.setText(message)

    def showEvent(self, event):
        exclude_from_capture(self)
        super().showEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() <= 52:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def toggle_drawer(self):
        if self.tools.isVisible():
            self.home()
            return
        self.reset_panels()
        self.welcome.hide()
        self.tools.show()
        self.title.setText("Tools and settings")
        self.header_mode(True)
        self.fit()

    def voice_draft(self, text):
        """A free-form utterance is a draft, never authorization to share."""
        if (self.busy() or self.recorder or self.voice.pending or self.section is not None
                or QApplication.activeModalWidget() or self.tools.isVisible()):
            msg = "Return to the task box to dictate a request."
            self.status.setText(msg)
            self._say(msg)
            return
        if self.prompt_mode == "local":
            msg = "Try “list windows” or exit Offline command to dictate an AI task."
            self.status.setText(msg)
            self._say(msg)
            return
        if self.goal.text().strip():
            msg = "Kept your existing draft. Say clear draft first."
            self.status.setText(msg)
            self._say(msg)
            return
        if self.scroll.isHidden():
            self.expand()
        self.goal.setText(text)
        self.goal.setFocus()
        if self.cloud.isChecked():
            msg = "Draft ready. Say send draft or press Enter."
        else:
            msg = "Draft saved. Connect AI first."
        self.status.setText(msg)
        self._say(msg)

    def hold_voice(self):
        selected = [self.items[i.row()] for i in self.targets.selectedIndexes()]
        self.voice.held_target = (selected[0] if len(selected) == 1 else None) if selected else self._auto_target
        self.voice.speech.set_ptt(True)

    def toggle_mute(self):
        mode = self.voice.speech.mode
        if mode != "muted":
            self.previous_mode = mode
        self.set_mic(getattr(self, "previous_mode", "wake") if mode == "muted" else "muted")

    def cycle_mic(self):
        order = ("wake", "ptt", "muted")
        curr = getattr(self.voice.speech, "mode", "wake")
        nxt = order[(order.index(curr) + 1) % len(order)] if curr in order else "wake"
        self.set_mic(nxt)

    def set_mic(self, nxt):
        self.voice.speech.set_mode(nxt)
        self.voice.continuous = False
        self.preferences.setValue("micMode", nxt)
        self.sync_controls()
        self.fit()

    def _track_active(self):
        try:
            fg = gui.GetForegroundWindow()
            own = int(self.winId())
            if not fg or fg == own or fg == self._last_fg:
                return
            self._last_fg = fg
            b, app = identity(fg)
            if Path(app).name.lower() in {"explorer.exe", "searchhost.exe", "shellexperiencehost.exe"} and not gui.GetWindowText(fg):
                return
            if fg in windows():
                self._auto_target = (b, app)
                self._update_target_badge()
        except (OSError, RuntimeError, pywintypes.error):
            # A window can close between foreground detection and identity lookup.
            return

    def _update_target_badge(self):
        max_w = 112 if self.shell.width() >= 440 else 68

        def target(text):
            self.target_badge.setAccessibleName(text + " · Choose an app")
            self.target_badge.setToolTip(text + " · Choose an app")
            self.target_badge.setText(
                self.target_badge.fontMetrics().elidedText(text, Qt.ElideRight, max_w).replace("&", "&&")
            )

        manual = [self.items[i.row()] for i in self.targets.selectedIndexes()]
        if manual:
            label = (
                Path(manual[0][1]).stem
                if len(manual) == 1
                else f"{len(manual)} windows selected"
            )
            target("In " + label)
            return
        if self._auto_target:
            name = Path(self._auto_target[1]).stem
            target("In " + name)
        elif self.items:
            name = Path(self.items[0][1]).stem
            target("In " + name)
        else:
            target("Choose an app")

    def safe(self, fn):
        try:
            if self.busy() and fn != self.stop:
                self.status.setText("Task active · Stop before starting another")
                return
            fn()
        except Exception as exc:  # noqa: BLE001 -- UI boundary hides provider and OS data
            self.status.setText(
                str(exc) if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__, error=True
            )
            self.scroll.ensureWidgetVisible(self.status)

    def refresh(self):
        selected_hwnds = {self.items[i.row()][0]["hwnd"] for i in self.targets.selectedIndexes()} if hasattr(self, "items") else set()
        self.targets.clear()
        self.items = list(windows().values())
        for idx, (b, app) in enumerate(self.items):
            self.targets.addItem(f"{idx + 1} · " + Path(app).stem + "    ·    " + gui.GetWindowText(b["hwnd"])[:95])
            if b["hwnd"] in selected_hwnds:
                self.targets.item(idx).setSelected(True)
        self._update_target_badge()

    def selected(self):
        manual = [self.items[i.row()] for i in self.targets.selectedIndexes()]
        if manual:
            return manual
        live = windows()
        if self._auto_target and self._auto_target[0]["hwnd"] in live:
            return [live[self._auto_target[0]["hwnd"]]]
        self.refresh()
        if self.items:
            return [self.items[0]]
        return []

    def open_app(self):
        catalog = discover()
        rank = {"link": 0, "packaged": 1, "exe": 2}
        unique = {}
        for entry in sorted(catalog, key=lambda k: (rank.get(catalog[k], 3), k[0].casefold(), k[1].casefold())):
            unique.setdefault(entry[0].casefold(), entry)
        entries = sorted(unique.values(), key=lambda k: (k[0].casefold(), k[1].casefold()))
        labels = [f"{name}  ·  {p}" for name, p in entries]
        if not labels:
            self.status.setText("No installed apps found.")
            return
        item, ok = QInputDialog.getItem(self, "Start an application", "Installed apps", labels, 0, False)
        if ok and item in labels:
            chosen = entries[labels.index(item)]
            launch(chosen, catalog[chosen])
            QTimer.singleShot(1600, self.refresh)

    def lock_provider(self, locked):
        for field in (self.vendor, self.model, self.endpoint, self.port, self.controls_only, self.review_each,
                      self.find_models, self.choices, self.advanced, self.done_btn):
            field.setEnabled(not locked)
        self.key_btn.setEnabled(not locked and (self.vendor.currentData() != HOSTED or self.cloud.isEnabled()))

    def reset_models(self):
        self.lookup += 1
        self.choices.hide()
        self.choices.clear()
        if PROVIDERS[self.vendor.currentData()].port:
            self.model.setVisible(self.advanced.isChecked() or bool(self.model.text()))

    def diagnostic_key(self, provider="Gemini"):
        if provider == "Gemini" and self.session_key:
            return self.session_key
        target = "model/" + provider
        variable = provider.upper() + "_API_KEY"
        try:
            saved = vault(target)
            if warning := key_mismatch(provider, saved):
                raise RuntimeError(warning)
            return saved
        except pywintypes.error as error:
            if error.winerror == 1168 and target not in self.saved_keys and os.getenv(variable):
                env_key = os.environ[variable]
                if warning := key_mismatch(provider, env_key):
                    raise RuntimeError(warning) from None
                return env_key
            raise RuntimeError(f"Add a {provider} API key first.") from None

    def list_models(self):
        if not PROVIDERS[self.vendor.currentData()].port:
            return
        self.reset_models()
        generation, port = self.lookup, self.port.value()
        self.status.setText(f"Looking for models on 127.0.0.1:{port}…")

        def fetch():
            self.inventory.emit(generation, local_models(port))

        threading.Thread(target=fetch, daemon=True).start()

    def show_models(self, generation, models):
        if generation != self.lookup or self.busy():
            return
        if not models:
            self.advanced.setChecked(True)
            self.model.show()
            self.status.setText("No models listed. Start your local server or type its model ID.", error=True)
            return
        self.choices.addItems(models)
        self.choices.setPlaceholderText("Select a local model")
        self.choices.setCurrentIndex(-1)
        self.choices.show()
        self.model.hide()
        self.status.setText("Select a model below, then review access.")
        self.choices.setFocus()

    def select_model(self, index):
        if not self.busy() and index >= 0:
            if self.vendor.currentData() in ("Gemini", "NVIDIA"):
                self.advanced.setChecked(True)
                self.cloud.setChecked(False)
            model = self.choices.itemData(index) or self.choices.itemText(index)
            if self.vendor.currentData() == "NVIDIA":
                from skyfall.runtime.nvidia import TEXT_ONLY
                if model in TEXT_ONLY:
                    self.controls_only.setChecked(True)
            self.model.setText(model)
            self.choices.hide()
            self.model.show()
            self.status.setText("Review the data below before allowing access.")
            self.scroll.ensureWidgetVisible(self.cloud)

    def hosted_scope(self):
        return (HostedEndpoint(self.endpoint.text()).url, self.model.text().strip(),
                self.controls_only.isChecked())

    def toggle_custom_model(self, checked):
        self.advanced_box.setVisible(checked)
        self.model.setVisible(checked)
        name = self.vendor.currentData()
        if PROVIDERS[name].port:
            self.port.setVisible(checked)
            self.advanced.setText("Hide advanced" if checked else "Advanced")
            if not checked:
                self.model.setVisible(bool(self.model.text()))
            self.fit()
            return
        self.advanced.setText("Hide advanced" if checked else "Advanced")
        if name == HOSTED:
            self.model.setVisible(True)
            self.port.hide()
            self.fit()
            return
        self.port.hide()
        if name in PRESETS:
            title = PRESETS[name][0]
            self.vendor.setItemText(self.vendor.currentIndex(), title + (" · Custom" if checked else ""))
        if not checked and name in PRESETS:
            self.model.setText(PRESETS[name][2])
        self.fit()

    def credential_target(self):
        name = self.vendor.currentData()
        if name == HOSTED:
            return HostedEndpoint(self.endpoint.text()).credential_name
        credential = PROVIDERS[name].credential
        return "model/" + credential if credential else None

    def reset_consent(self):
        self.lookup += 1
        self.cloud.setChecked(False)
        self.update_access()
        self.hosted_grant = None
        name = self.vendor.currentData()
        model = self.model.text().strip()
        controls = self.controls_only.isChecked()
        short = SHORT_NAMES.get(name, name)
        self.done_btn.setText(f"Use {short}")
        self.destination.setVisible(name == HOSTED)
        self.details.setVisible(name != HOSTED)
        self.cloud.setEnabled(bool(model))
        details = "Shares your task, control labels, and "
        details += "no images." if controls else "masked screenshots."
        self.key_btn.setEnabled(not self.busy())
        if name == HOSTED:
            self.cloud.setText("Allow this destination and data for this session")
            hosted_details = "Tasks, preferences, app names, history, control labels and geometry"
            hosted_details += " · no images" if controls else " and masked window images"
            try:
                url, model, controls = self.hosted_scope()
            except ValueError:
                self.destination.setText("Enter a public HTTPS address ending in /chat/completions.")
                self.cloud.setEnabled(False)
                self.key_btn.setEnabled(False)
                self.key_btn.setText("Add dedicated key…")
                return
            self.destination.setText(f"Send to {url}\nModel {model}\n{hosted_details}")
        else:
            destination = f"{name} (127.0.0.1:{self.port.value()})" if PROVIDERS[name].port else short
            self.details.setText(details)
            self.cloud.setText(f"Allow sharing with {destination} for this session")
        target = self.credential_target()
        state = getattr(self, "key_states", {}).get(name, "missing")
        saved = target in self.saved_keys or state in ("ready_saved", "mismatch")
        if target in self.saved_keys and state != "mismatch":
            self.key_states[name] = "ready_saved"
        self._refresh_vendor_dot(name)
        if name == "Gemini" and self.session_key:
            self.key_btn.setText("Session key · Replace…")
            self.remove_key_btn.setVisible(False)
        elif state == "mismatch":
            self.key_btn.setText("Wrong key saved · Replace…")
            self.remove_key_btn.setVisible(not PROVIDERS[name].port)
        elif target in self.saved_keys or state == "ready_saved":
            self.key_btn.setText("Key saved · Replace…")
            self.remove_key_btn.setVisible(not PROVIDERS[name].port)
        elif state == "ready_env":
            self.key_btn.setText("Env key ready · Replace…")
            self.remove_key_btn.setVisible(False)
        else:
            self.key_btn.setText("Add API key…")
            self.remove_key_btn.setVisible(saved and not PROVIDERS[name].port)

    def configure_provider(self, name):
        self.reset_models()
        if self.active_provider:
            self.profiles[self.active_provider] = (
                self.model.text(), self.port.value(), self.controls_only.isChecked()
            )
        self.active_provider = name
        provider = PROVIDERS[name]
        model, port, controls = self.profiles.get(name, ("", provider.port, False))
        self.port.hide()
        self.find_models.setVisible(bool(provider.port))
        self.endpoint.setVisible(name == HOSTED)
        self.key_btn.setVisible(not provider.port)
        self.advanced.setVisible(True)
        custom = name in PRESETS and PRESETS[name][2] != model
        with QSignalBlocker(self.advanced):
            self.advanced.setChecked(custom)
        self.advanced_box.setVisible(custom)
        self.advanced.setText("Hide advanced" if custom else "Advanced")
        state = getattr(self, "key_states", {}).get(name, "missing")
        if name == HOSTED:
            hint = "Enter your HTTPS endpoint, dedicated key, and model ID."
        elif provider.port:
            self.port.setValue(port)
            hint = "Pick a model running on this PC."
        elif state == "mismatch":
            hint = f"Saved key looks wrong for {SHORT_NAMES.get(name, name)}. Replace or remove it."
        elif state in ("session", "ready_saved", "ready_env"):
            hint = f"Key ready — allow sharing below and click Use {SHORT_NAMES.get(name, name)}."
        else:
            hint = f"Paste your {PRESETS[name][3]} API key to get started."
        if name == "NVIDIA" and not controls:
            hint += " Tip: enable Exclude screenshots under Advanced if NVIDIA returns HTTP 503."
        if name in PRESETS:
            self.vendor.setItemText(
                self.vendor.currentIndex(),
                PRESETS[name][0] + (" · Custom" if custom else ""),
            )
        self.provider_hint.setText(hint)
        self.controls_only.setChecked(controls)
        self.model.setText(model)
        self.model.setVisible(custom or name == HOSTED or (bool(provider.port) and bool(model)))
        self.reset_consent()
        if self.drawer.isVisible():
            self.fit()

    def complete_setup(self):
        name = self.vendor.currentData()
        try:
            if name == HOSTED:
                self.hosted_scope()
            if not self.model.text().strip():
                raise ValueError("Choose a model first or enter its ID.")
            if not self.cloud.isChecked():
                raise ValueError("Review the sharing options and allow access, or go back to stay offline.")
            target = self.credential_target()
            if target and target not in self.saved_keys and not (name == "Gemini" and self.session_key):
                credential = PROVIDERS[name].credential
                env_key = credential and os.environ.get(credential.upper() + "_API_KEY")
                if env_key:
                    if warning := key_mismatch(name, env_key):
                        raise ValueError(warning)
                else:
                    saved_val = vault(target)
                    if not saved_val:
                        raise ValueError("Add an API key for this service first.")
                    if credential:
                        if warning := key_mismatch(name, saved_val):
                            self.key_states[name] = "mismatch"
                            self._refresh_vendor_dot(name)
                            self.remove_key_btn.show()
                            raise ValueError(warning)
                        self.saved_keys.add(target)
                        self.key_states[name] = "ready_saved"
                        self._refresh_vendor_dot(name)
            self.configured_planner()
        except (pywintypes.error, OSError, UnicodeError):
            self.cloud.setChecked(False)
            self.status.setText("No saved key found. Choose Add API key to continue.", error=True)
            self.scroll.ensureWidgetVisible(self.status)
            return
        except (ValueError, RuntimeError) as error:
            self.cloud.setChecked(False)
            self.status.setText(str(error), error=True)
            self.scroll.ensureWidgetVisible(self.status)
            return
        if name in PRESETS and self.model.text().strip() == PRESETS[name][2]:
            self.preferences.setValue("provider", name)
        source = ""
        if PROVIDERS[name].credential:
            source = "Saved key selected. " if target in self.saved_keys else "Environment key selected. "
        if name == "Gemini" and self.session_key:
            source = "Session key selected. "
        self.status.setText(source + "Send a task to try your model.")
        self.use_prompt("guide" if self.prompt_mode == "guide" else "run")

    def configured_planner(self):
        if not self.cloud.isChecked() or not self.model.text().strip():
            return None
        name=self.vendor.currentData()
        if name==HOSTED:
            scope=self.hosted_scope()
            if scope!=self.hosted_grant:
                raise ValueError("Authorize this endpoint, model and data first")
            return Planner(name,scope[1],controls_only=scope[2],endpoint=scope[0])
        planner = Planner(name,self.model.text().strip(),port=self.port.value() if PROVIDERS[name].port else None,
                       saved_key=self.credential_target() in self.saved_keys,
                       controls_only=self.controls_only.isChecked())
        if name == "Gemini":
            planner.session_key = self.session_key
        return planner

    def key(self):
        name = self.vendor.currentData()
        credential = PROVIDERS[name].credential
        if name==HOSTED:
            endpoint=HostedEndpoint(self.endpoint.text())
            target = endpoint.credential_name
            prompt = "Dedicated API key for\n"+textwrap.fill(endpoint.url,55)
        elif credential:
            target="model/"+credential
            prompt = f"{name} API key from {PRESETS[name][3]}"
        else:
            return
        key, ok = QInputDialog.getText(self, "Save API key", prompt, QLineEdit.Password)
        if ok and key:
            verdict = check_key(name, key)
            if verdict == "invalid":
                raise ValueError("Check the API key for spaces or invalid characters.")
            if verdict == "mismatch":
                raise ValueError(key_mismatch(name, key))
            if target != self.credential_target() or name != self.vendor.currentData():
                raise ValueError("The service changed. Add the key again for the selected service.")
            try:
                vault(target, key)
            except (pywintypes.error, OSError, UnicodeError, RuntimeError):
                if name != "Gemini" or QMessageBox.question(
                    self, "Cannot save key", "Use this Gemini key in memory until Skyfall closes?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                ) != QMessageBox.Yes:
                    raise ValueError("Cannot save the key. Check Windows Credential Manager.") from None
                self.session_key = key
                self.key_states[name] = "session"
                self.reset_consent()
                self.status.setText("Gemini key held in memory for this session only.")
                return
            if name == "Gemini":
                self.session_key = None
            self.saved_keys.add(target)
            self.key_states[name] = "ready_saved"
            self.reset_consent()
            self.status.setText(f"Key saved — allow sharing below and click Use {SHORT_NAMES.get(name, name)}.")

    def remove_key(self):
        target = self.credential_target()
        if not target:
            return
        try:
            vault_delete(target)
        except (pywintypes.error, OSError, UnicodeError):
            raise ValueError("Cannot remove the saved key. Check Windows Credential Manager.") from None
        self.saved_keys.discard(target)
        name = self.vendor.currentData()
        env_var = ENV_VARS.get(name)
        env_val = os.environ.get(env_var) if env_var else None
        if env_val and check_key(name, env_val) == "ok":
            self.key_states[name] = "ready_env"
        else:
            self.key_states[name] = "missing"
        self.reset_consent()
        self.status.setText("Saved key removed.")

    def review_frame(self, engine, task, obs):
        ticket = {"engine": engine, "task": task, "obs": obs, "event": threading.Event(),
                  "revision": engine.steering.planned, "until": min(time.monotonic()+60, engine.deadline)}
        self.review_request.emit(ticket)
        while not ticket["event"].wait(.1):
            if engine.surface.cancelled.is_set() or time.monotonic() >= ticket["until"]:
                ticket["event"].set()
                return None
        return ticket.get("out")

    def show_review(self, ticket):
        from .review import Review

        if (ticket["event"].is_set() or ticket["engine"] is not self.engine
                or self.review_panel or not self.cloud.isChecked()):
            ticket["event"].set()
            return
        try:
            self.review_panel = Review(self, ticket)
            self.review_panel.show()
            exclude_from_capture(self.review_panel)
        except (ValueError, RuntimeError, KeyError, TypeError):
            self.review_panel = None
            ticket["event"].set()

    def confirm(self, text, state):
        self.voice.ask(text, state)

    def approve(self, text):
        state = [threading.Event(), False]
        self.consent.emit(text, state)
        return state[0].wait(30) and state[1]

    def toggle(self):
        if self.steps is None:
            scope = self.selected()
            if not scope:
                raise ValueError("No target windows available to record")
            self.recorder = Recorder(scope, self.done.emit)
            self.steps = self.recorder.steps
            self.rec.setText("Review recording")
            self.status.setText("Recording target window · Add control for named inputs · Esc pauses")
            return
        steps = self.recorder.stop()
        self.recorder = None
        self.steps = None
        self.rec.setText("Record")
        if not steps:
            self.status.setText("Empty recording discarded")
            return
        summary = "\n".join(
            f"{i + 1}. {Path(st['app']).stem} · {st['op']} · {st['selector'].get('name', '')[:65]} {st['parameter']}"
            for i, st in enumerate(steps)
        )
        box = QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setText(f"Save {len(steps)} steps? Review details before replay.")
        box.setDetailedText(summary)
        box.setStandardButtons(QMessageBox.Save | QMessageBox.Discard)
        if box.exec() == QMessageBox.Save:
            self.status.setText(str(save(steps)))
        else:
            self.status.setText("Discarded")

    def add(self):
        scope = self.selected()
        if self.steps is None or len(scope) != 1:
            raise ValueError("Start recording and target one window")
        b, app = scope[0]
        with Surface() as s:
            obs = s.ask(b)
        nodes = [n for n in obs["nodes"] if n["id"] and (n["name"] or n["aid"])]
        names = [f"{n['id']}   {n['role']}   {n['name'][:80]}   {n['aid'][:35]}" for n in nodes]
        name, ok = QInputDialog.getItem(self, "Workflow", "Control", names, 0, False)
        if not ok:
            return
        node = nodes[names.index(name)]
        op, ok = QInputDialog.getItem(
            self,
            "Workflow",
            "Action",
            ["focus", "select", "invoke", "set_text", "secret", "Ctrl+F", "Ctrl+H", "Enter"],
            0,
            False,
        )
        if not ok:
            return
        param = ""
        secret = op == "secret"
        args = {}
        if op in ("set_text", "secret"):
            op = "set_text"
            param, ok = QInputDialog.getText(self, "Variable", "Variable name")
            if not ok or not param:
                return
            if secret:
                text, ok = QInputDialog.getText(
                    self, "Final step only", "Store in Credential Manager", QLineEdit.Password
                )
                if not ok:
                    return
                vault("workflow/" + param, text)
        elif op in ("Ctrl+F", "Ctrl+H", "Enter"):
            args = {"chord": op}
            op = "shortcut"
        self.steps.append(record(app, op, args, node, obs["nodes"], param, secret))
        self.steps[-1]["class"] = gui.GetClassName(b["hwnd"])
        self.status.setText(f"{len(self.steps)} steps recorded")

    def replay(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open workflow", str(directory()), "Workflow (*.flow)")
        if not path:
            return
        steps = load(path)
        inputs = {}
        for st in steps:
            key = st["parameter"]
            if key and not st["secret"] and key not in inputs:
                value, ok = QInputDialog.getText(self, "Input", key)
                if not ok:
                    return
                inputs[key] = value
        self.start("replay", steps, inputs)

    def local_command(self):
        self.voice.execute(self.goal.text(), 1, 0, typed=True)

    def show_pointer(self, engine, binding, revision, point):
        if engine is not self.engine or self.voice.pending or self.voice.paused:
            return
        try:
            guard(binding)
            with engine.commit():
                if revision == engine.steering.revision:
                    self.pointer.owner = engine, revision
                    self.pointer.mark(*point)
        except (RuntimeError, OSError, pywintypes.error):
            return  # Lost focus or superseded while the GUI event was queued.

    def annotate(self, engine, binding, region, op, args):
        result = Future()
        self.overlay_request.emit(result, (engine, binding, region, op, args))
        try:
            return result.result(timeout=5)
        except TimeoutError as error:
            result.cancel()
            raise RuntimeError("Overlay unavailable") from error

    def render_overlay(self, result, request):
        if result.cancelled():
            return
        engine, binding, region, op, args = request
        try:
            if engine is not self.engine:
                raise RuntimeError("Expired annotation")
            engine.check_dispatch()
            guard(binding)
            # The worker waits without a lock. Only claim the queued request
            # after foreground validation and a fresh check at GUI commit.
            with engine.commit():
                if not result.set_running_or_notify_cancel():
                    return
                if op == "reply":
                    if not self.cloud.isChecked():
                        raise RuntimeError("Model access disabled")
                    self.sidebar.add("Model reply", args["text"])
                    self.sidebar.open()
                    self._say("Reply ready. Say read reply to hear it.")
                    feedback = None
                else:
                    feedback = self.annotations.render(binding, region, op, args)
        except Exception as error:  # noqa: BLE001 -- transfer the exception to the worker thread
            if result.running() or result.set_running_or_notify_cancel():
                result.set_exception(error)
        else:
            result.set_result(feedback)

    def draw(self):
        self.place_annotation("")

    def note(self):
        text = self.goal.text().strip()
        if not text:
            raise ValueError("Type a note in the text field, then choose Pin note")
        self.place_annotation(text)

    def place_annotation(self, note, mode="draw"):
        if self.busy() or self.recorder:
            raise RuntimeError("Finish the task or recording before annotating")
        if len(note) > 240:
            raise RuntimeError("Keep notes to 240 characters or fewer")
        ink = (self.ink_color.currentText().lower(), int(self.ink_width.currentText().split()[0]),
               self.ink_style.currentText().lower())
        self.annotations.begin(self.screen(), note, mode, ink)

    def cloud_changed(self, allowed):
        if not allowed and self.practice:
            self.practice.revoke()
        if not allowed:
            self.hosted_grant=None
        elif self.vendor.currentData()==HOSTED:
            if not self.cloud.isEnabled():
                self.cloud.setChecked(False)
                return
            self.hosted_grant=self.hosted_scope()
        else:
            # Resolve an environment conflict when the user opts in. Keep the
            # selected account fixed even if the saved key is later removed.
            credential = PROVIDERS[self.vendor.currentData()].credential
            if credential and os.environ.get(credential.upper() + "_API_KEY") and not (credential == "Gemini" and self.session_key):
                env_val = os.environ[credential.upper() + "_API_KEY"]
                target = self.credential_target()
                if target not in self.saved_keys:
                    try:
                        saved_val = vault(target)
                        if saved_val:
                            if warning := key_mismatch(self.vendor.currentData(), saved_val):
                                self.key_states[self.vendor.currentData()] = "mismatch"
                                self._refresh_vendor_dot(self.vendor.currentData())
                                self.cloud.setChecked(False)
                                self.remove_key_btn.show()
                                self.status.setText(warning, error=True)
                                return
                            self.saved_keys.add(target)
                            self.key_states[self.vendor.currentData()] = "ready_saved"
                            self._refresh_vendor_dot(self.vendor.currentData())
                        elif warning := key_mismatch(self.vendor.currentData(), env_val):
                            self.cloud.setChecked(False)
                            self.status.setText(warning, error=True)
                            return
                    except pywintypes.error as error:
                        if error.winerror != 1168:  # ERROR_NOT_FOUND
                            self.cloud.setChecked(False)
                            self.status.setText("Cannot check your saved key. Check Windows Credential Manager.", error=True)
                            return
                        if warning := key_mismatch(self.vendor.currentData(), env_val):
                            self.cloud.setChecked(False)
                            self.status.setText(warning, error=True)
                            return
                    except (OSError, UnicodeError):
                        self.cloud.setChecked(False)
                        self.status.setText("Cannot check your saved key. Check Windows Credential Manager.", error=True)
                        return
                self.key_btn.setText("Key saved · Replace…" if target in self.saved_keys else "Env key ready · Replace…")
        if allowed or not self.busy() or self.task_mode not in ("run", "guide","replay"):
            return
        if self.task_mode == "run" and self.engine and not self.voice.pending:
            self.edit_update()
            self.status.setText("Paused · " + self.consent_message())
        else:
            self.stop()
            self.status.setText("Model access disabled · Stopping task")

    def consent_message(self):
        access = "local server" if PROVIDERS[self.vendor.currentData()].port else "cloud"
        return f"Allow {access} access to continue or select Stop"

    def edit_update(self):
        if self.busy() and self.task_mode == "run" and self.engine and not self.voice.pending:
            self.engine.paused.set()
            self.voice.paused = True
            self.resume_btn.show()
            self.status.setText("Paused · Enter to update, or Stop")

    def submit(self):
        if not self.busy():
            if self.section == 3:
                self.safe(self.note)
                return
            text = self.goal.text().strip()
            if self.prompt_mode == "local" or (
                not self.cloud.isChecked()
                and (
                    text.casefold() in LOCAL_COMMANDS
                    or text.casefold().startswith("open ")
                )
            ):
                self.safe(self.local_command)
            else:
                self.safe(lambda: self.start(self.prompt_mode))
            return
        try:
            self.update_goal(self.goal.text().strip())
        except RuntimeError as error:
            prefix = "Paused · " if self.voice.paused else ""
            self.status.setText(prefix + str(error), error=True)
            self.goal.setFocus()

    def resume_original(self):
        try:
            self.validate_update()
        except RuntimeError as error:
            self.status.setText(str(error), error=True)
            return False
        if not self.voice.paused:
            return False
        self.resume_task("Resuming task…")
        return True

    def validate_update(self):
        if not self.busy() or self.task_mode != "run" or not self.engine:
            raise RuntimeError("Only a running cloud task can accept updates")
        if self.voice.pending:
            raise RuntimeError("Resolve the approval request first")
        if not self.cloud.isChecked():
            raise RuntimeError(self.consent_message())

    def update_goal(self, text):
        self.validate_update()
        if not text.strip():
            raise RuntimeError("Enter an update before submitting")
        self.engine.updates.put(text)
        self.sidebar.add("You", text)
        self.resume_task("Updating task…")

    def resume_task(self, message):
        self.engine.paused.clear()
        self.voice.paused = False
        self.resume_btn.hide()
        self.goal.clear()
        self.status.setText(message)
        self.collapse()

    def start(self, mode, steps=None, inputs=None, *, offline=False):
        self.annotations.cancel()
        if mode in ("run", "guide") and not self.goal.text().strip():
            raise ValueError("Describe a task first")
        if self.recorder:
            self.recorder.stop()
        scope = self.selected()
        if not scope or (mode not in ("run", "replay") and len(scope) != 1):
            raise ValueError("No target window open")
        planner = None if offline else self.configured_planner()
        reviewed = self.review_each.isChecked() and mode in ("run", "guide")
        if mode == "replay" and self.review_each.isChecked():
            planner = None
        if mode in ("run", "guide") and not planner:
            self.settings()
            if PROVIDERS[self.vendor.currentData()].port:
                raise ValueError("Set a loaded model ID and allow local server access")
            raise ValueError("Connect AI and allow cloud access to send your task.")
        goal = self.goal.text()
        if self.instructions.text().strip():
            goal += "\nPreferences: " + self.instructions.text().strip()
        delay = (0.8, 0.2, 0)[self.speed.currentIndex()]
        self.surface = Surface(watch_mouse=not self.voice_only.isChecked()) if mode == "run" else Surface()
        if mode in ("run", "guide"):
            self.sidebar.add("You", self.goal.text())
        self.engine = None
        self.voice.paused = False
        self.task_mode = mode
        self.status.setText("Running · Escape stops the helper")
        from .artifacts import event, new_run

        audit = None
        if mode in ("run", "guide"):
            provider = self.vendor.currentData()
            preset = PRESETS.get(provider)
            model = self.model.text() if preset and self.model.text() == preset[2] else provider + " (custom)"
            audit = new_run(model, "Desktop task" if mode == "run" else "Desktop guide")

        def work():
            was_cancelled = False
            try:
                if mode == "run" and gui.GetForegroundWindow() != scope[0][0]["hwnd"]:
                    with contextlib.suppress(RuntimeError, OSError, pywintypes.error):
                        activate(scope[0][0])
                with self.surface as s:
                    try:
                        engine = Engine(s, [b for b, _ in scope], self.approve, planner)
                        engine.action_delay = delay
                        if audit:
                            engine.audit = lambda op, decision, result: event(audit, op, decision, result)
                        if reviewed:
                            engine.review = self.review_frame
                        engine.progress = self.progress.emit
                        engine.annotate = self.annotate
                        engine.indicate = self.indicated.emit
                        self.engine = engine
                        if mode == "replay":
                            msg = engine.replay(steps, inputs)
                        elif mode in ("left", "right"):
                            b = scope[0][0]
                            engine.perform(b, engine.observe(b), "tile", {"side": mode})
                            if self.steps is not None:
                                self.steps.append(
                                    record(engine.scope[b["hwnd"]][1], "tile", {"side": mode}, None, [])
                                )
                            msg = "Window positioned"
                        else:
                            msg = engine.run(
                                scope[0][0], goal, self.showGuide.emit if mode == "guide" else None, self.steps
                            )
                    except Exception:
                        was_cancelled = s.cancelled.is_set()
                        raise
                if audit:
                    audit["stop"] = "Guide shown" if mode == "guide" else "Planner finished · Check result"
                self.done.emit(msg or "Guide shown")
            except Exception as exc:  # noqa: BLE001 -- UI boundary hides provider and OS data
                reason = str(exc) if type(exc) == RuntimeError else "Stopped · " + type(exc).__name__
                if audit:
                    if was_cancelled or reason == "Stopped":
                        stop_text = "Cancelled"
                    elif reason in (
                        "Step limit reached",
                        "Two-minute limit reached",
                        "Sharing declined or expired",
                        "Approval denied or expired",
                        "Approval invalidated",
                        "Planner stopped",
                        "no change",
                    ):
                        stop_text = reason
                    else:
                        stop_text = reason[:140]
                    audit["stop"] = stop_text
                    if audit["steps"] and audit["steps"][-1]["verification"] == "Pending":
                        audit["steps"][-1]["verification"] = stop_text
                self.done.emit(reason)
            finally:
                if audit:
                    self.recorded.emit(audit)

        self.worker = threading.Thread(target=work, daemon=True)
        self.lock_provider(True)
        self.worker.start()
        if mode == "run":
            self.goal.clear()
            self.collapse()

    def finish(self, text):
        if text.startswith("Speech unavailable"):
            text = "Speech unavailable. Check microphone access or type a command and choose Local."
        self.status.setText(text)
        if hasattr(self, "voice") and not text.startswith(("Starting voice", "Listening", "Push-to-Talk", "Microphone muted")):
            self.voice.speech.say(text[:300])

    def stop(self):
        if self.review_panel:
            self.review_panel.reject()
        modal = QApplication.activeModalWidget()
        if modal is not None and modal.isVisible():
            if hasattr(modal, "reject"):
                modal.reject()
            else:
                modal.close()
        if self.practice:
            self.practice.stop()
        self.pointer.hide()
        if hasattr(self, "voice") and hasattr(getattr(self.voice, "speech", None), "hush"):
            self.voice.speech.hush()
        self.voice.answer(False)
        self.voice.paused = False
        self.resume_btn.hide()
        self.voice.continuous = False
        self.guide.hide()
        self.annotations.cancel()
        self.status.setText("Stopped")
        if self.recorder:
            self.recorder.stop()
        if self.surface:
            self.surface.close()

    def closeEvent(self, event):
        app = QApplication.instance()
        if app is not None:
            with contextlib.suppress(TypeError, RuntimeError):
                app.focusChanged.disconnect(self._ensure_focus_visible)
        if self.practice:
            self.practice.close()
        self.session_key = None
        self.register_shortcut(0)
        if hasattr(self, "poll_timer"):
            self.poll_timer.stop()
        self.compact.tray.hide()
        self.sidebar.hide()
        self.annotations.clear()
        self.voice.speech.close()
        self.stop()
        self.sidebar.clear()
        QApplication.quit()


def main():
    app = QApplication(sys.argv)
    if sys.argv[1:] == ["--self-test"]:
        from .selftest import check

        return check(app)
    window = Bar()
    app.aboutToQuit.connect(window.voice.speech.close)
    window.fit()
    area = window.screen().availableGeometry()
    window.move(area.center().x() - window.width() // 2, area.top() + 4)
    window.show()
    return app.exec()

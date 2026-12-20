import sys
import textwrap
import threading
from concurrent.futures import Future
from pathlib import Path

import pywintypes
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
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
from .catalog import discover, launch
from .compact import Compact
from .overlay import Guide, exclude_from_capture
from .store import directory, load, save, vault

ASSETS = Path(__file__).resolve().parent


def _stylesheet():
    qss_path = ASSETS / "style.qss"
    qss = qss_path.read_text(encoding="utf-8") if qss_path.is_file() else ""
    qss = qss.replace("@assets/", ASSETS.as_posix().rstrip("/") + "/")
    return (
        qss
        + "\nQPushButton#go{background:#2756cf;color:white;font-weight:600;border:none;border-radius:14px;padding:6px 14px}"
        "\nQPushButton#go:hover{background:#173eab}"
        "\nQListWidget{background:#ffffff;border:1px solid #d6d8df;border-radius:10px;padding:4px;color:#1b1c20}"
        "\nQListWidget::item{padding:4px 6px;border-radius:6px}"
        "\nQListWidget::item:selected{background:#dfe6f2;color:#102e64}"
        "\nQCheckBox{color:#35435a;font-size:12px}"
    )


class Bar(QWidget):
    done = Signal(str)
    progress = Signal(str)
    showGuide = Signal(object, object, str)
    overlay_request = Signal(object, object)
    consent = Signal(str, object)

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setObjectName("root")
        self.setWindowTitle("Skyfall   /   Windows")
        orb_file = ASSETS / "orb.svg"
        if orb_file.is_file():
            self.setWindowIcon(QIcon(str(orb_file)))
        self.task_mode = None
        self.setStyleSheet(_stylesheet())

        self.guide = Guide()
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

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        self.shell = QFrame()
        self.shell.setObjectName("shell")
        outer.addWidget(self.shell)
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

        # Header capsule row
        header = QHBoxLayout()
        header.setSpacing(8)
        badge = QLabel()
        if orb_file.is_file():
            px = QPixmap(str(orb_file))
            if not px.isNull():
                badge.setPixmap(px.scaled(22, 22, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        title = QLabel("Skyfall")
        title.setObjectName("heading")
        self.target_badge = QPushButton("Auto · No window")
        self.target_badge.setObjectName("chip")
        self.target_badge.setToolTip("Click to pick specific target windows or return to auto-target")
        self.target_badge.clicked.connect(self.toggle_drawer)

        self.mic_btn = QPushButton("Mic: Wake")
        self.mic_btn.setObjectName("chip")
        self.mic_btn.setToolTip("Mute or restore microphone input")
        self.mic_btn.clicked.connect(self.toggle_mute)

        self.talk_btn = QPushButton("Hold to Talk")
        self.talk_btn.setObjectName("chip")
        self.talk_btn.setVisible(False)
        self.talk_btn.pressed.connect(lambda: self.voice.speech.set_ptt(True))
        self.talk_btn.released.connect(lambda: self.voice.speech.set_ptt(False))

        minimize = QPushButton("−")
        minimize.setObjectName("bare")
        minimize.setFixedWidth(24)
        minimize.setToolTip("Minimize to orb")
        minimize.clicked.connect(self.collapse)
        self.more_btn = QPushButton("Settings ▾")
        self.more_btn.setObjectName("chip")
        self.more_btn.clicked.connect(self.toggle_drawer)

        close_btn = QPushButton("×")
        close_btn.setObjectName("bare")
        close_btn.setFixedSize(26, 26)
        close_btn.setToolTip("Quit Skyfall and stop microphone")
        close_btn.clicked.connect(self.close)

        for w in (badge, title, self.target_badge):
            header.addWidget(w)
        header.addStretch(1)
        for w in (self.mic_btn, self.talk_btn, self.more_btn, minimize, close_btn):
            header.addWidget(w)
        layout.addLayout(header)

        # Prompt + primary action row
        self.goal = QLineEdit()
        self.goal.setPlaceholderText("Ask Skyfall…")
        self.goal.returnPressed.connect(self.submit)
        self.goal.textEdited.connect(self.edit_update)
        local = button("Local", self.local_command, "chip")
        local.setToolTip("Run an offline command, for example list windows or press tab")
        guide_btn = button("Guide", lambda: self.start("guide"), "chip")
        self.run_btn = QPushButton("Run")
        self.run_btn.setObjectName("go")
        self.run_btn.clicked.connect(self.submit)
        stop_btn = button("Stop · Esc", self.stop, "stop")
        row(layout, self.goal, local, guide_btn, self.run_btn, stop_btn)
        self.resume_btn = QPushButton("Discard edit and resume original task")
        self.resume_btn.clicked.connect(self.resume_original)
        self.resume_btn.hide()
        layout.addWidget(self.resume_btn)
        self.clear_btn = QPushButton("Clear screen")
        self.clear_btn.setObjectName("link")
        self.clear_btn.clicked.connect(lambda: self.annotations.clear_screen(self.screen()))
        self.clear_btn.hide()
        self.annotations.changed.connect(self.clear_btn.setVisible)
        self.draw_btn = button("Draw", self.draw, "link")
        self.note_btn = button("Pin note", self.note, "link")
        self.note_btn.setToolTip("Use the text field as a note, then click where to place it")
        self.erase_btn = button("Eraser", lambda: self.place_annotation("", "erase"), "link")
        self.select_btn = button("Select", lambda: self.place_annotation("", "select"), "link")
        self.select_btn.setToolTip("Drag to move · Click to edit a note or apply the current pen to a stroke")
        self.group_btn = button("Group", lambda: self.place_annotation("", "group"), "link")
        self.group_btn.setToolTip("Box marks, then drag inside to move or drag the blue corner to resize")
        self.erase_btn.setToolTip("Click to remove a mark or drag to erase using the width in Settings")
        row(layout, self.draw_btn, self.note_btn, self.select_btn, self.group_btn, self.erase_btn, self.clear_btn)

        # Consent + live status
        self.cloud = QCheckBox("Allow masked screenshots and labels to provider for cloud tasks this session")
        self.hosted_grant = None
        self.destination = QLabel()
        self.destination.setTextFormat(Qt.PlainText)
        self.destination.setWordWrap(True)
        self.destination.hide()
        layout.addWidget(self.destination)
        self.cloud.toggled.connect(self.cloud_changed)
        layout.addWidget(self.cloud)
        self.status = QLabel("Starting offline speech...")
        self.status.setObjectName("status")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.progress.connect(self.show_progress)
        self.annotations.error.connect(self.status.setText)

        # Collapsible options & workflows drawer
        self.drawer = QFrame()
        self.drawer.setObjectName("panel")
        self.drawer.setVisible(False)
        dlay = QVBoxLayout(self.drawer)
        dlay.setContentsMargins(12, 10, 12, 10)
        dlay.setSpacing(6)

        self.ink_style = QComboBox()
        self.ink_style.addItems(["Pen", "Marker"])
        self.ink_color = QComboBox()
        self.ink_color.addItems(["Blue", "Red", "Green", "Yellow", "Purple"])
        self.ink_width = QComboBox()
        self.ink_width.addItems(["2 px", "4 px", "8 px", "16 px", "24 px"])
        self.ink_width.setCurrentIndex(1)
        self.ink_style.activated.connect(lambda i: self.ink_width.setCurrentIndex(3 if i else 1))
        clear_generated = QPushButton("Clear assistant marks")
        clear_generated.clicked.connect(lambda: self.annotations.clear_screen(self.screen(), assistant_only=True))
        row(dlay, self.ink_style, self.ink_color, self.ink_width, clear_generated)

        win_label = QLabel("Windows (optional override — otherwise tracks active app)")
        win_label.setObjectName("muted")
        dlay.addWidget(win_label)
        self.targets = QListWidget()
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
            button("Auto-target", self.targets.clearSelection),
        )

        self.vendor = QComboBox()
        self.vendor.addItems(list(PROVIDERS))
        self.model = QLineEdit()
        self.model.setPlaceholderText("Model ID")
        self.key_btn = button("Store key", self.key)
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setPrefix("Port ")
        self.port.setToolTip("Trusted OpenAI-compatible server on 127.0.0.1")
        row(dlay, self.vendor, self.model, self.key_btn, self.port)
        self.endpoint = QLineEdit()
        self.endpoint.setPlaceholderText("https://host.example/v1/chat/completions")
        self.endpoint.setAccessibleName("Hosted Chat Completions HTTPS URL")
        dlay.addWidget(self.endpoint)
        self.controls_only = QCheckBox("Controls only · no images, drawing or pointer tools")
        dlay.addWidget(self.controls_only)
        self.provider_hint = QLabel()
        self.provider_hint.setObjectName("muted")
        self.provider_hint.setWordWrap(True)
        dlay.addWidget(self.provider_hint)

        self.listening = QComboBox()
        self.listening.addItems(["Wake", "Push-to-Talk", "Muted"])
        self.listening.activated.connect(lambda i: self.set_mic(("wake", "ptt", "muted")[i]))
        self.speed = QComboBox()
        self.speed.addItems(["Deliberate", "Balanced", "Fast"])
        self.speed.setCurrentIndex(1)
        row(dlay, QLabel("Microphone"), self.listening, QLabel("Action speed"), self.speed)
        self.instructions = QLineEdit()
        self.instructions.setPlaceholderText("Custom instructions for model tasks · this session only")
        self.instructions.setMaxLength(1000)
        dlay.addWidget(self.instructions)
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

        self.voice = Control(self)
        self.profiles = {"Gemini": ("gemini-3.1-flash-lite", None, False)}
        self.active_provider = None
        self.vendor.currentTextChanged.connect(self.configure_provider)
        self.model.textChanged.connect(self.reset_consent)
        self.endpoint.textChanged.connect(self.reset_consent)
        self.port.valueChanged.connect(self.reset_consent)
        self.controls_only.toggled.connect(self.reset_consent)
        self.configure_provider(self.vendor.currentText())

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._track_active)
        self.poll_timer.timeout.connect(self.sync_controls)
        self.poll_timer.start(200)
        self._track_active()

    def settings(self):
        self.expand()
        if self.drawer.isHidden():
            self.toggle_drawer()

    def fit(self):
        area = self.screen().availableGeometry()
        center = self.geometry().center().x()
        self.layout().activate()
        self.adjustSize()
        self.move(max(area.left(), min(center - self.width() // 2, area.right() - self.width() + 1)),
                  max(area.top(), min(self.y(), area.bottom() - self.height() + 1)))

    def collapse(self):
        self.shell.hide()
        self.compact.show()
        self.sync_controls()
        self.fit()

    def expand(self):
        if self.compact.isVisible():
            self.edit_update()
        self.compact.hide()
        self.shell.show()
        self.fit()
        self.activateWindow()
        self.goal.setFocus()

    def busy(self):
        return bool(self.worker and self.worker.is_alive())

    def sync_controls(self):
        mode = getattr(self.voice.speech, "mode", "wake")
        self.listening.setCurrentIndex(("wake", "ptt", "muted").index(mode))
        label = "Continuous" if self.voice.continuous else self.listening.currentText()
        self.mic_btn.setText("Mic: " + label)
        self.talk_btn.setVisible(mode == "ptt")
        active = self.busy()
        self.lock_provider(active)
        if (active and self.task_mode == "run" and self.engine
                and not self.voice.paused and self.engine.paused.is_set()):
            self.voice.paused = True
            self.status.setText("Mouse takeover · Paused · Say Skyfall resume or expand to continue")
        self.resume_btn.setVisible(bool(active and self.task_mode == "run" and self.voice.paused))
        self.run_btn.setText("Update" if active and self.task_mode == "run" else "Run")
        if not self.compact.isHidden():
            self.compact.refresh(active, label)

    def show_progress(self, message):
        if self.busy() and not self.voice.pending and not self.voice.paused:
            self.status.setText(message)

    def showEvent(self, event):
        exclude_from_capture(self)
        super().showEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() <= 46:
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
        vis = not self.drawer.isVisible()
        self.drawer.setVisible(vis)
        self.more_btn.setText("Settings ▴" if vis else "Settings ▾")
        if vis:
            self.refresh()
        self.fit()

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
        manual = [self.items[i.row()] for i in self.targets.selectedIndexes()]
        if manual:
            label = (
                Path(manual[0][1]).stem
                if len(manual) == 1
                else f"{len(manual)} windows selected"
            )
            self.target_badge.setText("Selected · " + label)
            self.goal.setPlaceholderText(f"Ask Skyfall in {label}…")
            return
        if self._auto_target:
            name = Path(self._auto_target[1]).stem
            self.target_badge.setText("Auto · " + name)
            self.goal.setPlaceholderText(f"Ask Skyfall in {name}…")
        elif self.items:
            name = Path(self.items[0][1]).stem
            self.target_badge.setText("Auto · " + name)
            self.goal.setPlaceholderText(f"Ask Skyfall in {name}…")
        else:
            self.target_badge.setText("Auto · None")
            self.goal.setPlaceholderText("Ask Skyfall…")

    def safe(self, fn):
        try:
            if self.busy() and fn != self.stop:
                self.status.setText("Task active · Stop before starting another")
                return
            fn()
        except Exception as exc:  # noqa: BLE001 -- UI boundary hides provider and OS data
            self.status.setText(
                str(exc) if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__
            )

    def refresh(self):
        selected_hwnds = {self.items[i.row()][0]["hwnd"] for i in self.targets.selectedIndexes()} if hasattr(self, "items") else set()
        self.targets.clear()
        self.items = list(windows().values())
        for idx, (b, app) in enumerate(self.items):
            self.targets.addItem(Path(app).stem + "    ·    " + gui.GetWindowText(b["hwnd"])[:95])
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
        entries = sorted(discover())
        labels = [name + "  ·  " + p for name, p in entries]
        item, ok = QInputDialog.getItem(self, "Start an application", "Installed apps", labels, 0, False)
        if ok:
            launch(entries[labels.index(item)])
            QTimer.singleShot(1600, self.refresh)

    def lock_provider(self, locked):
        for field in (self.vendor,self.model,self.endpoint,self.port,self.controls_only,self.key_btn):
            field.setEnabled(not locked)

    def hosted_scope(self):
        return (HostedEndpoint(self.endpoint.text()).url, self.model.text().strip(),
                self.controls_only.isChecked())

    def reset_consent(self):
        self.cloud.setChecked(False)
        self.hosted_grant = None
        name = self.vendor.currentText()
        self.destination.setVisible(name==HOSTED)
        self.cloud.setEnabled(True)
        if name==HOSTED:
            self.cloud.setText("Allow this destination and data for this session")
            try:
                url, model, controls = self.hosted_scope()
            except ValueError:
                self.destination.setText("Enter a valid HTTPS Chat Completions URL in Settings.")
                self.cloud.setEnabled(False)
                return
            self.cloud.setEnabled(bool(model))
            details = "Tasks, preferences, app names, history, control labels and geometry"
            details += " · no images" if controls else " and masked window images"
            self.destination.setText("Send to "+textwrap.fill(url,55)+"\nModel "+textwrap.fill(model,50)+"\n"+details)
            return
        destination = f"{name} (127.0.0.1:{self.port.value()})" if PROVIDERS[name].port else name
        data = "task and labels" if self.controls_only.isChecked() else "task, labels and masked images"
        self.cloud.setText(f"Allow {data} to {destination} this session")

    def configure_provider(self, name):
        if self.active_provider:
            self.profiles[self.active_provider] = (
                self.model.text(), self.port.value(), self.controls_only.isChecked()
            )
        self.active_provider = name
        provider=PROVIDERS[name]
        model, port, controls = self.profiles.get(name, ("", provider.port, False))
        self.port.setVisible(bool(provider.port))
        self.endpoint.setVisible(name==HOSTED)
        self.key_btn.setVisible(bool(provider.credential) or name==HOSTED)
        if name==HOSTED:
            hint="Use a trusted public HTTPS endpoint and a dedicated API key. The service may retain or forward data."
        elif provider.port:
            self.port.setValue(port)
            hint = "Use a trusted local server and a loaded tool-calling model. The server can forward data."
        elif name=="Anthropic":
            hint = "Claude Messages API · Anthropic API key and API billing required."
        elif name=="OpenAI Responses":
            hint = "Use a Responses API model with function calling, including compatible Codex models. API billing applies."
        else:
            hint = "Use an API model with function calling. Enable Controls only if it cannot read images."
        self.provider_hint.setText(hint)
        self.controls_only.setChecked(controls)
        self.model.setText(model)
        self.reset_consent()
        if self.drawer.isVisible():
            self.fit()

    def configured_planner(self):
        if not self.cloud.isChecked() or not self.model.text().strip():
            return None
        name=self.vendor.currentText()
        if name==HOSTED:
            scope=self.hosted_scope()
            if scope!=self.hosted_grant:
                raise ValueError("Authorize this endpoint, model and data first")
            return Planner(name,scope[1],controls_only=scope[2],endpoint=scope[0])
        return Planner(name,self.model.text().strip(),port=self.port.value() if PROVIDERS[name].port else None,
                       controls_only=self.controls_only.isChecked())

    def key(self):
        name = self.vendor.currentText()
        credential = PROVIDERS[name].credential
        if name==HOSTED:
            endpoint=HostedEndpoint(self.endpoint.text())
            target = endpoint.credential_name
            prompt = "Dedicated API key for\n"+textwrap.fill(endpoint.url,55)
        elif credential:
            target="model/"+credential
            prompt=name+" API key"
        else:
            return
        key, ok = QInputDialog.getText(
            self, "Credential Manager", prompt, QLineEdit.Password
        )
        if ok and key:
            vault(target, key)
            self.reset_consent()
            self.status.setText("Saved to Windows Credential Manager")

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
        if not allowed:
            self.hosted_grant=None
        elif self.vendor.currentText()==HOSTED:
            if not self.cloud.isEnabled():
                self.cloud.setChecked(False)
                return
            self.hosted_grant=self.hosted_scope()
        if allowed or not self.busy() or self.task_mode not in ("run", "guide","replay"):
            return
        if self.task_mode == "run" and self.engine and not self.voice.pending:
            self.edit_update()
            self.status.setText("Paused · " + self.consent_message())
        else:
            self.stop()
            self.status.setText("Model access disabled · Stopping task")

    def consent_message(self):
        access = "local server" if PROVIDERS[self.vendor.currentText()].port else "cloud"
        return f"Allow {access} access to continue or select Stop"

    def edit_update(self):
        if self.busy() and self.task_mode == "run" and self.engine and not self.voice.pending:
            self.engine.paused.set()
            self.voice.paused = True
            self.resume_btn.show()
            self.status.setText("Paused · Enter to update, or Stop")

    def submit(self):
        if not self.busy():
            self.safe(lambda: self.start("run"))
            return
        try:
            self.update_goal(self.goal.text().strip())
        except RuntimeError as error:
            prefix = "Paused · " if self.voice.paused else ""
            self.status.setText(prefix + str(error))
            self.goal.setFocus()

    def resume_original(self):
        try:
            self.validate_update()
        except RuntimeError as error:
            self.status.setText(str(error))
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
        if mode in ("run", "guide") and not planner:
            if PROVIDERS[self.vendor.currentText()].port:
                raise ValueError("Set a loaded model ID and allow local server access")
            raise ValueError("Set a model ID and allow cloud access")
        goal = self.goal.text()
        if self.instructions.text().strip():
            goal += "\nPreferences: " + self.instructions.text().strip()
        delay = (0.8, 0.2, 0)[self.speed.currentIndex()]
        self.surface = Surface(watch_mouse=True) if mode == "run" else Surface()
        self.engine = None
        self.voice.paused = False
        self.task_mode = mode
        self.status.setText("Running · Escape stops the helper")

        def work():
            try:
                with self.surface as s:
                    engine = Engine(s, [b for b, _ in scope], self.approve, planner)
                    engine.action_delay = delay
                    engine.progress = self.progress.emit
                    engine.annotate = self.annotate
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
                self.done.emit(msg or "Guide shown")
            except Exception as exc:  # noqa: BLE001 -- UI boundary hides provider and OS data
                self.done.emit(str(exc) if type(exc) == RuntimeError else "Stopped · " + type(exc).__name__)

        self.worker = threading.Thread(target=work, daemon=True)
        self.lock_provider(True)
        self.worker.start()
        if mode == "run":
            self.goal.clear()
            self.collapse()

    def finish(self, text):
        self.status.setText(text)
        if hasattr(self, "voice") and not text.startswith(("Listening", "Push-to-Talk", "Microphone muted")):
            self.voice.speech.say(text[:300])

    def stop(self):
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
        if hasattr(self, "poll_timer"):
            self.poll_timer.stop()
        self.compact.tray.hide()
        self.annotations.clear()
        self.voice.speech.close()
        self.stop()
        QApplication.quit()


def main():
    app = QApplication(sys.argv)
    if sys.argv[1:] == ["--self-test"]:
        from .selftest import check

        return check(app)
    window = Bar()
    app.aboutToQuit.connect(window.voice.speech.close)
    window.adjustSize()
    area = window.screen().availableGeometry()
    window.move(area.center().x() - window.width() // 2, area.top() + 4)
    window.show()
    return app.exec()

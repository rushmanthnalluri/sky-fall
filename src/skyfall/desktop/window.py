import sys
import threading
from pathlib import Path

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
    QVBoxLayout,
    QWidget,
)

from skyfall.runtime.engine import Engine
from skyfall.runtime.planner import ENDPOINTS, Planner
from skyfall.runtime.surface import Surface, gui, identity, windows
from skyfall.workflows.recorder import Recorder
from skyfall.workflows.steps import record

from .catalog import discover, launch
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
    showGuide = Signal(object, object, str)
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
        self.setMinimumWidth(580)
        self.setStyleSheet(_stylesheet())

        self.guide = Guide()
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
        self.mic_btn.setToolTip("Switch between Wake ('Skyfall ...'), Push-to-Talk (Ctrl+Space), or Muted")
        self.mic_btn.clicked.connect(self.cycle_mic)

        self.talk_btn = QPushButton("Hold to Talk")
        self.talk_btn.setObjectName("chip")
        self.talk_btn.setVisible(False)
        self.talk_btn.pressed.connect(lambda: self.voice.speech.set_ptt(True))
        self.talk_btn.released.connect(lambda: self.voice.speech.set_ptt(False))

        self.more_btn = QPushButton("Options ▾")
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
        for w in (self.mic_btn, self.talk_btn, self.more_btn, close_btn):
            header.addWidget(w)
        layout.addLayout(header)

        # Prompt + primary action row
        self.goal = QLineEdit()
        self.goal.setPlaceholderText("Ask Skyfall to act in the active window...")
        self.goal.returnPressed.connect(lambda: self.safe(lambda: self.start("run")))
        guide_btn = button("Guide", lambda: self.start("guide"), "chip")
        run = button("Run", lambda: self.start("run"), "go")
        stop_btn = button("Stop · Esc", self.stop, "stop")
        row(layout, self.goal, guide_btn, run, stop_btn)

        # Consent + live status
        self.cloud = QCheckBox("Allow masked screenshots and labels to provider for cloud tasks (stays enabled this session)")
        layout.addWidget(self.cloud)
        self.status = QLabel("Starting offline speech...")
        self.status.setObjectName("status")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        # Collapsible options & workflows drawer
        self.drawer = QFrame()
        self.drawer.setObjectName("panel")
        self.drawer.setVisible(False)
        dlay = QVBoxLayout(self.drawer)
        dlay.setContentsMargins(12, 10, 12, 10)
        dlay.setSpacing(6)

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
        self.vendor.addItems(list(ENDPOINTS))
        self.model = QLineEdit()
        self.model.setPlaceholderText("Model ID")
        row(dlay, self.vendor, self.model, button("Store key", self.key))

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
        self.vendor.setCurrentText("Gemini")
        self.model.setText("gemini-3.1-flash-lite")

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._track_active)
        self.poll_timer.start(300)
        self._track_active()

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
        self.more_btn.setText("Options ▴" if vis else "Options ▾")
        if vis:
            self.refresh()
        self.adjustSize()

    def cycle_mic(self):
        order = ("wake", "ptt", "muted")
        curr = getattr(self.voice.speech, "mode", "wake")
        nxt = order[(order.index(curr) + 1) % len(order)] if curr in order else "wake"
        self.voice.speech.set_mode(nxt)
        self.voice.continuous = False
        labels = {"wake": "Mic: Wake", "ptt": "Mic: Push-to-Talk", "muted": "Mic: Muted"}
        self.mic_btn.setText(labels[nxt])
        self.talk_btn.setVisible(nxt == "ptt")
        self.adjustSize()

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
        except Exception:
            pass

    def _update_target_badge(self):
        manual = [self.items[i.row()] for i in self.targets.selectedIndexes()]
        if manual:
            label = (
                Path(manual[0][1]).stem
                if len(manual) == 1
                else f"{len(manual)} windows selected"
            )
            self.target_badge.setText("Selected · " + label)
            self.goal.setPlaceholderText(f"Ask Skyfall to act in {label}...")
            return
        if self._auto_target:
            name = Path(self._auto_target[1]).stem
            self.target_badge.setText("Auto · " + name)
            self.goal.setPlaceholderText(f"Ask Skyfall to act in {name}...")
        elif self.items:
            name = Path(self.items[0][1]).stem
            self.target_badge.setText("Auto · " + name)
            self.goal.setPlaceholderText(f"Ask Skyfall to act in {name}...")
        else:
            self.target_badge.setText("Auto · None")

    def safe(self, fn):
        try:
            if self.worker and self.worker.is_alive() and fn != self.stop:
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

    def key(self):
        key, ok = QInputDialog.getText(
            self, "Credential Manager", self.vendor.currentText() + " API key", QLineEdit.Password
        )
        if ok and key:
            vault("model/" + self.vendor.currentText(), key)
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

    def start(self, mode, steps=None, inputs=None):
        if self.recorder:
            self.recorder.stop()
        scope = self.selected()
        if not scope or (mode not in ("run", "replay") and len(scope) != 1):
            raise ValueError("No target window open")
        planner = (
            Planner(self.vendor.currentText(), self.model.text().strip())
            if self.cloud.isChecked() and self.model.text().strip()
            else None
        )
        if mode in ("run", "guide") and not planner:
            raise ValueError("Set a model ID and allow cloud access")
        goal = self.goal.text()
        self.surface = Surface()
        self.status.setText("Running · Escape stops the helper")

        def work():
            try:
                with self.surface as s:
                    engine = Engine(s, [b for b, _ in scope], self.approve, planner)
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
        self.worker.start()

    def finish(self, text):
        self.status.setText(text)
        if hasattr(self, "voice") and not text.startswith(("Listening", "Push-to-Talk", "Microphone muted")):
            self.voice.speech.say(text[:300])

    def stop(self):
        self.voice.answer(False)
        if self.recorder:
            self.recorder.stop()
        if self.surface:
            self.surface.close()

    def closeEvent(self, event):
        if hasattr(self, "poll_timer"):
            self.poll_timer.stop()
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
    window.show()
    return app.exec()

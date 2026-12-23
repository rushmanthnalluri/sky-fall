import ctypes
import math
import re
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from skyfall.desktop import catalog
from skyfall.desktop.catalog import activate, discover, launch
from skyfall.desktop.overlay import exclude_from_capture
from skyfall.desktop.store import directory, load, vault
from skyfall.runtime.engine import APPROVAL_SECONDS, Engine
from skyfall.runtime.surface import Surface, gui, windows

from .commands import SCROLL, command, confirmation, format_dictation, match, open_target, shortcut
from .local import Speech

NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
CLICKS = (
    ("double click ", "left", 2),
    ("right click ", "right", 1),
    ("click ", "left", 1),
)
ACTIONABLE_ROLES = (50000, 50011, 50004, 50005, 50007, 50019)
VOLUME_KEYS = {
    "volume up": (0xAF, "Volume up"),
    "volume down": (0xAE, "Volume down"),
    "mute audio": (0xAD, "Audio mute toggled"),
    "unmute audio": (0xAD, "Audio mute toggled"),
}
SENSITIVE_WORDS = ("password", "passkey", "security code", "credit card", "cvv", "secret", "token")


def _windows(include_minimized=False):
    if include_minimized and windows is not dict:
        try:
            return windows(include_minimized=True)
        except TypeError:
            return windows()
    return windows()


def _media_key(vk):
    user32 = ctypes.windll.user32
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 2, 0)


def _is_sensitive_node(node):
    if node.get("password") or node.get("is_password"):
        return True
    label = (node.get("name", "") + " " + node.get("aid", "")).casefold()
    return any(word in label for word in SENSITIVE_WORDS)


def _collect_readable(nodes, *, actionable_only=False, limit=10):
    seen = set()
    items = []
    for node in nodes:
        if _is_sensitive_node(node):
            continue
        if actionable_only and node.get("role") not in ACTIONABLE_ROLES:
            continue
        name = " ".join(node.get("name", "").split())
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        items.append(node)
        if len(items) >= limit:
            break
    return items


def _rank_controls(nodes, label):
    q_norm = " ".join(label.split()).casefold()
    q_clean = re.sub(r"[^a-z0-9]+", " ", label.casefold()).strip()
    tiers = ([], [], [], [])
    pattern = re.compile(r"\b" + re.escape(q_clean) + r"\b") if q_clean else None
    for node in nodes:
        raw_name = node.get("name", "")
        if not raw_name:
            continue
        n_norm = " ".join(raw_name.split()).casefold()
        n_clean = re.sub(r"[^a-z0-9]+", " ", raw_name.casefold()).strip()
        if n_norm == q_norm:
            tiers[0].append(node)
        elif q_clean and n_clean == q_clean:
            tiers[1].append(node)
        elif pattern and node.get("role") in ACTIONABLE_ROLES:
            if pattern.search(n_clean):
                tiers[2].append(node)
            elif q_clean in n_clean:
                tiers[3].append(node)
    for bucket in tiers:
        if not bucket:
            continue
        if len(bucket) > 1:
            actionable = [n for n in bucket if n.get("role") in ACTIONABLE_ROLES]
            if actionable:
                return actionable
        return bucket
    return []


def _control_key(node):
    # Each command starts a new helper. Tree IDs alone are local to one observation.
    return (
        node.get("id"), node.get("role"), node.get("aid"), node.get("name"),
        node.get("parent"), tuple(node["rect"]),
    )


def _select_windows(bar, targets):
    bar.refresh()
    bar.targets.clearSelection()
    for target in targets:
        if target not in bar.items:
            raise RuntimeError("Target window closed")
        bar.targets.item(bar.items.index(target)).setSelected(True)


def digits(text):
    return re.sub(r"\b(" + "|".join(NUMBERS) + r")\b", lambda m: str(NUMBERS.index(m[0])), text)


class Control(QObject):
    received = Signal(str, float, float)
    held = Signal(str, float, float)

    def __init__(self, bar):
        super().__init__(bar if isinstance(bar, QObject) else None)
        self.bar = bar
        self.received.connect(self.handle)
        self.held.connect(self.handle_held)
        self.continuous = False
        self.pending = None
        self._pending_prompt = ""
        self._pending_callback = None
        self.held_target = None
        self.paused = False
        self.last = []
        self.last_controls = []
        self.flows = []
        self.current = None
        prefs = getattr(bar, "preferences", None)
        initial_mode = prefs.value("micMode", "wake") if prefs is not None else "wake"
        if initial_mode not in ("wake", "ptt", "muted"):
            initial_mode = "wake"
        self.speech = Speech(self.received.emit, bar.done.emit, self.held.emit, initial_mode)

    def ask(self, text, state, expires=None):
        now = time.monotonic()
        if expires is None:
            expires = now + APPROVAL_SECONDS
        if self.pending or now >= expires:
            state[0].set()
            return
        panel = QFrame()
        request = [state, panel, None, expires]
        panel.setObjectName("panel")
        panel.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        )
        panel.setAttribute(Qt.WA_ShowWithoutActivating)
        panel.setAttribute(Qt.WA_TranslucentBackground)
        panel.setFixedWidth(480)
        sheet = self.bar.styleSheet() if hasattr(self.bar, "styleSheet") and self.bar.styleSheet() else ""
        if sheet:
            panel.setStyleSheet(sheet)
        else:
            panel.setStyleSheet(
                "QFrame#panel{background:rgba(20,20,23,246);border:1px solid rgba(255,255,255,0.11);"
                "border-radius:20px;color:#f4f4f7}"
                "QLabel#heading{font-weight:600;font-size:10.5pt;color:#f5f5f8}"
                "QLabel{color:#f4f4f7;background:transparent}"
                "QPushButton#primary{background:#ff7e1f;color:#1a0d00;font-weight:600;"
                "border:1px solid transparent;border-radius:12px;padding:6px 14px}"
                "QPushButton#primary:hover{background:#ff984a}"
                "QPushButton#stop{background:rgba(200,56,28,0.20);border:1px solid rgba(235,88,52,0.42);"
                "color:#ffbaaa;font-weight:600;border-radius:12px;padding:6px 14px}"
                "QPushButton#stop:hover{background:#b8381d;color:white;border-color:#b8381d}"
            )
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        head = QLabel()
        head.setObjectName("heading")
        body = QLabel(text)
        body.setTextFormat(Qt.PlainText)
        body.setWordWrap(True)
        lay.addWidget(head)
        lay.addWidget(body)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("stop")
        cancel_btn.clicked.connect(lambda: self.answer(False, request))
        approve_btn = QPushButton("Approve")
        approve_btn.setObjectName("primary")
        approve_btn.clicked.connect(lambda: self.answer(True, request))
        actions.addWidget(cancel_btn)
        actions.addWidget(approve_btn)
        lay.addLayout(actions)
        self.pending = request
        self._pending_callback = None
        self._update_deadline(request, head)
        if self.pending is not request:
            return
        panel.show()
        exclude_from_capture(panel)
        lines = text.splitlines()
        app_label = Path(lines[0]).stem if lines else "App"
        head_line = lines[2] if len(lines) > 2 else (lines[1] if len(lines) > 1 else "")
        head_line = " ".join(re.sub(r"[{}\[\]'\"]|·", " ", head_line).split())[:50]
        self._pending_prompt = f"Approval needed, {app_label}, {head_line}, say confirm or cancel."
        self.speech.say(
            self._pending_prompt,
            lambda timestamp, r=request: r.__setitem__(2, timestamp),
        )

    def _update_deadline(self, request, head):
        if self.pending is not request:
            return
        remaining = request[3] - time.monotonic()
        if remaining <= 0:
            self.answer(False)
            return
        seconds = math.ceil(remaining)
        head.setText(f"Approval needed · Say confirm / cancel or click ({seconds} s)")
        # Recalculate from the absolute deadline even if Qt delivered a tick late.
        delay = max(1, math.ceil((remaining - (seconds - 1)) * 1000))
        QTimer.singleShot(delay, head, lambda: self._update_deadline(request, head))

    def answer(self, allow, request=None):
        if request is not None and self.pending is not request:
            return
        if self.pending:
            state, panel, _, expires = self.pending
            # The event loop may deliver a button click before an overdue timer.
            allow = allow and time.monotonic() < expires
            on_resolve = self._pending_callback
            self.pending = None
            self._pending_prompt = ""
            self._pending_callback = None
            if hasattr(self.speech, "hush"):
                self.speech.hush()
            panel.hide()
            panel.deleteLater()
            state[1] = allow
            state[0].set()
            if on_resolve:
                on_resolve(allow)

    def handle_held(self, text, confidence, started):
        try:
            if self.speech.mode != "muted":
                self.handle(text, confidence, started, held=True)
        finally:
            ptt_event = getattr(self.speech, "ptt_active", None)
            if not (ptt_event and ptt_event.is_set()):
                self.held_target = None

    def handle(self, text, confidence, started, *, held=False):
        try:
            self.execute(text, confidence, started, held=held)
        except Exception as error:  # noqa: BLE001
            self.bar.finish(
                str(error)
                if type(error) == RuntimeError
                else "Command unavailable. " + type(error).__name__
            )

    def resolve(self, name, include_minimized=False):
        items = _windows(include_minimized=include_minimized)
        name = digits(name)
        if name.startswith("window ") and name[7:].isdigit():
            i = int(name[7:]) - 1
            if not 0 <= i < len(self.last) or self.last[i] not in items.values():
                raise RuntimeError("List windows again")
            return self.last[i]
        choices = []
        for h, (_, app) in items.items():
            choices.extend([(Path(app).stem, h), (gui.GetWindowText(h), h)])
        return items[match(name.removesuffix(" dialog"), choices)]

    def _number_controls(self, binding, nodes, separator):
        title = gui.GetWindowText(binding["hwnd"])
        target = (binding.copy(), title)
        self.last_controls = [(target, _control_key(node)) for node in nodes]
        # All ten entries must fit in the 280-character spoken status.
        return separator.join(
            f"{i} {' '.join(node['name'].split())[:24]}" for i, node in enumerate(nodes, 1)
        )

    def _numbered_control(self, binding, nodes, number):
        if not 1 <= number <= len(self.last_controls):
            raise RuntimeError("Say list controls first")
        target, key = self.last_controls[number - 1]
        if target == (binding, gui.GetWindowText(binding["hwnd"])):
            matches = [n for n in nodes if not _is_sensitive_node(n) and _control_key(n) == key]
            if len(matches) == 1:
                return matches[0]
        self.last_controls = []
        raise RuntimeError("Window or control changed. Say list controls again.")

    def execute(self, text, confidence, started, *, typed=False, held=False):
        bar = self.bar
        ptt = getattr(self.speech, "mode", "wake") == "ptt"
        cmd = command(text, typed or self.continuous or ptt or held)
        if typed and (not cmd or cmd.startswith(("cloud ", "model task ", "guide "))):
            raise RuntimeError("Enter a local command, or select Run or Guide for cloud tasks")
        if typed and self.pending:
            raise RuntimeError("Use the approval card")
        # A resume request is not an answer to an outstanding approval.
        if cmd == "resume" and getattr(bar, "task_mode", None) == "run" and bar.busy():
            if bar.resume_original():
                self.speech.say("Resumed")
            return
        if self.pending:
            pending_cmd = cmd or " ".join(text.lower().split())
            if time.monotonic() >= self.pending[3] and pending_cmd not in ("stop", "cancel"):
                self.answer(False)
                return
            if confirmation(pending_cmd, confidence, started, *self.pending[2:]):
                self.answer(True)
                return
            if pending_cmd in ("cancel", "stop", "no", "reject"):
                self.answer(False)
                if pending_cmd in ("stop", "cancel"):
                    bar.stop()
                    self.continuous = False
                    self.paused = False
                    bar.finish("Stopped")
                else:
                    bar.finish("Cancelled")
                return
            if pending_cmd in ("pause", "wait"):
                bar.status.setText("Approval still waiting. Say confirm or cancel.")
                return
            if pending_cmd in ("quiet", "stop talking"):
                if hasattr(self.speech, "hush"):
                    self.speech.hush()
                bar.status.setText("Approval still waiting. Say confirm or cancel.")
                return
            if pending_cmd in ("repeat", "read details"):
                request = self.pending
                if self._pending_prompt:
                    cb = (
                        (lambda timestamp, r=request: r.__setitem__(2, timestamp))
                        if request[2] is None
                        else None
                    )
                    self.speech.say(self._pending_prompt, cb)
                bar.status.setText("Approval still waiting. Say confirm or cancel.")
                return
            if text.strip() or held:
                bar.status.setText("Didn't catch confirm. Say confirm or cancel.")
                self.speech.say("Didn't catch confirm. Say confirm or cancel.")
            return
        if cmd in ("stop", "cancel"):
            if hasattr(self.speech, "hush"):
                self.speech.hush()
            bar.stop()
            self.continuous = False
            self.paused = False
            bar.finish("Stopped")
            return
        if cmd in ("quiet", "stop talking"):
            if hasattr(self.speech, "hush"):
                self.speech.hush()
            bar.status.setText("Quiet")
            return
        if cmd in ("pause", "wait", "resume"):
            self.paused = cmd != "resume"
            if bar.engine:
                if self.paused:
                    bar.engine.paused.set()
                else:
                    bar.engine.paused.clear()
            bar.finish("Paused" if self.paused else "Resumed")
            return
        if not cmd or confidence < 0.65:
            if (held or cmd) and not bar.busy():
                bar.status.setText("Didn't catch that. Hold to talk, say “help”, then release.")
            return
        if cmd == "repeat":
            if not (hasattr(self.speech, "repeat") and self.speech.repeat()):
                bar.status.setText("Nothing to repeat")
            return
        if cmd == "read status":
            status_text = bar.status.text() if hasattr(bar.status, "text") else ""
            self.speech.say(status_text or "No status")
            return
        if cmd == "read reply":
            if hasattr(bar, "read_last_reply"):
                reply = bar.read_last_reply()
                if isinstance(reply, str) and reply.strip():
                    self.speech.say(reply[:400])
            else:
                self.speech.say("No reply available")
            return
        if cmd in ("speak faster", "speak slower"):
            delta = 1 if cmd == "speak faster" else -1
            if hasattr(self.speech, "set_rate"):
                rate = self.speech.set_rate(delta)
                bar.finish(f"Speech speed {rate}")
            else:
                bar.status.setText("Speech speed control unavailable")
            return
        if cmd in VOLUME_KEYS:
            vk, label = VOLUME_KEYS[cmd]
            _media_key(vk)
            bar.finish(label)
            return
        if cmd in ("go home", "close panel", "close menu"):
            if hasattr(bar, "home"):
                bar.home()
            bar.finish("Home")
            return
        if cmd in ("show conversation", "hide conversation"):
            if cmd == "show conversation":
                bar.sidebar.open()
            else:
                bar.sidebar.hide()
            return
        if cmd.startswith("update ") and bar.worker and bar.worker.is_alive():
            bar.update_goal(cmd[7:].strip())
            return
        if cmd in ("clear annotation", "clear annotations", "clear guide", "clear screen",
                   "clear all annotations", "clear assistant marks"):
            if cmd == "clear guide":
                bar.guide.hide()
            else:
                bar.annotations.clear_screen(bar.screen(), assistant_only=cmd == "clear assistant marks")
            bar.finish("Annotation cleared")
            return
        if self.paused:
            return
        if cmd == "draw" or cmd.startswith("pin note "):
            bar.place_annotation(cmd.removeprefix("pin note ") if cmd != "draw" else "")
            return
        if hasattr(bar, "annotations") and bar.annotations.placement.isVisible():
            bar.finish("Finish placing the annotation or say stop")
            return
        if bar.worker and bar.worker.is_alive():
            if cmd == "undo":
                bar.stop()
                bar.finish("Stopped. Say undo again after checking the target.")
            return
        if cmd == "clear draft":
            if hasattr(bar, "goal"):
                if hasattr(bar.goal, "clear"):
                    bar.goal.clear()
                else:
                    bar.goal.setText("")
            bar.finish("Draft cleared")
            return
        if cmd in ("send draft", "run draft"):
            if hasattr(bar, "send_draft"):
                bar.send_draft()
            else:
                raise RuntimeError("Send draft is unavailable")
            return
        if cmd in ("use run mode", "use guide mode", "use local mode"):
            target_mode = {
                "use run mode": "run",
                "use guide mode": "guide",
                "use local mode": "local",
            }[cmd]
            if hasattr(bar, "set_prompt_mode"):
                bar.set_prompt_mode(target_mode)
            elif hasattr(bar, "use_prompt"):
                bar.use_prompt(target_mode)
            bar.finish(f"Switched to {target_mode} mode")
            return
        if cmd.startswith(("ask ", "draft ")):
            draft_text = cmd.split(" ", 1)[1].strip()
            if not draft_text:
                raise RuntimeError("Say what to ask or draft")
            if hasattr(bar, "voice_draft"):
                bar.voice_draft(draft_text)
            else:
                raise RuntimeError("Draft box unavailable")
            return
        if cmd in ("practice", "open practice"):
            bar.open_practice()
            return
        if cmd == "help":
            if hasattr(bar, "show_help"):
                bar.show_help()
            bar.finish(
                "Try Skyfall list windows, Skyfall scroll down, or Skyfall switch to Chrome. Say stop to cancel."
            )
            return
        if cmd in ("continuous mode", "wake mode", "push to talk", "mute microphone"):
            if cmd == "push to talk":
                self.continuous = False
                if hasattr(self.speech, "set_mode"):
                    self.speech.set_mode("ptt")
            elif cmd == "mute microphone":
                self.continuous = False
                if hasattr(self.speech, "set_mode"):
                    self.speech.set_mode("muted")
            else:
                self.continuous = cmd == "continuous mode"
                if hasattr(self.speech, "set_mode"):
                    self.speech.set_mode("wake")
            bar.finish(cmd)
            return
        if cmd == "list windows":
            self.last = list(_windows(include_minimized=True).values())
            labels = []
            for i, (b, a) in enumerate(self.last[:10]):
                stem = Path(a).stem
                title = " ".join(gui.GetWindowText(b["hwnd"]).split())
                if title and title.casefold() != stem.casefold():
                    short = title if len(title) <= 28 else title[:25].rstrip() + "..."
                    entry = f"{i + 1} {stem} - {short}"
                else:
                    entry = f"{i + 1} {stem}"
                if hasattr(gui, "IsIconic") and gui.IsIconic(b["hwnd"]):
                    entry += " [minimized]"
                labels.append(entry)
            bar.finish(". ".join(labels) or "No windows")
            return
        if cmd == "list workflows":
            root = directory()
            self.flows = sorted(root.glob("*.flow")) if root.exists() else []
            bar.finish(
                ". ".join(f"{i + 1} {p.stem}" for i, p in enumerate(self.flows[:10])) or "No workflows"
            )
            return
        if cmd.startswith("replay "):
            head, _, value = cmd[7:].partition(" with ")
            head = digits(head.strip())
            root = directory()
            flows = sorted(root.glob("*.flow")) if root.exists() else []
            if head.startswith("workflow ") and head[9:].isdigit():
                i = int(head[9:]) - 1
                if not 0 <= i < len(self.flows) or not self.flows[i].exists():
                    raise RuntimeError("List workflows again")
                path = self.flows[i]
            else:
                path = match(head, [(p.stem, p) for p in flows])
            steps = load(path)
            params = list(
                dict.fromkeys(st["parameter"] for st in steps if st["parameter"] and not st["secret"])
            )
            if len(params) > 1 or (params and not value):
                raise RuntimeError("Workflow needs input: " + ", ".join(params))
            inputs = {params[0]: value} if params else {}
            open_windows = windows()
            by_exe = {}
            for b, exe_path in open_windows.values():
                by_exe.setdefault(Path(exe_path).name.casefold(), []).append((b, exe_path))
            fg = open_windows.get(gui.GetForegroundWindow())
            scope = []
            for st in steps:
                exe = Path(st["app"]).name.casefold()
                matches = by_exe.get(exe, [])
                if not matches:
                    raise RuntimeError("Open target app first: " + Path(st["app"]).stem)
                if len(matches) == 1:
                    chosen = matches[0]
                elif fg in matches:
                    chosen = fg
                elif self.current and any(b == self.current for b, _ in matches):
                    chosen = next(item for item in matches if item[0] == self.current)
                else:
                    raise RuntimeError("Focus one " + Path(st["app"]).stem + " window first")
                if chosen not in scope:
                    scope.append(chosen)
            _select_windows(bar, scope)
            self.speech.say("Heard replay " + path.stem)
            if typed:
                bar.start("replay", steps, inputs, offline=True)
            else:
                bar.start("replay", steps, inputs)
            return
        if cmd.startswith("open "):
            target_name = open_target(cmd[5:])
            if not target_name.strip():
                raise RuntimeError("Name an app to open")
            hint = "Try saying the full app name."

            def _try_open(refresh=False):
                entries = discover(refresh=True) if refresh else discover()
                ranked = sorted(entries, key=lambda k: {"link": 0, "packaged": 1, "exe": 2}[entries[k]])
                unique = {}
                for k in ranked:
                    unique.setdefault(k[0].casefold(), k)
                key = match(target_name, list(unique.items()), hint=hint)
                launch(key, entries[key])
                return key

            try:
                key = _try_open(refresh=False)
            except (RuntimeError, FileNotFoundError):
                key = _try_open(refresh=True)
            bar.finish("Opening " + key[0])
            QTimer.singleShot(2400, bar.refresh)
            return
        if cmd.startswith("switch to "):
            b, app = self.resolve(cmd.removeprefix("switch to "), include_minimized=True)
            state_fn = getattr(catalog, "window_state", None)
            if state_fn and hasattr(gui, "IsIconic") and gui.IsIconic(b["hwnd"]):
                state_fn(b, "restore")
            activate(b)
            self.current = b
            bar.finish("Focused " + Path(app).stem)
            return
        if cmd.startswith("focus "):
            target_label = cmd.removeprefix("focus ").strip()
            try:
                b, app = self.resolve(target_label, include_minimized=True)
                state_fn = getattr(catalog, "window_state", None)
                if state_fn and hasattr(gui, "IsIconic") and gui.IsIconic(b["hwnd"]):
                    state_fn(b, "restore")
                activate(b)
                self.current = b
                bar.finish("Focused " + Path(app).stem)
                return
            except RuntimeError:
                if target_label.startswith("window "):
                    raise
        for win_action, past in (("minimize", "Minimized"), ("maximize", "Maximized"), ("restore", "Restored")):
            if cmd == win_action or cmd.startswith(win_action + " "):
                target_name = cmd[len(win_action) :].strip()
                if target_name:
                    b, app = self.resolve(target_name, include_minimized=(win_action == "restore"))
                elif win_action == "restore" and isinstance(self.current, dict):
                    all_wins = _windows(include_minimized=True)
                    matched = all_wins.get(self.current["hwnd"])
                    if not matched or matched[0] != self.current:
                        raise RuntimeError("No target window to restore")
                    b, app = matched
                else:
                    fg = gui.GetForegroundWindow()
                    matched = _windows(include_minimized=(win_action == "restore")).get(fg)
                    if not matched:
                        raise RuntimeError("Name a window or switch to it first")
                    b, app = matched
                state_fn = getattr(catalog, "window_state", None)
                if not state_fn:
                    raise RuntimeError("Window state control unavailable")
                state_fn(b, win_action)
                self.current = b
                bar.finish(f"{past} {Path(app).stem}")
                return
        if cmd == "close window" or cmd.startswith("close window "):
            target_name = cmd.removeprefix("close window").strip()
            if target_name:
                b, app = self.resolve(target_name, include_minimized=True)
            else:
                fg = gui.GetForegroundWindow()
                matched = _windows().get(fg)
                if not matched:
                    raise RuntimeError("Name a window or switch to it first")
                b, app = matched
            state_fn = getattr(catalog, "window_state", None)
            if not state_fn:
                raise RuntimeError("Window state control unavailable")
            title = gui.GetWindowText(b["hwnd"])[:60]
            state = [threading.Event(), False]
            self.ask(f"{app}\n{title}\nClose window · close\n{{}}", state)
            if self.pending and self.pending[0] is state:
                def _on_close(allow, binding=b, exe=app, fn=state_fn):
                    if not allow:
                        bar.finish("Cancelled")
                        return
                    try:
                        fn(binding, "close")
                        bar.finish("Closed " + Path(exe).stem)
                    except Exception as err:  # noqa: BLE001
                        bar.finish(str(err) if type(err) == RuntimeError else "Could not close window")

                self._pending_callback = _on_close
            return
        if cmd == "quit skyfall":
            if typed:
                bar.close()
                return
            state = [threading.Event(), False]
            self.ask("Skyfall\nExit\nQuit Skyfall · close\n{}", state)
            if self.pending and self.pending[0] is state:
                self._pending_callback = lambda allow: bar.close() if allow else bar.finish("Cancelled")
            return
        jobs = []
        if cmd.startswith("tile "):
            for part in cmd[5:].split(" and "):
                part = part.strip()
                if " " not in part:
                    raise RuntimeError("Say tile <window> left or right")
                name, side = part.rsplit(" ", 1)
                if side not in ("left", "right"):
                    raise RuntimeError("Say tile <window> left or right")
                b, app = self.resolve(name)
                jobs.append((b, "tile", {"side": side}))
        else:
            explicit = held or ptt or bool(command(text))
            if typed:
                scope = bar.selected()
                if len(scope) != 1:
                    raise RuntimeError("Select one target window")
                target = scope[0]
            else:
                foreground = gui.GetForegroundWindow()
                live = windows()
                target = live.get(foreground)
                if held and self.held_target:
                    expected = self.held_target
                    ptt_event = getattr(self.speech, "ptt_active", None)
                    if not (ptt_event and ptt_event.is_set()):
                        self.held_target = None
                    if (foreground not in (int(bar.winId()), expected[0]["hwnd"])
                            or live.get(expected[0]["hwnd"]) != expected):
                        raise RuntimeError("Target changed. Choose the app and try again.")
                    target = expected
                try:
                    is_shortcut = bool(shortcut(target[1] if target else "", cmd))
                except RuntimeError:
                    is_shortcut = False
                if (explicit and not cmd.startswith(("model task ", "cloud task ", "cloud guide ", "guide ",
                                                     "type ", "dictate ", "use secret ", "press ",
                                                     "focus ", "select ", "read screen", "read focused",
                                                     "list controls", *(c[0] for c in CLICKS)))
                        and " then " not in cmd and cmd not in SCROLL
                        and not is_shortcut):
                    bar.voice_draft(cmd)
                    return
                if not target:
                    if self.continuous and not explicit:
                        return
                    if held and foreground == int(bar.winId()):
                        raise RuntimeError("Select one app before using Hold to talk.")
                    raise RuntimeError("Switch to the target application first")
            if not target:
                raise RuntimeError("Switch to the target application first")
            b, app = target
            if cmd in ("read screen", "read focused", "list controls"):
                if cmd == "list controls":
                    self.last_controls = []
                bar.status.setText("Reading screen…")
                bar.surface = Surface()
                bar.engine = None
                bar.task_mode = "local"

                def read_work():
                    try:
                        with bar.surface as surface:
                            engine = Engine(surface, [b], bar.approve)
                            engine.origin = "user"
                            bar.engine = engine
                            obs = engine.observe(b)
                        nodes = obs.get("nodes", [])
                        if cmd == "read focused":
                            focused = [n for n in nodes if n.get("focus")]
                            if not focused:
                                msg = "No focused control"
                            elif any(_is_sensitive_node(n) for n in focused):
                                msg = "Password field hidden"
                            else:
                                names = [n["name"].strip()[:120] for n in focused if n.get("name", "").strip()]
                                msg = "Focused: " + (", ".join(names) if names else "unlabeled control")
                        elif cmd == "list controls":
                            listed = _collect_readable(nodes, actionable_only=True, limit=10)
                            if not listed:
                                listed = _collect_readable(nodes, actionable_only=False, limit=10)
                            msg = self._number_controls(b, listed, ". ") or "No controls found"
                        else:
                            visible = _collect_readable(nodes, actionable_only=False, limit=12)
                            msg = (
                                f"{Path(app).stem}: " + ", ".join(n["name"].strip()[:40] for n in visible)
                                if visible
                                else f"{Path(app).stem}: no readable text"
                            )
                        bar.done.emit(msg[:280])
                    except Exception as error:  # noqa: BLE001
                        bar.done.emit(
                            str(error) if type(error) == RuntimeError else "Stopped. " + type(error).__name__
                        )

                bar.worker = threading.Thread(target=read_work, daemon=True)
                bar.worker.start()
                return
            if cmd.startswith(("model task ", "cloud task ", "cloud guide ", "guide ")):
                mode = "run" if cmd.startswith(("cloud task ","model task ")) else "guide"
                goal = (
                    cmd.removeprefix("cloud task ")
                    .removeprefix("model task ")
                    .removeprefix("cloud guide ")
                    .removeprefix("guide ")
                    .strip()
                )
                if not goal:
                    raise RuntimeError("Describe the goal")
                if not bar.model.text().strip():
                    raise RuntimeError("Set a model ID first")
                if not bar.cloud.isChecked():
                    raise RuntimeError("Allow the selected model to receive task data in Skyfall first")
                _select_windows(bar, [(b, app)])
                bar.goal.setText(goal)
                self.speech.say("Heard " + mode + " " + goal)
                bar.start(mode)
                return
            if cmd.startswith("type "):
                value = re.split(r"\btype\s+", text.strip(), maxsplit=1, flags=re.IGNORECASE)[-1] if typed else cmd[5:]
                jobs.append((b, "set_text", {"text": value}))
            elif cmd.startswith("dictate "):
                raw = (
                    re.split(r"\bdictate\s+", text.strip(), maxsplit=1, flags=re.IGNORECASE)[-1]
                    if typed
                    else cmd[8:]
                )
                value = format_dictation(raw)
                if not value:
                    raise RuntimeError("Say text to dictate")
                jobs.append((b, "set_text", {"text": value}))
            elif cmd.startswith("use secret "):
                jobs.append((b, "secret", {"ref": cmd[11:]}))
            elif cmd.startswith("focus "):
                label = cmd[6:].strip()
                if not label:
                    raise RuntimeError("Name a control to focus")
                jobs.append((b, "focus_label", {"label": label}))
            elif cmd.startswith("select "):
                label = cmd[7:].strip()
                if not label:
                    raise RuntimeError("Name a control to select")
                jobs.append((b, "select_label", {"label": label}))
            else:
                for prefix, button, count in CLICKS:
                    if cmd.startswith(prefix):
                        label = cmd[len(prefix) :].strip()
                        if not label:
                            raise RuntimeError("Name a control to click")
                        jobs.append(
                            (b, "label", {"label": label, "button": button, "count": count})
                        )
                        break
                else:
                    for phrase in cmd.split(" then "):
                        if phrase in SCROLL:
                            dx, dy = SCROLL[phrase]
                            jobs.append((b, "scroll", {"dx": dx, "dy": dy}))
                            continue
                        try:
                            chord = shortcut(app, phrase)
                        except RuntimeError:
                            if self.continuous and not explicit and not typed:
                                return
                            raise
                        if not chord:
                            if self.continuous and not explicit and not typed:
                                return
                            raise RuntimeError("No matching offline command. Say Skyfall help or choose Run for an AI task.")
                        jobs.append((b, "shortcut", {"chord": chord}))
        if not 1 <= len(jobs) <= 16:
            raise RuntimeError("Too many steps")
        private_cmd = cmd.startswith(("type ", "dictate ", "use secret "))
        bar.status.setText("Heard · " + ("private input" if private_cmd else cmd))
        if not private_cmd:
            self.speech.say("Heard " + cmd)
        bar.surface = Surface()
        bar.engine = None
        bar.task_mode = "local"

        def run():
            try:
                with bar.surface as surface:
                    engine = Engine(surface, [b for b, _, _ in jobs], bar.approve)
                    engine.origin = "user"
                    if hasattr(bar, "indicated"):
                        engine.indicate = bar.indicated.emit
                    bar.engine = engine
                    for b, op, args in jobs:
                        if engine.paused.is_set():
                            raise RuntimeError("Paused. Repeat after resume.")
                        obs = engine.observe(b)
                        secret = op == "secret"
                        if op in ("label", "focus_label", "select_label"):
                            nodes = obs["nodes"]
                            label = args["label"]
                            num_str = digits(label)
                            if op == "label" and num_str.isdigit():
                                n = self._numbered_control(b, nodes, int(num_str))
                            else:
                                candidates = nodes if op == "label" else [n for n in nodes if n.get("id")]
                                hits = _rank_controls(candidates, label)
                                if not hits:
                                    raise RuntimeError("No matching control")
                                if len(hits) != 1:
                                    readable = [h for h in hits if not _is_sensitive_node(h)]
                                    choices = self._number_controls(b, readable[:5], ", ")
                                    if not choices:
                                        raise RuntimeError("No readable control. Say list controls again.")
                                    raise RuntimeError(f"Multiple matches: {choices}. Say click <number>.")
                                n = hits[0]
                            if op == "focus_label":
                                op, args = "focus", {"id": n["id"]}
                            elif op == "select_label":
                                op, args = "select", {"id": n["id"]}
                            elif n["role"] in (50000, 50011) and args["button"] == "left" and args["count"] == 1:
                                op, args = "invoke", {"id": n["id"]}
                            else:
                                x, y, w, h = n["rect"]
                                op, args = (
                                    "click",
                                    {
                                        "x": x + w // 2,
                                        "y": y + h // 2,
                                        "count": args["count"],
                                        "button": args["button"],
                                    },
                                )
                        elif op == "scroll":
                            w, h = obs["region"][2:]
                            args = {"x": w // 2, "y": h // 2, "dx": args["dx"], "dy": args["dy"]}
                        elif op != "tile":
                            hits = [n for n in obs["nodes"] if n["focus"] and n["id"]]
                            if len(hits) != 1:
                                raise RuntimeError("Focus an accessible field first")
                            if secret:
                                op, args = "set_text", {"text": vault("workflow/" + args["ref"])}
                            args["id"] = hits[0]["id"]
                        engine.perform(b, obs, op, args, secret)
                bar.done.emit("Action verified")
            except Exception as error:  # noqa: BLE001
                bar.done.emit(
                    str(error) if type(error) == RuntimeError else "Stopped. " + type(error).__name__
                )

        bar.worker = threading.Thread(target=run, daemon=True)
        bar.worker.start()

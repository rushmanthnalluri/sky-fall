import re
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from skyfall.desktop.catalog import activate, discover, launch
from skyfall.desktop.overlay import exclude_from_capture
from skyfall.desktop.store import directory, load, vault
from skyfall.runtime.engine import Engine
from skyfall.runtime.surface import Surface, gui, windows

from .commands import SCROLL, command, confirmation, match, shortcut
from .local import Speech

NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
CLICKS = (
    ("double click ", "left", 2),
    ("right click ", "right", 1),
    ("click ", "left", 1),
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

    def __init__(self, bar):
        super().__init__(bar if isinstance(bar, QObject) else None)
        self.bar = bar
        self.received.connect(self.handle)
        self.continuous = False
        self.pending = None
        self.paused = False
        self.last = []
        self.flows = []
        self.current = None
        self.speech = Speech(self.received.emit, bar.done.emit)

    def ask(self, text, state):
        if self.pending:
            state[0].set()
            return
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        )
        panel.setAttribute(Qt.WA_ShowWithoutActivating)
        panel.setFixedWidth(480)
        sheet = self.bar.styleSheet() if hasattr(self.bar, "styleSheet") and self.bar.styleSheet() else ""
        if sheet:
            panel.setStyleSheet(sheet)
        else:
            panel.setStyleSheet(
                "QFrame#panel{background:#fafbfd;border:1px solid #cdd7e8;border-radius:18px;color:#1b1c20}"
                "QLabel#heading{font-weight:600;font-size:14px}QPushButton#primary{background:#1858bc;color:white;border-radius:12px;padding:6px 14px}"
                "QPushButton#stop{background:#b33536;color:white;border-radius:12px;padding:6px 14px}"
            )
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        head = QLabel("Approval needed · Say confirm / cancel or click (30 s)")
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
        cancel_btn.clicked.connect(lambda: self.answer(False))
        approve_btn = QPushButton("Approve")
        approve_btn.setObjectName("primary")
        approve_btn.clicked.connect(lambda: self.answer(True))
        actions.addWidget(cancel_btn)
        actions.addWidget(approve_btn)
        lay.addLayout(actions)
        panel.show()
        exclude_from_capture(panel)
        request = [state, panel, None, time.monotonic() + 30]
        self.pending = request
        QTimer.singleShot(30000, lambda: self.answer(False) if self.pending is request else None)
        lines = text.splitlines()
        app_label = Path(lines[0]).stem if lines else "App"
        head_line = lines[2] if len(lines) > 2 else (lines[1] if len(lines) > 1 else "")
        head_line = " ".join(re.sub(r"[{}\[\]'\"]|·", " ", head_line).split())[:50]
        self.speech.say(
            f"Approval needed, {app_label}, {head_line}, say confirm or cancel.",
            lambda timestamp: request.__setitem__(2, timestamp),
        )

    def answer(self, allow):
        if self.pending:
            state, panel, _, _ = self.pending
            self.pending = None
            panel.hide()
            panel.deleteLater()
            state[1] = allow
            state[0].set()

    def handle(self, text, confidence, started):
        try:
            self.execute(text, confidence, started)
        except Exception as error:  # noqa: BLE001
            self.bar.finish(
                str(error)
                if type(error) == RuntimeError
                else "Command unavailable. " + type(error).__name__
            )

    def resolve(self, name):
        items = windows()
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

    def execute(self, text, confidence, started, *, typed=False):
        bar = self.bar
        ptt = getattr(self.speech, "mode", "wake") == "ptt"
        cmd = command(text, typed or self.continuous or ptt)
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
            self.answer(confirmation(text, confidence, started, *self.pending[2:]))
            if cmd not in ("stop", "cancel", "pause", "wait"):
                return
        if cmd in ("stop", "cancel"):
            bar.stop()
            self.continuous = False
            self.paused = False
            bar.finish("Stopped")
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
        if cmd == "help":
            bar.finish(
                "Say Skyfall, then list windows, switch to Chrome, open Excel, list workflows, replay name, scroll down, click, right click, double click, guide task, press control S, type a draft, or continuous mode. Say stop at any time."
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
            self.last = list(windows().values())
            bar.finish(
                ". ".join(f"{i + 1} {Path(a).stem}" for i, (_, a) in enumerate(self.last[:10]))
                or "No windows"
            )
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
            entries = discover()
            ranked = sorted(entries, key=lambda k: {"link": 0, "packaged": 1, "exe": 2}[entries[k]])
            unique = {}
            for k in ranked:
                unique.setdefault(k[0].casefold(), k)
            key = match(cmd[5:], list(unique.items()))
            launch(key)
            bar.finish("Opening " + key[0])
            QTimer.singleShot(2400, bar.refresh)
            return
        if cmd.startswith(("switch to ", "focus ")):
            b, app = self.resolve(cmd.removeprefix("switch to ").removeprefix("focus "))
            activate(b)
            self.current = b
            bar.finish("Focused " + Path(app).stem)
            return
        if cmd == "quit skyfall":
            QApplication.quit()
            return
        jobs = []
        if cmd.startswith("tile "):
            for part in cmd[5:].split(" and "):
                name, side = part.rsplit(" ", 1)
                b, app = self.resolve(name)
                jobs.append((b, "tile", {"side": side}))
        else:
            if typed:
                scope = bar.selected()
                if len(scope) != 1:
                    raise RuntimeError("Select one target window")
                target = scope[0]
            else:
                target = windows().get(gui.GetForegroundWindow())
            if not target:
                raise RuntimeError("Switch to the target application first")
            b, app = target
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
            elif cmd.startswith("use secret "):
                jobs.append((b, "secret", {"ref": cmd[11:]}))
            else:
                for prefix, button, count in CLICKS:
                    if cmd.startswith(prefix):
                        jobs.append(
                            (b, "label", {"label": cmd[len(prefix) :].strip(), "button": button, "count": count})
                        )
                        break
                else:
                    for phrase in cmd.split(" then "):
                        if phrase in SCROLL:
                            dx, dy = SCROLL[phrase]
                            jobs.append((b, "scroll", {"dx": dx, "dy": dy}))
                            continue
                        chord = shortcut(app, phrase)
                        if not chord:
                            raise RuntimeError("Unknown command. Say Skyfall help.")
                        jobs.append((b, "shortcut", {"chord": chord}))
        if not 1 <= len(jobs) <= 16:
            raise RuntimeError("Too many steps")
        bar.status.setText(
            "Heard · " + ("private input" if cmd.startswith(("type ", "use secret ")) else cmd)
        )
        if not cmd.startswith(("type ", "use secret ")):
            self.speech.say("Heard " + cmd)
        bar.surface = Surface()
        bar.engine = None
        bar.task_mode = "local"

        def run():
            try:
                with bar.surface as surface:
                    engine = Engine(surface, [b for b, _, _ in jobs], bar.approve)
                    bar.engine = engine
                    for b, op, args in jobs:
                        if engine.paused.is_set():
                            raise RuntimeError("Paused. Repeat after resume.")
                        obs = engine.observe(b)
                        secret = op == "secret"
                        if op == "label":
                            hits = [
                                n
                                for n in obs["nodes"]
                                if " ".join(n["name"].split()).casefold() == args["label"]
                            ]
                            if len(hits) != 1:
                                raise RuntimeError("No unique label")
                            n = hits[0]
                            if n["role"] == 50000 and args["button"] == "left" and args["count"] == 1:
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

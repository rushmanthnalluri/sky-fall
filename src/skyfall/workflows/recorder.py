"""Opt-in recording of scoped semantic events. No raw keyboard or mouse stream is stored."""

import ctypes
import threading
from pathlib import Path

from skyfall.runtime.surface import Surface, gui, identity

from .steps import record


class Recorder:
    def __init__(self, scope, notify):
        self.scope = {b["hwnd"]: (b, app) for b, app in scope}
        self.notify = notify
        self.steps = []
        self.stopped = threading.Event()
        self.worker = threading.Thread(target=self.listen, daemon=True)
        self.worker.start()

    def stop(self):
        self.stopped.set()
        return self.steps.copy()

    def listen(self):
        key = ctypes.windll.user32.GetAsyncKeyState
        previous = set()
        with Surface() as surface:
            while not self.stopped.wait(0.035) and not surface.cancelled.is_set():
                if key(27) < 0:
                    break
                hwnd = gui.GetForegroundWindow()
                down = {k for k in (1, 13, 70, 72) if key(k) < 0}
                pressed = down - previous
                previous = down
                if hwnd not in self.scope or not pressed:
                    continue
                b, app = self.scope[hwnd]
                if key(16) < 0 or key(18) < 0 or key(91) < 0 or key(92) < 0:
                    continue
                ctrl = key(17) < 0
                op = None
                args = {}
                if 1 in pressed and not ctrl:
                    op = "click"
                    point = gui.GetCursorPos()
                elif ctrl and pressed.intersection({70, 72}):
                    op = "shortcut"
                    args["chord"] = "Ctrl+F" if 70 in pressed else "Ctrl+H"
                elif 13 in pressed and not ctrl:
                    op = "shortcut"
                    args["chord"] = "Enter"
                if not op:
                    continue
                try:
                    if identity(hwnd) != (b, app):
                        break
                    obs = surface.ask(b)
                    if gui.GetForegroundWindow() != hwnd or self.stopped.is_set():
                        continue
                    nodes = [n for n in obs["nodes"] if n["id"]]
                    if op == "click":
                        x = point[0] - obs["region"][0]
                        y = point[1] - obs["region"][1]
                        matches = []
                        for n in nodes:
                            l, t, w, h = n["rect"]
                            if (
                                l <= x < l + w
                                and t <= y < t + h
                                and n["role"] in (50000, 50004, 50007, 50011, 50019, 50024, 50029)
                            ):
                                matches.append(n)
                        if not matches:
                            continue
                        target = min(matches, key=lambda n: n["rect"][2] * n["rect"][3])
                        if target["role"] == 50004:
                            self.notify("Edit field detected. Add a named input with Add control.")
                            continue
                        op = "invoke" if target["role"] in (50000, 50011) else "select"
                    else:
                        targets = [n for n in nodes if n["focus"]]
                        if len(targets) != 1:
                            continue
                        target = targets[0]
                    if self.stopped.is_set():
                        return
                    step = record(app, op, args, target, nodes)
                    step["class"] = gui.GetClassName(hwnd)
                    self.steps.append(step)
                    self.notify(f"Recording · {len(self.steps)} steps · {Path(app).stem} · {op}")
                    if len(self.steps) >= 256:
                        break
                except (OSError, RuntimeError):
                    break
        if not self.stopped.is_set():
            self.notify("Recording paused. Review and save captured steps.")

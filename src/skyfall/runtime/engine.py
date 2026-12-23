import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from skyfall.desktop.catalog import activate, tile
from skyfall.desktop.store import vault
from skyfall.desktop.verify import guard, verify
from skyfall.workflows.steps import record, resolve

from .planner import ANNOTATIONS, ImageScreeningUnavailable, validate
from .policy import decide
from .surface import excluded, gui, identity

APPROVAL_SECONDS = 30
SPATIAL = {"click", "hover", "drag", "scroll"}
_EXPLORER_MUTATING_CHORDS = {"delete", "shift+delete", "backspace", "ctrl+x", "ctrl+v", "f2"}
_EXPLORER_MUTATING_LABEL_RE = re.compile(
    r"\b(delete|remove|rename|replace|overwrite|cut|paste)\b", re.IGNORECASE
)


class Replan(RuntimeError):
    """The proposed action was superseded before dispatch."""


@dataclass(frozen=True)
class LastEdit:
    binding: dict
    context: int
    control: int
    text: str = field(repr=False)
    verified: bool


class Steering:
    """Serialize instruction changes and the commitment to dispatch one action."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pending = []
        self.paused = False
        self.revision = 0
        self.planned = 0
        self.mouse_moved = None
        self.approving = False

    def _poll_mouse(self):
        if not self.paused and not self.approving and self.mouse_moved and self.mouse_moved() is True:
            self.paused = True
            self.revision += 1

    @contextmanager
    def approval(self):
        with self.lock:
            self._poll_mouse()
            if self.paused or self.revision != self.planned:
                raise Replan("Interrupted before approval")
            self.approving = True
        try:
            yield
        finally:
            with self.lock:
                # Moving to the approval button is expected. Explicit pause and
                # update revisions remain valid through the approval.
                if self.mouse_moved:
                    self.mouse_moved()
                self.approving = False

    def put(self, text):
        with self.lock:
            self.pending.append(text)
            self.revision += 1

    def set(self):
        with self.lock:
            self.paused = True
            self.revision += 1

    def clear(self):
        with self.lock:
            if self.mouse_moved:
                self.mouse_moved()
            self.paused = False

    def is_set(self):
        with self.lock:
            self._poll_mouse()
            return self.paused

    def begin(self):
        with self.lock:
            self._poll_mouse()
            if self.paused:
                return None
            refresh = self.revision != self.planned
            self.planned = self.revision
            updates, self.pending = self.pending, []
            return refresh, updates

    @contextmanager
    def dispatch(self):
        with self.lock:
            self._poll_mouse()
            if self.paused or self.revision != self.planned:
                raise Replan("Instruction changed before input")
            yield

    def check(self):
        with self.dispatch():
            pass


def locate(obs, op, args):
    if not obs["image"]:
        raise RuntimeError("Spatial input requires inspected pixels")
    x, y = args.get("x", args.get("x1")), args.get("y", args.get("y1"))
    a, b = args.get("x2", args.get("dx", 0)), args.get("y2", args.get("dy", 0))
    w, h = obs["region"][2:]
    if not 0 <= x < w or not 0 <= y < h or op == "drag" and not (0 <= a < w and 0 <= b < h):
        raise RuntimeError("Outside target")

    def contains(n):
        l, t, r, d = n["rect"]
        return l <= x < l + r and t <= y < t + d and n["name"]

    hits = sorted(filter(contains, obs["nodes"]), key=lambda n: n["rect"][2] * n["rect"][3])
    label = hits[0]["name"] if hits else "Unlabeled region"
    return {
        "id": -1,
        "role": 0,
        "aid": "",
        "name": label,
        "rect": [max(0, x - 65), max(0, y - 45), 130, 90],
    }, [x, y, a, b, int(args.get("button") == "right"), args.get("count", 1)]


def explorer_identity(binding, nodes):
    # Resolve only visible, local Explorer items. Keep file IDs inside the process.
    import pythoncom
    import pywintypes
    import win32com.client

    initialized = False
    try:
        try:
            pythoncom.CoInitialize()
            initialized = True
            matches = [
                w
                for w in win32com.client.Dispatch("Shell.Application").Windows()
                if int(w.HWND) == binding["hwnd"]
            ]
            if len(matches) != 1:
                # Windows 11 tabbed Explorer shares one top-level HWND across tabs.
                return None
            folder = matches[0].Document.Folder
            raw_path = str(folder.Self.Path or "")
        except (AttributeError, TypeError, ValueError, pywintypes.com_error):
            return None
        if not raw_path or raw_path.startswith(("::", "\\\\")):
            return None
        base = Path(raw_path)
        try:
            if not base.is_absolute() or str(base).startswith("\\\\") or not base.is_dir():
                return None
        except OSError:
            return None
        visible = {n["name"] for n in nodes if n["role"] == 50007}
        result = {}
        for item in folder.Items():
            if item.Name in visible:
                path = Path(item.Path)
                if path.parent != base:
                    raise RuntimeError("File outside bound folder")
                st = path.lstat()
                result[str(path)] = (st.st_dev, st.st_ino, st.st_ctime_ns, st.st_size)
        return result
    finally:
        if initialized:
            pythoncom.CoUninitialize()

class Engine:
    def __init__(self, surface, scope, approve, planner=None):
        self.surface = surface
        self.scope = {b["hwnd"]: (b, identity(b["hwnd"])[1]) for b in scope}
        if any(excluded(app) or identity(b["hwnd"])[0] != b for b, app in self.scope.values()):
            raise RuntimeError("Invalid or excluded scope")
        self.approve = approve
        self.planner = planner
        self.origin = "planner"
        self.private = False
        self.owners={}
        self.steering = Steering()
        self.steering.mouse_moved = getattr(surface, "mouse_moved", None)
        self.surface.input_guard = self.commit
        self.paused = self.steering
        self.updates = self.steering
        self.action_delay = 0
        self.progress = None
        self.review = None
        self.audit = None
        self.deadline = None
        self.annotate = None
        self.indicate = None
        self.targets = {i: b for i, (b, _) in enumerate(self.scope.values(), 1)}

    def observe(self, b):
        if self.scope[b["hwnd"]][0] != b:
            raise RuntimeError("Window outside session")
        if self.surface.cancelled.is_set():
            raise RuntimeError("Cancelled")
        activate(b)
        obs = self.surface.ask(b)
        if Path(self.scope[b["hwnd"]][1]).name=="explorer.exe":
            obs["files"]=explorer_identity(b,obs["nodes"])
        guard(b)
        return obs

    @staticmethod
    def _same_editor(obs, fresh, node):
        # Tree indexes are volatile. Require a unique editor in the same native context.
        hits = [
            n for n in fresh["nodes"]
            if n["id"] and all(n[k] == node[k] for k in ("name", "aid", "role", "rect", "focus"))
        ]
        if fresh["context"] != obs["context"] or len(hits) != 1:
            raise RuntimeError("Document or editor changed before typing")
        return hits[0]

    def _check_approval(self, b, obs, node, point, expires):
        # A blinking caret can change the JPEG. Wait briefly for the exact approved
        # frame to recur, never accepting a pixel tolerance or a changed target.
        blinking = any(n["role"] in (50004, 50030) and n.get("focus") for n in obs["nodes"])
        settle = min(expires, time.monotonic() + 0.9)
        while True:
            self.check_dispatch()
            guard(b)
            after = self.observe(b)
            if time.monotonic() >= expires:
                raise RuntimeError("Approval denied or expired")
            if (
                after.get("files") != obs.get("files")
                or any(after[k] != obs[k] for k in ("stamp", "context", "region"))
                or ((point or self.review) and after["nodes"] != obs["nodes"])
                or (not point and node and node not in after["nodes"])
            ):
                raise RuntimeError("Approval invalidated")
            if not (point or self.review) or after["image"] == obs["image"]:
                return
            if not blinking or time.monotonic() >= settle:
                raise RuntimeError("Approval invalidated")
            if self.surface.cancelled.wait(0.08):
                raise RuntimeError("Stopped")

    def perform(self, b, obs, op, args, secret=False):
        guard(b)
        if (
            obs["binding"] != b
            or self.scope[b["hwnd"]][0] != b
            or obs["session"] != self.surface.nonce
            or obs["seq"] != self.surface.seq
        ):
            raise RuntimeError("Expired observation")
        app = self.scope[b["hwnd"]][1]
        node = next((n for n in obs["nodes"] if n["id"] == args.get("id")), None)
        point = None
        if op in SPATIAL:
            node, point = locate(obs, op, args)
        if "files" in obs and explorer_identity(b, obs["nodes"]) != obs["files"]:
            raise RuntimeError("File identity changed")
        if "files" in obs and obs["files"] is None and (
            op == "drag"
            or (op in ("shortcut", "hold") and args.get("chord", "").casefold() in _EXPLORER_MUTATING_CHORDS)
            or (op in ("invoke", "click") and _EXPLORER_MUTATING_LABEL_RE.search((node or {}).get("name", "")))
        ):
            raise RuntimeError("Cannot verify file identity in this Explorer view")
        decision = (
            decide(app, op, args, node, secret, origin=self.origin)
            if self.origin != "planner"
            else decide(app, op, args, node, secret)
        )
        context = " ".join(
            n["name"]
            for n in obs["nodes"]
            if n["name"] and (n["source"] == "ocr" or n["role"] in (50000, 50020))
        )
        financial = re.search(
            r"\b(buy|sell|order ticket|submit order|close position|transfer funds|pay now|place order)\b",
            context,
            re.IGNORECASE,
        )
        if financial and decision == "allow" and op not in ("focus", "hover", "tile"):
            decision = "confirm"
        if decision in ("deny", "handoff"):
            raise RuntimeError("Protected or unsupported action. Choose another control or switch windows.")
        if self.review:
            label = (node or {}).get("name", "")
            if financial or re.search(r"\b(password|pay|send|delete|purchase|transfer|security|permission|install|checkout)\b", label, re.IGNORECASE):
                raise RuntimeError("Finish this protected action manually.")
            decision = "confirm"
        if op == "set_text" and decision == "allow" and not secret:
            fresh = self.surface.ask(b)
            guard(b)
            node = self._same_editor(obs, fresh, node)
            obs = fresh
        if decision == "confirm":
            expires = time.monotonic() + APPROVAL_SECONDS
            target_label = node["name"] if node else "Window"
            prompt = f"{app}\n{gui.GetWindowText(b['hwnd'])}\n{target_label} · {op}\n" + (
                "Stored secret" if secret else str(args)
            )
            if point:
                prompt = (
                    f"{Path(app).stem}\n{gui.GetWindowText(b['hwnd'])[:60]}\nUses your mouse · {node['name'][:55]} {op} "
                    + ", ".join(str(v) for v in args.values())
                )
            if financial:
                prompt += (
                    "\nOrder or payment context: "
                    + context[max(0, financial.start() - 80) : financial.end() + 140]
                )
            with self.steering.approval():
                approved = self.approve(prompt) and time.monotonic() < expires
                if self.audit:
                    self.audit(op, "Approved once" if approved else "Rejected or expired", "Pending" if approved else "No input")
                if not approved:
                    raise RuntimeError("Approval denied or expired")
            self._check_approval(b, obs, node, point, expires)
        if self.surface.cancelled.is_set():
            raise RuntimeError("Stopped")
        guard(b)
        if op == "tile":
            if self.surface.ask(b)["context"]!=obs["context"]:raise RuntimeError("Window context changed")
            guard(b)
            with self.commit():
                tile(b, args["side"])
            guard(b)
            return self.observe(b)
        self.check_dispatch()
        if secret:
            self.private = True
        if point:
            self.surface.ask(b, op, point=point)
        else:
            result = self.surface.ask(
                b,
                "shortcut" if op == "hold" else op,
                id=node["id"],
                text=args.get("text", args.get("chord", "")),
                hold=args.get("ms", 0),
            )
        # Mark completed input only. The cue never determines or delays dispatch.
        if self.indicate and not self.private and obs.get("region"):
            rect = node.get("rect") if node else None
            if point or rect:
                if point:
                    x, y = point[2:4] if op == "drag" else point[:2]
                else:
                    x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
                self.indicate(self, b, self.steering.planned, (obs["region"][0] + x, obs["region"][1] + y))
        if secret:
            guard(b)
            return None
        try:
            post = verify(self.surface, b, obs, node, op)
            if op == "set_text" and result and result.get("value_verified") is True:
                post["value_verified"] = True
            if op in ("invoke", "shortcut") and (
                args.get("chord", "").casefold() in ("ctrl+shift+s", "ctrl+m", "f12", "ctrl+o")
                or any(k in (node.get("name") or "").casefold() for k in ("save as", "export"))
            ):
                for _ in range(12):
                    if res := self._transition(b, app, gui.GetForegroundWindow()):
                        return res
                    time.sleep(0.05)
            return post
        except RuntimeError:
            # UIA Invoke can destroy its dialog before the next capture. Accept
            # only a positively identified owned dialog or its recorded owner.
            if op not in ("invoke", "shortcut", "click") or self.surface.cancelled.is_set():
                raise
            if res := self._transition(b, app, gui.GetForegroundWindow()):
                return res
            raise

    def _transition(self, b, app, h):
        if not h or h == b["hwnd"]:
            return None
        next_binding, path = identity(h)
        if path != app or next_binding["pid"] != b["pid"] or next_binding["started"] != b["started"]:
            return None
        if gui.GetWindow(h, 4) == b["hwnd"] and (
            gui.GetClassName(h) == "#32770"
            or gui.GetWindowText(h).casefold()
            in {"export media", "save as", "export", "open", "save", "select folder", "browse"}
        ):
            self.scope[h] = (next_binding, path)
            self.targets[len(self.targets) + 1] = next_binding
            self.owners[h] = b
        elif self.owners.get(b["hwnd"]) == next_binding and (
            not gui.IsWindow(b["hwnd"]) or not gui.IsWindowVisible(b["hwnd"])
        ):
            self.scope.pop(b["hwnd"], None)
            self.targets = {i: t for i, t in self.targets.items() if t != b}
        else:
            return None
        for _ in range(15):
            if gui.IsWindowVisible(next_binding["hwnd"]):
                break
            time.sleep(0.04)
        for attempt in range(5):
            try:
                return self.observe(next_binding)
            except RuntimeError as err:
                if attempt == 4 or str(err) not in ("scope", "empty", "size"):
                    raise
                time.sleep(0.06)
        return None

    @contextmanager
    def commit(self):
        """Check movement, revision and cancellation at the point of no return."""
        with self.steering.dispatch():
            self.check_time()
            if self.surface.cancelled.is_set():
                raise RuntimeError("Stopped")
            yield

    def check_dispatch(self):
        with self.commit():
            pass

    def check_time(self):
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise RuntimeError("Two-minute limit reached")

    def run(self, b, goal, guide=None, recording=None):
        obs = None
        history = []
        last_edit = None
        budget = min(96, max(20, len(goal.split()) * 2))
        if self.review:
            budget = 10
            self.deadline = time.monotonic() + 120
        consecutive = 0
        step = 0
        while step < budget:
            self.check_time()
            while (plan := self.steering.begin()) is None:
                self.check_time()
                if self.surface.cancelled.wait(0.1):
                    raise RuntimeError("Stopped")
            if self.private:
                raise RuntimeError("Private session")
            refresh, updates = plan
            if refresh:
                last_edit = None
            for update in updates:
                goal += "\nUpdated instruction: " + update
            if obs is None or refresh:
                obs = self.observe(b)
            try:
                self.check_dispatch()
            except Replan:
                continue
            guard(b)
            if self.surface.cancelled.is_set():
                raise RuntimeError("Stopped")
            task = {
                "request": goal,
                "mode": "guide" if guide else "run",
                "progress": history[-12:],
                "windows": {i: Path(self.scope[t["hwnd"]][1]).name for i, t in self.targets.items()},
                "current": next(i for i, t in self.targets.items() if t == b),
            }
            if self.progress:
                self.progress(f"Planning · Step {step + 1}")
            if last_edit and (last_edit.binding != b or last_edit.context != obs["context"]):
                last_edit = None
            if last_edit:
                task["last_edit"] = {
                    "id": last_edit.control,
                    "status": "Exact text verified by Windows" if last_edit.verified else "Field change observed",
                }
            outgoing = obs
            if self.review:
                try:
                    with self.steering.approval():
                        outgoing = self.review(self, task, obs)
                    self.check_dispatch()
                    guard(b)
                except Replan:
                    continue
                if not outgoing:
                    raise RuntimeError("Sharing declined or expired")
                if self.audit:
                    self.audit("Share frame" if outgoing["image"] else "Share controls", "Approved once", "Requested")
            try:
                op, args = self.planner.choose(task, outgoing)
            except ImageScreeningUnavailable:
                if self.planner.controls_only or not outgoing["image"]:
                    raise
                # The planner belongs to this run. Re-enter the usual cancellation,
                # foreground and optional per-send review gates before requesting again.
                self.planner.controls_only = True
                if self.audit:
                    self.audit("NVIDIA", "Image screening unavailable", "Switching to controls only")
                if self.progress:
                    self.progress("NVIDIA image screening unavailable · Using controls only")
                continue
            if op not in ("finish", "stop") and self.action_delay:
                self.surface.cancelled.wait(self.action_delay)
            try:
                self.check_dispatch()
            except Replan:
                continue
            guard(b)
            if self.audit:
                self.audit(op, "Proposed", "Pending")
            if op in ANNOTATIONS or op == "reply":
                validate(op, args)
                if not self.annotate:
                    raise RuntimeError("No annotation overlay available")
                region = obs["region"]
                if op in ("place_label","draw_stroke","erase_path","select_outline") and (
                    not obs["image"] or any(
                        point["x"] >= region[2] or point["y"] >= region[3]
                        for point in args.get("points", [args])
                    )
                ):
                    raise RuntimeError("Annotation outside inspected window")
                try:
                    feedback = self.annotate(self, b, region, op, args)
                except Replan:
                    if self.audit:
                        self.audit(op, "Interrupted", "No input")
                    continue
                if self.audit:
                    self.audit(op, "Session", "Displayed")
                if op == "reply":
                    return "Reply in the conversation sidebar."
                history.append([op, "overlay", args, feedback])
                step += 1
                continue
            if op == "activate":
                if self.review:
                    raise RuntimeError("Switch apps manually and start a new reviewed task.")
                target = self.targets.get(args["window"])
                if not target or target == b or guide:
                    raise RuntimeError("Unavailable transition")
                b = target
                obs = self.observe(b)
                if self.audit:
                    self.audit(op, "Executed", "Window activated")
                step += 1
                continue
            if op == "stop":
                raise RuntimeError("Planner stopped")
            if op == "finish":
                if self.audit:
                    self.audit(op, "Planner finished", "Check result")
                return "Planner finished. Check the result."
            node = next((n for n in obs["nodes"] if n["id"] == args.get("id")), None)
            if guide:
                if op in SPATIAL:
                    _, point = locate(obs, op, args)
                    return guide(obs["region"], [point[0] - 12, point[1] - 12, 24, 24], op)
                if not node:
                    raise RuntimeError("No guide target")
                return guide(obs["region"], node["rect"], op)
            # A model can repeat a completed focus or selection. Neither can
            # produce the change required by verify() when already satisfied.
            reason = None
            if op == "focus" and node and node.get("focus") is True:
                reason = "Already focused"
            elif op == "select" and node and node.get("selected") is True:
                reason = "Already selected"
            elif op == "set_text" and node and last_edit and (
                last_edit.control == args["id"] and last_edit.text == args["text"]
            ):
                reason = "Text already entered"
            if reason:
                if consecutive:
                    raise RuntimeError("Planner repeated an already satisfied action")
                if self.audit:
                    self.audit(op, "Not dispatched", reason)
                history.append([op, "not dispatched", reason, node["id"]])
                consecutive += 1
                step += 1
                obs = self.observe(b)
                continue
            if self.progress:
                device = " · Uses your mouse" if op in SPATIAL else ""
                self.progress(f"Step {step + 1} · {op.replace('_', ' ').capitalize()}{device}")
            try:
                post = self.perform(b, obs, op, args)
            except Replan:
                if self.audit:
                    self.audit(op, "Interrupted", "No input")
                continue
            except RuntimeError as error:
                needs_focus = (
                    str(error) == "unsupported" and op == "set_text"
                    and node and node["role"] == 50004 and not node["focus"]
                )
                if self.review or consecutive >= 1 or (not needs_focus and str(error) not in ("stale", "no change")):
                    raise
                consecutive += 1
                step += 1
                history.append([op, "not dispatched", str(error)])
                if self.audit:
                    self.audit(op, "Not dispatched", str(error))
                guard(b)
                fresh = self.observe(b)
                if not needs_focus or step >= budget:
                    obs = fresh
                    continue
                # Focus is a separate, verified action. Never replay text automatically.
                node = self._same_editor(obs, fresh, node)
                obs, op, args = fresh, "focus", {"id": node["id"]}
                if self.audit:
                    self.audit(op, "Focus before typing", "Pending")
                try:
                    post = self.perform(b, obs, op, args)
                except Replan:
                    if self.audit:
                        self.audit(op, "Interrupted", "No input")
                    continue
            consecutive = 0
            step += 1
            # Keep text local for duplicate detection. Only the helper's readback
            # status and control ID belong in the next model request.
            last_edit = None
            if op == "set_text":
                last_edit = LastEdit(b, post["context"], args["id"], args["text"], post.get("value_verified", False))
            history.append([op, "observed change", node["name"][:50] if node else ""])
            if self.audit:
                self.audit(op, "Executed", "Text verified" if post.get("value_verified") else "Observed change")
            if recording is not None and op not in SPATIAL:
                recording.append(
                    record(
                        self.scope[b["hwnd"]][1],
                        op,
                        args,
                        node,
                        obs["nodes"],
                        f"input {len(recording) + 1}" if op == "set_text" else "",
                    )
                )
                recording[-1]["class"] = gui.GetClassName(b["hwnd"])
            b = post["binding"]
            obs = post
        raise RuntimeError("Step limit reached")

    def replay(self, steps, inputs):
        for i, step in enumerate(steps):
            matches = [
                b
                for b, app in self.scope.values()
                if app == step["app"]
                and (not step.get("class") or gui.GetClassName(b["hwnd"]) == step["class"])
            ]
            if len(matches) != 1:
                raise RuntimeError("Select one window for each recorded application")
            b = matches[0]
            obs = self.observe(b)
            # Wait for two stable observations before selecting a control. Never re-dispatch.
            for _ in range(3):
                guard(b)
                fresh = self.observe(b)
                guard(b)
                if fresh["stamp"] == obs["stamp"]:
                    obs = fresh
                    break
                obs = fresh
            else:
                raise RuntimeError("Window has not settled")
            secret = step["secret"]
            if secret and (step["op"] != "set_text" or i != len(steps) - 1):
                raise RuntimeError("Secret must be the final input")
            node = resolve(step, obs, self.planner if not secret else None)
            args = step["args"].copy()
            if node:
                args["id"] = node["id"]
            if step["op"] == "set_text":
                key = step["parameter"]
                args["text"] = vault("workflow/" + key) if secret else inputs[key]
            self.perform(b, obs, step["op"], args, secret)
        return "Workflow verified"

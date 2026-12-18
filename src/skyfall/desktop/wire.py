"""The Qt client speaks the same authenticated v1 protocol as the native clients."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace
import hmac
from io import BytesIO
import json
import re
import secrets
from types import SimpleNamespace
import uuid

from PIL import Image, ImageChops
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from .. import RELEASE_SERIES, draw, instant
from ..act.backend import make_input_backend
from ..act.executor import Executor
from ..act.focus import WindowsFrontApp, bring_to_front
from ..act.interrupt import UserInputMonitor
from ..clock import SessionClock
from ..elements import parse_table
from ..commands import Command, MUTATING, parse_line
from ..providers._http import aclose_all
from ..server import Hub, OWNER_APP_ROLE, OWNER_BRAIN_ROLE, owner_proof, take_owner_token
from ..server.session import HEADER
from ..types import DisplayGeometry, Frame
from . import native, verify


def proof_ok(token, nonce, data):
    reply = data.get("owner_proof")
    return isinstance(reply, str) and hmac.compare_digest(
        reply.encode(), owner_proof(token, OWNER_BRAIN_ROLE, nonce).encode()
    )


MIN_AREA_PX = 32


def map_widget_rect_to_display(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    widget_w: int,
    widget_h: int,
    screen,
) -> tuple[int, int, int, int] | None:
    """Map local overlay drag coordinates onto physical/point display coordinates."""
    if widget_w <= 0 or widget_h <= 0 or screen is None or screen.width_pt <= 0 or screen.height_pt <= 0:
        return None
    lx0 = max(0.0, min(float(widget_w), min(x0, x1)))
    ly0 = max(0.0, min(float(widget_h), min(y0, y1)))
    lx1 = max(0.0, min(float(widget_w), max(x0, x1)))
    ly1 = max(0.0, min(float(widget_h), max(y0, y1)))
    gx = round(screen.x + lx0 * screen.width_pt / widget_w)
    gy = round(screen.y + ly0 * screen.height_pt / widget_h)
    gr = round(screen.x + lx1 * screen.width_pt / widget_w)
    gb = round(screen.y + ly1 * screen.height_pt / widget_h)
    w = max(0, min(round(screen.x + screen.width_pt) - gx, gr - gx))
    h = max(0, min(round(screen.y + screen.height_pt) - gy, gb - gy))
    if w < MIN_AREA_PX or h < MIN_AREA_PX:
        return None
    return int(gx), int(gy), int(w), int(h)


def crop_frame_to_area(
    payload: bytes,
    geometry: DisplayGeometry,
    area: tuple[int, int, int, int],
    jpeg_quality: int = 80,
) -> tuple[bytes, DisplayGeometry]:
    """Crop an already-captured/redacted JPEG frame to global rect `area`."""
    ix = max(geometry.x, float(area[0]))
    iy = max(geometry.y, float(area[1]))
    ir = min(geometry.x + geometry.width_pt, float(area[0] + area[2]))
    ib = min(geometry.y + geometry.height_pt, float(area[1] + area[3]))
    iw = ir - ix
    ih = ib - iy
    if iw < 32 or ih < 32:
        raise RuntimeError("Selected area is outside the chosen display.")
    with Image.open(BytesIO(payload)) as im:
        sx = im.width / max(1.0, geometry.width_pt)
        sy = im.height / max(1.0, geometry.height_pt)
        px0 = max(0, min(im.width - 1, round((ix - geometry.x) * sx)))
        py0 = max(0, min(im.height - 1, round((iy - geometry.y) * sy)))
        px1 = max(px0 + 1, min(im.width, round((ir - geometry.x) * sx)))
        py1 = max(py0 + 1, min(im.height, round((ib - geometry.y) * sy)))
        crop = im.crop((px0, py0, px1, py1)).convert("RGB")
        buf = BytesIO()
        crop.save(buf, "JPEG", quality=jpeg_quality)
    cropped_geom = DisplayGeometry(geometry.display_id, ix, iy, iw, ih, 1)
    return buf.getvalue(), cropped_geom


class DesktopClient:
    def __init__(self, s, ws):
        self.s, self.ws = s, ws
        self.clock = SessionClock()
        self.seq = 0
        self.frames = {}
        self.launch_target = None
        self.playback = False
        self.music_side = None
        self.music_window = None
        self.surface = None
        self.monitor = None
        self.executor = None
        self.identity = None
        self.bound = None
        self._bound_seq = 0
        self.mutations = 0
        self.verified = False
        self.asked = False
        self.last_said = ""
        self.seen = False
        self.working = False
        self.events = 0
        self.confirming = False
        self.session_id = None
        self.last_table = None
        self.tables = {}
        self.pending_check = False
        self._uncertain_seq = 0
        self._uncertain_kind = ""
        self._uncertain_line = ""
        self.step_index = 0
        self._posted_at = None

    async def send(self, kind, **data):
        await self.ws.send(
            json.dumps(
                dict(type=kind, id=uuid.uuid4().hex, session=self.session_id, ts=self.clock.now(), data=data),
                allow_nan=False,
            )
        )

    async def begin(self, token, stack):
        s = self.s
        self.screen, self.source = s.capture()
        screen = self.screen
        self.real = not s.demo and self.source.name == "mss"
        if s.live and s.mode == "drive" and not (s.demo or s.recipe or s.target):
            self.music_side = instant.live_music_layout(s.task)
            media = instant.youtube_request("Play live music on YouTube" if self.music_side else s.task)
            intent = instant.match(s.task, platform="windows")
            if media:
                self.launch_target, self.playback = media
            elif intent and intent.kind == "open" and s.cfg.decider == "local":
                self.launch_target = intent.text
        nonce = secrets.token_hex(24)
        await self.send(
            "session.create",
            client=f"skyfall-windows/{RELEASE_SERIES}",
            platform="windows",
            modes=["dry-run", "background", "drive", "guide"],
            mode=s.mode,
            drive_consent=s.mode == "drive",
            input_backend="sendinput" if s.live else "dry-run",
            confirmations=bool(s.cfg.confirmations),
            app_notes=False,
            capture="app" if s.target else "screen",
            **({"target_app": s.target.name} if s.target else {}),
            displays=[
                dict(
                    id=screen.display_id,
                    origin=[screen.x, screen.y],
                    width_pt=screen.width_pt,
                    height_pt=screen.height_pt,
                    scale=1,
                )
            ],
            capabilities=["draw", "windows.editor", "ax.elements", "routines"]
            + (["routines.local"] if s.recipe else [])
            + (["windows.launch"] if self.launch_target else [])
            + (["windows.layout"] if self.music_side else []),
            owner_nonce=nonce,
            owner_proof=owner_proof(token, OWNER_APP_ROLE, nonce),
        )
        async with asyncio.timeout(5):
            event = json.loads(await self.ws.recv())
        if event["type"] != "session.created" or not proof_ok(token, nonce, event["data"]):
            raise RuntimeError("The local brain did not prove its identity. Nothing shared.")
        self.session_id = event["data"]["session"]
        if self.real and not self.launch_target and (s.target or native.surface_binary()):
            self.surface = await native.Surface.start(
                screen, s.target, s.mode == "background", privacy=getattr(s, "privacy", None)
            )
            stack.push_async_callback(self.surface.close)
        if self.real and not self.launch_target and not self.surface:
            raise RuntimeError("Native privacy filters are unavailable. Sharing paused.")
        if s.target and not self.surface:
            raise RuntimeError("Single-app capture unavailable. Nothing shared.")
        if s.live:
            self.monitor = s.voice_monitor or UserInputMonitor(s.stop).start()
            if not s.voice_monitor:
                stack.callback(self.monitor.stop)
            if self.monitor.error:
                raise RuntimeError("Emergency stop unavailable. " + self.monitor.error)
            self.monitor.on_user_input = self.takeover
            stack.callback(setattr, self.monitor, "on_user_input", None)
        self.executor = Executor(make_input_backend(s.mode == "drive"), self.clock, s.stop, live=s.mode == "drive")
        self.executor.user_event_count = lambda: self.events
        stack.callback(self.executor.release_all)
        await self.capture()
        if s.recipe:
            await self.send("routines.set", routines=[s.recipe])
            await self.send("input.text.append", text=s.task, routine_only=True)
        else:
            await self.send("input.text.append", text=s.task)

    def takeover(self, kind, keycode=None, at=None):
        if self.confirming:
            return
        if kind != "mouse_move":
            self.events += 1
            if self.s.mode == "drive":
                self.s.stop.trigger("Stopped on user input.")

    async def capture(self):
        s = self.s
        if s.stop.stopped:
            raise RuntimeError("Stopped.")
        if self.real:
            self.source.check()
        captured = self.clock.now()
        geometry = self.screen
        table = None
        meta = {}
        if self.launch_target:
            # The v1 gate requires a frame sequence even for a non-spatial open.
            # Supply only an empty canvas. apply() rejects all other commands.
            buf = BytesIO()
            Image.new("RGB", (int(geometry.width_pt), int(geometry.height_pt))).save(buf, "JPEG")
            payload = buf.getvalue()
        elif self.surface:
            try:
                packets = await self.surface.exchange()
            except TimeoutError:
                raise RuntimeError("Windows protected capture timed out. No unfiltered frame was shared.") from None
            payload = next(p for p in packets if isinstance(p, bytes))[HEADER.size :]
            meta = next(p["data"] for p in packets if isinstance(p, dict) and p["type"] == "media.frame.meta")
            table = next((p["data"] for p in packets if isinstance(p, dict) and p["type"] == "ax.elements"), None)
            if s.target:
                region = meta.get("region")
                if not region or not table:
                    raise RuntimeError("No verified app frame. Sharing paused.")
                geometry = DisplayGeometry(self.screen.display_id, *region, 1)
        else:
            im = self.source.grab(self.screen, s.cfg.max_edge)
            buf = BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=s.cfg.jpeg_quality)
            payload = buf.getvalue()
        if self.real:
            self.source.check()
        self.seq += 1
        if meta and meta["seq"] != self.seq:
            raise RuntimeError("Capture sequence changed.")
        if getattr(s, "area", None) and not s.target and not s.demo:
            payload, geometry = crop_frame_to_area(payload, geometry, s.area, jpeg_quality=s.cfg.jpeg_quality)
            meta["region"] = [round(geometry.x), round(geometry.y), round(geometry.width_pt), round(geometry.height_pt)]
        with Image.open(BytesIO(payload)) as im:
            w, h = im.size
        prev = self.frames.get(self.seq - 1)
        if (
            not self.launch_target
            and s.live
            and meta.get("changed_rect") is None
            and prev
            and (prev.width, prev.height) == (w, h)
        ):
            if prev.jpeg == payload:
                meta["changed_rect"] = []
            else:
                with Image.open(BytesIO(prev.jpeg)) as old_im, Image.open(BytesIO(payload)) as new_im:
                    diff = ImageChops.difference(old_im.convert("RGB"), new_im.convert("RGB"))
                    bbox = diff.convert("L").point(lambda v: 255 if v > 8 else 0).getbbox()
                meta["changed_rect"] = [bbox[0], bbox[1], bbox[2] - bbox[0], bbox[3] - bbox[1]] if bbox else []
        self.frames[self.seq] = Frame(payload, w, h, self.clock.now(), self.seq, geometry)
        self.frames.pop(self.seq - 80, None)
        if s.stop.stopped:
            raise RuntimeError("Stopped before sharing.")
        if self.real and not self.launch_target:
            self.identity, path = native.foreground()
            self.frames[self.seq].meta["foreground"] = self.identity
            await self.send(
                "client.state",
                held=self.executor.held.keys,
                frontmost_app=path.stem if path and not s.target else (s.target.name if s.target else ""),
            )
        meta.update(
            seq=self.seq,
            display=self.screen.display_id,
            width=w,
            height=h,
            scale=w / geometry.width_pt,
            captured=captured,
        )
        await self.ws.send(HEADER.pack(1, self.clock.now(), self.seq) + payload)
        await self.send("media.frame.meta", **meta)
        if table:
            if table.get("elements") is not None:
                self.last_table = table
                tid = table.get("table")
                if tid is not None:
                    self.tables[tid] = table
                    if len(self.tables) > 40:
                        self.tables.pop(next(iter(self.tables)))
            await self.send("ax.elements", **table)

    async def confirm(self, d):
        s = self.s
        if not s.live or s.prompt is None or s.stop.stopped:
            return False
        front = WindowsFrontApp() if self.real and s.mode == "drive" else None
        before = front.front_pid() if front else None
        if front and (not before or (self.bound and before != self.bound)):
            return False
        self.confirming = True
        try:
            async with asyncio.timeout(55):
                if await s.prompt(d["summary"]) is not True or s.stop.stopped:
                    return False
                if front and not await asyncio.to_thread(bring_to_front, front, before):
                    return False
                return not s.stop.stopped
        except TimeoutError:
            return False
        finally:
            self.confirming = False

    async def sample(self, item, previous=None):
        await self.capture()
        if self.s.target:
            window, focus, rect = self.s.target.pid, 0, ()
        else:
            window = self.identity
            try:
                focus, rect = native.focused_control(window)
            except RuntimeError:
                if previous is None:
                    raise
                await asyncio.sleep(0.02)
                await self.capture()
                window = self.identity
                if window != previous.window:
                    focus, rect = 0, ()
                else:
                    focus, rect = native.focused_control(window)
        return verify.checkpoint(
            self.frames[self.seq], item, window, focus, rect, self.last_table, previous.crop if previous else None
        )

    def _clear_uncertain(self):
        self.pending_check = False
        self._uncertain_kind = ""
        self._uncertain_line = ""

    def _needs_uncertain_confirm(self, item, checked: bool, verb: str) -> bool:
        if not self.pending_check or (not checked and verb not in MUTATING):
            return False
        if self.s.recipe or self.s.target:
            return True
        if item.get("frame_seq", 0) <= self._uncertain_seq:
            return True
        return self._uncertain_kind == "unchanged" and item.get("line") == self._uncertain_line

    async def apply(self, item):
        if self.launch_target:
            line = item["line"]
            exact = line == "open " + instant.quote(self.launch_target)
            watch = self.playback and re.fullmatch(r'open "https://www\.youtube\.com/watch\?v=[A-Za-z0-9_-]{11}"', line)
            allowed = (not self.mutations and (exact or watch)) or (
                self.music_side and self.mutations == 1 and self.music_window and line == 'open "Antigravity"'
            )
            if item.get("element") or not allowed:
                raise RuntimeError("Only the requested launch is allowed.")
        verb = item["line"].split(maxsplit=1)[0]
        checked = verb in ("click", "double", "press", "type", "focus")
        unverified = self.pending_check and not checked and verb in MUTATING
        if unverified and self._needs_uncertain_confirm(item, checked, verb):
            if not await self.confirm(
                {"summary": "Previous action could not be verified. Allow this new step? " + item["line"][:160]}
            ):
                raise RuntimeError("Stopped after an unverified action.")
        if not (self.real and self.s.live and checked):
            result = await self.post(item)
            if unverified:
                self._clear_uncertain()
            return result
        if self.s.recipe:
            if not self.s.controls or self.step_index >= len(self.s.controls) or not item.get("element"):
                raise RuntimeError("Missing recorded control. Stopped.")
            from ..commands import element_name

            node = next(
                (
                    e
                    for e in (self.last_table or {}).get("elements", [])
                    if e.get("n") == item.get("element", {}).get("n")
                ),
                None,
            )
            ref = self.s.controls[self.step_index]
            if not node or node["role"] != ref["role"]:
                raise RuntimeError("Routine target changed. Stopped.")
            w, h = self.last_table["frame"]
            x, y = ref["anchor"]
            if (
                element_name(node) != ref["name"]
                or node.get("id", "") != ref["automation_id"]
                or abs((node["x"] + node["w"] / 2) / w - x) > 0.25
                or abs((node["y"] + node["h"] / 2) / h - y) > 0.25
            ):
                if not await self.confirm(
                    {
                        "summary": f"Routine control changed. Use {element_name(node)[:100]} instead of {ref['name'][:100]}?"
                    }
                ):
                    raise RuntimeError("Routine cancelled.")
            approved_node = dict(node)
        if self.pending_check:
            if self._needs_uncertain_confirm(item, checked, verb):
                if not await self.confirm(
                    {"summary": "Previous action could not be verified. Allow this new step? " + item["line"][:160]}
                ):
                    raise RuntimeError("Stopped after an unverified action.")
            self._clear_uncertain()
        before = await self.sample(item)
        if self.s.recipe:
            # Sampling can refresh the table while an approval is on screen.
            # Never reuse an element number that now names a different field.
            latest = self.last_table or {}
            if latest.get("truncated") or approved_node not in latest.get("elements", []):
                raise RuntimeError("Routine control changed before input. Stopped.")
        if not self.s.target:
            original = self.frames.get(item["frame_seq"])
            if self.bound and item.get("frame_seq", 0) <= self._bound_seq:
                expected = self.bound
            else:
                if self.bound and original and original.meta.get("foreground") != self.bound:
                    self.bound = None
                expected = (original and original.meta.get("foreground")) or self.bound
            if before.window != expected or native.foreground()[0] != expected:
                raise RuntimeError("Focus drifted since planning. No input sent.")
        expected = None
        if self.s.recipe and verb == "type":
            from hashlib import blake2s

            if not self.last_table or not item.get("element"):
                raise RuntimeError("Missing routine field. Nothing typed.")
            table = parse_table(self.last_table)
            cmd = parse_line(item["line"], width=table.width, height=table.height, elements=table)
            if not isinstance(cmd, Command) or cmd.verb != "el_type" or cmd.args["el"] != item["element"]["n"]:
                raise RuntimeError("Invalid routine field. Nothing typed.")
            expected = blake2s(cmd.args["text"].encode()).digest()
        result = await self.post(item)
        for delay in (0.075, 0.18, 0.32):
            await asyncio.sleep(delay)
            after = await self.sample(item, before)
            try:
                changed = before.changed(after, verb)
            except verify.Transition:
                if self.s.target:
                    raise RuntimeError("The bound window changed. Stopped.") from None
                self.bound = None
                self.pending_check = True
                self._uncertain_seq = max(self.seq, item.get("frame_seq", 0))
                self._uncertain_kind = "transition"
                self._uncertain_line = item["line"]
                self.verified = False
                raise
            if expected is not None:
                if after.value != expected:
                    continue
                self.verified = True
            if changed or (verb == "type" and self.verified):
                if self.s.recipe:
                    self.step_index += 1
                self._clear_uncertain()
                return result
        self.pending_check = True
        self._uncertain_seq = max(self.seq, item.get("frame_seq", 0))
        self._uncertain_kind = "unchanged"
        self._uncertain_line = item["line"]
        self.verified = False
        if expected is not None:
            raise verify.Unchanged("Could not verify the exact field value. Check the app before continuing.")
        raise verify.Unchanged("No observable change. Paused to inspect the target.")

    async def post(self, item):
        s = self.s
        self._posted_at = None
        if item.get("mode") != s.mode or s.stop.stopped:
            raise ValueError("Wrong mode or cancelled.")
        frame = self.frames.get(item.get("frame_seq"))
        if frame is None:
            raise ValueError("stale_target")
        if self.real:
            self.source.check()
        line = item["line"]
        shown = "type [routine input]" if s.recipe and line.startswith("type ") else line
        s(f"cmd {item['cmd_id']}  {shown}")
        if getattr(s, "voice_monitor", None) and s.live and line.split(maxsplit=1)[0] in MUTATING:
            s.input_started = True
        if item.get("element") and s.mode == "background":
            return await self.background(item)
        table = None
        if item.get("element"):
            tid = item["element"].get("table")
            raw_table = self.tables.get(tid) or (
                self.last_table if self.last_table and tid == self.last_table.get("table") else None
            )
            if raw_table is not None:
                table = parse_table(raw_table)
        cmd = parse_line(line, width=frame.width, height=frame.height, elements=table)
        if not isinstance(cmd, Command):
            raise ValueError("The command could not be parsed.")
        if cmd.verb in draw.ALL_DRAW_VERBS or cmd.verb in ("point_at", "el_point"):
            if s.draw:
                s.draw(cmd, frame)
            return {"via": "noop"}
        if cmd.verb in ("done", "say", "task", "note", "inspect", "wait"):
            if cmd.verb == "wait" and s.live:
                await asyncio.sleep(min(cmd.args.get("ms", 0), 5000) / 1000)
            return {"via": "noop"}
        if s.mode == "guide":
            raise ValueError("Guide does not post input.")
        if s.mode == "dry-run":
            if s.draw and item.get("target"):
                s.draw(Command("circle", {**item["target"], "r": 14}, ""), frame)
            return {"via": "dry-run"}
        if s.mode == "background":
            return await self.background(item)
        if s.target:
            raise ValueError("Use Background for single-app actions.")
        if cmd.verb == "open":
            launched_at = self.clock.now()
            first_verified = self.verified
            self.bound, app = await native.launch(cmd.args["text"], s.stop)
            self._posted_at = self.clock.now()
            self._bound_seq = self.seq
            self.mutations += 1
            self.verified = not (cmd.args["text"]).startswith(("https:", "http:"))
            if self.music_side:
                if self.mutations == 1:
                    self.music_window = self.bound
                elif self.bound == self.music_window:
                    raise RuntimeError("The second launch did not open a separate window.")
                if self.real:
                    side = self.music_side if self.mutations == 1 else native.opposite(self.music_side)
                    await native.place_window(self.bound, self.screen, side, s.stop)
                    if self.mutations == 2:
                        native.check_placement(self.music_window, self.screen, self.music_side)
                        s("Both windows positioned on the selected display.")
                if self.mutations == 2:
                    self.verified = first_verified
            if self.real and self.playback and self.mutations == 1 and cmd.args["text"] != self.launch_target:
                from .playback import verify as verify_playback

                self.verified = await verify_playback(
                    self.bound, cmd.args["text"], s.stop, min(15, 27 - (self.clock.now() - launched_at))
                )
                s("YouTube playback verified." if self.verified else "Playback unverified. Check the YouTube player.")
            return {"via": "open", "opened_app": app}
        expected_bound = self.bound if item.get("frame_seq", 0) <= self._bound_seq else None
        if self.real and expected_bound and native.foreground()[0] != expected_bound:
            raise ValueError("The opened app lost focus. No keys sent.")
        fg_token, fg_path = native.foreground() if (self.real or expected_bound) else (None, None)
        editor_token = expected_bound or fg_token
        editor = cmd.verb == "type" and editor_token and getattr(fg_path, "name", "").lower() == "notepad.exe"
        if editor:
            for _ in range(30):
                if s.stop.stopped or native.foreground()[0] != editor_token:
                    raise RuntimeError("Notepad lost focus. No text sent.")
                if native.editor_text(editor_token) == "":
                    break
                await asyncio.sleep(0.07)
            else:
                raise ValueError("Expected a blank Notepad editor. No text sent.")
        result = await self.executor.execute(cmd, frame)
        if result.error:
            raise RuntimeError(result.error)
        self._posted_at = result.posted_t if result.posted_t is not None else self.clock.now()
        if cmd.verb in MUTATING:
            self.mutations += 1
            self.verified = False
        if editor:
            for _ in range(15):
                if native.editor_text(editor_token) == cmd.args["text"]:
                    self.verified = True
                    break
                await asyncio.sleep(0.05)
            else:
                raise RuntimeError("Could not verify the text in Notepad. Check it before retrying.")
        return {"via": "hid-events"}

    async def background(self, item):
        if not self.surface or not self.s.target or self.s.mode != "background":
            raise ValueError("No bound Background client.")
        event = dict(
            type="computer.commands",
            session=self.session_id,
            id=uuid.uuid4().hex,
            ts=self.clock.now(),
            data={"cmds": [item]},
        )
        packets = await self.surface.exchange(event)
        reply = next(
            p["data"]["results"][0] for p in packets if isinstance(p, dict) and p["type"] == "computer.command.results"
        )
        if reply["cmd_id"] != item["cmd_id"] or not reply["ok"]:
            raise RuntimeError(reply.get("error") or "The app refused the action.")
        self._posted_at = self.clock.now()
        self.mutations += 1
        self.verified = False
        return reply.get("observed", {})

    async def listen(self):
        s = self.s
        refresh = self.clock.now() + 0.25
        while not s.stop.stopped:
            if self.clock.now() >= refresh and not s.demo and not self.launch_target:
                await self.capture()
                refresh = self.clock.now() + 0.25
            try:
                async with asyncio.timeout(0.08):
                    event = json.loads(await self.ws.recv())
            except TimeoutError:
                continue
            kind, d = event["type"], event["data"]
            if event.get("session") != self.session_id:
                raise RuntimeError("Session changed.")
            if kind == "computer.commands":
                for item in d["cmds"]:
                    try:
                        observed = await self.apply(item)
                    except verify.Transition as exc:
                        s("  PAUSED " + str(exc))
                        await self.send(
                            "computer.command.results",
                            results=[
                                dict(cmd_id=item["cmd_id"], at=self.clock.now(), ok=False, error="postcondition_failed")
                            ],
                        )
                        if s.live:
                            refresh = 0
                        break
                    except verify.Unchanged as exc:
                        s("  REFUSED " + str(exc))
                        await self.send(
                            "computer.command.results",
                            results=[
                                dict(cmd_id=item["cmd_id"], at=self.clock.now(), ok=False, error="postcondition_failed")
                            ],
                        )
                        if s.live:
                            refresh = 0
                        break
                    except Exception as exc:
                        s("  REFUSED " + str(exc))
                        await self.send(
                            "computer.command.results",
                            results=[dict(cmd_id=item["cmd_id"], at=self.clock.now(), ok=False, error="input refused")],
                        )
                        raise
                    at = self._posted_at if self._posted_at is not None else self.clock.now()
                    await self.send(
                        "computer.command.results",
                        results=[dict(cmd_id=item["cmd_id"], at=at, ok=True, observed=observed)],
                    )
                    if s.live:
                        refresh = 0
            elif kind == "confirm.request":
                ok = await self.confirm(d)
                await self.send("confirm.reply", confirm_id=d["confirm_id"], approved=ok)
                if not ok:
                    s.stop.trigger("Action cancelled or original window unavailable.")
            elif kind == "ax.query":
                table = self.last_table or {}
                await self.send(
                    "ax.result",
                    query_id=d["query_id"],
                    elements=table.get("elements", []),
                    frame=table.get("frame", [0, 0]),
                )
            elif kind == "error":
                raise RuntimeError(d["message"])
            elif kind == "say":
                self.asked = True
                self.last_said = d["text"]
                s("say: " + d["text"])
            elif kind == "task.updated" and d.get("origin") == "user":
                self.seen = True
                if d["state"] == "stopped":
                    raise RuntimeError("Task interrupted.")
            elif kind == "computer.label.updated" and self.seen and d["label"] == "Listening":
                if self.pending_check:
                    if (
                        not s.recipe
                        and not s.target
                        and self._uncertain_kind == "transition"
                        and self.seq > self._uncertain_seq
                    ):
                        self._clear_uncertain()
                    else:
                        raise RuntimeError("Previous action could not be verified. Check the target.")
                if s.live and not self.mutations and not self.asked:
                    raise RuntimeError("No action was carried out. The model returned no usable steps.")
                if not s.live:
                    status = "done" if s.demo else "previewed" if s.mode == "dry-run" else "guided"
                elif self.music_side and self.mutations != 2:
                    raise RuntimeError("The requested layout was not completed.")
                elif not self.mutations or (self.asked and self.last_said.rstrip().endswith("?")):
                    status = "asked"
                else:
                    status = "done" if self.verified else "issued"
                s.result = SimpleNamespace(status=status, summary=self.last_said if status == "asked" else "")
                s("result: " + status + (" (input sent, outcome unverified)" if status == "issued" else ""))
                return 0
        return 1


async def run_client(s):
    token = take_owner_token() or secrets.token_hex(32)
    cfg = replace(s.cfg, decider="local", pointer="", review_clicks=False) if s.recipe else s.cfg
    hub = Hub(cfg, owner_token=token, owner_line=s.typed_line)
    async with AsyncExitStack() as resources:
        resources.push_async_callback(aclose_all)
        try:
            async with asyncio.timeout(s.cfg.max_seconds + 15):
                server = await resources.enter_async_context(
                    serve(hub.websocket, "127.0.0.1", 0, compression=None, max_size=17000000, close_timeout=1)
                )
                port = server.sockets[0].getsockname()[1]
                ws = await resources.enter_async_context(
                    connect(f"ws://127.0.0.1:{port}/v1/session", proxy=None, compression=None, close_timeout=1)
                )
                client = DesktopClient(s, ws)
                await client.begin(token, resources)
                return await client.listen()
        except Exception as exc:
            s.result = SimpleNamespace(status="stopped" if s.stop.stopped else "error")
            s("result: " + (str(exc) or "Task timed out. Check the app before retrying."))
            return 1

import ctypes as c
import hashlib
import json
import os
import secrets
import struct
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from pathlib import Path

import win32event
import win32gui as gui
import win32process

kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.restype = c.c_void_p


def identity(hwnd):
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    handle = c.c_void_p(kernel.OpenProcess(0x1000, False, pid))
    if not handle:
        raise RuntimeError("Cannot bind this process")
    try:
        times = [c.c_ulonglong() for _ in range(4)]
        path = c.create_unicode_buffer(32768)
        if not kernel.GetProcessTimes(
            handle, *(c.byref(t) for t in times)
        ) or not kernel.QueryFullProcessImageNameW(handle, 0, path, c.byref(c.c_ulong(len(path)))):
            raise RuntimeError("Window identity unavailable")
        return {"hwnd": hwnd, "pid": pid, "started": times[0].value}, path.value.lower()
    finally:
        kernel.CloseHandle(handle)


def excluded(app):
    name = Path(app).name.casefold().removesuffix(".exe")
    return name in {
        a.strip().casefold().removesuffix(".exe") for a in os.getenv("SKYFALL_NEVER_SHARE", "").split(",")
    }


def windows(include_minimized=False):
    result = {}

    def visit(h, _):
        if gui.IsWindowVisible(h) and gui.GetWindowText(h) and (include_minimized or not gui.IsIconic(h)):
            try:
                binding, app = identity(h)
                if binding["pid"] != os.getpid() and not excluded(app):
                    result[h] = (binding, app)
            except (OSError, RuntimeError):
                # Skip windows that close or deny access during enumeration.
                return True
        return True

    gui.EnumWindows(visit, None)
    return result


def executable():
    if getattr(sys, "frozen", False):
        path = Path(sys._MEIPASS) / "skyfall-surface.exe"
        from skyfall_manifest import SHA256

        if hashlib.sha256(path.read_bytes()).hexdigest() != SHA256:
            raise RuntimeError("Helper integrity check failed")
    else:
        path = Path(__file__).resolve().parents[3] / "clients/target/release/skyfall-surface.exe"
    return path


class Surface:
    input_guard = staticmethod(nullcontext)
    failure = None

    def __init__(self, *, watch_mouse=False):
        self.nonce = secrets.token_hex(16)
        self.seq = 0
        self.cancelled = threading.Event()
        name="Local\\SkyfallStop-"+self.nonce
        self.event=win32event.CreateEvent(None,True,False,name)
        args = [str(executable()), name]
        self.movement = None
        if watch_mouse:
            movement_name = "Local\\SkyfallMouse-" + self.nonce
            self.movement = win32event.CreateEvent(None, False, False, movement_name)
            args.append(movement_name)
        self.child = subprocess.Popen(
            args,
            stdin=-1,
            stdout=-1,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env={
                k: v
                for k, v in os.environ.items()
                if k
                in (
                    "SYSTEMROOT",
                    "WINDIR",
                    "TEMP",
                    "TMP",
                    "USERPROFILE",
                    "LOCALAPPDATA",
                    "APPDATA",
                    "PATH",
                    "SKYFALL_NEVER_SHARE",
                    "SKYFALL_REDACT_RECTS",
                    "SKYFALL_MASK_NUMBERS",
                    "SKYFALL_SCAN_TEXT",
                )
            },
        )
        threading.Thread(target=self.watch, daemon=True).start()

    def watch(self):
        last_esc = None
        was_down = False
        while not self.cancelled.wait(0.025):
            if self.child.poll() is not None:
                self._fail("Helper stopped unexpectedly")
                break
            down = bool(c.windll.user32.GetAsyncKeyState(27) & 0x8000)
            if down and not was_down:
                now = time.monotonic()
                if last_esc is not None and now - last_esc <= 0.6:
                    self.close()
                    break
                last_esc = now
            was_down = down

    def mouse_moved(self):
        return self.movement is not None and win32event.WaitForSingleObject(self.movement, 0) == 0

    def _fail(self, reason):
        if not self.cancelled.is_set():
            self.failure = reason
            self.close()

    def close(self):
        self.cancelled.set()
        win32event.SetEvent(self.event)
        try:self.child.wait(timeout=.18)
        except subprocess.TimeoutExpired:
            if self.child.poll() is None:self.child.kill()
        self.child.wait()

    def read(self):
        header = self.child.stdout.read(4)
        if len(header) != 4:
            raise RuntimeError("Helper stopped")
        length = struct.unpack("<I", header)[0]
        if length > 16777216:
            raise RuntimeError("Invalid frame size")
        data = self.child.stdout.read(length)
        if len(data) != length:
            raise RuntimeError("Incomplete observation")
        return data

    def ask(self, binding, op="observe", **fields):
        # Only retry a withheld observation. Never repeat a dispatched input.
        for attempt in range(3):
            try:
                return self._request(binding, op, **fields)
            except RuntimeError as error:
                if (
                    op != "observe"
                    or attempt == 2
                    or str(error) not in {"empty", "drift", "geometry"}
                    or identity(binding["hwnd"])[0] != binding
                ):
                    raise
                self.cancelled.wait(0.06 * (attempt + 1))
        raise RuntimeError("Observation failed")

    def _request(self, binding, op="observe", **fields):
        if self.cancelled.is_set():
            raise RuntimeError("Cancelled")
        next_seq = self.seq + 1
        raw = json.dumps(
            dict(v=2, seq=next_seq, session=self.nonce, op=op, **binding, **fields), ensure_ascii=False
        ).encode()
        if len(raw) > 65536:
            raise ValueError("Request too large")
        timer = threading.Timer(15, self._fail, args=("Helper timed out",))
        timer.start()
        try:
            # Commit the frame under the same lock as user updates. Never hold
            # it while waiting for the helper to execute or return an image.
            with self.input_guard() if op != "observe" else nullcontext():
                if self.cancelled.is_set():
                    raise RuntimeError("Cancelled")
                self.seq = next_seq
                self.child.stdin.write(struct.pack("<I", len(raw)) + raw)
                self.child.stdin.flush()
            info = json.loads(self.read())
            image = self.read()
            if info["seq"] != self.seq or info["session"] != self.nonce:
                raise RuntimeError("Session mismatch")
            if "error" in info:
                raise RuntimeError(info["error"])
            return dict(info, image=image, binding=binding.copy())
        finally:
            timer.cancel()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

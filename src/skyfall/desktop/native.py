"""Windows client for the native skyfall-surface child and verified launches.

The child only sees its inherited pipes. It has no Drive mode. Input outside
a bound Background target belongs to the guarded foreground executor.
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import NamedTuple

from ..act.focus import WindowsFrontApp
from ..open_links import link_error


class App(NamedTuple):
    pid: int
    born: int
    name: str


def surface_binary():
    if sys.platform != "win32":
        return None
    base = Path(__file__).resolve()
    for folder in (
        Path(sys.executable).parent,
        Path(sys.executable).parent.parent.parent / "bin",
        base.parents[3] / ".tools",
        base.parents[3] / "clients" / "target" / "release",
    ):
        candidate = folder / "skyfall-surface.exe"
        if candidate.is_file():
            return candidate
    return None


def apps():
    path = surface_binary()
    if path is None:
        return []
    result = subprocess.run(
        [str(path), "list"], capture_output=True, check=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW
    )
    found = []
    for record in result.stdout.decode().splitlines():
        pid, born, name = record.split("\t", 2)
        if int(pid) != os.getpid():
            found.append(App(int(pid), int(born), name))
    return sorted(found, key=lambda a: a.name.casefold())


def parse_firewall(regions: str = "", apps: str = "", scan: bool = False) -> dict[str, str]:
    """Validate client privacy firewall rules identically to clients/core/src/firewall.rs."""
    out: dict[str, str] = {}
    cleaned_apps: list[str] = []
    if apps.strip():
        for name in apps.split(","):
            clean = name.strip().lower()
            if not clean or "\\" in clean or "/" in clean:
                raise ValueError("expected executable names")
            cleaned_apps.append(clean)
        out["SKYFALL_NEVER_SHARE"] = ",".join(cleaned_apps)
    cleaned_rects: list[str] = []
    if regions.strip():
        for value in regions.split(";"):
            parts = [s.strip() for s in value.split(",")]
            if len(parts) != 4:
                raise ValueError("invalid redact region")
            try:
                nums = [int(p) for p in parts]
            except ValueError as exc:
                raise ValueError("invalid redact region") from exc
            if any(not -(2**31) <= n <= 2**31 - 1 for n in nums):
                raise ValueError("invalid redact region")
            if nums[2] <= 0 or nums[3] <= 0:
                raise ValueError("invalid redact dimensions")
            cleaned_rects.append(",".join(str(n) for n in nums))
        out["SKYFALL_REDACT_RECTS"] = ";".join(cleaned_rects)
    if scan:
        out["SKYFALL_SCAN_TEXT"] = "1"
    return out


def surface_environment(privacy):
    """Keep the capture helper isolated and combine both sources of restrictions."""
    allowed = {"SYSTEMROOT", "WINDIR", "USERPROFILE", "TEMP", "TMP", "LOCALAPPDATA"}
    separators = {"SKYFALL_NEVER_SHARE": ",", "SKYFALL_REDACT_RECTS": ";"}
    scan = "SKYFALL_SCAN_TEXT"
    rules = privacy or {}
    if rules.keys() - separators.keys() - {scan}:
        raise ValueError("Unknown privacy setting")
    allowed.update(separators, {scan})
    env = {k.upper(): v for k, v in os.environ.items() if k.upper() in allowed}
    for key, separator in separators.items():
        if value := rules.get(key):
            env[key] = separator.join(filter(None, (env.get(key), value)))
    flags = (env.get(scan, ""), rules.get(scan, ""))
    if any(flag not in ("", "0", "1") for flag in flags):
        raise ValueError("Invalid text scan option")
    if "1" in flags:
        env[scan] = "1"
    return env


class Surface:
    def __init__(self, process):
        self.process = process
        self.lock = asyncio.Lock()

    @classmethod
    async def start(cls, screen, target, background, *, privacy=None):
        path = surface_binary()
        if not path:
            raise RuntimeError("Install the Skyfall Windows client to use app capture.")
        if background and target is None:
            raise ValueError("Background needs a selected app.")
        args = [
            str(path),
            # Older helpers reject this mode instead of silently omitting full-screen masks.
            "background" if background else ("preview" if target else "protected-screen"),
            *map(str, (screen.x, screen.y, screen.width_pt, screen.height_pt)),
        ]
        if target:
            args.extend([str(target.pid), str(target.born)])
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=-1,
            stdout=-1,
            stderr=-1,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=surface_environment(privacy),
        )
        return cls(proc)

    async def exchange(self, event=None):
        # Cold WGC startup and a large UIA privacy scan can take several
        # seconds. Never retry an input or extend its acknowledgement limit.
        async with self.lock, asyncio.timeout(20 if event is None else 8):
            raw = b"capture" if event is None else json.dumps(event, allow_nan=False).encode()
            self.process.stdin.write(raw + b"\n")
            await self.process.stdin.drain()
            packets = []
            read = self.process.stdout.readexactly
            try:
                while True:
                    kind = (await read(1))[0]
                    if kind == 0:
                        return packets
                    size = int.from_bytes(await read(4), "big")
                    if kind not in (1, 2) or size > 16000000:
                        raise ValueError("Invalid native frame")
                    data = await read(size)
                    packets.append(data if kind == 2 else json.loads(data))
            except asyncio.IncompleteReadError:
                error = (await self.process.stderr.read(512)).decode(errors="replace").strip()
                raise RuntimeError(error or "The capture client stopped.") from None

    async def close(self):
        self.process.stdin.close()
        try:
            async with asyncio.timeout(1):
                await self.process.wait()
        except TimeoutError:
            self.process.kill()
            await self.process.wait()


def process_path(pid):
    t = ctypes.wintypes

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.restype = t.HANDLE
    handle = api.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = t.DWORD(len(path))
        if api.QueryFullProcessImageNameW(t.HANDLE(handle), 0, path, ctypes.byref(size)):
            return Path(path.value)
    finally:
        api.CloseHandle(t.HANDLE(handle))
    return None


def foreground():
    token = WindowsFrontApp().front_pid()
    return token, process_path(token & 0xFFFFFFFF) if token else None


def editor_text(token):
    """Read only a focused Notepad editor. A missing or ambiguous control is unknown."""
    t = ctypes.wintypes
    import win32gui
    import win32process

    if not token or token != WindowsFrontApp().front_pid():
        return None
    pid = token & 0xFFFFFFFF
    image = process_path(pid)
    if image is None or image.name.casefold() != "notepad.exe":
        return None
    editors = []

    def inspect(hwnd, _):
        if (
            win32gui.IsWindowVisible(hwnd)
            and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
            and win32gui.GetClassName(hwnd).casefold() in {"edit", "richeditd2dpt", "richedit50w"}
        ):
            editors.append(hwnd)

    win32gui.EnumChildWindows(token >> 32, inspect, None)
    if len(editors) != 1:
        return None
    field = editors[0]
    buf = ctypes.create_unicode_buffer(2049)
    copied = ctypes.c_size_t()
    api = ctypes.windll.user32
    if not api.SendMessageTimeoutW(t.HWND(field), 13, len(buf), ctypes.byref(buf), 2, 200, ctypes.byref(copied)):
        return None
    if copied.value >= len(buf) - 1 or WindowsFrontApp().front_pid() != token:
        return None
    return buf.value


def launch_spec(name):
    """Resolve only fixed trusted executable locations. No shell or PATH search."""
    from urllib.parse import urlsplit
    import win32api
    from ..instant import WINDOWS_SITES

    key = name.strip().casefold().removesuffix(".exe")
    system = Path(win32api.GetSystemDirectory())
    known = {
        "note pad": "notepad.exe",
        "notepad": "notepad.exe",
        "calculator": "calc.exe",
        "calc": "calc.exe",
        "paint": "mspaint.exe",
    }
    if key in known:
        return [str(system / known[key])], {
            "calc.exe": {"calculatorapp.exe", "calc.exe", "applicationframehost.exe"}
        }.get(known[key], {known[key]})
    name = WINDOWS_SITES.get(key, name)
    url = urlsplit(name)
    web = url.scheme in {"https", "http"} and bool(url.hostname) and not link_error(name)
    # Do not pass arbitrary app names, arguments or protocols to a shell.
    apps = [
        ({"chrome", "google chrome", "googlechrome"}, "Google/Chrome/Application/chrome.exe", True),
        ({"edge", "microsoft edge", "msedge"}, "Microsoft/Edge/Application/msedge.exe", True),
        ({"firefox", "mozilla firefox"}, "Mozilla Firefox/firefox.exe", True),
        ({"brave", "brave browser"}, "BraveSoftware/Brave-Browser/Application/brave.exe", True),
        ({"vs code", "vscode", "visual studio code", "code"}, "Microsoft VS Code/Code.exe", False),
        ({"antigravity", "anti-gravity", "anti gravity", "google antigravity"}, "Antigravity/Antigravity.exe", False),
        ({"spotify"}, "Spotify/Spotify.exe", False),
    ]
    for aliases, relative, browser in apps:
        if not (web and browser) and key not in aliases:
            continue
        for folder in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "APPDATA"):
            root = os.environ.get(folder)
            if not root or not Path(root).is_absolute():
                continue
            if folder == "APPDATA" and key != "spotify":
                continue
            path = Path(root) / relative
            if not browser and key != "spotify" and folder == "LOCALAPPDATA":
                path = Path(root) / "Programs" / relative
            if path.is_file():
                return [str(path), *([name] if web else [])], {path.name.casefold()}
    if web:
        raise RuntimeError("No supported browser found. Install Chrome, Edge, Firefox or Brave.")
    raise RuntimeError("No verified installation found for that app. Open it manually and try again.")


def _calculator_frame(token):
    """A shared ApplicationFrameHost window alone is not proof of Calculator."""
    import win32gui
    import win32process

    children = set()

    def inspect(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            children.add(win32process.GetWindowThreadProcessId(hwnd)[1])
        return True

    win32gui.EnumChildWindows(token >> 32, inspect, None)
    return any((path := process_path(pid)) and path.name.casefold() == "calculatorapp.exe" for pid in children)


async def launch(name, stop):
    argv, expected = launch_spec(name)
    if stop.stopped:
        raise RuntimeError("Stopped before launch.")
    subprocess.Popen(argv, close_fds=True, shell=False, cwd=str(Path(argv[0]).parent))
    # A cold browser can take longer than an already-running desktop app.
    # Keep the check within the wire's 30-second command deadline.
    until = time.monotonic() + (20 if name.startswith(("https://", "http://")) else 7)
    while not stop.stopped and time.monotonic() < until:
        await asyncio.sleep(0.08)
        token, path = foreground()
        if token and path and path.name.lower() in expected:
            if path.name.lower() == "applicationframehost.exe" and not _calculator_frame(token):
                continue
            if (
                path.name.lower() not in {"calculatorapp.exe", "applicationframehost.exe", "mspaint.exe", "notepad.exe"}
                and path.resolve() != Path(argv[0]).resolve()
            ):
                continue
            await asyncio.sleep(0.35)
            if not stop.stopped and foreground()[0] == token:
                return token, path.stem
    raise RuntimeError("Could not verify the app in the foreground. No keys were sent.")


def opposite(side):
    return {"left": "right", "right": "left"}[side]


def half_rect(work, side):
    left, top, right, bottom = work
    mid = (left + right) // 2
    return {"left": (left, top, mid, bottom), "right": (mid, top, right, bottom)}[side]


def _placement(token, screen, side):
    import win32api
    import win32gui
    import win32process

    hwnd = token >> 32
    if not win32gui.IsWindow(hwnd) or win32process.GetWindowThreadProcessId(hwnd)[1] != token & 0xFFFFFFFF:
        raise RuntimeError("The launched window changed. Layout stopped.")
    bounds = (int(screen.x), int(screen.y), int(screen.x + screen.width_pt), int(screen.y + screen.height_pt))
    monitor = win32api.GetMonitorInfo(win32api.MonitorFromPoint(bounds[:2], 0))
    if monitor["Monitor"] != bounds:
        raise RuntimeError("Display changed. Select the display again.")
    return hwnd, half_rect(monitor["Work"], side)


def check_placement(token, screen, side):
    import win32gui

    hwnd, expected = _placement(token, screen, side)
    if any(abs(a - b) > 10 for a, b in zip(win32gui.GetWindowRect(hwnd), expected)):
        raise RuntimeError(f"The window did not fit the {side} half of the display.")


async def place_window(token, screen, side, stop):
    import win32con
    import win32gui

    hwnd, (x, y, right, bottom) = _placement(token, screen, side)
    if stop.stopped or foreground()[0] != token:
        raise RuntimeError("Focus changed before layout. Stopped.")
    if win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMAXIMIZED:
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        await asyncio.sleep(0.2)
    if stop.stopped or foreground()[0] != token:
        raise RuntimeError("Focus changed before layout. Stopped.")
    win32gui.SetWindowPos(hwnd, 0, x, y, right - x, bottom - y, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
    await asyncio.sleep(0.25)
    check_placement(token, screen, side)


def focused_control(token):
    """Return the focus handle and screen-space caret (or control) bounds, never its text."""
    t = ctypes.wintypes
    import win32gui
    import win32process

    class GuiInfo(ctypes.Structure):
        _fields_ = (
            [("size", t.DWORD), ("flags", t.DWORD)]
            + [(k, t.HWND) for k in ("active", "focus", "capture", "menu", "move", "caret")]
            + [("rect", t.RECT)]
        )

    info = GuiInfo()
    info.size = ctypes.sizeof(info)
    if not token or not ctypes.windll.user32.GetGUIThreadInfo(0, ctypes.byref(info)) or info.active != token >> 32:
        raise RuntimeError("Foreground window changed. Stopped.")
    hwnd = info.focus or info.active
    pid = token & 0xFFFFFFFF
    root = token >> 32
    if win32process.GetWindowThreadProcessId(hwnd)[1] != pid and not win32gui.IsChild(root, hwnd):
        raise RuntimeError("Unknown focused process. Stopped.")
    if info.caret == hwnd:
        x, y = win32gui.ClientToScreen(hwnd, (info.rect.left, info.rect.top))
        return hwnd, (x, y, x + 1, y + 1)
    return hwnd, win32gui.GetWindowRect(hwnd)

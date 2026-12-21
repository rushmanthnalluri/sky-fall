import contextlib
import ctypes as c
import os
import threading
import time
import winreg
from pathlib import Path

import pythoncom
import pywintypes
import win32api
import win32com.client
import win32con
import win32gui as gui
import win32process

from skyfall.runtime.surface import identity

_DISCOVER_TTL = 60.0
_CACHE = {"at": 0.0, "entries": None, "gen": 0}
_CACHE_LOCK = threading.Lock()


def invalidate():
    with _CACHE_LOCK:
        _CACHE["at"] = 0.0
        _CACHE["entries"] = None
        _CACHE["gen"] += 1


def discover(refresh=False):
    now = time.monotonic()
    with _CACHE_LOCK:
        cached_at = _CACHE["at"]
        cached = _CACHE["entries"]
        gen = _CACHE["gen"]
        if not refresh and cached is not None and now - cached_at < _DISCOVER_TTL:
            return dict(cached)
    result = {}
    for root in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(root)
        if not base:
            continue
        programs = Path(base) / "Microsoft/Windows/Start Menu/Programs"
        try:
            if not programs.is_dir():
                continue
            for link in programs.rglob("*.lnk"):
                result[(link.stem, str(link))] = "link"
        except OSError:
            continue
    for hive in [winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE]:
        for view in [winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY]:
            try:
                with winreg.OpenKey(
                    hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths", 0, view | winreg.KEY_READ
                ) as key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            name = winreg.EnumKey(key, i)
                            raw = os.path.expandvars(winreg.QueryValue(key, name).strip('"'))
                            if raw.startswith("\\\\"):
                                continue
                            path = Path(raw)
                            if (
                                path.suffix.lower() == ".exe"
                                and path.is_absolute()
                                and not str(path).startswith("\\\\")
                                and path.is_file()
                            ):
                                result[(path.stem, str(path))] = "exe"
                        except OSError:
                            continue
            except OSError:
                continue
    initialized = False
    try:
        pythoncom.CoInitialize()
        initialized = True
        with contextlib.suppress(OSError, AttributeError, pywintypes.com_error):
            folder = win32com.client.Dispatch("Shell.Application").NameSpace("shell:AppsFolder")
            if folder is not None:
                for item in folder.Items():
                    item_path = getattr(item, "Path", None)
                    if item_path and "!" in item_path:
                        result[(item.Name, item_path)] = "packaged"
    finally:
        if initialized:
            pythoncom.CoUninitialize()
    with _CACHE_LOCK:
        if _CACHE["gen"] == gen:
            _CACHE["at"] = time.monotonic()
            _CACHE["entries"] = dict(result)
    return result


def launch(entry, kind=None):
    if kind is None:
        kind = discover()[entry]
    os.startfile("shell:AppsFolder\\" + entry[1] if kind == "packaged" else entry[1])


def activate(binding):
    h = binding["hwnd"]
    if identity(h)[0] != binding:
        raise RuntimeError("App restarted")
    if gui.IsIconic(h):
        gui.ShowWindow(h, win32con.SW_RESTORE)
    if gui.GetForegroundWindow() != h:
        fg = gui.GetForegroundWindow()
        u = c.windll.user32
        cur_tid = win32api.GetCurrentThreadId()
        fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
        t_tid = win32process.GetWindowThreadProcessId(h)[0]
        attached_fg = bool(fg_tid and fg_tid != cur_tid and u.AttachThreadInput(cur_tid, fg_tid, True))
        attached_t = bool(t_tid and t_tid != cur_tid and t_tid != fg_tid and u.AttachThreadInput(cur_tid, t_tid, True))
        try:
            gui.BringWindowToTop(h)
            gui.SetForegroundWindow(h)
        except pywintypes.error as exc:
            raise RuntimeError("Windows refused activation") from exc
        finally:
            if attached_t:
                u.AttachThreadInput(cur_tid, t_tid, False)
            if attached_fg:
                u.AttachThreadInput(cur_tid, fg_tid, False)
    # SetForegroundWindow can finish asynchronously across input queues.
    for _ in range(25):
        if gui.GetForegroundWindow() == h and identity(h)[0] == binding:
            return
        time.sleep(0.04)
    raise RuntimeError("Select the target window to continue")


def window_state(binding, action):
    h = binding["hwnd"]
    if identity(h)[0] != binding:
        raise RuntimeError("App restarted")
    if action == "minimize":
        gui.ShowWindow(h, win32con.SW_MINIMIZE)
    elif action == "maximize":
        gui.ShowWindow(h, win32con.SW_MAXIMIZE)
    elif action == "restore":
        gui.ShowWindow(h, win32con.SW_RESTORE)
    elif action == "close":
        gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
    else:
        raise ValueError(f"Unknown window action: {action}")


def visible_bounds(h):
    rect = (c.c_long * 4)()
    if c.windll.dwmapi.DwmGetWindowAttribute(c.c_void_p(h), 9, c.byref(rect), 16) != 0:
        raise RuntimeError("DWM bounds unavailable")
    return tuple(rect)


def tile(binding, side):
    activate(binding)
    h = binding["hwnd"]
    l, t, r, b = win32api.GetMonitorInfo(win32api.MonitorFromWindow(h, 2))["Work"]
    mid = (l + r) // 2
    if side == "left":
        r = mid
    elif side == "right":
        l = mid
    else:
        raise ValueError("Unknown zone")
    if gui.GetWindowPlacement(h)[1] == win32con.SW_SHOWMAXIMIZED:
        gui.ShowWindow(h, win32con.SW_RESTORE)
    activate(binding)
    target = (l, t, r, b)
    tolerance = max(3, round(4 * c.windll.user32.GetDpiForWindow(c.c_void_p(h)) / 96))

    def matches():
        return max(abs(a - b) for a, b in zip(visible_bounds(h), target, strict=True)) <= tolerance

    if matches():
        raise RuntimeError("Already in this position")
    outer = gui.GetWindowRect(h)
    x, y, end, bottom = [a + o - v for a, o, v in zip(target, outer, visible_bounds(h), strict=True)]
    gui.SetWindowPos(h, 0, x, y, end - x, bottom - y, win32con.SWP_NOZORDER)
    deadline = time.monotonic() + 2
    stable = 0
    while time.monotonic() < deadline:
        if identity(h)[0] != binding or gui.GetForegroundWindow() != h:
            raise RuntimeError("Target changed during resize")
        stable = stable + 1 if matches() else 0
        if stable >= 2:
            return
        time.sleep(0.04)
    raise RuntimeError(f"App rejected bounds {visible_bounds(h)} expected {target}")

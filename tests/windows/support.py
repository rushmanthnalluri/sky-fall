import ctypes
import time

import win32api
import win32gui as gui
import win32process


def foreground(h):
    # Only the test process requests activation of disposable test windows.
    if gui.GetForegroundWindow() == h:
        return True
    u = ctypes.windll.user32
    fg = gui.GetForegroundWindow()
    cur_tid = win32api.GetCurrentThreadId()
    fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    t_tid = win32process.GetWindowThreadProcessId(h)[0]
    attached_fg = bool(fg_tid and fg_tid != cur_tid and u.AttachThreadInput(cur_tid, fg_tid, True))
    attached_t = bool(t_tid and t_tid != cur_tid and t_tid != fg_tid and u.AttachThreadInput(cur_tid, t_tid, True))
    try:
        u.BringWindowToTop(h)
        u.SetForegroundWindow(h)
    except (OSError, ctypes.ArgumentError):
        return False
    finally:
        if attached_t:
            u.AttachThreadInput(cur_tid, t_tid, False)
        if attached_fg:
            u.AttachThreadInput(cur_tid, fg_tid, False)
    time.sleep(0.25)
    return gui.GetForegroundWindow() == h

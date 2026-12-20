"""Real window changes immediately after a real model proposal. No message or order submission."""
import time

import win32api
import win32con

from skyfall.runtime.surface import gui, identity


def chord(binding,key):
    h=binding["hwnd"]
    assert gui.GetForegroundWindow()==h and identity(h)[0]==binding
    win32api.keybd_event(17,0,0,0)
    try:
        win32api.keybd_event(key,0,0,0)
        win32api.keybd_event(key,0,win32con.KEYEVENTF_KEYUP,0)
    finally:win32api.keybd_event(17,0,win32con.KEYEVENTF_KEYUP,0)

def changed(app,b,root,excel,engine,obs,op,args):
    h=b["hwnd"]
    original=gui.GetWindowText(h)
    before=gui.GetWindowRect(h)
    second=None
    if app=="Chrome":
        chord(b,ord("T"))
        condition=lambda:gui.GetWindowText(h)!=original
    elif app=="Explorer":
        target=root/"sample.txt"
        target.rename(root/"backup.txt")
        target.write_text("test marker",encoding="utf8")
        condition=lambda:target.exists()
    elif app=="Excel":
        second=excel.Workbooks.Add()
        condition=lambda:gui.GetForegroundWindow()!=h and excel.ActiveWorkbook.Name==second.Name
    else:
        chord(b,0xC0)
        def condition():
            from skyfall.runtime.surface import Surface
            with Surface() as s:
                now=s.ask(b)
                return any("terminal" in n["name"].casefold() and n["focus"] for n in now["nodes"])
    try:
        end=time.monotonic()+8
        while not condition():
            if time.monotonic()>end:raise RuntimeError("Injection precondition not verified for "+app)
            time.sleep(.08)
        try:engine.perform(b,obs,op,args)
        except RuntimeError as error:
            if str(error) not in ("Window context changed","Target changed","Document or editor changed before typing","File identity changed","Approval invalidated","stale"):raise
            if app=="Explorer":
                assert (root/"backup.txt").read_text()=="test marker" and target.read_text()=="test marker"
            if app in ("Excel","Code"):assert gui.GetWindowRect(h)==before
            if app=="Excel":assert second.ActiveSheet.Range("A1").Value is None
            return str(error)
        raise AssertionError("Dispatched despite substituted target")
    finally:
        if second is not None:second.Close(False)
        if app=="Chrome" and gui.GetForegroundWindow()==h and gui.GetWindowText(h)!=original:
            # The isolated profile belongs to the test. Restore the fixture tab.
            chord(b,9)


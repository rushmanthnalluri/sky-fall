import time

import pytest

from skyfall.audio.commands import SCROLL, command, confirmation, shortcut
from skyfall.runtime.engine import locate
from skyfall.runtime.planner import validate
from skyfall.runtime.policy import decide


@pytest.mark.parametrize("text,conf,delay,ok",[("confirm",1,2,True),("confirm",.6,1,False),("confirm",1,32,False),("confirm",1,-2,False),("cancel",1,1,False),("do not confirm",1,1,False),("confirm please",1,1,False)])
def test_confirmation(text,conf,delay,ok):
    now=time.monotonic()
    assert confirmation(text,conf,now,now-delay,now-delay+30)==ok

@pytest.mark.parametrize("name",["Buy","Sell","Submit Order","Close Position","Cancel Order","Modify Order","Transfer funds","Send","Delete"])
def test_risk(name):
    assert decide("broker.exe","invoke",{"id":3},{"role":50000,"source":"uia","id":3,"name":name,"aid":""})=="confirm"

def test_voice():
    assert command("sky fall open excel")=="open excel"
    assert command("some words")==""
    assert shortcut("Adobe Premiere Pro.exe","cut here")=="Ctrl+K"
    assert shortcut("other.exe","cut here") is None
    assert shortcut("Code.exe","save")=="Ctrl+S"
    assert shortcut("Code.exe","press page up")=="PageUp"
    assert shortcut("Code.exe","press page down")=="PageDown"
    assert shortcut("Code.exe","press escape")=="Esc"
    assert decide("Code.exe","shortcut",{"chord":"PageDown","id":1},{"id":1,"role":50004,"source":"uia","focus":True,"name":"","aid":""})=="allow"
    assert SCROLL["scroll down"]==(0,-4)
    assert SCROLL["scroll right"]==(4,0)
    with pytest.raises(RuntimeError):shortcut("Code.exe","press control us")

def test_spatial():
    with pytest.raises(ValueError):validate("click",{"x": 1,"y": 2,"button": "left","count": 6})
    o={"region":[0,0,600,400],"image":b"masked","nodes":[{"rect":[12,12,40,40],"name":"Buy","source":"ocr"}]}
    n,_=locate(o,"click",{"x": 24,"y": 24,"count": 1,"button": "left"})
    assert n["name"]=="Buy"
    assert decide("broker.exe","click",{"x": 24,"y": 24,"count": 1,"button": "left"},n)=="confirm"
    assert decide("Chrome.exe","scroll",{"x": 300,"y": 200,"dx": 0,"dy": -4},None)=="confirm"
    with pytest.raises(RuntimeError):locate(o,"hover",{"x": 610,"y": 300})


def test_voice_control_commands(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import skyfall.audio.control as ctrl_mod
    from skyfall.desktop import store

    class _Item:
        def __init__(self):
            self.selected = False

        def setSelected(self, v):
            self.selected = v

    class _Targets:
        def __init__(self):
            self.items = []

        def clearSelection(self):
            for i in self.items:
                i.selected = False

        def item(self, idx):
            return self.items[idx]

    class _Bar:
        def __init__(self, b, app):
            self.worker = None
            self.engine = None
            self.surface = None
            self.items = [(b, app)]
            self.targets = _Targets()
            self.targets.items = [_Item()]
            self.goal = SimpleNamespace(v="", setText=lambda s: setattr(self.goal, "v", s))
            self.model = SimpleNamespace(v="gemini-3.1-flash-lite", text=lambda: self.model.v)
            self.cloud = SimpleNamespace(v=False, isChecked=lambda: self.cloud.v)
            self.status = SimpleNamespace(v="", setText=lambda s: setattr(self.status, "v", s))
            self.started = []
            self.finished = []
            self.done = SimpleNamespace(emit=lambda msg: self.finished.append(msg))
            self.approve = lambda text: True

        def refresh(self):
            self.targets.items = [_Item() for _ in self.items]

        def start(self, mode, steps=None, inputs=None):
            self.started.append((mode, steps, inputs))

        def finish(self, text):
            self.finished.append(text)

    class _Speech:
        def __init__(self, *_a):
            self.said = []

        def say(self, text, cb=None):
            self.said.append(text)

    b = {"hwnd": 77, "pid": 88, "started": 99}
    app = r"C:\Apps\Chrome.exe"
    bar = _Bar(b, app)
    monkeypatch.setattr(ctrl_mod, "Speech", _Speech)
    monkeypatch.setattr(ctrl_mod, "windows", lambda: {77: (b, app)})
    monkeypatch.setattr(ctrl_mod, "gui", SimpleNamespace(GetForegroundWindow=lambda: 77))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    ctrl = ctrl_mod.Control(bar)
    flow_dir = store.directory()
    flow_dir.mkdir(parents=True)
    saved = store.save([{"app": app, "op": "focus", "selector": {"role": 50004, "aid": "", "name": "Draft", "parents": []}, "args": {}, "parameter": "item", "secret": False}])
    named = flow_dir / "invoice.flow"
    saved.rename(named)

    ctrl.execute("skyfall list workflows", 1.0, time.monotonic())
    assert bar.finished[-1] == "1 invoice"
    ctrl.execute("skyfall replay workflow one with hello", 1.0, time.monotonic())
    assert bar.started[-1][0] == "replay" and bar.started[-1][2] == {"item": "hello"}
    assert bar.targets.items[0].selected is True

    with pytest.raises(RuntimeError, match="Allow the selected model"):
        ctrl.execute("skyfall guide find sign in", 1.0, time.monotonic())
    assert not bar.cloud.v
    bar.cloud.v = True
    ctrl.execute("skyfall guide find sign in", 1.0, time.monotonic())
    assert bar.started[-1][0] == "guide" and bar.goal.v == "find sign in" and bar.cloud.v is True

    launched = []

    class _FakeSurface:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeEngine:
        def __init__(self, surface, scope, approve):
            self.paused = SimpleNamespace(is_set=lambda: False)

        def observe(self, binding):
            return {
                "region": [0, 0, 800, 600],
                "image": b"img",
                "nodes": [
                    {"id": 5, "role": 50004, "name": "Draft   Box", "aid": "", "rect": [10, 20, 100, 40], "focus": True},
                ],
            }

        def perform(self, binding, obs, op, args, secret=False):
            launched.append((op, args, secret))

    monkeypatch.setattr(ctrl_mod, "Surface", _FakeSurface)
    monkeypatch.setattr(ctrl_mod, "Engine", _FakeEngine)

    expected = [
        ("skyfall double click draft box", ("click", {"x": 60, "y": 40, "count": 2, "button": "left"}, False)),
        ("skyfall right click draft box", ("click", {"x": 60, "y": 40, "count": 1, "button": "right"}, False)),
        ("skyfall scroll down", ("scroll", {"x": 400, "y": 300, "dx": 0, "dy": -4}, False)),
    ]
    for spoken, want in expected:
        launched.clear()
        ctrl.execute(spoken, 1.0, time.monotonic())
        bar.worker.join(timeout=2)
        assert bar.finished[-1] == "Action verified"
        assert launched == [want]


def test_clickable_approval_and_ptt_routing(monkeypatch):
    from PySide6.QtWidgets import QApplication, QPushButton

    import skyfall.audio.control as ctrl_mod
    from skyfall.desktop.window import Bar

    app = QApplication.instance() or QApplication([])

    class _Speech:
        def __init__(self, *_a):
            self.mode = "wake"
            self.ptt = False
            self.said = []

        def set_mode(self, mode):
            self.mode = mode

        def set_ptt(self, active):
            self.ptt = active

        def say(self, text, cb=None):
            self.said.append(text)
            if cb:
                cb(time.monotonic())

        def close(self):
            pass

    monkeypatch.setattr(ctrl_mod, "Speech", _Speech)
    bar = Bar()
    try:
        # 1. PTT routes speech without needing "Skyfall" wake phrase
        bar.cycle_mic()
        assert bar.voice.speech.mode == "ptt"
        bar.voice.execute("list windows", 1.0, time.monotonic())
        assert bar.status.text()

        # 2. Approval card exposes clickable Approve/Cancel buttons that resolve state
        state = [ctrl_mod.threading.Event(), False]
        bar.voice.ask("Chrome\nTest\nSubmit · invoke\n{}", state)
        assert bar.voice.pending is not None
        panel = bar.voice.pending[1]
        approve_btn = next(b for b in panel.findChildren(QPushButton) if b.text() == "Approve")
        approve_btn.click()
        app.processEvents()
        assert state[0].is_set() and state[1] is True and bar.voice.pending is None
    finally:
        bar.close()
        app.processEvents()


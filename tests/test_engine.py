import json

import pytest

from skyfall.desktop import store
from skyfall.runtime.planner import validate
from skyfall.runtime.policy import decide
from skyfall.workflows.steps import record, resolve


def node(**changes):
    return dict(
        {
            "id": 8,
            "source": "uia",
            "name": "Draft",
            "aid": "draft",
            "role": 50004,
            "focus": True,
            "parent": 0,
        },
        **changes,
    )


@pytest.mark.parametrize(
    "op,args",
    [
        ("click", {"x": 10}),
        ("focus", {"id": True}),
        ("focus", {"id": 0}),
        ("set_text", {"id": 1, "text": "ok", "approved": True}),
        ("set_text", {"id": 2, "text": "abc" * 4096}),
    ],
)
def test_invalid_tool(op, args):
    with pytest.raises(ValueError):
        validate(op, args)


@pytest.mark.parametrize(
    "app,role,result",
    [
        ("Slack.exe", 50004, "confirm"),
        ("EXCEL.EXE", 50029, "allow"),
        ("unknown.exe", 50004, "deny"),
        ("powershell.exe", 50004, "deny"),
    ],
)
def test_context(app, role, result):
    assert decide(app, "shortcut", {"id": 8, "chord": "Enter"}, node(role=role)) == result


def test_excel_enter_and_formula_gate():
    assert decide("EXCEL.EXE", "shortcut", {"id": 8, "chord": "Enter"}, node(role=50004, aid="FormulaBar")) == "allow"
    assert decide("EXCEL.EXE", "shortcut", {"id": 8, "chord": "Enter"}, node(role=50004, aid="1001")) == "allow"
    assert decide("EXCEL.EXE", "set_text", {"id": 8, "text": "=SUM(A1:A3)"}, node(role=50004, aid="FormulaBar")) == "confirm"


def test_verify_structural_shortcut_and_caret_noop(monkeypatch):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage

    import skyfall.desktop.verify as verify_mod

    def png(color):
        img = QImage(100, 60, QImage.Format_RGB32)
        img.fill(QColor(color))
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        return bytes(buf.data())

    pre_img = png("#112233")
    post_img = png("#224466")
    root_node = {"id": 1, "role": 50032, "aid": "", "name": "scratch.txt - Code", "rect": [0, 0, 100, 60], "focus": True, "source": "uia"}
    find_node = {"id": 5, "role": 50004, "aid": "", "name": "Find", "rect": [10, 10, 40, 20], "focus": True, "source": "uia"}
    ocr_before = {"id": 0, "role": 0, "aid": "", "name": "A1", "rect": [12, 12, 20, 10], "focus": False, "source": "ocr"}
    ocr_after = {"id": 0, "role": 0, "aid": "", "name": "2", "rect": [12, 12, 20, 10], "focus": False, "source": "ocr"}

    monkeypatch.setattr(verify_mod, "guard", lambda _b: None)

    class _Surf:
        def __init__(self, post):
            self.post = post

        def ask(self, _b):
            return self.post

    b = {"hwnd": 1, "pid": 1, "started": 1}
    # 1. Container shortcut changing focused descendant passes
    pre = {"region": [0, 0, 100, 60], "stamp": 10, "image": pre_img, "nodes": [root_node]}
    post = {"region": [0, 0, 100, 60], "stamp": 11, "image": post_img, "nodes": [root_node, find_node]}
    assert verify_mod.verify(_Surf(post), b, pre, root_node, "shortcut")["stamp"] == 11

    # 2. Blinking caret in an Edit box (only pixels changed, identical nodes/focus) fails
    import itertools

    edit_node = {"id": 5, "role": 50004, "aid": "", "name": "Draft", "rect": [0, 0, 100, 60], "focus": True, "source": "uia"}
    edit_pre = {"region": [0, 0, 100, 60], "stamp": 20, "image": pre_img, "nodes": [edit_node]}
    edit_noop = {"region": [0, 0, 100, 60], "stamp": 21, "image": post_img, "nodes": [edit_node]}
    monkeypatch.setattr(verify_mod.time, "monotonic", itertools.chain([0.0, 0.5], itertools.repeat(4.0)).__next__)
    monkeypatch.setattr(verify_mod.time, "sleep", lambda _s: None)
    with pytest.raises(RuntimeError, match="No verified change"):
        verify_mod.verify(_Surf(edit_noop), b, edit_pre, edit_node, "shortcut")

    # 3. OCR change inside Edit rect verifies set_text on ValuePattern-less controls (e.g. Excel FormulaBar)
    monkeypatch.setattr(verify_mod.time, "monotonic", itertools.repeat(0.0).__next__)
    fb = {"id": 9, "role": 50004, "aid": "FormulaBar", "name": "Formula Bar", "rect": [10, 10, 80, 40], "focus": True, "source": "uia"}
    pre_fb = {"region": [0, 0, 100, 60], "stamp": 50, "image": pre_img, "nodes": [fb, ocr_before]}
    post_fb = {"region": [0, 0, 100, 60], "stamp": 50, "image": post_img, "nodes": [fb, ocr_after]}
    assert verify_mod.verify(_Surf(post_fb), b, pre_fb, fb, "set_text")["nodes"][1]["name"] == "2"


@pytest.mark.parametrize(
    "label,result",
    [
        ("Send", "confirm"),
        ("Delete", "confirm"),
        ("Pay with credit card", "handoff"),
        ("Run as administrator", "handoff"),
        ("Unrecognized", "deny"),
    ],
)
def test_boundary(label, result):
    assert decide("example.exe", "invoke", {"id": 8}, node(name=label, role=50000)) == result


def test_reference_and_dpapi(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "directory", lambda: tmp_path)
    n = node()
    secret = "disposable-test-input-008"
    step = record(
        "app.exe", "set_text", {"text": secret, "id": 8}, n, [n], "变量 12345678901234567890", True
    )
    assert secret not in json.dumps(step)
    path = store.save([step])
    assert b"app.exe" not in path.read_bytes()
    assert store.load(path) == [step]
    raw = path.read_bytes()
    path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    import pywintypes

    with pytest.raises(pywintypes.error):
        store.load(path)


def test_replay_and_repair():
    n = node()
    step = record("app.exe", "focus", {}, n, [n])

    class Fake:
        calls = 0

        def choose(self, request, obs, repair):
            self.calls += 1
            assert set(request) == {"operation", "repair"} and repair
            return "focus", {"id": 19}

    model = Fake()
    assert resolve(step, {"nodes": [node(id=17)]}, model)["id"] == 17
    assert model.calls == 0
    with pytest.raises(RuntimeError):
        resolve(step, {"nodes": [n, n]}, model)
    assert resolve(step, {"nodes": [node(id=19, name="Renamed")]}, model)["id"] == 19
    assert model.calls == 1
    with pytest.raises(RuntimeError):
        resolve(dict(step, secret=True), {"nodes": []}, model)
    assert model.calls == 1


def _validate_surface_payload(payload, schema):
    import re

    props = schema["properties"]
    if schema.get("additionalProperties") is False:
        assert set(payload) <= set(props), f"Unexpected fields: {set(payload) - set(props)}"
    for req in schema["required"]:
        assert req in payload, f"Missing required field: {req}"
    for key, val in payload.items():
        spec = props[key]
        if "const" in spec:
            assert val == spec["const"]
        if "enum" in spec:
            assert val in spec["enum"], f"{key}={val!r} not in {spec['enum']}"
        if "pattern" in spec:
            assert isinstance(val, str) and re.fullmatch(spec["pattern"], val)
        if spec.get("type") == "integer":
            assert type(val) is int
            if "minimum" in spec:
                assert val >= spec["minimum"]
            if "maximum" in spec:
                assert val <= spec["maximum"]
        elif spec.get("type") == "string":
            assert isinstance(val, str)
            if "maxLength" in spec:
                assert len(val) <= spec["maxLength"]
        elif spec.get("type") == "array":
            assert isinstance(val, list)
            if "minItems" in spec:
                assert len(val) >= spec["minItems"]
            if "maxItems" in spec:
                assert len(val) <= spec["maxItems"]
            if spec.get("items", {}).get("type") == "integer":
                assert all(type(item) is int for item in val)


def test_surface_schema_contract():
    import io
    import re
    import struct
    import threading
    from pathlib import Path

    from skyfall.runtime.surface import Surface

    root = Path(__file__).resolve().parents[1]
    schema = json.loads((root / "protocol" / "surface.v2.schema.json").read_text(encoding="utf-8"))
    rust = (root / "clients" / "windows" / "src" / "bin" / "surface.rs").read_text(encoding="utf-8")
    pointer_block = rust.split("let pointer = matches!", 1)[1].split(";", 1)[0]
    match_block = rust.split("match q.op.as_str()", 1)[1].split("_ => return Err", 1)[0]
    rust_ops = {"observe"} | set(re.findall(r'"([a-z_]+)"', pointer_block)) | set(
        re.findall(r'"([a-z_]+)"(?:\s+if\b|\s*=>)', match_block)
    )
    assert rust_ops == set(schema["properties"]["op"]["enum"])

    class _FakeChild:
        def __init__(self, session):
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO()
            self.session = session

        def prime(self, seq):
            info = json.dumps({"session": self.session, "seq": seq}).encode()
            self.stdout = io.BytesIO(
                struct.pack("<I", len(info)) + info + struct.pack("<I", 0)
            )

    surf = Surface.__new__(Surface)
    surf.nonce = "a1b2c3d4" * 4
    surf.seq = 0
    surf.cancelled = threading.Event()
    surf.child = _FakeChild(surf.nonce)
    surf.close = lambda: None

    cases = [
        ("observe", {}),
        ("focus", {"id": 3}),
        ("select", {"id": 4}),
        ("invoke", {"id": 5}),
        ("set_text", {"id": 6, "text": "hello"}),
        ("shortcut", {"text": "Ctrl+S", "hold": 0}),
        ("shortcut", {"text": "Space", "hold": 250}),
        ("click", {"point": [120, 240, 0, 0, 0, 1]}),
        ("hover", {"point": [120, 240, 0, 0, 0, 0]}),
        ("drag", {"point": [100, 100, 300, 200, 0, 0]}),
        ("scroll", {"point": [150, 250, 0, -240, 0, 0]}),
    ]
    seen_ops = set()
    for op, fields in cases:
        seen_ops.add(op)
        surf.child.stdin = io.BytesIO()
        surf.child.prime(surf.seq + 1)
        surf._request({"hwnd": 1234, "pid": 5678, "started": 9001}, op, **fields)
        raw = surf.child.stdin.getvalue()
        length = struct.unpack("<I", raw[:4])[0]
        payload = json.loads(raw[4 : 4 + length].decode("utf-8"))
        _validate_surface_payload(payload, schema)
    assert seen_ops == set(schema["properties"]["op"]["enum"])


def test_surface_env_forwards_scan_flags():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "src" / "skyfall" / "runtime" / "surface.py"
    text = src.read_text(encoding="utf-8")
    assert '"SKYFALL_MASK_NUMBERS"' in text and '"SKYFALL_SCAN_TEXT"' in text


@pytest.mark.parametrize("case", ["child", "foreign", "other_window", "stuck", "null"])
def test_focus_wait_accepts_only_transient_same_process_child(monkeypatch, case):
    from unittest.mock import Mock

    from skyfall.desktop import verify

    binding = {"hwnd": 1, "pid": 2, "started": 3}
    gui = Mock()
    gui.GetForegroundWindow.side_effect = {
        "child": [4, 1, 1, 1],
        "stuck": [4] * 11,
        "null": [0],
    }.get(case, [4])
    gui.GetAncestor.return_value = 5 if case == "other_window" else 1
    monkeypatch.setattr(verify, "gui", gui)
    monkeypatch.setattr(verify, "identity", lambda h: (
        dict(binding, hwnd=h, pid=6 if case == "foreign" else 2), "test.exe"
    ))
    before = node(focus=False)
    surface = Mock()
    post = {"nodes": [node()]}
    surface.ask.return_value = post
    if case == "child":
        assert verify.verify(surface, binding, {}, before, "focus") is post
    else:
        with pytest.raises(RuntimeError, match="Target changed"):
            verify.verify(surface, binding, {}, before, "focus")
        surface.ask.assert_not_called()


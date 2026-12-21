import io
import json
import threading
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from skyfall.desktop import artifacts
from skyfall.runtime import engine as runtime
from skyfall.runtime import planner, surface


@pytest.fixture
def session(monkeypatch):
    binding = {"hwnd": 1}
    monkeypatch.setattr(runtime, "identity", lambda h: (binding, "test.exe"))
    monkeypatch.setattr(runtime, "excluded", lambda app: False)
    monkeypatch.setattr(runtime, "guard", lambda b: None)
    monkeypatch.setattr(runtime, "gui", SimpleNamespace(GetWindowText=lambda h: "Test"))
    surface = SimpleNamespace(cancelled=threading.Event(), nonce="s", seq=1, ask=Mock())
    engine = runtime.Engine(surface, [binding], Mock(), Mock())
    node = {"id": 1, "source": "uia", "role": 50000, "name": "Test", "rect": [0, 0, 30, 30]}
    engine.observe = Mock(
        side_effect=lambda b: {
            "binding": b,
            "nodes": [node],
            "session": "s",
            "seq": 1,
            "stamp": 1,
            "context": "test",
            "region": [10, 20, 100, 100],
            "image": b"image",
        }
    )
    return engine, binding


def test_review_rejects_superseded_share(session):
    engine, b = session
    shown = []

    def review(engine, task, obs):
        shown.append(task["request"])
        if len(shown) == 1:
            engine.updates.put("new")
        return obs

    engine.review = review
    engine.planner.choose.return_value = "finish", {}
    engine.run(b, "old")
    assert len(shown) == 2 and "new" in shown[-1]
    engine.planner.choose.assert_called_once()
    assert "new" in engine.planner.choose.call_args.args[0]["request"]
    engine.surface.ask.assert_not_called()


def test_review_deadline_blocks_late_dispatch(session):
    engine, b = session
    engine.review = lambda engine, task, obs: obs

    def delayed(task, obs):
        engine.deadline = 0
        return "focus", {"id": 1}

    engine.planner.choose = delayed
    with pytest.raises(RuntimeError, match="Two-minute"):
        engine.run(b, "focus field")
    engine.approve.assert_not_called()
    engine.surface.ask.assert_not_called()
    with pytest.raises(RuntimeError, match="Two-minute"), engine.surface.input_guard():
        pytest.fail("A late dispatch was accepted")


def test_review_ten_step_cap(session):
    engine, b = session
    engine.review = lambda engine, task, obs: obs
    engine.perform = Mock(side_effect=lambda b, obs, op, args: obs)
    engine.planner.choose.return_value = "focus", {"id":1}
    with pytest.raises(RuntimeError, match="Step limit"):
        engine.run(b, "fixture")
    assert engine.perform.call_count == 10


@pytest.mark.parametrize("interrupt", ["pause", "update"])
def test_interrupt_last_step_replans_without_dispatch(session, interrupt):
    engine, b = session
    sent = []
    plans = []
    waiting = threading.Event()
    engine.perform = lambda b, obs, op, args: sent.append(args["id"]) or obs

    def choose(task, obs):
        plans.append((task["request"], obs))
        if len(plans) == 20:
            if interrupt == "pause":
                engine.paused.set()
                waiting.set()
            else:
                engine.updates.put("change course")
            return "invoke", {"id": 99}
        if len(plans) == 21:
            return "finish", {}
        return "invoke", {"id": 1}

    engine.planner.choose = choose
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(engine.run, b, "test")
        if interrupt == "pause":
            try:
                assert waiting.wait(2)
                assert not result.done()
            finally:
                engine.paused.clear()
        assert result.result(timeout=3).startswith("Planner finished")
    assert sent == [1] * 19
    assert len(plans) == 21
    assert plans[19][1] is not plans[20][1]
    assert ("change course" in plans[-1][0]) == (interrupt == "update")


@pytest.mark.parametrize("action", [("invoke", {"id": 1}), ("click", {"x": 10, "y": 10})])
def test_update_during_approval_supersedes_approved_input(session, monkeypatch, action):
    engine, b = session
    monkeypatch.setattr(runtime, "decide", lambda *args: "confirm")
    pending, release = threading.Event(), threading.Event()

    def approve(prompt):
        pending.set()
        return release.wait(3)

    engine.approve = approve
    engine.planner.choose.side_effect = [action, ("finish", {})]
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(engine.run, b, "original")
        try:
            assert pending.wait(2)
            engine.updates.put("new direction")
        finally:
            release.set()
        assert result.result(timeout=3).startswith("Planner finished")
    engine.surface.ask.assert_not_called()
    assert "new direction" in engine.planner.choose.call_args.args[0]["request"]


def test_update_during_tile_validation(session, monkeypatch):
    engine, b = session
    monkeypatch.setattr(runtime, "decide", lambda *args: "allow")
    tile = Mock()
    monkeypatch.setattr(runtime, "tile", tile)

    def validate(binding):
        engine.updates.put("leave it alone")
        return {"context": "test"}

    engine.surface.ask.side_effect = validate
    engine.planner.choose.side_effect = [("tile", {"side": "left"}), ("finish", {})]
    assert engine.run(b, "tile").startswith("Planner finished")
    tile.assert_not_called()
    assert "leave it alone" in engine.planner.choose.call_args.args[0]["request"]


def test_guide_points_without_dispatch(session):
    engine, b = session
    engine.planner.choose.return_value = "click", {"x": 20, "y": 40}
    guide = Mock()
    engine.run(b, "show", guide)
    guide.assert_called_once_with([10, 20, 100, 100], [8, 28, 24, 24], "click")
    engine.surface.ask.assert_not_called()


@pytest.mark.parametrize(
    "op,args",
    [
        ("place_label", {"x": 100, "y": 10, "text": "outside"}),
        ("draw_stroke", {"points": [{"x": 5, "y": 1}, {"x": 2, "y": 100}]}),
    ],
)
def test_annotations_reject_out_of_window_points(session, op, args):
    engine, b = session
    engine.annotate = Mock()
    engine.planner.choose.return_value = (op, args)
    with pytest.raises(RuntimeError, match="outside inspected window"):
        engine.run(b, "mark")
    engine.annotate.assert_not_called()
    engine.surface.ask.assert_not_called()


def test_update_after_serializing_never_writes_native_frame(session, monkeypatch):
    engine, b = session
    helper = surface.Surface.__new__(surface.Surface)
    helper.cancelled = threading.Event()
    helper.seq = 7
    helper.nonce = "test"
    helper.child = Mock()
    helper.input_guard = engine.steering.dispatch
    serialize = surface.json.dumps

    def interrupt(*args, **kwargs):
        raw = serialize(*args, **kwargs)
        engine.updates.put("changed during serialization")
        return raw

    monkeypatch.setattr(surface.json, "dumps", interrupt)
    with pytest.raises(runtime.Replan):
        helper.ask(b, "invoke", id=1)
    helper.child.stdin.write.assert_not_called()
    assert helper.seq == 7


def test_step_limit_still_applies_to_dispatched_actions(session):
    engine, b = session
    engine.planner.choose.return_value = "invoke", {"id": 1}
    engine.perform = Mock(side_effect=lambda b, obs, op, args: obs)
    with pytest.raises(RuntimeError, match="Step limit reached"):
        engine.run(b, "test")
    assert engine.perform.call_count == 20


def test_motion_after_planning_rejects_input_without_gui_poll(session, monkeypatch):
    engine, b = session
    motion = threading.Event()
    engine.steering.mouse_moved = motion.is_set
    monkeypatch.setattr(runtime, "decide", lambda *args: "allow")
    engine.planner.choose.side_effect = [("invoke", {"id": 1}), ("finish", {})]
    interrupted = threading.Event()

    def progress(message):
        if message.startswith("Step 1"):
            motion.set()
            interrupted.set()

    engine.progress = progress
    waiting = threading.Event()
    wait = engine.surface.cancelled.wait

    def on_wait(timeout):
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(engine.surface.cancelled, "wait", on_wait)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(engine.run, b, "test")
        try:
            assert interrupted.wait(2)
            # Wait for the worker to reach its own pause loop.
            assert waiting.wait(2)
            assert engine.steering.paused and not result.done()
            engine.surface.ask.assert_not_called()
        finally:
            motion.clear()
            engine.paused.clear()
        assert result.result(timeout=3).startswith("Planner finished")
    assert engine.observe.call_count == 2
    engine.surface.ask.assert_not_called()


def test_approval_pointer_motion_does_not_force_an_approval_loop():
    steering = runtime.Steering()
    moves = iter((False, True, False, True))
    steering.mouse_moved = lambda: next(moves)
    with steering.approval():
        assert not steering.is_set()
    steering.check()
    with pytest.raises(runtime.Replan):
        steering.check()


@pytest.mark.parametrize(("op", "args", "point", "tip"), [
    ("drag", {"x1": 1, "y1": 2, "x2": 32, "y2": 56}, [1, 2, 32, 56, 0, 1], (42, 76)),
    ("click", {"x": 5, "y": 6, "button": "left", "count": 1}, [5, 6, 0, 0, 0, 1], (15, 26)),
    ("scroll", {"x": 5, "y": 6, "dx": 0, "dy": -1}, [5, 6, 0, -1, 0, 1], (15, 26)),
    ("hover", {"x": 5, "y": 6}, [5, 6, 0, 0, 0, 1], (15, 26)),
])
def test_cursor_does_not_replace_native_dispatch(session, monkeypatch, op, args, point, tip):
    engine, b = session
    obs = engine.observe(b)
    monkeypatch.setattr(runtime, "verify", lambda *_: obs)
    engine.indicate = Mock()
    if op != "hover":
        engine.approve.return_value = False
        with pytest.raises(RuntimeError, match="denied"):
            engine.perform(b, obs, op, args)
        assert "Uses your mouse" in engine.approve.call_args.args[0]
        engine.indicate.assert_not_called()
        engine.surface.ask.assert_not_called()
        engine.approve.return_value = True
    engine.perform(b, obs, op, args)
    engine.surface.ask.assert_called_once_with(b, op, point=point)
    engine.indicate.assert_called_once_with(engine, b, 0, tip)


def test_control_indication_requires_no_pointer_dispatch(session, monkeypatch):
    engine, b = session
    obs = engine.observe(b)
    obs["nodes"][0]["aid"] = "test"
    monkeypatch.setattr(runtime, "verify", lambda *_: obs)
    engine.indicate = Mock()
    engine.perform(b, obs, "focus", {"id": 1})
    engine.surface.ask.assert_called_once_with(b, "focus", id=1, text="", hold=0)
    engine.indicate.assert_called_once_with(engine, b, 0, (25, 35))


CLICK = {"x": 10, "y": 10, "button": "left", "count": 1}


def test_approval_waits_for_identical_frame_after_blink(session, monkeypatch):
    engine, b = session
    obs = engine.observe(b)
    obs["nodes"][0].update(role=50004, focus=True)
    engine.observe = Mock(side_effect=[dict(obs, image=b"blink"), obs])
    monkeypatch.setattr(runtime, "verify", lambda *_: obs)
    engine.perform(b, obs, "click", CLICK)
    assert engine.observe.call_count == 2
    engine.approve.assert_called_once()
    engine.surface.ask.assert_called_once_with(b, "click", point=[10, 10, 0, 0, 0, 1])


@pytest.mark.parametrize("change", [
    {"region": [20, 20, 100, 100]}, {"stamp": 2}, {"context": "different"},
    {"files": {"changed": True}}, {"nodes": [], "image": b"blink"}, {"nodes": []},
])
def test_changed_approval_cannot_be_reused(session, change):
    engine, b = session
    obs = engine.observe(b)
    obs["nodes"][0].update(role=50030, focus=True)
    engine.observe = Mock(side_effect=[dict(obs, **change), obs])
    with pytest.raises(RuntimeError, match="invalidated"):
        engine.perform(b, obs, "click", CLICK)
    assert engine.observe.call_count == 1
    engine.surface.ask.assert_not_called()


@pytest.mark.parametrize("interrupt", ["changed", "expired", "cancelled", "updated"])
def test_caret_wait_is_bounded_and_interruptible(session, monkeypatch, interrupt):
    engine, b = session
    obs = engine.observe(b)
    obs["nodes"][0].update(role=50004, focus=True)
    clock = Mock(return_value=0.0)
    monkeypatch.setattr(runtime, "time", SimpleNamespace(monotonic=clock))

    def inspect(_):
        if interrupt == "cancelled":
            engine.surface.cancelled.set()
        if interrupt == "updated":
            engine.updates.put("new")
        clock.return_value = {"changed": 1, "expired": 31}.get(interrupt, 0)
        return dict(obs, image=b"blink")

    engine.observe = inspect
    expected = {"changed": "invalidated", "expired": "expired", "cancelled": "Stopped", "updated": "changed"}
    with pytest.raises(RuntimeError, match=expected[interrupt]):
        engine.perform(b, obs, "click", CLICK)
    engine.surface.ask.assert_not_called()


def nvidia_failure(message, code=503):
    body = io.BytesIO(json.dumps({"error": {"message": message}}).encode())
    return urllib.error.HTTPError("fixture", code, "private detail", {}, body)


@pytest.mark.parametrize("review", [False, True])
def test_screening_outage_retries_only_with_controls(session, monkeypatch, review):
    engine, b = session
    engine.planner = planner.Planner("NVIDIA", "fixture")
    engine.planner.session_key = "test"
    obs = engine.observe(b)
    obs["nodes"][0]["focus"] = False
    sends = []
    if review:
        def approve_share(eng, task, frame):
            sends.append(eng.planner.controls_only)
            return dict(frame, image=None) if eng.planner.controls_only else frame
        engine.review = approve_share
    opener = Mock()
    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *_: opener)
    call = {"function": {"name": "finish", "arguments": "{}"}}
    opener.open.side_effect = [
        nvidia_failure("Content safety screening is temporarily unavailable"),
        io.BytesIO(json.dumps({"choices": [{"message": {"tool_calls": [call]}}]}).encode()),
    ]
    assert engine.run(b, "test").startswith("Planner finished")
    first, second = [call.args[0] for call in opener.open.call_args_list]
    assert first.full_url == second.full_url and engine.planner.calls == 2
    assert b"image_url" in first.data and b"image_url" not in second.data
    assert not planner.VISUAL_TOOLS.intersection(t["function"]["name"] for t in json.loads(second.data)["tools"])
    assert sends == ([False, True] if review else [])
    engine.surface.ask.assert_not_called()


@pytest.mark.parametrize(("message", "code", "count"), [
    ("image screening is temporarily unavailable", 503, 2),
    ("image screening is temporarily unavailable", 403, 1),
    ("content safety screening rejected request", 503, 1),
    ("server busy", 503, 1),
])
def test_screening_retry_boundaries(session, monkeypatch, message, code, count):
    engine, b = session
    engine.observe(b)["nodes"][0]["focus"] = False
    engine.planner = planner.Planner("NVIDIA", "fixture")
    engine.planner.session_key = "test"
    opener = Mock()
    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *_: opener)
    opener.open.side_effect = [nvidia_failure(message, code) for _ in range(count)]
    with pytest.raises(RuntimeError, match="NVIDIA returned HTTP"):
        engine.run(b, "test")
    assert opener.open.call_count == count
    engine.surface.ask.assert_not_called()


@pytest.mark.parametrize("failed", [False, True])
def test_audit_keeps_approval_and_final_outcome(session, monkeypatch, failed):
    engine, b = session
    run = artifacts.new_run("sample")
    engine.audit = lambda *args: artifacts.event(run, *args)
    engine.planner.choose.side_effect = [("click", CLICK), ("finish", {})]
    if failed:
        engine.surface.ask.side_effect = RuntimeError("unverified")
        with pytest.raises(RuntimeError, match="unverified") as exc:
            engine.run(b, "test")
        artifacts.finish_run(run, str(exc.value))
    else:
        monkeypatch.setattr(runtime, "verify", lambda *_: engine.observe(b))
        artifacts.finish_run(run, engine.run(b, "test"))
    assert run["steps"][0]["decision"] == "Approved once"
    assert run["steps"][0]["verification"] == ("unverified" if failed else "Observed change")
    assert "Pending" not in artifacts.markdown(run)
    engine.surface.ask.assert_called_once()


@pytest.mark.parametrize("case", ["focused", "ambiguous", "changed", "reviewed", "unverified"])
def test_focus_recovery_does_not_replay_uncertain_input(session, case):
    engine, b = session
    obs = engine.observe(b)
    field = obs["nodes"][0]
    field.update(role=50004, aid="draft", focus=case == "focused")
    fresh = dict(obs)
    if case == "ambiguous":
        fresh["nodes"] = [field, dict(field, id=2)]
    if case == "changed":
        fresh["context"] = "another document"
    if case == "reviewed":
        engine.review = lambda eng, task, frame: frame
    engine.observe = Mock(side_effect=[obs, fresh])
    engine.planner.choose.return_value = "set_text", {"id": 1, "text": "test"}
    engine.perform = Mock(side_effect=RuntimeError("unverified" if case == "unverified" else "unsupported"))
    with pytest.raises(RuntimeError, match="unsupported|unverified|editor changed"):
        engine.run(b, "test")
    engine.perform.assert_called_once()
    engine.surface.ask.assert_not_called()


def test_reviewed_screening_retry_can_be_declined(session):
    engine, b = session
    engine.planner.controls_only = False
    engine.planner.choose.side_effect = planner.ImageScreeningUnavailable("offline")
    engine.review = Mock(side_effect=[engine.observe(b), None])
    with pytest.raises(RuntimeError, match="Sharing declined"):
        engine.run(b, "test")
    assert engine.review.call_count == 2
    engine.planner.choose.assert_called_once()
    engine.surface.ask.assert_not_called()


@pytest.mark.parametrize(("op", "state"), [("focus", "focus"), ("select", "selected")])
def test_redundant_control_state_is_not_dispatched_or_retried_forever(session, op, state):
    engine, b = session
    engine.observe(b)["nodes"][0][state] = True
    engine.planner.choose.return_value = op, {"id": 1}
    with pytest.raises(RuntimeError, match="already satisfied"):
        engine.run(b, "test")
    assert engine.planner.choose.call_count == 2
    engine.surface.ask.assert_not_called()


@pytest.mark.parametrize("exact", [True, False])
def test_verified_edit_summary_never_includes_input_or_retypes_it(session, monkeypatch, exact):
    engine, b = session
    obs = engine.observe(b)
    obs["nodes"][0].update(role=50004, aid="name", focus=True)
    edit = ("set_text", {"id": 1, "text": "disposable input"})
    engine.planner.choose.side_effect = [edit, edit, ("finish", {})]
    engine.surface.ask.side_effect = [obs, {"applied": True, "value_verified": exact}]
    engine.observe = Mock(return_value=obs)
    monkeypatch.setattr(runtime, "verify", lambda *_: dict(obs))
    engine.run(b, "test")
    assert engine.surface.ask.call_count == 2
    for call in engine.planner.choose.call_args_list[1:]:
        task = call.args[0]
        assert "disposable input" not in json.dumps(task)
        assert ("Exact text verified" in task["last_edit"]["status"]) is exact
    assert task["progress"][-1][2] == "Text already entered"


def test_repeated_edit_on_missing_id_stops_at_policy(session, monkeypatch):
    engine, b = session
    obs = engine.observe(b)
    obs["nodes"][0].update(role=50004, aid="name", focus=True)
    edit = ("set_text", {"id": 1, "text": "disposable input"})
    engine.planner.choose.side_effect = [edit, edit]
    engine.surface.ask.side_effect = [obs, {"applied": True, "value_verified": True}]
    monkeypatch.setattr(runtime, "verify", lambda *_: dict(obs, nodes=[dict(obs["nodes"][0], id=2)]))
    with pytest.raises(RuntimeError, match="Protected or unsupported"):
        engine.run(b, "test")
    assert engine.surface.ask.call_count == 2

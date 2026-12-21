"""Opt-in, billable desktop checks using only Skyfall's disposable native fixture."""

import argparse
import ctypes
import subprocess
import time

import win32con
import win32gui
from support import foreground

from skyfall.desktop.setup import PRESETS, credential_status
from skyfall.desktop.store import vault
from skyfall.runtime.engine import Engine
from skyfall.runtime.planner import Planner
from skyfall.runtime.surface import Surface, executable, windows


def read_field(binding):
    field = win32gui.GetDlgItem(binding["hwnd"], 1)
    value = ctypes.create_unicode_buffer(80)
    win32gui.SendMessage(field, win32con.WM_GETTEXT, len(value), ctypes.addressof(value))
    return value.value


def exercise(provider, controls_only):
    status = credential_status(provider, "model/" + provider, provider.upper() + "_API_KEY", vault)
    if status not in ("ready_saved", "ready_env"):
        raise RuntimeError("Provider credential unavailable")
    expected = "Skyfall" + provider
    proc = subprocess.Popen([executable().with_name("skyfall-fixture.exe")], stdout=subprocess.PIPE)
    try:
        if b"ready" not in proc.stdout.readline():
            raise RuntimeError("Fixture failed to start")
        time.sleep(0.4)
        binding = next(b for b, _ in windows().values() if b["pid"] == proc.pid)
        if not foreground(binding["hwnd"]) or read_field(binding):
            raise RuntimeError("Fixture not ready")

        class FixturePlanner(Planner):
            def choose(self, task, obs):
                if self.calls >= 5 or obs["binding"] != binding or "fixture-secret" in str(obs["nodes"]):
                    raise RuntimeError("Fixture checks failed or request limit reached")
                edits = [n for n in obs["nodes"] if n["role"] == 50004]
                if len(edits) != 1 or not obs["image"]:
                    raise RuntimeError("Expected one unmasked edit and a valid capture")
                start = time.monotonic()
                try:
                    op, args = super().choose(task, obs)
                finally:
                    print(provider, "controls" if self.controls_only else "image", self.calls,
                          round(time.monotonic() - start, 2), "seconds", flush=True)
                if op in ("finish", "stop"):
                    return op, args
                if op not in ("focus", "set_text") or args["id"] != edits[0]["id"]:
                    raise RuntimeError("Unexpected fixture action: " + op)
                if op == "set_text" and args["text"] != expected:
                    raise RuntimeError("Unexpected text")
                return op, args

        class FixtureSurface(Surface):
            def ask(self, target, op="observe", **fields):
                if target != binding or (op == "set_text" and read_field(binding)):
                    raise RuntimeError("Unexpected target or repeated input")
                return super().ask(target, op, **fields)

        planner = FixturePlanner(provider, PRESETS[provider][2], controls_only=controls_only,
                                 saved_key=status == "ready_saved")
        with FixtureSurface() as surface:
            engine = Engine(surface, [binding], lambda _: False, planner)
            engine.audit = lambda *entry: print(provider, *entry, flush=True)
            result = engine.run(
                binding,
                f"Focus the Name field, then enter exactly {expected} with set_text once. "
                "Finish after the verified text change in progress. Do not press any button.",
            )
            if not result.startswith("Planner finished") or read_field(binding) != expected:
                raise RuntimeError("Independent fixture readback failed")
            print(provider, "PASS exact native readback", planner.calls, "requests", flush=True)
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("providers", nargs="+", choices=["NVIDIA", "Gemini"])
    parser.add_argument("--controls-only", action="store_true")
    options = parser.parse_args()
    failed = False
    for name in options.providers:
        try:
            exercise(name, options.controls_only)
        except RuntimeError as error:
            print(name, "FAIL", error, flush=True)
            failed = True
    raise SystemExit(int(failed))

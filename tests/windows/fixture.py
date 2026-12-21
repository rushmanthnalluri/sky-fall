"""Windowed smoke tests with synthetic input only."""

import os
import subprocess
import time

from PySide6.QtGui import QImage
from support import foreground

from skyfall.runtime.surface import Surface, executable, windows


def refused(fn, expected):
    try:
        fn()
    except RuntimeError as error:
        assert str(error) == expected, error
    else:
        raise AssertionError("Unexpected grant")


def smoke():
    proc = subprocess.Popen([executable().with_name("skyfall-fixture.exe")], stdout=-1)
    try:
        assert b"ready" in proc.stdout.readline()
        time.sleep(0.4)
        binding = next(b for b, a in windows().values() if b["pid"] == proc.pid)
        assert foreground(binding["hwnd"])
        with Surface() as s:
            obs = s.ask(binding)
            assert obs["vision"] and obs["image"] and "fixture-secret" not in str(obs["nodes"])
            frame = QImage.fromData(obs["image"])
            assert max(frame.pixelColor(x, 64).lightness() for x in range(112, 379)) < 10
            edits = [n for n in obs["nodes"] if n["role"] == 50004]
            assert len(edits) == 1
            node = edits[0]
            button = next(n for n in obs["nodes"] if n["role"] == 50000)
            refused(lambda: s.ask(binding, "set_text", id=button["id"], text="unused"), "unsupported")
            s.ask(binding)
            result = s.ask(binding, "set_text", id=node["id"], text="SkyfallV2")
            assert result["applied"] and result["value_verified"] and "SkyfallV2" not in str(result)
            post = s.ask(binding)
            assert obs["stamp"] != post["stamp"]
            refused(lambda: s.ask(binding, "set_text", id=node["id"], text="SkyfallV2"), "no change")
            refused(lambda: s.ask(dict(binding, started=0)), "scope")
            left, top = obs["region"][:2]
        os.environ["SKYFALL_REDACT_RECTS"] = f"{int(left) + 100},{int(top) + 12},300,26"
        with Surface() as s:
            obs = s.ask(binding)
            assert all(n["role"] != 50004 for n in obs["nodes"])
            assert QImage.fromData(obs["image"]).pixelColor(150, 24).lightness() < 10
            refused(lambda: s.ask(binding, "focus", id=node["id"]), "stale")
            obs = s.ask(binding)
            button = next(n for n in obs["nodes"] if n["role"] == 50000)
            assert s.ask(binding, "focus", id=button["id"])["applied"]
            assert any(n["role"] == 50000 and n["focus"] for n in s.ask(binding)["nodes"])
        os.environ["SKYFALL_NEVER_SHARE"] = "skyfall-fixture.exe"
        with Surface() as s:
            refused(lambda: s.ask(binding), "scope")
        print("PASS: native OCR, password and pinned masks, excluded app, PID reuse, exact input, no-op")
    finally:
        proc.terminate()
        proc.wait()


if __name__ == "__main__":
    smoke()

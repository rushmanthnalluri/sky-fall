"""Replay a variable into a Chrome draft, then select a file in Explorer offline."""

import os
import subprocess
import tempfile
import time
from pathlib import Path

import win32com.client
from apps import wait
from support import foreground

from skyfall.runtime.engine import Engine
from skyfall.runtime.surface import Surface, gui
from skyfall.workflows.steps import record


def run():
    root = Path(tempfile.mkdtemp(prefix="SkyfallHybrid"))
    (root / "report.txt").write_text("disposable", encoding="utf8")
    (root / "form.html").write_text(
        f"""<title>{root.name}</title><label>Order<input oninput="document.querySelector('p').innerText=this.value"></label><p></p>"""
    )
    bindings = []
    try:
        subprocess.Popen(["explorer.exe", str(root)])
        explorer = wait("explorer.exe", root.name)
        bindings.append(explorer)
        subprocess.Popen(
            [
                os.environ["PROGRAMFILES"] + r"\Google\Chrome\Application\chrome.exe",
                "--user-data-dir=" + str(root / "user"),
                "--no-first-run",
                "--disable-sync",
                "--no-default-browser-check",
                "--force-renderer-accessibility",
                (root / "form.html").as_uri(),
            ]
        )
        chrome = wait("chrome.exe", root.name)
        bindings.append(chrome)
        time.sleep(2)
        assert foreground(chrome["hwnd"])
        with Surface() as s:
            e = Engine(s, bindings, lambda _: False)
            steps = []
            for b, role, label, op, key in [
                (chrome, 50004, "Order", "set_text", "订单"),
                (explorer, 50007, "report", "select", ""),
            ]:
                nodes = s.ask(b)["nodes"]
                n = next(n for n in nodes if n["role"] == role and n["name"].startswith(label))
                steps.append(record(e.scope[b["hwnd"]][1], op, {}, n, nodes, key))
            assert foreground(chrome["hwnd"])
            value = "0012345678901234"
            e.replay(steps, {"订单": value})
            assert any(value in n["name"] for n in s.ask(chrome)["nodes"])
            assert any(
                int(w.HWND) == explorer["hwnd"]
                and w.Document.SelectedItems().Item(0).Path == str(root / "report.txt")
                for w in win32com.client.Dispatch("Shell.Application").Windows()
            )
            print("PASS: Chrome to Explorer, Unicode variable, 16 digits, no planner")
    finally:
        for b in bindings:
            if root.name in gui.GetWindowText(b["hwnd"]):
                gui.PostMessage(b["hwnd"], 16, 0, 0)


if __name__ == "__main__":
    run()

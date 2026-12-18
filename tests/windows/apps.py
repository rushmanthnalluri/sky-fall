"""Exercise disposable real app windows, through the public engine. Never submit data."""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

import win32com.client
from support import foreground

from skyfall.runtime.engine import Engine
from skyfall.runtime.planner import Planner
from skyfall.runtime.surface import Surface, gui, windows


def wait(exe, tag):
    for _ in range(60):
        for h, (b, path) in windows().items():
            if Path(path).name == exe and tag in gui.GetWindowText(h):
                return b
        time.sleep(0.3)
    raise RuntimeError("Test window missing")


def proposal(planner, obs, goal, expected, labels):
    # Minimize cloud disclosure on a real desktop. Send only allowlisted test controls.
    nodes = [n for n in obs["nodes"] if n["name"] in labels and n["id"]]
    op, args = planner.choose(goal, dict(obs, nodes=nodes, image=b""))
    if op != expected:
        raise RuntimeError(f"Unexpected proposal {op}, required {expected}")
    return args


def check(b, app, root, planner,excel,result):
    def action(engine,obs,op,args):
        if os.getenv("SKYFALL_INJECT")=="1":
            from injections import changed
            result["rejection"]=changed(app,b,root,excel,engine,obs,op,args)
            return None
        return engine.perform(b,obs,op,args)
    h = b["hwnd"]
    # Activate only the disposable fixture before creating any grants.
    deadline = time.monotonic() + 8
    while not foreground(h):
        if time.monotonic() >= deadline:
            raise RuntimeError("Fixture activation rejected")
    with Surface() as s:
        engine = Engine(s, [b], lambda _: False, planner)
        deadline = time.monotonic() + 12
        prior = None
        while True:
            if gui.GetForegroundWindow() != h:
                raise RuntimeError("Focus moved while initializing")
            o = engine.observe(b)
            nodes = o["nodes"]
            ready = app != "Chrome" or any(n["name"] == "Draft" and n["role"] == 50004 for n in nodes)
            if ready and o["stamp"] == prior:
                break
            if time.monotonic() > deadline:
                raise RuntimeError("Application did not settle")
            prior = o["stamp"]
        assert o["vision"] and o["image"]
        if app == "Chrome":
            assert "fixture-secret" not in str(nodes)
            node = next(n for n in nodes if n["name"] == "Draft" and n["role"] == 50004)
            args = proposal(
                planner,
                o,
                "Use set_text on the Draft edit field to enter exactly VerifiedDraft",
                "set_text",
                {"Draft"},
            )
            if args != {"id": node["id"], "text": "VerifiedDraft"}:
                raise RuntimeError("Planner did not target draft")
            if not action(engine,o,"set_text",args):return len(nodes)
            assert any("VerifiedDraft" in x["name"] for x in s.ask(b)["nodes"])
        elif app == "Explorer":
            node = next(n for n in nodes if "sample" in n["name"] and n["role"] == 50007)
            args = proposal(
                planner,
                o,
                "Select sample using the select tool on the list item",
                "select",
                {"sample", "sample.txt"},
            )
            if args["id"] != node["id"]:
                raise RuntimeError("Wrong file ID")
            if not action(engine,o,"select",args):return len(nodes)
            shell = win32com.client.Dispatch("Shell.Application")
            assert any(
                int(w.HWND) == h
                and w.Document.SelectedItems().Count == 1
                and w.Document.SelectedItems().Item(0).Path == str(root / "sample.txt")
                for w in shell.Windows()
            )
        else:
            side = "left" if o["region"][0] > 100 or o["region"][2] > 900 else "right"
            args = proposal(
                planner, o, "Use tile to move this window to the " + side + " half", "tile", set()
            )
            if args["side"] != side:
                raise RuntimeError("Incorrect side")
            post=action(engine,o,"tile",args)
            if post is None:return len(nodes)
            assert post["region"] != o["region"]
        return len(nodes)


def run():
    root = Path(tempfile.mkdtemp(prefix="SkyfallCheck"))
    tag = root.name
    (root / "sample.txt").write_text("test marker", encoding="utf8")
    (root / "form.html").write_text(
        f"""<title>{tag}</title><label>Draft<input oninput="document.querySelector('p').innerText=this.value"></label><p></p><input type=password value="fixture-secret">"""
    )
    for app, exe, cmd in [
        (
            "Chrome",
            "chrome.exe",
            [
                os.environ["PROGRAMFILES"] + r"\Google\Chrome\Application\chrome.exe",
                "--user-data-dir=" + str(root / "profile"),
                "--disable-sync",
                "--no-first-run",
                "--no-default-browser-check",
                "--force-renderer-accessibility",
                (root / "form.html").as_uri(),
            ],
        ),
        ("Explorer", "explorer.exe", ["explorer.exe", str(root)]),
        (
            "Code",
            "code.exe",
            [
                os.environ["LOCALAPPDATA"] + r"\Programs\Microsoft VS Code\Code.exe",
                "--user-data-dir=" + str(root / "vscode"),
                "--disable-extensions",
                "--new-window",
                str(root / "sample.txt"),
                str(root),
            ],
        ),
        ("Excel", "excel.exe", []),
    ]:
        b = excel = book = None
        planner = Planner("Gemini", "gemini-3.1-flash-lite")
        result = {
            "app": app,
            "model": planner.model,
            "case": {"Chrome": "draft", "Excel": "tile", "Explorer": "select", "Code": "tile"}[app],
        }
        if app not in os.getenv("SKYFALL_TEST_APPS", "Chrome Explorer Code Excel").split():
            continue
        try:
            if cmd:
                subprocess.Popen(cmd, stdout=-3, stderr=-3)
                b = wait(exe, tag)
            else:
                excel = win32com.client.DispatchEx("Excel.Application")
                excel.Visible = True
                book = excel.Workbooks.Add()
                book.Windows(1).Caption = tag
                b = wait(exe, tag)
                deadline = time.monotonic() + 15
                while not (
                    excel.Ready and excel.ActiveWorkbook.Name == book.Name and int(excel.Hwnd) == b["hwnd"]
                ):
                    if time.monotonic() > deadline:
                        raise RuntimeError("Workbook did not become active")
                    time.sleep(0.08)
                # Complete initial layout before granting the test window.
                excel.ActiveWindow.Activate()
            start = time.monotonic()
            result.update(
                nodes=check(b, app, root, planner,excel,result),
                seconds=round(time.monotonic() - start, 2),
                status="pass",
            )
        except Exception as exc:  # noqa: BLE001 -- retain all failures in the benchmark

            def clean(text):
                return re.sub(
                    r"(?i)[a-z]:[\\/][^\n\"]+",
                    "<path>",
                    text.replace(os.environ.get("GEMINI_API_KEY", "<unset>"), "<key>").replace(
                        tag, "<run>"
                    ),
                )

            result.update(
                status="failed",
                error=type(exc).__name__,
                message=clean(str(exc)),
                traceback=clean(traceback.format_exc()),
            )
        finally:
            if book is not None:
                book.Close(False)
            if excel is not None:
                excel.Quit()
            if cmd and b and tag in gui.GetWindowText(b["hwnd"]):
                gui.PostMessage(b["hwnd"], 16, 0, 0)
        result["mode"]="injection" if os.getenv("SKYFALL_INJECT")=="1" else "normal"
        result["model_calls"] = planner.calls
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    for _ in range(int(sys.argv[1]) if len(sys.argv) > 1 else 1):
        run()

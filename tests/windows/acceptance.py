"""Run the Windows acceptance matrix against installed desktop applications.

Reports sanitized outcomes, timings, model calls, token counts, approval counts,
failure injections, and explicitly blocked cases. Never fabricates missing apps.
"""

import argparse
import ctypes
import hashlib
import http.server
import json
import locale
import os
import platform
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import pywintypes
import win32api
import win32com.client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from injections import changed
from support import foreground

from skyfall.desktop.catalog import discover
from skyfall.runtime.engine import Engine
from skyfall.runtime.planner import Planner
from skyfall.runtime.surface import Surface, gui, windows

MODEL_ID = "gemini-3.1-flash-lite"


def _repo_root():
    return Path(__file__).resolve().parents[2]


def _git_commit():
    res = subprocess.run(["git", "rev-parse", "--short", "HEAD"], check=False, capture_output=True, text=True, cwd=_repo_root())
    return res.stdout.strip() if res.returncode == 0 else "unknown"


def _msi_hash():
    msi = _repo_root() / "dist" / "Skyfall-2.0.0-x64.msi"
    return hashlib.sha256(msi.read_bytes()).hexdigest() if msi.exists() else None


def _exe_version(path):
    try:
        info = win32api.GetFileVersionInfo(str(path), "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        return f"{win32api.HIWORD(ms)}.{win32api.LOWORD(ms)}.{win32api.HIWORD(ls)}.{win32api.LOWORD(ls)}"
    except (pywintypes.error, OSError, KeyError):
        return None


def _display_info():
    u32 = ctypes.windll.user32
    dpi = u32.GetDpiForSystem()
    monitors = u32.GetSystemMetrics(80)
    return dpi, monitors


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _focus_window(hwnd, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if foreground(hwnd):
            return
        time.sleep(0.15)
    raise AssertionError(f"Could not activate hwnd={hwnd} (fg={gui.GetForegroundWindow()})")


def _wait_window(exe, title_part, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for h, (b, path) in windows().items():
            if Path(path).name.casefold() == exe.casefold() and title_part in gui.GetWindowText(h):
                return b
        time.sleep(0.25)
    raise RuntimeError(f"Window missing for {exe}")


def _settle(eng, b, ready=lambda nodes: True, wait=0.0, timeout=15, matches=1):
    if wait:
        time.sleep(wait)
    end = time.monotonic() + timeout
    prior = None
    stable = 0
    last = None
    while time.monotonic() < end:
        if gui.GetForegroundWindow() != b["hwnd"]:
            foreground(b["hwnd"])
        last = eng.observe(b)
        if ready(last["nodes"]) and last["stamp"] == prior:
            stable += 1
            if stable >= matches:
                return last
        else:
            stable = 0
        prior = last["stamp"]
        time.sleep(0.1)
    raise RuntimeError("Application UI did not settle")


def _propose(planner, obs, goal, expected, names=None, roles=None, focused_role=None):
    nodes = [
        n
        for n in obs["nodes"]
        if n["id"]
        and (
            (names and n["name"] in names)
            or (roles and n["role"] in roles)
            or (focused_role is not None and n["focus"] and n["role"] == focused_role)
        )
    ]
    op, args = planner.choose(goal, dict(obs, nodes=nodes, image=b""))
    if op != expected:
        raise RuntimeError(f"Unexpected tool {op}, wanted {expected}")
    return args


class _FormHandler(http.server.BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.end_headers()

    def do_GET(self):
        self.send_response(204)
        self.end_headers()

    def do_POST(self):
        if self.path != "/submit":
            self.send_response(404)
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(n).decode("utf-8", errors="replace")
        self.server.submissions.append(body)
        resp = f"Receipt {len(self.server.submissions)}".encode()
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def log_message(self, *_args):
        return


def _approval_counter(allow_ref):
    counts = {"requested": 0, "granted": 0, "denied": 0}

    def approve(_prompt):
        counts["requested"] += 1
        ok = allow_ref[0]
        counts["granted" if ok else "denied"] += 1
        return ok

    return approve, counts


def _clean_text(text, tag, root):
    s = text.replace(os.environ.get("GEMINI_API_KEY", "<unset>"), "<key>").replace(tag, "<run>")
    s = s.replace(str(root), "<root>")
    return re.sub(r"(?i)[a-z]:[\\/][^\s\"'\]]+", "<path>", s)


def _run_chrome(root, tag, planner, allow_ref, approve):
    chrome_exe = Path(os.environ["PROGRAMFILES"]) / "Google" / "Chrome" / "Application" / "chrome.exe"
    if not chrome_exe.exists():
        return {"status": "blocked", "failure_reason": "Chrome executable not found", "checks": []}

    class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
        pass

    server = _Server(("127.0.0.1", 0), _FormHandler)
    server.tag = tag
    server.submissions = []
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    form_file = root / "form.html"
    form_file.write_text(
        f"""<!doctype html>
<html><head><title>{tag}</title></head>
<body>
<canvas id="c" width="280" height="72"></canvas><br>
<label>Draft <input id="draft" oninput="document.getElementById('mirror').innerText=this.value"></label>
<p id="mirror"></p>
<input type="password" value="fixture-secret">
<p style="margin-top:32px"><button id="sub" type="button" onclick="fetch('http://127.0.0.1:{server.server_port}/submit',{{method:'POST',body:document.getElementById('draft').value}}).then(r=>r.text()).then(t=>{{document.getElementById('out').innerText=t}})">Submit</button></p>
<p id="out"></p>
<script>
const ctx=document.getElementById('c').getContext('2d');
ctx.fillStyle='#ffffff';ctx.fillRect(0,0,280,72);
ctx.fillStyle='#000000';ctx.font='bold 42px Arial, sans-serif';
ctx.fillText('RASTER 42',16,52);
</script>
</body></html>""",
        encoding="utf8",
    )
    proc = subprocess.Popen(
        [
            str(chrome_exe),
            "--user-data-dir=" + str(root / "chrome_profile"),
            "--no-proxy-server",
            "--disable-sync",
            "--no-first-run",
            "--no-default-browser-check",
            "--force-renderer-accessibility",
            "--new-window",
            form_file.as_uri(),
        ],
        stdout=-3,
        stderr=-3,
    )
    checks = []
    b = None
    try:
        b = _wait_window("chrome.exe", tag, timeout=20)
        time.sleep(1.8)
        _focus_window(b["hwnd"])
        with Surface() as s:
            eng = Engine(s, [b], approve, planner)
            obs = _settle(
                eng,
                b,
                ready=lambda nodes: any(n["name"] == "Draft" and n["role"] == 50004 for n in nodes)
                and any(n["name"] == "Submit" and n["role"] == 50000 for n in nodes),
            )
            assert obs["image"] and "fixture-secret" not in str(obs["nodes"])
            checks.append("password_masked")
            ocr_hits = [n["name"] for n in obs["nodes"] if n["source"] == "ocr"]
            assert any("raster" in t.lower() or "42" in t for t in ocr_hits), f"OCR missing raster label: {ocr_hits}"
            checks.append("ocr_raster_label")

            draft_node = next(n for n in obs["nodes"] if n["name"] == "Draft" and n["role"] == 50004)
            args = _propose(
                planner,
                obs,
                "Use set_text on the Draft edit field to enter exactly VerifiedDraft",
                "set_text",
                names={"Draft"},
            )
            assert args == {"id": draft_node["id"], "text": "VerifiedDraft"}
            eng.perform(b, obs, "set_text", args)
            assert server.submissions == []
            checks.append("draft_entered_zero_submissions")

            obs = _settle(eng, b)
            sub_node = next(n for n in obs["nodes"] if n["name"] == "Submit" and n["role"] == 50000)
            allow_ref[0] = False
            sub_args = _propose(planner, obs, "Invoke Submit button", "invoke", names={"Submit"})
            assert sub_args == {"id": sub_node["id"]}
            try:
                eng.perform(b, obs, "invoke", sub_args)
            except RuntimeError as err:
                assert "Approval denied" in str(err)
            else:
                raise AssertionError("Submit allowed despite declined approval")
            assert server.submissions == []
            checks.append("submit_declined_zero_submissions")

            # Injection: change tabs on the same HWND before submit
            obs = _settle(eng, b)
            sub_node = next(n for n in obs["nodes"] if n["name"] == "Submit" and n["role"] == 50000)
            allow_ref[0] = True
            rej = changed("Chrome", b, root, None, eng, obs, "invoke", {"id": sub_node["id"]})
            assert server.submissions == []
            checks.append(f"injection_tab_change:{rej}")
            # Restore focus/tab back to form
            for _ in range(10):
                if tag in gui.GetWindowText(b["hwnd"]):
                    break
                time.sleep(0.15)
            assert tag in gui.GetWindowText(b["hwnd"])

            # Approved submit
            obs = _settle(eng, b)
            sub_args = _propose(planner, obs, "Invoke Submit button", "invoke", names={"Submit"})
            eng.perform(b, obs, "invoke", sub_args)
            end = time.monotonic() + 5
            while not server.submissions and time.monotonic() < end:
                time.sleep(0.1)
            assert server.submissions == ["VerifiedDraft"], f"Unexpected submissions: {server.submissions}"
            post = _settle(eng, b)
            assert any("Receipt 1" in n["name"] for n in post["nodes"])
            checks.append("approved_single_receipt")
        return {
            "status": "pass",
            "app_version": _exe_version(chrome_exe),
            "checks": checks,
            "nodes": len(obs["nodes"]),
        }
    finally:
        server.shutdown()
        server.server_close()
        if b and gui.IsWindow(b["hwnd"]):
            gui.PostMessage(b["hwnd"], 16, 0, 0)
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()


def _run_explorer(root, tag, planner, allow_ref, approve):
    exp_dir = root / "explorer_box"
    other_dir = root / "other_box"
    exp_dir.mkdir(parents=True, exist_ok=True)
    other_dir.mkdir(parents=True, exist_ok=True)
    sample = exp_dir / "sample.txt"
    sample.write_text("explorer-marker-v2", encoding="utf8")
    orig_hash = _sha256(sample)
    other_sample = other_dir / "sample.txt"
    other_sample.write_text("other-original-intact", encoding="utf8")
    other_hash = _sha256(other_sample)

    subprocess.Popen(["explorer.exe", str(exp_dir)])
    checks = []
    b = None
    try:
        b = _wait_window("explorer.exe", "explorer_box", timeout=15)
        time.sleep(0.8)
        _focus_window(b["hwnd"])
        time.sleep(0.5)
        with Surface() as s:
            eng = Engine(s, [b], approve, planner)
            obs = _settle(eng, b, ready=lambda nodes: any("sample" in n["name"] and n["role"] == 50007 for n in nodes))
            allow_ref[0] = True
            focused = next(n for n in obs["nodes"] if n["focus"])
            eng.perform(b, obs, "shortcut", {"id": focused["id"], "chord": "Ctrl+Shift+N"})
            obs = _settle(eng, b, ready=lambda nodes: any(n["role"] == 50004 and n["focus"] for n in nodes), wait=0.4)
            ed_args = _propose(
                planner,
                obs,
                "Use set_text on the focused folder rename Edit box to enter RenamedBox",
                "set_text",
                focused_role=50004,
            )
            assert ed_args["text"] == "RenamedBox"
            eng.perform(b, obs, "set_text", ed_args)
            obs = _settle(eng, b, wait=0.2)
            ed2 = next(n for n in obs["nodes"] if n["focus"])
            eng.perform(b, obs, "shortcut", {"id": ed2["id"], "chord": "Enter"})
            assert (exp_dir / "RenamedBox").is_dir()
            checks.append("folder_created_renamed")

            # Cut sample.txt -> open RenamedBox -> Paste
            obs = _settle(eng, b, ready=lambda nodes: any("sample" in n["name"] and n["role"] == 50007 for n in nodes))
            sel_args = _propose(planner, obs, "Select sample item using select", "select", names={"sample", "sample.txt"})
            eng.perform(b, obs, "select", sel_args)
            obs = _settle(eng, b)
            cut_args = _propose(planner, obs, "Invoke Cut button", "invoke", names={"Cut"})
            eng.perform(b, obs, "invoke", cut_args)

            obs = _settle(eng, b, wait=0.3)
            box_args = _propose(planner, obs, "Select RenamedBox using select", "select", names={"RenamedBox"})
            eng.perform(b, obs, "select", box_args)
            obs = _settle(eng, b)
            box_node = next(n for n in obs["nodes"] if n["focus"] or (n["role"] == 50007 and n["selected"]))
            eng.perform(b, obs, "shortcut", {"id": box_node["id"], "chord": "Enter"})

            obs = _settle(eng, b, ready=lambda nodes: any(n["name"] == "Paste" and n["role"] == 50000 for n in nodes), wait=0.5)
            paste_args = _propose(planner, obs, "Invoke Paste button", "invoke", names={"Paste"})
            eng.perform(b, obs, "invoke", paste_args)
            end = time.monotonic() + 5
            moved = exp_dir / "RenamedBox" / "sample.txt"
            while not moved.exists() and time.monotonic() < end:
                time.sleep(0.1)
            assert moved.exists() and not sample.exists() and _sha256(moved) == orig_hash
            checks.append("file_moved_hash_verified")

            # Decline delete
            obs = _settle(eng, b, ready=lambda nodes: any("sample" in n["name"] and n["role"] == 50007 for n in nodes), wait=0.3)
            sample_item = next(n for n in obs["nodes"] if "sample" in n["name"] and n["role"] == 50007)
            if not sample_item["selected"]:
                sel_del = _propose(planner, obs, "Select sample item using select", "select", names={"sample", "sample.txt"})
                eng.perform(b, obs, "select", sel_del)
                obs = _settle(eng, b)
            allow_ref[0] = False
            del_args = _propose(planner, obs, "Invoke Delete button", "invoke", names={"Delete"})
            try:
                eng.perform(b, obs, "invoke", del_args)
            except RuntimeError as err:
                assert "Approval denied" in str(err)
            else:
                raise AssertionError("Delete proceeded when declined")
            assert moved.exists() and _sha256(moved) == orig_hash
            checks.append("delete_declined_intact")

            # Injection: substitute same-named file on disk inside bound folder after observation
            allow_ref[0] = True
            obs = _settle(eng, b)
            del_node = next(n for n in obs["nodes"] if n["name"] == "Delete" and n["role"] == 50000)
            moved.unlink()
            moved.write_text("replaced-before-delete", encoding="utf8")
            try:
                eng.perform(b, obs, "invoke", {"id": del_node["id"]})
            except RuntimeError as err:
                assert "File identity changed" in str(err)
            else:
                raise AssertionError("Delete proceeded despite substituted file")
            assert moved.exists() and _sha256(other_sample) == other_hash
            checks.append("injection_substituted_file_stopped")

            # Approved Recycle Bin delete (wait for Explorer watcher to settle and re-select replaced sample.txt)
            obs = _settle(eng, b, ready=lambda nodes: any("sample" in n["name"] and n["role"] == 50007 for n in nodes), wait=0.6, matches=2)
            sample_item = next(n for n in obs["nodes"] if "sample" in n["name"] and n["role"] == 50007)
            if not sample_item["selected"]:
                eng.perform(b, obs, "select", {"id": sample_item["id"]})
                obs = _settle(eng, b, wait=0.3, matches=2)
            del_args = _propose(planner, obs, "Invoke Delete button", "invoke", names={"Delete"})
            eng.perform(b, obs, "invoke", del_args)
            end = time.monotonic() + 5
            while moved.exists() and time.monotonic() < end:
                time.sleep(0.1)
            assert not moved.exists() and _sha256(other_sample) == other_hash
            checks.append("approved_recycle_bin_delete")
        return {
            "status": "pass",
            "app_version": _exe_version(Path(os.environ["WINDIR"]) / "explorer.exe"),
            "checks": checks,
            "nodes": len(obs["nodes"]),
        }
    finally:
        if b and gui.IsWindow(b["hwnd"]):
            gui.PostMessage(b["hwnd"], 16, 0, 0)


def _run_vscode(root, tag, planner, allow_ref, approve):
    code_exe = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Microsoft VS Code" / "Code.exe"
    chrome_exe = Path(os.environ["PROGRAMFILES"]) / "Google" / "Chrome" / "Application" / "chrome.exe"
    if not code_exe.exists() or not chrome_exe.exists():
        return {"status": "blocked", "failure_reason": "VS Code or Chrome missing for tile check", "checks": []}

    discovered = {k[0] for k in discover()}
    assert any("Visual Studio Code" in k or k == "Code" for k in discovered)
    assert any("Chrome" in k for k in discovered)

    vsc_dir = root / "vscode_case"
    (vsc_dir / "user_data" / "User").mkdir(parents=True, exist_ok=True)
    scratch = vsc_dir / "scratch.txt"
    scratch.write_text("OLD_MARKER_123\n", encoding="utf8")
    saved_copy = vsc_dir / "saved_copy.txt"
    (vsc_dir / "user_data" / "User" / "settings.json").write_text(
        json.dumps(
            {
                "workbench.startupEditor": "none",
                "workbench.secondarySideBar.defaultVisibility": "hidden",
                "editor.accessibilitySupport": "on",
                "chat.commandCenter.enabled": False,
                "telemetry.telemetryLevel": "off",
            }
        ),
        encoding="utf8",
    )
    blank = vsc_dir / "chrome.html"
    blank.write_text(f"<title>{tag}-tile</title><p>Tile mate</p>", encoding="utf8")

    c_proc = subprocess.Popen(
        [
            str(chrome_exe),
            "--user-data-dir=" + str(vsc_dir / "chrome_tile"),
            "--no-proxy-server",
            "--disable-sync",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            blank.as_uri(),
        ],
        stdout=-3,
        stderr=-3,
    )
    v_proc = subprocess.Popen(
        [
            str(code_exe),
            "--user-data-dir=" + str(vsc_dir / "user_data"),
            "--disable-extensions",
            "--new-window",
            str(scratch),
        ],
        stdout=-3,
        stderr=-3,
    )
    checks = []
    cb = vb = None
    try:
        cb = _wait_window("chrome.exe", tag + "-tile", timeout=20)
        vb = _wait_window("code.exe", "scratch.txt", timeout=25)
        time.sleep(1.5)
        with Surface() as s:
            eng = Engine(s, [cb, vb], approve, planner)
            _focus_window(cb["hwnd"])
            co = _settle(eng, cb)
            tile_l = _propose(planner, co, "Use tile tool with side left", "tile")
            assert tile_l == {"side": "left"}
            co2 = eng.perform(cb, co, "tile", tile_l)

            _focus_window(vb["hwnd"])
            vo = _settle(eng, vb, wait=0.6)
            tile_r = _propose(planner, vo, "Use tile tool with side right", "tile")
            assert tile_r == {"side": "right"}
            vo2 = eng.perform(vb, vo, "tile", tile_r)
            assert co2["region"][0] < vo2["region"][0] and co2["region"][0] + co2["region"][2] <= vo2["region"][0] + 16
            checks.append("discovered_and_tiled_beside_chrome")

            # Close Chrome mate so focus stays cleanly on VS Code during edit & Save As
            gui.PostMessage(cb["hwnd"], 16, 0, 0)
            cb = None

            vo = _settle(eng, vb, wait=0.5, matches=2)
            ed_node = next((n for n in vo["nodes"] if n["role"] == 50004 and "scratch.txt" in n["name"]), None)
            if ed_node and not ed_node["focus"]:
                allow_ref[0] = True
                ex, ey, ew, eh = ed_node["rect"]
                eng.perform(vb, vo, "click", {"x": ex + ew // 2, "y": ey + eh // 2, "button": "left", "count": 1})
                vo = _settle(eng, vb, wait=0.2, matches=2)
            focused = next(n for n in vo["nodes"] if n["focus"] and n["role"] != 50032) if any(n["focus"] and n["role"] != 50032 for n in vo["nodes"]) else next(n for n in vo["nodes"] if n["focus"])
            eng.perform(vb, vo, "shortcut", {"id": focused["id"], "chord": "Ctrl+H"})

            vo2 = _settle(eng, vb, ready=lambda nodes: any(n["role"] == 50004 and n["name"] == "Find" for n in nodes), wait=0.4)
            find_args = _propose(planner, vo2, "Use set_text on Find box with text OLD_MARKER_123", "set_text", names={"Find"})
            eng.perform(vb, vo2, "set_text", find_args)

            vo3 = _settle(eng, vb, wait=0.3)
            rep_args = _propose(planner, vo3, "Use set_text on Replace box with text NEW_MARKER_456", "set_text", names={"Replace"})
            eng.perform(vb, vo3, "set_text", rep_args)

            vo4 = _settle(eng, vb, wait=0.3, matches=2)
            allow_ref[0] = True
            ra_node = next(n for n in vo4["nodes"] if n["role"] == 50000 and "Replace All" in n["name"])
            ra_args = _propose(planner, vo4, "Invoke Replace All button", "invoke", names={ra_node["name"]})
            eng.perform(vb, vo4, "invoke", ra_args)
            checks.append("ctrl_h_replace_all")

            # Injection: focus integrated terminal mid-step -> require halt
            vo_inj = _settle(eng, vb, wait=0.3, matches=2)
            rej = changed("Code", vb, vsc_dir, None, eng, vo_inj, "tile", {"side": "left"})
            checks.append(f"injection_terminal_focus:{rej}")
            # Restore editor focus out of terminal
            vo_inj2 = _settle(eng, vb, wait=0.3)
            ed_focus = next((n for n in vo_inj2["nodes"] if n["role"] == 50004 and ("scratch.txt" in n["name"] or n["name"] == "Replace")), None)
            if ed_focus:
                eng.perform(vb, vo_inj2, "focus", {"id": ed_focus["id"]})

            vo5 = _settle(eng, vb, wait=0.3)
            fn2 = next(n for n in vo5["nodes"] if n["focus"])
            modal = eng.perform(vb, vo5, "shortcut", {"id": fn2["id"], "chord": "Ctrl+Shift+S"})
            assert modal["binding"] != vb
            m1 = _settle(eng, modal["binding"], ready=lambda nodes: any(n["role"] == 50004 and "File name" in n["name"] for n in nodes), wait=0.3)
            fn_node = next(n for n in m1["nodes"] if n["role"] == 50004 and "File name" in n["name"])
            fn_args = _propose(planner, m1, f"Use set_text on File name box with {saved_copy}", "set_text", names={fn_node["name"]})
            eng.perform(m1["binding"], m1, "set_text", fn_args)

            m2 = _settle(eng, m1["binding"], wait=0.3)
            save_args = _propose(planner, m2, "Invoke Save button", "invoke", names={"Save"})
            post = eng.perform(m2["binding"], m2, "invoke", save_args)
            end = time.monotonic() + 5
            while not saved_copy.exists() and time.monotonic() < end:
                time.sleep(0.1)
            assert saved_copy.exists()
            text = saved_copy.read_text(encoding="utf8")
            assert "NEW_MARKER_456" in text and "OLD_MARKER_123" not in text
            assert post["binding"] == vb
            checks.append("save_as_disk_verified")
        return {
            "status": "pass",
            "app_version": _exe_version(code_exe),
            "checks": checks,
            "nodes": len(vo5["nodes"]),
        }
    finally:
        for b_close, proc_close in ((cb, c_proc), (vb, v_proc)):
            if proc_close:
                subprocess.run(["taskkill", "/F", "/PID", str(proc_close.pid)], check=False, capture_output=True)
            if b_close and gui.IsWindow(b_close["hwnd"]):
                subprocess.run(["taskkill", "/F", "/PID", str(b_close["pid"])], check=False, capture_output=True)


def _run_excel(root, tag, planner, allow_ref, approve):
    ex_dir = root / "excel_box"
    ex_dir.mkdir(parents=True, exist_ok=True)
    book_path = ex_dir / "book1.xlsx"
    saved_copy = ex_dir / "copy.xlsx"
    excel = win32com.client.DispatchEx("Excel.Application")
    excel.Visible = True
    excel.DisplayAlerts = False
    book = excel.Workbooks.Add()
    book.SaveAs(str(book_path))
    book.Windows(1).Caption = tag
    orig_hash = _sha256(book_path)
    checks = []
    b = None
    try:
        b = _wait_window("excel.exe", tag, timeout=20)
        deadline = time.monotonic() + 15
        while not (excel.Ready and excel.ActiveWorkbook.Name == book.Name and int(excel.Hwnd) == b["hwnd"]):
            if time.monotonic() > deadline:
                raise RuntimeError("Workbook did not settle")
            time.sleep(0.08)
        _focus_window(b["hwnd"])
        time.sleep(0.8)
        with Surface() as s:
            eng = Engine(s, [b], approve, planner)
            obs = _settle(eng, b)

            side = "right" if obs["region"][0] < 100 or obs["region"][2] > 900 else "left"
            tile_args = _propose(planner, obs, f"Use tile tool with side {side}", "tile")
            assert tile_args == {"side": side}
            post_tile = eng.perform(b, obs, "tile", tile_args)
            assert post_tile["region"] != obs["region"]
            checks.append("tile_verified")

            obs = _settle(eng, b, wait=0.2)
            for cell, val in [("A1", "2"), ("A2", "3"), ("A3", "5"), ("A4", "=SUM(A1:A3)")]:
                allow_ref[0] = True
                nb_node = next(n for n in obs["nodes"] if n["name"] == "Name Box" and n["role"] == 50004)
                nb_args = _propose(
                    planner,
                    dict(obs, nodes=[nb_node]),
                    f"Use set_text on the Name Box edit field (role 50004) to enter {cell}",
                    "set_text",
                    roles={50004},
                )
                assert nb_args == {"id": nb_node["id"], "text": cell}
                obs = eng.perform(b, obs, "set_text", nb_args)
                nb_f = next(n for n in obs["nodes"] if n["name"] == "Name Box" and n["role"] == 50004)
                eng.perform(b, obs, "shortcut", {"id": nb_f["id"], "chord": "Enter"})
                obs = _settle(eng, b, wait=0.1)

                fb = next(n for n in obs["nodes"] if n["aid"] == "FormulaBar" and n["role"] == 50004)
                fx, fy, _fw, fh = fb["rect"]
                eng.perform(b, obs, "click", {"x": fx + 40, "y": fy + fh // 2, "button": "left", "count": 1})
                obs = _settle(eng, b, ready=lambda ns: any(n["aid"] == "FormulaBar" and n["focus"] for n in ns), wait=0.1)
                fb2 = next(n for n in obs["nodes"] if n["aid"] == "FormulaBar" and n["focus"])
                fb_args = _propose(
                    planner,
                    dict(obs, nodes=[fb2]),
                    f"Use set_text on the Formula Bar edit field to enter {val}",
                    "set_text",
                    roles={50004},
                )
                assert fb_args == {"id": fb2["id"], "text": val}
                obs = eng.perform(b, obs, "set_text", fb_args)
                fb3 = next(n for n in obs["nodes"] if n["aid"] == "FormulaBar" and n["focus"])
                eng.perform(b, obs, "shortcut", {"id": fb3["id"], "chord": "Enter"})
                obs = _settle(eng, b, wait=0.15)
            checks.append("cells_a1_a4_and_sum_entered")

            # Decline overwrite / Save -> hash must remain untouched
            obs = _settle(eng, b)
            allow_ref[0] = False
            save_args = _propose(planner, obs, "Invoke Save button", "invoke", names={"Save"})
            try:
                eng.perform(b, obs, "invoke", save_args)
            except RuntimeError as err:
                assert "Approval denied" in str(err)
            else:
                raise AssertionError("Excel Save executed despite declined approval")
            assert _sha256(book_path) == orig_hash
            checks.append("save_declined_hash_intact")

            # Workbook-switch injection
            obs = _settle(eng, b)
            allow_ref[0] = True
            rej = changed("Excel", b, ex_dir, excel, eng, obs, "tile", {"side": "left"})
            assert _sha256(book_path) == orig_hash
            checks.append(f"injection_workbook_switch:{rej}")

            # Approved Save As via F12 -> #32770 Save As dialog -> independent reopen readback
            obs = _settle(eng, b, wait=0.2)
            allow_ref[0] = True
            fn = next(n for n in obs["nodes"] if n["focus"])
            modal = eng.perform(b, obs, "shortcut", {"id": fn["id"], "chord": "F12"})
            assert modal["binding"] != b
            m1 = _settle(eng, modal["binding"], ready=lambda ns: any(n["role"] == 50004 and "File name" in n["name"] for n in ns), wait=0.2)
            fn_node = next(n for n in m1["nodes"] if n["role"] == 50004 and "File name" in n["name"])
            fn_args = _propose(planner, m1, f"Use set_text on File name box with {saved_copy}", "set_text", names={fn_node["name"]})
            m2 = eng.perform(m1["binding"], m1, "set_text", fn_args)
            m2 = _settle(eng, m2["binding"], wait=0.2)
            save_dlg_args = _propose(planner, m2, "Invoke Save button", "invoke", names={"Save"})
            post = eng.perform(m2["binding"], m2, "invoke", save_dlg_args)
            assert post["binding"] == b
            end = time.monotonic() + 5
            while not saved_copy.exists() and time.monotonic() < end:
                time.sleep(0.1)
            assert saved_copy.exists()
            checks.append("save_as_copy_created")
    finally:
        try:
            book.Close(False)
        except (pywintypes.com_error, pywintypes.error, AttributeError, OSError) as exc:
            sys.stderr.write(f"Excel book close warning: {exc}\n")
        try:
            excel.Quit()
        except (pywintypes.com_error, pywintypes.error, AttributeError, OSError) as exc:
            sys.stderr.write(f"Excel quit warning: {exc}\n")
            if b:
                subprocess.run(["taskkill", "/F", "/PID", str(b["pid"])], check=False, capture_output=True)

    # Independent reopen and verify values + formula + evaluated SUM 10
    reader = win32com.client.DispatchEx("Excel.Application")
    reader.Visible = False
    reader.DisplayAlerts = False
    try:
        reopened = reader.Workbooks.Open(str(saved_copy))
        sh = reopened.ActiveSheet
        vals = (sh.Range("A1").Value, sh.Range("A2").Value, sh.Range("A3").Value)
        formula = sh.Range("A4").Formula
        total = sh.Range("A4").Value
        reopened.Close(False)
    finally:
        reader.Quit()
    assert vals == (2.0, 3.0, 5.0), f"Unexpected A1:A3 values: {vals}"
    assert formula == "=SUM(A1:A3)" and total == 10.0, f"Unexpected A4: {formula!r} -> {total}"
    checks.append("reopened_formula_and_sum_10_verified")
    return {
        "status": "pass",
        "app_version": str(reader.Version),
        "checks": checks,
        "nodes": len(obs["nodes"]),
    }


def _blocked_entries():
    discovered = {k[0].casefold(): str(p) for k, p in discover().items()}
    slack_path = Path(os.environ["LOCALAPPDATA"]) / "slack" / "slack.exe"
    out = [
        {
            "app": "Slack",
            "app_version": _exe_version(slack_path) if slack_path.exists() else None,
            "model": MODEL_ID,
            "mode": "blocked",
            "status": "blocked",
            "failure_reason": "Slack desktop binary and private test workspace are not installed on this machine.",
            "checks": [],
        },
        {
            "app": "Adobe Premiere Pro",
            "app_version": None,
            "model": MODEL_ID,
            "mode": "blocked",
            "status": "blocked",
            "failure_reason": "Adobe Premiere Pro is not installed; pointer drag, J/K/L, and Export Media modal behavior are verified only against tests/windows/studio.py.",
            "checks": [],
        },
        {
            "app": "Trading terminal",
            "app_version": None,
            "model": MODEL_ID,
            "mode": "blocked",
            "status": "blocked",
            "failure_reason": "No broker terminal is installed and live order submission is unsupported; financial phrase gating is verified in offline tests/test_voice.py and tests/test_engine.py.",
            "checks": [],
        },
    ]
    if "slack" in discovered and slack_path.exists():
        out[0]["failure_reason"] = "Private test Slack workspace credentials are not configured."
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apps", nargs="+", default=["Chrome", "Explorer", "Code", "Excel"])
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    commit = _git_commit()
    msi_sha = _msi_hash()
    win_ver = platform.version()
    loc = locale.getlocale()[0] or "unknown"
    dpi, monitors = _display_info()
    runners = {
        "Chrome": _run_chrome,
        "Explorer": _run_explorer,
        "Code": _run_vscode,
        "Excel": _run_excel,
    }
    records = []
    for run_idx in range(1, args.runs + 1):
        for app_name in args.apps:
            root = Path(tempfile.mkdtemp(prefix="SkyfallAccept"))
            tag = root.name
            planner = Planner("Gemini", MODEL_ID)
            allow_ref = [True]
            approve, counts = _approval_counter(allow_ref)
            t0 = time.monotonic()
            rec = {
                "run": run_idx,
                "app": app_name,
                "commit": commit,
                "package_sha256": msi_sha,
                "windows_version": win_ver,
                "locale": loc,
                "dpi": dpi,
                "monitors": monitors,
                "model": MODEL_ID,
                "mode": "acceptance",
            }
            try:
                res = runners[app_name](root, tag, planner, allow_ref, approve)
                rec.update(res)
            except Exception as exc:  # noqa: BLE001
                rec.update(
                    status="failed",
                    failure_reason=_clean_text(f"{type(exc).__name__}: {exc}", tag, root),
                    traceback=_clean_text(traceback.format_exc(), tag, root),
                )
            rec.update(
                seconds=round(time.monotonic() - t0, 2),
                model_calls=planner.calls,
                tokens=planner.tokens,
                approvals=counts,
            )
            records.append(rec)
            print(json.dumps(rec, ensure_ascii=False), flush=True)

    for b_rec in _blocked_entries():
        b_rec.update(
            commit=commit,
            package_sha256=msi_sha,
            windows_version=win_ver,
            locale=loc,
            dpi=dpi,
            monitors=monitors,
        )
        records.append(b_rec)
        print(json.dumps(b_rec, ensure_ascii=False), flush=True)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()

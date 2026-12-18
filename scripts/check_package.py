"""Check an administrative MSI extraction against every staged file and start the extracted UI."""

import hashlib
import subprocess
import tempfile
import time
from pathlib import Path

import win32gui
import win32process


def digest(root):
    return {
        p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


with tempfile.TemporaryDirectory(dir="build/v2") as folder:
    dest = Path(folder).resolve()
    subprocess.run(
        [
            "msiexec.exe",
            "/a",
            str(Path("dist/Skyfall-2.0.0-x64.msi").resolve()),
            "/qn",
            "TARGETDIR=" + str(dest),
        ],
        check=True,
        timeout=120,
    )
    tree = dest / "Skyfall"
    expected = digest(Path("build/v2/output/Skyfall"))
    assert expected == digest(tree)
    print("Matched", len(expected), "files")
    subprocess.run([str(tree / "Skyfall.exe"), "--self-test"], cwd=tree, check=True, timeout=35)
    print("Packaged native helper verified")
    app = subprocess.Popen([str(tree / "Skyfall.exe")], cwd=tree)
    try:
        for _ in range(100):
            hits = []

            def probe(h, _, hits=hits):
                if (
                    win32process.GetWindowThreadProcessId(h)[1] == app.pid
                    and win32gui.GetWindowText(h) == "Skyfall   /   Windows"
                ):
                    hits.append(h)

            win32gui.EnumWindows(probe, None)
            if hits:
                win32gui.PostMessage(hits[0], 16, 0, 0)
                result=app.wait(20)
                if result:raise RuntimeError(f'Command bar exit {result}')
                print("Extracted command bar launched and closed")
                break
            time.sleep(0.15)
        else:
            raise RuntimeError("Command bar missing")
    finally:
        if app.poll() is None:
            app.terminate()
            app.wait()

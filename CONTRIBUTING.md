# Windows development

Use a 64-bit Python 3.12 build host, Rust with a Windows linker and a normal interactive Windows session for GUI tests. Python 3.12 is required by the current MSI builder. From the repository root in PowerShell run

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r scripts/build-requirements.txt
$env:PYTHONPATH = "$PWD\src"
cargo build --release --locked --manifest-path clients/Cargo.toml --bins
cargo test --release --locked --manifest-path clients/Cargo.toml
python -m pytest -q
.\scripts\build_windows.ps1 -Development
python scripts/check_package.py
python tests/windows/fixture.py
python tests/windows/cross_app.py
python tests/windows/speech.py
python tests/windows/voice_flow.py
python tests/windows/spatial.py
```

The build downloads the pinned Vosk English model archive on first use and checks its SHA-256 digest. Normal release mode requires a signing certificate thumbprint and SignTool. Never distribute the development build as a signed release.

The live tests run in the foreground, create temporary profiles and may change window positions. In a disposable interactive session with Chrome, Excel, VS Code and Gemini access configured, run `python tests/windows/acceptance.py --out benchmarks/windows/acceptance.jsonl` (add `--runs 5` for repeated reliability checks) or `python tests/windows/apps.py 5`. Slack, Adobe Premiere Pro and trading terminals are marked blocked unless installed and configured locally. Do not use the machine during the run. Review individual JSON results, including failures and blocked cases, before updating any claims.

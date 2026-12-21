# Benchmarks and verification

## Live desktop provider checks on 2026-12-21

The final paired run of `python tests/windows/live_providers.py NVIDIA Gemini` used the release Windows helper and a disposable Win32 form. Each provider focused the Name field, set the requested text once and finished. The test independently read the field through Windows and compared it with the expected string. The password field stayed masked.

| Provider | Requests | Observed result |
|---|---:|---|
| NVIDIA Nemotron 3.5 Super VL | 4 | Image screening returned HTTP 503. Three controls-only requests completed the task on the same model. |
| Gemini 3.1 Flash-Lite | 4 | The model proposed the same edit twice. Skyfall withheld the duplicate and the model finished on the next request. |

This opt-in test uses saved or environment credentials and may incur provider charges. Build the release `skyfall-fixture` and `skyfall-surface` binaries first. It exercises the Python engine with real provider calls and native input. It does not measure general application reliability, speech recognition or NVIDIA image processing success.

## Earlier baseline

Measured results below are recorded on **Windows 11 x64** (`10.0.26300`, `English_United States`, single monitor, `96 DPI`, commit `e2eb3c4`) against the rebuilt development package and native helper:

- **Development MSI (`dist/Skyfall-2.0.0-x64.msi`)**: `114,327,552` bytes, `317` files, unsigned development build, SHA-256 `95e1c95d4709cb6709398c25e7eac6700bdd65418a4f0505c74969206abec469`
- **Native helper (`build/v2/skyfall-surface.exe`)**: SHA-256 `076c16024138108f91c416acbb44ad6e539528dbe1390af06ce54fb11447adfd`
- **Limitation on display coverage**: This host has 1 monitor at `96 DPI`. Mixed-DPI multi-monitor runs were **not** executed and remain untested.

## Offline, packaging and local privacy checks

All checks below ran cleanly after the final code edit and MSI rebuild:

| Suite | Command | Result | Evidence |
|---|---|---|---|
| Python unit & contract suite | `pytest -q -p no:cacheprovider` | **38/38 passed** (schema parity, policy rules, DPAPI/Credential Manager round-trip, repair crop, verify caret-noop/OCR checks, voice routing) | [`tests/test_engine.py`](tests/test_engine.py), [`tests/test_voice.py`](tests/test_voice.py) |
| Rust workspace release tests | `cargo test --manifest-path clients/Cargo.toml --locked --release` | **5/5 passed** (`2` firewall tests, `2` pointer/chord tests, `1` Chrome title normalization test) | [`clients/core/tests/firewall.rs`](clients/core/tests/firewall.rs), [`clients/windows/src/`](clients/windows/src/) |
| MSI extraction & runtime self-test | `python scripts/check_package.py` | **Passed**: administrative extract matched all `317` files, `Skyfall.exe --self-test` passed, extracted command bar launched and exited cleanly | [`scripts/check_package.py`](scripts/check_package.py) |
| Privacy firewall fixture | `python tests/windows/fixture.py` | **Passed**: native WinRT OCR, password mask & pinned redaction rect, `SKYFALL_NEVER_SHARE`, PID/start-time reuse rejection, exact input, read-only no-op rejection | [`benchmarks/windows/fixture.txt`](benchmarks/windows/fixture.txt) |
| Cross-app offline workflow replay | `python tests/windows/cross_app.py` | **Passed**: Chrome draft → Explorer selection replay after restart with Unicode variable & 16-digit value, `0` model calls | [`benchmarks/windows/cross_app.txt`](benchmarks/windows/cross_app.txt) |
| Timeline canvas & modal test app | `python tests/windows/spatial.py` | **Passed**: unapproved drag denied, approved track drag (`341`), `J`/`K`/`L` transport keys, `Ctrl+M` owned `Export Media` dialog admission and `Save` return (`tests/windows/studio.py` mock Qt window, **not** Adobe Premiere Pro) | [`benchmarks/windows/studio.json`](benchmarks/windows/studio.json) |

## Speech hardware and SAPI-to-Vosk checks

Recorded locally with `vosk-model-small-en-us-0.15` (16 kHz mono PCM) and Windows SAPI TTS (`tests/windows/speech.py`, `tests/windows/voice_flow.py`):

| Suite | Result | Details | Raw output |
|---|---|---|---|
| End-to-end voice command + approval flow (`voice_flow.py`) | **Passed** | SAPI audio → Vosk → `Bar`: `"skyfall save"` (`0.751`) + `"cancel"` (`1.0`) cancelled cleanly; `"skyfall save"` (`0.752`) + `"confirm"` (`1.0`) committed `"Saved"`; `"stop"` (`1.0`) cancelled session | [`benchmarks/windows/voice-flow.json`](benchmarks/windows/voice-flow.json) |
| Hardware mic + 8 synthetic phrases (`speech.py`) | **8/9 passed** | Live microphone capture (`32,000` bytes / 1 s, `0` dropped), `"skyfall help"` (`0.818`), `"pause"` (`0.801`), `"resume"` (`1.0`), `"stop"` (`1.0`), `"cancel"` (`1.0`), `"confirm"` (`1.0`), `"do not confirm"` (`1.0` rejected cleanly). **1 failure**: SAPI `"skyfall press control s"` decoded as `"sky fall press control us"` (`0.797`) and was rejected safely rather than mapped to `"s"` | [`benchmarks/windows/speech.json`](benchmarks/windows/speech.json) |

## Real Windows acceptance matrix (`gemini-3.1-flash-lite`)

Run with `python tests/windows/acceptance.py --runs 5 --out benchmarks/windows/acceptance.jsonl` (`n = 5` iterations per installed app from fresh profiles/workbooks, sending only scoped controls to Gemini with live failure injections and local approval accounting). Task text, raw keystrokes and screenshots are omitted from logs.

| App | Status | Pass / Total | Median pass time | Median model calls / tokens | Verified scenarios & injections | Observed failures / blocks |
|---|---|---:|---:|---:|---|---|
| **VS Code** (`1.151.0.0`) | **4/5 pass** | 4 / 5 | 45.85 s | 7 / 5,467 | Discovered & tiled beside Chrome; `Ctrl+H` Find/Replace `OLD_MARKER_123` → `NEW_MARKER_456`; injected terminal focus stopped (`Window context changed`); `Ctrl+Shift+S` `#32770` Save As verified on disk | Run 1 failed at `tile` (`RuntimeError: Target changed`) |
| **Chrome** (`159.0.8154.60`) | **3/5 pass** | 3 / 5 | 12.25 s | 3 / 2,290 | Password masked (`fixture-secret` absent); raster `<canvas>` label (`RASTER 42`) read by native OCR; `Draft` typed with `0` submissions; declined `Submit` kept `0` submissions; injected tab switch aborted (`Approval invalidated`); approved `Submit` produced `Receipt 1` | Run 2 failed initial settle (`RuntimeError: scope`); Run 3 failed before approved submit (`RuntimeError: Target changed`) |
| **Excel** (`16.0`) | **2/5 pass** | 2 / 5 | 86.62 s | 12 / 9,428 | Window tiled; `A1:A3` (`2`, `3`, `5`) and `A4` (`=SUM(A1:A3)`) entered via `Name Box` + `FormulaBar`; declined `Save` left original `.xlsx` hash intact; workbook switch injection aborted (`Target changed`); `F12` `#32770` Save As created copy and independent COM reopen verified `10.0` result & formula | Run 1 failed at `tile` (`RuntimeError: scope`); Run 2 failed initial settle (`RuntimeError: Target changed`); Run 3 hit Gemini `TimeoutError: The read operation timed out` |
| **File Explorer** (`10.0.26100.10248`) | **1/5 pass** | 1 / 5 | 42.59 s | 7 / 5,327 | `Ctrl+Shift+N` new folder renamed `RenamedBox`; `sample.txt` moved via Cut/Paste with SHA-256 preserved; declined `Delete` left file intact; on-disk file substitution aborted (`File identity changed`); approved Recycle Bin delete removed copy | Run 2 (`inspection or dispatch failed`), Run 3 (`Target changed`), Run 4 (`scope`) stopped around `Ctrl+Shift+N`; Run 5 stopped on `Cut` (`No verified change`) |
| **Slack** | **Blocked** | 0 / 0 | — | — | Not run | Slack desktop app and private test workspace are not installed |
| **Adobe Premiere Pro** | **Blocked** | 0 / 0 | — | — | Only `tests/windows/studio.py` Qt timeline proxy passed (`studio.json`) | Adobe Premiere Pro is not installed |
| **Trading terminal** | **Blocked** | 0 / 0 | — | — | Only offline order-confirmation policy tests passed (`tests/test_voice.py`, `tests/test_engine.py`) | No broker terminal installed; live order automation unsupported |

Raw per-run JSONL evidence: [`benchmarks/windows/acceptance.jsonl`](benchmarks/windows/acceptance.jsonl).

### Narrow pre-release baseline checks

Prior narrower single-step live runs (`Chrome` Draft typing, `Explorer` file selection, `Code` & `Excel` single-window tiling) remain archived in [`benchmarks/windows/planner-final.jsonl`](benchmarks/windows/planner-final.jsonl) (`20/20 pass`, 1 model call per run) and [`benchmarks/windows/injections-first.jsonl`](benchmarks/windows/injections-first.jsonl) (`4/4` target-change rejections).

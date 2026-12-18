<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/skyfall-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/skyfall-logo-light.png">
    <img src="assets/skyfall-logo-light.png" alt="Skyfall" width="320">
  </picture>
</h1>

<p align="center">
  <a href="https://github.com/rushmanthnalluri/sky-fall/actions/workflows/ci.yml"><img src="https://github.com/rushmanthnalluri/sky-fall/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/Windows-desktop-2756cf" alt="Windows desktop">
  <img src="https://img.shields.io/badge/macOS-14%2B-black?logo=apple" alt="macOS 14 or later">
  <img src="https://img.shields.io/badge/Linux-X11%20%2F%20Wayland%20preview-4c566a" alt="Linux X11 and Wayland preview">
</p>

<p align="center"><b>Speak a task. See the plan.</b></p>

Skyfall turns a spoken or typed request into a plan you can inspect before letting it control your desktop. Try “Find the export button” in Guide, preview the proposed clicks, or record a Windows routine to repeat a task without calling a model.

[Try it offline](#try-it-offline) · [Windows](#windows-desktop) · [macOS](#macos) · [Linux preview](#linux) · [Privacy](#what-leaves-your-computer) · [Contribute](#contributing)

<p align="center">
  <img src="docs/assets/command-bar.png" width="542" alt="Skyfall floating command bar on Windows showing Preview mode, Gemini selector, dictation toggle, and submit button.">
  <img src="docs/assets/listening.png" width="130" alt="Skyfall listening status orb with Stop button.">
</p>

## Try it offline

With Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/), run these commands in PowerShell or a POSIX shell. Installation downloads dependencies. The demo itself works offline, even on a headless machine.

```sh
git clone https://github.com/rushmanthnalluri/sky-fall
cd sky-fall
uv venv --seed --python 3.12
uv pip install -e .
uv run --no-project skyfall demo
```

Already installed Skyfall? Run **`skyfall demo`**. A scripted model proposes five commands against a generated screen. The real parser, safety checks and dry-run executor show what would happen. Look for `click 640 360`, `type "hello from Skyfall"` and `result: done`. No API key, display permissions or microphone are needed. The demo ignores your configuration and leaves no task history or run log by default.

To explore the timing data, activate the environment with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in Bash. Then run the following commands.

```sh
skyfall demo --runs-dir demo-runs
skyfall replay demo-runs
skyfall replay demo-runs --summary
```

Replay reads the newest JSONL log in the directory and never executes its commands. `--summary` shows counts and median milliseconds for measured intervals, omitting paths, model names and task text. The demo measures a local script. See [benchmarks](BENCHMARKS.md) for other workloads.

## Install

Choose a client for real desktop tasks. These are [source builds](#build-installers-from-source). Signed releases are not yet available.

| Platform | Interface | How to stop an acting session |
|---|---|---|
| [Windows](#windows-desktop) | Floating bar with Preview, Guide, Background and Drive | Press **Esc twice** within one second |
| [macOS](#macos) | Menu bar with Dry-run, Guide, Background and opt-in Drive | Press **Esc twice** within one second |
| [Linux preview](#linux) | Rust client with dry-run, Guide and Background | X11 uses **Esc twice**. Wayland uses the portal shortcut, normally **Super+Esc** |

**Before sharing a real screen**, close sensitive windows and review [what leaves your computer](#what-leaves-your-computer). Preview and dry-run prevent input. They can still send screenshots and task text to your chosen providers.

### Windows desktop

Requires Windows 10/11 and Python 3.12 or 3.13. In PowerShell:

```powershell
git clone https://github.com/rushmanthnalluri/sky-fall
Set-Location sky-fall
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[desktop,voice,local-stt]"
.\.venv\Scripts\python -m skyfall desktop
```

After setup, double-click **`Skyfall.cmd`** to launch the floating bar (or install `.[desktop]` for text-only mode).

Choose **Try demo** to use the sample screen. To share a real display, [build the Windows capture helper](#build-the-windows-capture-helper) first.

- **Floating bar & shortcuts:** Toggle visibility from anywhere with **Ctrl+Space** (fallback **Ctrl+Alt+Space**), or click the tray icon. Click the blue orb or mode chip to open **Controls**, **History**, **Voice setup**, and **Privacy**.
- **Dictation & Voice Drive:** Press **Ctrl+D** or **Ctrl+M** to dictate a local draft (**Esc** discards; dictation never types into another app). Click **Voice Drive** or press **Ctrl+Shift+D** for hands-free spoken tasks with **Listening** / **Stop** controls; Voice Drive ends on `"stop"`, clicking **Stop**, **Ctrl+Space**, **Esc twice**, 1 minute of silence, or 10 minutes total.
  In **Voice setup**, choose a recognition language or **Auto detect**. The desktop defaults to English when no language is configured. It prefers Whisper Turbo when installed. The Windows workspace remembers your model and language selections locally and skips a saved model if it has been removed. Whisper Small uses less memory. Wait for **Listening** before speaking. For unusual names, use the mic to edit the transcript first.
  Windows desktop Drive opens supported apps (including Notepad, Calculator, Paint, Chrome, Edge, Firefox, Antigravity, and VS Code) and websites directly. With the local safety model, a standalone launch uses no screenshot and accepts only one open command. Try “Open YouTube”, “Launch Calculator”, “Play Here Comes the Sun on YouTube”, or “Open YouTube and search for live music and play it”. For explicit song or live-music requests, Windows Drive sends the query to YouTube, checks public video results for a matching official artist channel (or verified live music stream) and opens the watch link through the normal action gate. If no match is available, it opens search results and asks for the song and artist. Reply with a title and artist such as “Hello by Adele” or say “no” to clear the question. Explicit split-screen layout commands such as “Open Antigravity on the right and play live music on YouTube on the left” place both windows side by side on the selected display and verify their bounds.

  For playback requests, the Windows desktop app checks the exact watch URL and the English YouTube player controls through Windows UI Automation. If the player is paused at the start, Skyfall can invoke Play once while the browser stays in front. It reports playback as verified only when the seek position advances. An issued URL means playback is unverified. Browser autoplay settings, localized controls and accessibility support can affect the result. Playback progress does not establish speaker volume.
  During a task say **pause** to discard the current plan. Say **change task to find maps** to replace the request, then **resume** to plan from a fresh screen. If input has already started, Skyfall requires a replacement request before resuming. Recognition takes time, so use **Esc twice** for an immediate stop.
- **Safety model** in Controls defaults to local checks when the planner runs on this PC. An explicit choice in Controls or a configured `decider` takes precedence. Check the destinations in the sharing prompt before continuing.
- **Review clicks** in Controls requests a second location from the planner or a separate reviewer you specify. The request includes the task and masked image without numbered badges or proposed coordinates. Disagreement, invalid output or timeout stops execution. This option adds latency and may cost another model call. It applies to planner pixel clicks, including double clicks. Local label commands and UI Automation actions use their own checks.
- **Save check** is enabled by default. English and Chinese unsaved indicators from accessibility text or optional local OCR block completion. Absence of an indicator does not prove a file was written.
- **Record routine** in History captures clicks in one selected Windows app for up to 60 seconds and 40 steps. Click each named field before typing. Search fields and supported public labels (City, Country, Category, Product, Project, Filter, Keyword, Keywords, Destination, Origin, Department, Subject, Title) become separate prompts at replay. Use only public phrases of up to 96 characters each. The combined request is limited to 512 characters. The template stores placeholders and control metadata. Avoid secrets in labels and routine names.
- Choose **Preview** or **Background**, then **Replay**. Desktop replay uses local UI Automation and the local safety checker, with no model key required. Missing or ambiguous controls stop the run. A changed label on a unique automation ID needs approval before input. Background replay reads typed values back before continuing. A button press alone does not prove the external outcome. The selected app itself may still use the network.
- **Demo & providers:** Pick **Try demo** for an offline sample screen (no mic, no desktop capture). Switch to **Use my own task** under **Controls** to select a provider (`openai:`, `anthropic:`, `gemini:`, `openrouter:`, `deepseek:`, `ollama:`, `lmstudio:`, `vllm:`, `openai-compatible:`), decider, and display or app target. API keys saved in Controls stay in **Windows Credential Manager**.
- **All four modes:**
  - **Preview:** Plans actions on your selected display or app without posting input.
  - **Background:** Acts inside one chosen app via UI Automation (`Invoke`, `Value`, `Toggle`, `SelectionItem`, `SetFocus`) without moving your pointer.
  - **Drive:** Types and clicks like a person (`15 ms/char` paced `SendInput`, 1,000-character limit per line, per-character modifier/takeover/foreground guards, floating `Cancel` / `Now` confirmation pill with exact `(HWND, PID)` focus restoration, and instant `Esc` twice stop). Elevated windows remain protected by Windows UIPI.
  - **Guide:** Draws click-through screen annotations (`box`, `circle`, `ellipse`, `arrow`, `step`, `label`, `point`) and markdown `answer` cards via a transparent overlay without acting.
- **Single-app capture, Privacy Firewall & DPAPI routines:** Under **Share**, pick **Entire display** or a single running app powered by `skyfall-surface.exe` (`Windows.Graphics.Capture` + `IsPassword` UI Automation blackout before JPEG encoding). Use **Select area** to restrict full-screen sharing and clicks to a dragged screen rectangle (`Esc` cancels), and toggle **Local OCR labels**, **Visual landmarks**, or **Save check** in **Controls**. On full-display capture, an incomplete accessibility scan blacks out all visible windows of the affected process. Single-app capture still stops on inspection failure. Under **Privacy**, configure **never-share apps**, **pinned redact regions**, and **local secret-pattern masking** (`sk-`, `ghp_`, `AIza`, `bearer`, card numbers). Under **History**, use **Record routine** to teach deterministic workflows replayed offline via UI Automation (DPAPI-encrypted in `~/.skyfall/workspace.sqlite`).

See [SECURITY.md](SECURITY.md), [clients/windows/README.md](clients/windows/README.md), and [docs/SMOKE_CHECKLIST.md](docs/SMOKE_CHECKLIST.md).

#### Build the Windows capture helper

Install [Rust 1.88+ for Windows](https://www.rust-lang.org/tools/install) with the MSVC toolchain and the Visual Studio **Desktop development with C++** workload, including a Windows SDK. Close Skyfall, then run this in PowerShell from the checkout you used for the Python install.

```powershell
cargo build --locked --release --manifest-path clients/Cargo.toml -p skyfall-windows --bin skyfall-surface
```

Restart **Skyfall.cmd**. The editable install finds `clients\target\release\skyfall-surface.exe` automatically with Cargo’s default target directory. Rebuild after updates. Older helpers lack full-screen password masking. If a stale copy is next to Python, in the installation’s `bin` folder or in `.tools`, it takes precedence over the Cargo build.

### macOS

Requires Apple silicon on macOS 14 or later, Xcode Command Line Tools (`xcode-select --install`), and Python 3.12 or 3.13 or [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/rushmanthnalluri/sky-fall
cd sky-fall
make app
open app/build/Skyfall.app
```

- **Menu-bar app & floating bar (`app/`):** Click the menu-bar icon to open the command bar, or hold push-to-talk (**⌃Space**, or **⌃⇧Space** with multiple keyboard layouts; **⌘D** inside the bar). Use `make app-stable` to reuse a local self-signed identity across rebuilds (`app/scripts/local-identity.sh`).
- **Four modes & safety:** `Dry-run`, `Background` (Accessibility element actions or `CGEvent.postToPid`), `Drive` (explicit opt-in in Settings, `Cancel / Now` pill), and `Guide` (companion annotations, never acts). **Esc twice** within 1 second stops everything.
- **Secure field masking (`SecureFieldMask`):** Holds frames fail-closed when Accessibility is missing or focus is unknown, and scans/blacks out password fields in native apps and Chromium/Chrome web content before JPEG encoding. Keys stay in the macOS login Keychain; logs write to `~/Library/Logs/Skyfall/brain.log`.
- **Headless CLI & offline tests:**

```bash
app/build/skyfall-client doctor
app/build/skyfall-client connect --brain ws://127.0.0.1:8765 --mode background --target-app FixtureApp
cd app && ./scripts/test.sh
```

> Note: macOS Swift builds, `FixtureApp` runs, and DMG packaging are verified on macOS CI runners. See [AUDIT.md](AUDIT.md).

### Linux

Use Python 3.12 or 3.13 for the brain and Rust 1.88+ with Cargo for the native client. On Linux, `skyfall-linux` handles display access and input. The standalone Python `skyfall run` capture path supports Windows and macOS.

Start the brain in the first terminal.

```bash
git clone https://github.com/rushmanthnalluri/sky-fall
cd sky-fall
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m skyfall serve --provider fake:demo --decider local
```

In a second terminal (simulated backend smoke test):

```bash
cargo run --locked --manifest-path clients/Cargo.toml -p skyfall-linux -- --fake --text "show me a dry run"
```

Headless clients support `dry-run` (default), `background`, and `guide` modes and refuse `drive`. Full X11/Wayland backend details and hardware test limits are documented in [clients/README.md#linux-client](clients/README.md#linux-client).

#### Linux AppImage

After [building the AppImage](#build-installers-from-source), you can run these commands without a desktop session or a separate Python installation. The demo uses a generated screen. The second command saves a sample log for replay.

```bash
./dist/Skyfall-linux-x86_64.AppImage --help
./dist/Skyfall-linux-x86_64.AppImage demo --runs-dir demo-runs
./dist/Skyfall-linux-x86_64.AppImage replay demo-runs --summary
```

If FUSE is unavailable, set `APPIMAGE_EXTRACT_AND_RUN=1` for the command. Use `client --help` for native client flags. Real Wayland capture needs the host PipeWire library and screen-sharing portal.

### Build installers from source

- **Windows MSI:** `make msi-windows` (or `.\scripts\build_windows.ps1`) packages the Qt workspace, `skyfall-windows.exe`, `skyfall-surface.exe`, hash-locked wheels (`scripts/brain-lock-windows.txt`), local-stt dependencies, and signed embeddable Python into `dist/Skyfall-windows-x64.msi`.
- **macOS DMG:** `make dmg` (verified via `make dmg-check`) builds `dist/Skyfall.dmg` for Apple silicon.
- **Linux AppImage:** `make appimage-linux` builds `dist/Skyfall-linux-x86_64.AppImage`.

See [docs/SMOKE_CHECKLIST.md](docs/SMOKE_CHECKLIST.md) for pre-release hardware checks.

## How it works

```mermaid
flowchart LR
    S[Screen stream<br/>change-gated, privacy-filtered] --> P
    V[Voice<br/>partial transcripts] --> D
    D{Decision model<br/>for me? done? risky?} --> P
    P[Planner model<br/>one command per line] -->|each line as it is written| G
    D --> G
    G[Safety gate + verifier<br/>rules, risk, checkpoints] --> E[OS client<br/>WGC/UIA, AX/Quartz, X11/Wayland]
    E --> M[Your desktop<br/>Windows / macOS / Linux]
    M -->|fresh frames| S
    U[You: Esc twice,<br/>mouse or keyboard] -.->|stop or pause| E
```

Every action flows from the brain over `ws://127.0.0.1:8765/v1/session` (authenticated with mutual owner HMAC when launched by a desktop workspace). On Windows, **closed-loop post-action verification** compares pre- and post-action focus, element text hashes, and cropped region pixels around mutating commands, stopping remaining streamed commands (`postcondition_failed`) if an action had no effect or focus drifted.

## Features

- **Cross-platform native workspaces & clients.** Rich Qt workspace on **Windows** (`Preview`, `Background`, `Drive`, `Guide`, `Privacy`, `History`, `Voice setup`), native SwiftUI menu-bar app on **macOS**, and Rust X11/Wayland/AT-SPI client on **Linux** over one strict schema ([`protocol/skyfall-protocol.v1.json`](protocol/skyfall-protocol.v1.json)).
- **Client-side Privacy Firewall & password blackout.** Never-share app blocks, pinned redaction rectangles, and local sensitive-pattern masking (`sk-`, `ghp_`, `AIza`, `bearer`, card numbers) filter frames and accessibility trees locally before JPEG encoding—alongside `IsPassword` blackout on Windows (`skyfall-surface.exe`), `SecureFieldMask` (including Chromium web views) on macOS, and AT-SPI password skipping on Linux.
- **Closed-loop verification & self-healing.** Checks target focus, element state, and local pixel changes after `click`, `type`, `press`, `el_press`, and `el_type`, halting remaining queued commands on unexpected drift while tolerating minor JPEG noise, throttling repeat replanning inside already-animating video regions, and keeping internal replans separate from user takeovers.
- **Teach-by-demonstration routines (Windows).** The desktop Replay button stops on unresolved steps. Other protocol clients without the local replay capability may still hand off to a configured planner.
- **Any model, any decider.** One `vendor:model` string selects OpenAI, Anthropic, Gemini, OpenRouter, DeepSeek, Ollama, LM Studio, vLLM, any OpenAI-compatible server, or your ChatGPT plan via Codex CLI (macOS/Linux).
- **On-device speech & instant commands.** Built-in ONNX Runtime speech models (`parakeet:v3`, `canary:180m-flash`, `whisper:small`, `whisper:turbo`) plus loopback-only `whisper-local`. Common actions (`scroll`, `next tab`, `zoom in/out`, `open`, `again`) execute locally in ~1 ms without a model call.
- **Live mode (preview) & MCP server.** Realtime multimodal streaming (`gemini-live:`, `openai-realtime:`) and local stdio/bearer-HTTP MCP server (`skyfall mcp`) exposing screen observation, planning, decisions, and gated actuation to external coding agents.
- **Six clocks & deterministic safety parity.** `skyfall replay` and `skyfall bench` break down observation, transport, inference, dispatch, app response, and feedback timing. Shared rule and grammar fixtures keep Python and Rust crates (`clients/brain/{pycompat,gate,lines}`) byte-for-byte aligned.

## Command line

Activate the environment with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in Bash. Run `skyfall doctor` to check the configured services and platform setup. It may probe configured server addresses. Use `skyfall demo` for an offline check.

| Command | What to expect |
|---|---|
| `skyfall doctor --strict` | Exit code 1 when the report lists fixes, including voice setup, data directory permissions and damaged local stores. Plain `doctor` keeps its informational exit status. |
| `skyfall doctor --ping-spec gemini:YOUR_MODEL_ID` | Send a short text request to one model. Repeat `--ping-spec` for more models. |
| `skyfall doctor --ping` | Try the default text probes for providers with keys. Provider charges may apply to either kind of ping. |
| `skyfall history` | Inspect the ten most recently updated CLI tasks, newest first. Shows IDs, statuses and UTC times without task text. |
| `skyfall history --status queued --limit 5 --json` | List up to five queued tasks for a script. Filter by `active`, `queued` or `done` and choose a limit from 1 to 100. |
| `skyfall replay runs/ --summary` | Print timing statistics for the most recently modified log. A partial final record produces a warning and exit code 1. |

**Windows and macOS** can also run a one-shot task from the terminal. With a local [Ollama](https://ollama.com/) server and the `gemma3:4b` vision model already loaded, try the following on a non-sensitive display.

```sh
skyfall run --dry-run --provider ollama:gemma3:4b --decider local --text "Where is the search box?"
```

For cloud models, [choose a provider](#use-any-model) and set its key in the environment. Use `--voice` with the voice extra or `--voice-file hello.wav` for a recorded request. Review the [speech settings](#voice-that-stays-on-this-computer) before supplying audio.

`--live` authorizes real input and starts a **new** run on the current screen. It can choose different actions from the preview. The input monitor is required in live mode. Press **Esc twice** within one second to stop. Linux users should follow the [two-terminal setup](#linux).

### Voice that stays on this computer

Two local options keep audio off the network (both block Live mode while active, since Live streams audio to a remote realtime endpoint):

1. **Built-in on-device models (`onnx-asr`).** For a Python source install use `python -m pip install -e ".[local-stt]"` on Python 3.12 or 3.13 before downloading weights.

   ```bash
   skyfall speech-model install parakeet:v3    # or whisper:small, canary:180m-flash, whisper:turbo
   skyfall serve --stt parakeet:v3
   ```

   Files download from Hugging Face pinned by revision, byte size, and SHA-256. On Windows you can install and select them directly under **Voice setup** in the floating bar.

2. **Loopback `whisper.cpp` server (`--stt whisper-local`):**
   Skyfall sends audio only to literal loopback (`127.0.0.1` or `::1`), rejects redirects, ignores proxies, and sends no API key. Start `whisper-server` (tested with `whisper.cpp` v1.9.5) on port `8178` (or set `SKYFALL_WHISPER_LOCAL_BASE_URL=http://127.0.0.1:PORT/v1`):

   ```bash
   git clone --depth 1 --branch v1.9.5 https://github.com/ggml-org/whisper.cpp
   cmake -S whisper.cpp -B whisper.cpp/build -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_SERVER=ON -DWHISPER_SDL2=OFF -DWHISPER_CURL=OFF
   cmake --build whisper.cpp/build -j 8 --target whisper-server
   curl -L --fail -o whisper.cpp/models/ggml-base.bin \
     https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin
   whisper.cpp/build/bin/whisper-server --host 127.0.0.1 --port 8178 \
     --inference-path /v1/audio/transcriptions -l auto -m whisper.cpp/models/ggml-base.bin
   ```

   In a second terminal, run `skyfall doctor --stt whisper-local --stt-language es`.

Per-app notes (`~/.skyfall/app-notes.json`) let you attach instructions sent only while a specific target app is active:

```bash
skyfall notes add Mail "Sign emails with 'Best, Sam'"
skyfall notes                           # list notes
skyfall notes remove Mail               # or: skyfall notes clear
```

## Live mode (preview)

The app server supports `skyfall serve --local-ocr --landmarks --goal-check --review-clicks`. Each flag also has a `--no-` form. With `skyfall run`, local OCR checks save status. Quoted-label commands are handled by app sessions. OCR, numbered landmarks and click review are opt-in. With Review clicks enabled, enter a separate vision provider and model in Controls or pass `--review-provider ollama:gemma3:4b` alongside `--review-clicks`. The reviewer receives the task and unmarked frame. Leaving it blank uses the planner again. Disagreement or a failed review blocks the click.

Live mode connects a realtime multimodal model (`gemini-live:<model>` default, `openai-realtime:<model>`, or offline `fake:fixture`; `qwen:<model>` is CLI-only/experimental) that hears audio continuously and watches changed frames (~1/s while speaking):

- **Tools & guardrails:** `act` (bounded line count, cancelled on denial), `find` (AX/UIA tree first, then grounding), `check`, `say`, and `task`, with a bounded 2 s reply timeout on `Stop`.
- **Single-app isolation:** When capturing one app, accessibility lookups read that app only and non-target pixels are masked out; password fields remain excluded/blacked out.

## Use it from other agents (MCP)

`skyfall mcp` serves MCP over stdio, or HTTP on loopback when `SKYFALL_MCP_TOKEN` (`openssl rand -hex 32`) is set (`skyfall mcp --http 127.0.0.1:8766`, Bearer token required).

```bash
claude mcp add skyfall -- skyfall mcp
```

Codex (`~/.codex/config.toml`) and Cursor (`.cursor/mcp.json`):

```toml
[mcp_servers.skyfall]
command = "skyfall"
args = ["mcp"]
```

```json
{ "mcpServers": { "skyfall": { "command": "skyfall", "args": ["mcp"] } } }
```

Exposed tools: `skyfall_observe`, `skyfall_run_task`, `skyfall_task_status`, `skyfall_tasks`, `skyfall_act`, `skyfall_decide`, `skyfall_point`, `skyfall_stop`, `skyfall_set_mode`. Start `skyfall serve` with your desktop client attached so MCP shares the live client session; without a client, `skyfall mcp` runs isolated `dry-run` only.

## Use any model

| Provider string | Backend |
|---|---|
| `openai:<model>` | OpenAI Responses API, streamed |
| `openai-realtime:<model>` | OpenAI Realtime over WebSocket |
| `anthropic:<model>` | Anthropic Messages API, streamed |
| `gemini:<model>` | Google Gemini, streamed |
| `gemini-live:<model>` | Gemini Live API (audio + frames) |
| `gemini-duplex:gemini-live-duplex-1` | Full-duplex Live backend for clients supporting live audio. Windows Voice Drive uses local speech recognition. |
| `gemini-computer-use:<model>` | Gemini Computer Use |
| `openrouter:<model id>` | OpenRouter, e.g. `openrouter:anthropic/claude-haiku-5.5` |
| `deepseek:<model>` | DeepSeek Chat Completions (`deepseek-v4-pro` is text-only) |
| `ollama:<model>`, `lmstudio:<model>`, `vllm:<model>`, `openai-compatible:<model>` | Local or self-hosted endpoints |
| `chatgpt:` / `chatgpt:<model>` | Codex CLI plan integration (macOS/Linux; locked down without shell/web/MCP; disabled on Windows due to POSIX ownership checks) |

**Decision backends (`--decider`):** `openai:gpt-6-luna`, `structured:<provider>`, `jev` / `jev:openrouter:typesafe/jev-1.14`, `nemotron` (local vLLM/SGLang via `SKYFALL_NEMOTRON_BASE_URL`, text-only fallback to offline floor on invalid reply), or `local` (offline heuristic).

**Local speech models (`--stt`):**

| Model | Download | Notes |
|---|---|---|
| `parakeet:v3` | 670 MB | Recommended; 25 European languages |
| `canary:180m-flash` | 580 MB | English, French, German, or Spanish (`stt_language`) |
| `whisper:small` | 250 MB | 99 languages; lighter footprint |
| `whisper:turbo` | 1.1 GB | 99 languages; heavier CPU/GPU load |

Remove downloaded models anytime with `skyfall speech-model remove <model>`. Provider keys are read from environment variables (`.env.example`), Windows Credential Manager, or macOS Keychain and scrubbed from errors/logs.

**Optional pointer lane:** With `SKYFALL_POINTER=dexter` and `SKYFALL_DEXTER_URL=ws://...`, `point "Click \"Apply\""` delegates targeting on scoped app frames to a [Dexter-1](https://github.com/Steelman-Labs/dexter) server (requires `wss://` or SSH tunnel remotely unless `SKYFALL_DEXTER_ALLOW_CLEARTEXT=1`).

## Why it feels fast

- **Continuous screen stream:** Frames flow as pixels change instead of synchronous screenshot-per-turn stalls. On Windows 11 (`skyfall bench capture --display 1 -n 50`), `1280x720` MSS capture measured `47.3 ms` grab median and `2.7 ms` JPEG q70 encode (`72 KB`).
- **Line-by-line streaming dispatch & safety overlap:** Action lines start executing and pass safety checks as soon as each newline streams in.
- **Typed decision models & zero-token fast paths:** Quick yes/no checks use specialized decision backends, common commands run offline via `instant.py`, and recorded Windows routines replay directly via UIA.

See [BENCHMARKS.md](BENCHMARKS.md) for offline reproducible end-of-speech latency measurements (`make bench-speed`).

## Which mode should I use?

| Goal | Mode | Example |
|---|---|---|
| Check the proposed actions | Preview / Dry-run | “Show me how you would search for a train.” |
| See instructions on screen | Guide | “Circle the export button.” |
| Use controls in one app without moving the pointer | Background | “Select the second item in the list.” |
| Interact with the foreground desktop | Drive | “Open Calculator.” |

Background can still change data. Availability depends on the controls exposed by the target app. If a control is missing or ambiguous, switch to Guide and inspect it yourself.

## Command grammar

```text
move X Y            click X Y [left|right|middle] [xN]     double X Y
drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
press KEY[+KEY]     hold KEY | release KEY                  wait MS
hold mouse [left|right|middle] | release mouse
inspect X Y W H     say "short spoken reply"                done "summary"
task add "..." | task activate ID | task done ID | note "..."
point "Click the \"Apply\" button"                          (pointer lane, optional)
press #N            type #N "text"      focus #N            (accessibility element N)
open "Notepad"      open "Safari"       open "Downloads"    (app or folder)
open "https://example.com"   open "mailto:hello@example.com"
point X Y ["label"] | point #N ["label"]                    (Guide mode: show, never act)
box/highlight/circle/ellipse/arrow/step/label/card/answer   (Guide annotations)
erase [@ID | X Y W H] | clear
```

**Instant local commands (no model call):**

| Say or type | Runs |
|---|---|
| `scroll up / down [N]`, `scroll down a bit` | `scroll` at pointer or screen center |
| `next tab`, `previous tab` | `press control+tab`, `press control+shift+tab` |
| `zoom in`, `zoom out` | `press ctrl+=` / `ctrl+-` (Windows/Linux) or `cmd+=` / `cmd+-` (macOS) |
| `scroll to top`, `scroll to bottom` | Jump to top or bottom (`control+home/end` or `cmd+up/down`) |
| `find`, `reload`, `new tab`, `reopen closed tab`, `undo`, `go back/forward` | Browser/editor shortcuts (`ctrl+...` on Win/Linux, `cmd+...` on macOS) |
| `select all`, `make bold/italic/underline`, `clear marks` | Editor selection/formatting chords or clear screen annotations |
| `click\|circle\|highlight\|mark "<label>"`, `find "<label>" then type "<text>"` | Zero-token AX first, then local OCR (`local_ocr = true`; fails closed on 0 or >1 matches) |
| `press ctrl+t`, `press return` | `press ...` |
| `click`, `double click`, `right click` | Click at pointer |
| `type hello`, `open Notepad`, `open example.com` | Quoted text or verified app / normalized HTTPS URL through `SafetyGate` |
| `Open Notepad and type Hello` (Windows) | Opens Notepad, starts a fresh blank tab, verifies empty editor, then types |
| `Play live music on YouTube` / `Play <song> on YouTube` | Resolves verified live-music or official artist video links directly and checks Windows playback |
| `Open Antigravity on the right and play live music on YouTube on the left` | Launches both windows cleanly, tiles them to left/right halves of the selected display, and verifies placement |
| `again`, `a little more` | Repeats the last scroll (or half of it) within 15 seconds |
| Trailing `never mind`, `scratch that`, `cancel that`, `forget it`, `wait no` | Cancels withdrawn utterances before running any command or calling a model |

## What leaves your computer

The desktop apps show the selected provider and capture scope. The CLI uses your command-line options and configuration. Check the planner, decider, click reviewer and speech provider separately. The following table describes native client behavior where those protections are supported.

| Scope | Whole screen | Single-app capture (`Share` / `Private`) |
|---|---|---|
| Screen frames | Selected display minus any Privacy Firewall regions (`REDACT_RECTS`, `IsPassword`, `SecureFieldMask`) | Target app's windows only (others black/excluded) |
| Voice | Dictation stays on-device when using `onnx-asr` or `whisper-local`; push-to-talk / Voice Drive sends only when cloud STT is selected | Same |
| Accessibility text | Foreground/active target metadata; password fields and masked secret text excluded | Bound target process only; passwords excluded |

**Check the server name before sharing.** A separately started `skyfall serve` can load different settings from the app. With current versions on both ends, the Mac app and Rust clients name remote self-hosted servers and include an enabled click reviewer in the disclosure. Older services may omit these details. A loopback address can also forward requests elsewhere, so check the server configuration.

To keep inference local, check that every enabled endpoint is on your computer, including custom base URLs. Choose a local vision server, `--decider local` and [local speech](#voice-that-stays-on-this-computer). Model downloads, update checks and websites opened by tasks can still use the network.

**Manage Rust client approvals.** Use `skyfall-linux --show-consent` or `skyfall-windows --show-consent` in a private terminal to review saved recipients offline. Use `--forget-consent` alone to clear them. Add [`--consent-once`](clients/README.md#manage-screen-sharing-consent) to a task to ignore existing approvals and leave them unchanged.

**Inspect local history.** Run `skyfall history --titles` on a private terminal to see task names. Titles can contain sensitive information. The command reads the standalone CLI database without sending requests or opening a screen session. It omits notes, Windows workspace records and JSONL logs.

**Skip saved history for one task.** Add `--no-history` to `skyfall run` to keep tasks and notes in memory and skip the JSONL log. The run cannot see previous tasks or change their status. This option also works with voice input. It leaves provider requests, terminal output and shell history unchanged. Do not combine it with `--runs-dir`.

**Keep real run logs private.** Standalone `skyfall run` writes JSONL files in `runs/` by default. They can include task text, typed content and model replies. Use `skyfall replay runs/ --summary` to share timings without the raw log. CLI tasks can also persist in `~/.skyfall/tasks.sqlite`.

## Safety

- **Default modes** — The Windows workspace starts in **Drive** and asks for authorization before controlling your computer. Choose **Preview** to inspect a plan without sending input. The CLI starts in `--dry-run`. Headless Rust clients default to `dry-run` and refuse `drive`.
- **Confirmations.** Keep the default confirmation checks enabled for actions such as sending, deleting, paying and entering credentials. The CLI supports an explicit `--no-confirm` override. Review the target and proposed input before approving anything.
- **Emergency stop.** Use the [platform shortcut](#install) for your session. Physical input interrupts Drive. The headless Linux client refuses Background when the stop monitor is unavailable.
- **Masking limits.** Native clients rely on accessibility data supplied by apps. Custom-drawn fields, images and unsupported controls can hide sensitive text from detection. Use pinned masks or exclude sensitive apps. The standalone Python capture path does not provide the Windows native helper’s guarantees.
- **Local-only telemetry & IPC:** Timing logs write locally to `runs/`; desktop history and routines encrypt via DPAPI (`~/.skyfall/workspace.sqlite`) on Windows; MCP HTTP binds only to `127.0.0.1` with a bearer token.

Report security issues privately; see [SECURITY.md](SECURITY.md).

## FAQ

**Do I need an API key?**
No. **Try demo** and `skyfall demo` run offline on generated screens, and local Ollama / LM Studio / vLLM endpoints run without cloud keys.

**Where are my API keys stored?**
In **Windows Credential Manager** (Windows workspace), **login Keychain** (macOS app), or your **process environment variables** (CLI / headless clients). Keys are never logged or saved to plaintext config files.

**Will Skyfall move my mouse unexpectedly?**
Foreground input requires **Drive** or standalone `skyfall run --live`. `Preview`/`Dry-run` and `Guide` never post input, and `Background` uses UI Automation / Accessibility without moving your pointer.

**Why does `chatgpt:` not appear on Windows?**
Codex CLI provider checks rely on POSIX file ownership verification and are restricted to macOS and Linux (`src/skyfall/providers/chatgpt.py`).

<a id="intel-mac"></a>**Are Intel Macs supported?**
No. The Skyfall macOS installer (`Skyfall-macOS.dmg`) targets Apple silicon. Intel Macs are untested and may require building `cryptography` from source with Rust and OpenSSL 3.

## Contributing

Start with the [contributor guide](CONTRIBUTING.md), [architecture](ARCHITECTURE.md) and [protocol](protocol/skyfall-protocol.v1.json). From an activated virtual environment, run the quick-start regression tests or the full Python suite.

```sh
python -m pip install -e ".[dev,desktop]"
python -m pytest tests/test_cli_demo.py tests/test_doctor_ping.py tests/test_replay.py
python -m pytest -p no:cacheprovider
```

In headless environments without `PySide6` (such as `python -m pip install -e ".[dev]"` on Linux), pytest collects the full suite cleanly and skips only Qt UI tests.

On Linux with Swift 6+, run `make ci-swift` to test the [portable Swift core](CONTRIBUTING.md#swift-tests-on-linux-and-macos), including the shared protocol and disclosure rules. The same command runs the full Swift suite on macOS.

The tests use simulated input and capture. Check the [hardware smoke checklist](docs/SMOKE_CHECKLIST.md) and [audit](AUDIT.md) for platform-specific verification. For a bug report, include the OS, Skyfall version, mode and a minimal task with fictional data. Report security issues [privately](SECURITY.md).

## License

MIT. See [LICENSE](LICENSE). The optional pointer lane integrates with Apache-2.0 [Dexter-1](https://github.com/Steelman-Labs/dexter) (not bundled).

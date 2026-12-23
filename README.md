# Skyfall for Windows

Skyfall is an experimental Windows 11 x64 desktop assistant. It can listen locally, work with accessible controls, show a Guide highlight and replay selected workflows. It is not a dependable sole access method for someone who cannot use a keyboard or mouse. Keep an independent Windows accessibility method available, particularly for setup, sign-in and recovery.

## Getting started

**Start safely.** Type `practice` (or `open practice`) or say **“Skyfall practice”** to try the offline sandbox before touching real apps. Preview the sample, press **Stop**, preview again, then choose **Plan offline**. Reject the first proposal. Start again to approve the field click and greeting separately. See [the walkthrough and setup report](docs/PRACTICE.md).

**Using this checkout on a prepared PC?** Double-click [Skyfall.cmd](Skyfall.cmd). It opens the orange interface from source when the project's Python environment and release helper are available. An older Start menu installation stays separate. If the checkout is incomplete, the launcher explains what is missing.

**Using the portable Windows build?** Open `Skyfall.exe` inside its folder. Keep the adjacent `_internal` directory with it. No MSI or separate Python installation is needed. This unsigned local build leaves an older Start menu shortcut unchanged. Check for **Connect AI** in the orange bar.

**Try it without an account.** Select **List open apps** on the **Quick start** card or type `list windows` and press Enter. Without connecting AI, you can type `list windows`, `help`, `list workflows`, `practice`, `open practice`, `clear screen`, `show conversation`, `hide conversation`, or `open <app>` directly in the main bar. Open **… → Help** to explore commands. The microphone opens automatically if Windows allows it. Click the microphone to mute recognition. Wait until you see **Listening locally** before speaking.

**Use AI.** Choose **Connect AI**, pick your provider, and paste your API key once (**Add API key…**). Skyfall automatically detects saved or environment keys locally (zero network calls) and shows a status dot beside each provider. Review what will be shared, check the session consent box, and click **Use \<Provider\>** (for example, **Use Gemini** or **Use NVIDIA**). No task is sent until you ask. Open **Advanced** only if you need to change the model ID, local port, **Exclude screenshots and mouse actions**, or opt into **Review each step before sending** (off by default). For local servers or a custom endpoint, see [model setup](docs/MODEL_PROVIDERS.md).

Redundant manual **List models**, **Test**, and **Test microphone** buttons have been removed — Skyfall stays focused on adding your key once and working across whichever window you are using.

**Verified live AI providers and current limits:**

- **Google Gemini** (`gemini-3.1-flash-lite` default): verified live with vision, full tool calling, and the 2-step Practice workflow (`click` → `type_text "Hello, Founder Labs"`).
- **NVIDIA** uses `nvidia/nemotron-3.5-super-vl-120b-a12b` by default. If NVIDIA reports a temporary image screening outage with HTTP 503, Run and Guide retry once with controls only on the same model. Reviewed tasks ask again before sending. Enable **Exclude screenshots and mouse actions** under **Advanced** to omit images from the start or use a text-only model such as `nvidia/nemotron-3.5-lightning-30b-a3b`.

**Credential safety.** Cross-provider key mismatch detection rejects obvious misplaced keys (for example, pasting an `nvapi-` key into Gemini) before saving and flags mismatched saved keys with a warning dot and hint. A one-click **Remove** button next to **Key saved · Replace…** / **Wrong key saved · Replace…** deletes a saved credential from Windows Credential Manager so Skyfall can fall back to the matching environment variable or a new key.

1. Wait for the greeting to finish. Say **Skyfall help** or **Skyfall list windows**. If the wake phrase is missed, hold **Talk**, say **help**, then release. The five-dot orange level meter inside the command bar responds to sound. If it stays flat, check the Windows default microphone and microphone privacy settings. Help runs locally without an API key.
2. Say **Skyfall open YouTube**, **Skyfall open WhatsApp**, **Skyfall open Telegram**, **Skyfall open VS Code**, **Skyfall switch to Chrome**, **Skyfall minimize / maximize / restore [window]**, **Skyfall close window [name]** (asks confirmation), **Skyfall tile Chrome left and Excel right**, **Skyfall list workflows** or **Skyfall replay invoice with sample**. App discovery is cached (`60 s` TTL, thread-safe, COM-guarded) with auto-refresh retry on miss so repeat launches avoid redundant `shell:AppsFolder` scans. Minimized windows stay visible to `list windows` and restore automatically.
3. Say **Skyfall copy**, **paste**, **cut**, **select all**, **undo**, **redo**, **new tab**, **close tab**, **next tab**, **previous tab**, **address bar**, **refresh**, **back**, **forward**, **quick open**, **command palette**, **enter**, **tab**, **backspace**, **delete**, **scroll down**, **click Draft**, **focus …**, **select …**, **type sample text**, or **dictate hello comma world period**. Control matching ranks exact labels, punctuation-stripped matches, and actionable roles with **click \<number\>** disambiguation. Explicit human-spoken navigation and read-only shortcuts (`origin="user"`) run without interrupting every scroll or copy, while destructive keys, sends, external AI calls, terminals, passwords, payments, and Explorer address-bar writes stay gated.
4. Hands-free AI & readback loop: say **Skyfall ask \<task\>** (or **draft \<task\>**) to fill the task box without prefix collisions, **Skyfall send draft** (requires existing session consent — never auto-enables sharing), **Skyfall clear draft**, **Skyfall use run / guide / local mode**, **Skyfall go home**, **Skyfall read screen**, **read focused**, **list controls**, **read status**, **read reply** (replies stay private until asked), **repeat**, **quiet**, **speak faster / slower**, and **volume up / down / mute audio**. During approval prompts, unrelated speech or low-confidence utterances no longer self-cancel — say **confirm** (exact, high-confidence), **cancel** / **reject**, **repeat** (reads the prompt again within the original 30 seconds), or **wait**. **Skyfall quit Skyfall** asks confirmation before closing cleanly.
5. Say **Skyfall continuous mode** to omit the wake phrase (unrelated casual speech stays silent instead of reading errors aloud), then **Skyfall wake mode** to require it again. Enable **Voice-only mode (ignore pointer jitter)** in **… → Preferences** when using an eye-tracker or head-mouse so micro-movements don't pause tasks; double-**Escape** (within 0.6 s) or **stop** / **cancel** stops immediately.

## Windows controls

- Say **Skyfall list controls**, then **Skyfall click one** to choose the first item. Numbered choices also work after a label matches several controls. If the window, its title or the chosen control changes, ask for the list again.
- Skyfall uses a minimal obsidian and luminous orange floating UI: a pure two-band expanded idle bar (header + `48px` rounded composer with auto-hiding status row), a 30fps animated liquid-orange orb (`idle`, `listening`, `thinking`, `paused`, `error`, and muted states) with a clean floating task capsule and circular **Stop** button, a refined **Conversation** sidebar that filters transient setup noise, and a crisp `8.5pt` gradient-orange assistant cursor with unclipped tip glow and zero `QFont::setPointSize` warnings.
- Select the sidebar icon beside **Connect AI**, right-click the compact orb, select **Conversation** in the tray, or say **Skyfall show conversation**. Read submitted tasks, updates, replies and progress. **Stop task** cancels the active task. **Clear** removes the local history. Closing the sidebar hides it until reopened or a new model reply arrives.
- **… → Preferences** offers optional global shortcuts (including **Ctrl+Shift+Space**, **Ctrl+Alt+S**, **Ctrl+Alt+Space**, and **Alt+Shift+S**) for opening or minimizing the bar, plus **Voice-only mode (ignore pointer jitter)**. Non-sensitive preferences (`provider`, `micMode`, `speed`, `shortcut`, `controlsOnly`, `voiceOnly`) persist between launches; session instructions and model sharing consent always reset each session. When **Voice-only mode** is off, typing or moving the mouse during Run pauses work (`Paused — you took control. Say resume or stop.`). Resume explicitly after checking the target.
- Select **Connect AI** to choose a provider. For a running local server, choose **Find local models**, select one or type its ID under **Advanced**, review the permission and choose **Use Ollama** / **Use LM Studio** / **Use Local compatible**. The orange arrow or Enter starts a task with the authorized model. **… → Show me where to click** highlights a target without performing the proposed action.
- The orange **Skyfall** cursor marks recent actions without accepting clicks. Windows still uses the shared mouse for coordinate clicks, hover, scroll and drag. Choose **Exclude screenshots and mouse actions** under **Advanced** to exclude model-driven mouse actions and image sharing. Manual and voice commands can still use your mouse.
- Select **−** to minimize to the orb (or drag the orb to reposition it). During a model run, expand the orb to pause and edit. Press Enter or say “Skyfall update” followed by a correction to change direction. **Discard edit and resume original task** and “Skyfall resume” both discard the unsent draft and continue the original task. Both require model access and a resolved approval request.
- Click the microphone control to mute recognition or restore it. Choose **… → Preferences** for microphone mode, action speed and session instructions. The audio stream can stay open while muted.
- Open **… → Draw or add a note**. Choose **Draw** and drag once, or type a note, choose **Pin note** and click to place it. Right-click or Escape cancels placement. Pick pen, marker, width and color on the drawing panel. Use **Select** to drag a mark, click a stroke to restyle it or click a note to edit. Use **Group** to box marks, then drag inside to move or drag the orange corner to resize. **Eraser** removes a mark on click or cuts ink on drag. You can edit each disconnected piece separately.
- Use **Clear screen** for all marks on the bar's display or **Draw or add a note → Clear assistant marks** for generated marks only. Voice equivalents are “Skyfall clear screen” and “Skyfall clear assistant marks”. Hover over a mark to remove it with ×. Marks last until removed or Skyfall exits.
- In Run or Guide, ask for a drawing or label at a visible location. The assistant can erase part of its ink, select its marks with a closed outline, move, resize or recolor the group, remove its marks for the current target or explicitly clear the entire target screen, including manual notes. Annotation tools do not drive the mouse.
- With the rebuilt helper, moving the mouse during Run can pause planning. Say “Skyfall resume” or expand the orb to continue. Input already sent may complete.

See the [Windows comparison and test coverage](docs/SKYDIVE_COMPARISON.md) and [licensing review](docs/LICENSING_REVIEW.md) for the reference observations, implementation choices and remaining gaps.

## Portable build and developer checks

From the repository root in PowerShell (with dependencies from [scripts/build-requirements.txt](scripts/build-requirements.txt) and `httpx2` installed as the required `google-genai` transport; see [contributing](CONTRIBUTING.md) for full setup):

```powershell
.\Skyfall.cmd
pytest
ruff check .
cargo test --manifest-path clients/Cargo.toml --locked --release
.\scripts\build_portable.ps1
```

[scripts/build_portable.ps1](scripts/build_portable.ps1) writes an unsigned portable build under `dist\portable-<timestamp>\Skyfall\Skyfall.exe` and leaves any older Start menu installation separate.

## Evidence

[Measured runs](BENCHMARKS.md) distinguish local execution, real model proposals, synthetic speech and blocked cases. [Product scope](PRODUCT.md) lists limitations. See [architecture](ARCHITECTURE.md) and [developer instructions](CONTRIBUTING.md) for the build and test procedures. The [MIT notices](LICENSE) cover retained portions of prior work.

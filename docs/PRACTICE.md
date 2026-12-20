# Practice and reviewed tasks on Windows

## First result without a key

1. Open the orange Skyfall bar. Say “Skyfall practice” or choose **… → Practice and view run history**.
2. Leave **Ask Gemini** off. Choose **Preview** to open the disposable target. The image is drawn from that window alone. Input starts disabled.
3. Click **Stop** or press **Esc** with Skyfall active. Choose **Preview** and **Plan offline**. **Reject** must leave the blank field unchanged.
4. Preview again. Approve the marked click once. Check the next preview, choose **Plan offline** again and approve the displayed greeting. The expected result is “Hello, Founder Labs” exactly once. The sample checks the actual field value and that Save remained untouched.
5. Open **Artifacts**. Inspect the timeline, select JSON or Markdown and check the exact preview before exporting. The optional current comparison is memory-only until explicitly exported. Reset the sample after reviewing. Delete a record or clear history if wanted.

The offline exercise uses a focus change, local Qt click events and text insertion in the owned field. It never drives another application. **Pause** discards the proposal. Resume requests a fresh preview. A changed target, lost focus, closure, rejected action, revoked access, 30-second approval expiry or two-minute run limit stops further input. A submitted network request can finish after cancellation. Its response cannot authorize an action.

## Gemini and other providers

Choose **Connect AI**. Gemini can use a saved key or the Windows user environment. **List Gemini models** asks Google for its catalog. **Test Gemini** sends an orange square and a color question. Both are separate from session sharing. A key alone does not guarantee quota or model support. API calls can cost money.

For Gemini practice, allow Gemini for the session with screenshots enabled, return to Practice and check **Ask Gemini**. Review the sample and choose **Send this preview to Gemini** for each step. The app sends a fixed task, field focus and an image of the sample. Each proposed input still requires approval. Only the two intended operations in order are eligible. Use the separate [provider instructions](MODEL_PROVIDERS.md) for NVIDIA, OpenAI, Claude, local and compatible services. The practice exercise supports offline and Gemini only.

## Working in other applications

- Start with a disposable document. Choose one ordinary target in **… → Choose an app to work in**. Stay at normal user privileges. Leave sensitive apps and permission prompts alone.
- In Connect AI enable **Review each task request and input**. It starts checked for Gemini and NVIDIA. Review-mode replay disables model-based selector repair. Unchecked Run and Guide use session consent and the existing policy checks.
- Enter your task or say “Skyfall model task” followed by a goal. Before each reviewed request, inspect the destination and JSON including app names, task, preferences, progress and controls. Drag on the preview to cover private areas. Masking also removes current control names. Check text carefully as it can contain copies from earlier steps. Stop if anything is unsuitable.
- **Send once** permits only the model request. Review proposed input separately. The assistant verifies identity and context again. Dynamic content, blinking carets, motion and typing may invalidate a proposal. Review mode limits a run to ten steps and two minutes. A slow request can return later but cannot dispatch expired input. An uncertain input is not automatically repeated.
- **Esc** stops the native helper. **Stop** cancels tasks. Moving the pointer or typing can pause a Run. Use the displayed resume action after checking the target. The visual cursor does not provide independent physical pointer control.
- Voice runs locally on the default Windows microphone. Wait until the greeting ends. Hold **Hold to talk**, say “help”, then release. The bar displays a microphone meter. Check **Settings → System → Sound → Input** and **Privacy & security → Microphone** in Windows if the meter stays flat. In Push-to-Talk mode Ctrl+Space is also available.
- Open **… → Microphone and preferences → Test microphone**. Say “Skyfall help” within four seconds. The test shows the actual input name, distinguishes quiet input from an unclear phrase, and never executes the words it hears. It runs locally. Restart Skyfall after changing the Windows default input.

## Data and permissions

Artifacts store a task category, preset model or custom-provider label, timestamps, action names, decisions, verification summaries and stop reasons. Storage is under `%LOCALAPPDATA%\Skyfall\practice`. Records are pruned when history loads after seven days. Exports live wherever saved. The conversation sidebar is separate. General tasks do not archive before/after images. The original task, window title, credential, and typed values are intentionally omitted from the desktop timeline. Individual offline voice commands and replay do not produce full timelines.

Uncheck sharing or quit to revoke session access. Quit to clear in-memory credentials. Delete an unwanted saved credential in Windows Credential Manager under the corresponding Skyfall/v2/model entry. If an environment variable is configured, remove that separately or it can still be selected. Revoke compromised keys at the provider. Quitting does not revoke provider keys. No administrative access is needed.

## Architecture

```mermaid
flowchart LR
    U[Text or local voice] --> B[Orange Skyfall bar]
    B --> P[Practice preview]
    P --> A[Offline or approved Gemini step]
    A --> V[Validate and approve once]
    V --> F[Owned field and exact value check]
    B --> E[Run or Guide]
    E --> N[Windows helper and target identity]
    N --> R[Optional per-request review and masking]
    R --> M[Selected provider only]
    M --> S[Local policy and approval]
    S --> D[Dispatch guard and verification]
    D --> N
    F --> H[Sanitized local history]
    D --> H
```

## Setup report and reproduction

Test host was Windows 11 Home build 26300 x64 on Intel Core 7 150U, PowerShell 7.7 and interactive local desktop. The project had a 64-bit Python 3.12.13 environment, Qt, pywin32, a compiled Rust helper and the offline English Vosk model. The system Python launcher listed 3.14. The existing environment had no pip. Installed google-genai and keyring with their dependencies through uv in that environment. No OS installation, elevation or shell policy changes.

The [Windows pins](../scripts/windows-x64-py312.lock) cover this build and tests. The offline resolver checked them against the existing environment. A fresh-machine rebuild has not been verified. For development use a prepared Python 3.12 x64 environment with uv, the approved speech assets and the release helper. On a new machine review the [build steps](../scripts/build_windows.ps1) and any downloads before use. The local portable script requires assets already on disk.

```powershell
uv pip check --python .venv\Scripts\python.exe
$env:QT_QPA_PLATFORM = 'windows'
.venv\Scripts\python.exe -m pytest -q
.\Skyfall.cmd
# After closing the app, create a separate portable folder using existing assets.
.\scripts\build_portable.ps1
```

The executable accepts `--self-test` for a disposable native capture, bundled SDK initialization and speech model checks. Keep the executable and its adjacent folder together. The local portable build is unsigned. Quit and remove its specific folder to roll it back. Old installed shortcuts remain independent. Trusted distribution still requires signing and a third-party notice review.

## Evidence and limits

On Windows, Google listed the suggested Gemini model, the synthetic image probe passed, and both Gemini practice proposals matched the requested operations. A real tool call reproduced an HTTP 400 caused by excessive schema complexity. Removing wire-only numeric and array bounds fixed the request while preserving local validation. In a disposable, separately running Qt window the native helper captured the window, Gemini selected focus and set_text, and the fixture independently reported a single exact greeting and no Save action. The fixture allowed only the expected sample operations. User interaction during other attempts stopped dispatch.

Neither the Windows helper nor this exercise certifies every third-party application. Native capture is window scoped and can include window chrome. There is no freeform crop editor, universal obscuration check or general Gemini before/after verifier. The practice Access tab covers the sandbox. It is not a system permissions manager. No macOS adapter, package or macOS test is included.

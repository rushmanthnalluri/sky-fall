# Skydive comparison for the Windows client

## Evidence and scope

The installed Windows Skydive overlay showed a scalloped blue orb near the top center, a dark rounded task label immediately below it, and a circular Stop control with a square glyph. The active task was left untouched. No reference task was submitted. The setup surface did not expose a readable setup flow. The rest of the comparison uses [OpenAI's Windows and Mac guide](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) and [the product introduction](https://openai.com/index/meet-skydive/). Mac-only instructions do not establish Windows behavior.

The implementation covers the Python/Qt Windows client in `src/skyfall`. It reuses Skyfall's own artwork, local speech recognition, cloud planner, policy checks, workflows and native helper. Changes require running the source or rebuilding the Windows package. An installed executable does not pick up these edits.

## Feature map

| Area | Reference evidence | Skyfall before | Implemented behavior and limits |
| --- | --- | --- | --- |
| Layout | Observed orb and dark task pill. Guide describes an expandable text field. | Floating light panel with a small logo and options drawer. | Panel opens top center. Minimize or start Run for the compact orb with a live label and Stop while working. Click the orb to expand. Drag the expanded header. Expanded styling is an approximation. |
| Text | Guide describes typed requests and follow-ups. | Enter submitted a cloud goal. Busy submissions were ignored. | Local runs the command grammar offline. Run or Enter starts planning with the selected local or remote provider. Expanding a running task pauses it for editing. Update submits a change. Discard resumes with the previous instructions. No cross-task chat memory. |
| Voice | Guide describes a mic toggle, optional voice and mid-task changes. | Wake, continuous and push-to-talk modes. | One-click mute and restore, mode selector and spoken “Skyfall update …”. Recognition waits for utterance completion. Muting discards audio frames. The existing microphone stream can stay open. |
| Desktop | Guide describes navigation and user takeover. | Scoped UI Automation, spatial input, confirmation, replay and interruption during some native actions. | The rebuilt Windows helper signals non-Skyfall mouse motion during Run. Skyfall pauses and requires explicit resume or an update. Focus changes may stop a task. There is no independent pointer. |
| Annotations | Guide describes pointers, drawings, notes and clearing. | Temporary click-through rectangle on a named node. | Manual and model-driven strokes and notes, temporary point highlights, hover dismissal, selection and scoped clearing. See below. |
| Task status | Observed short label with Stop. | One status line. | Planning step, action, pause, validation, result and error messages in the panel and an abbreviated compact label. Stop keeps the app open. The planner's finish message asks the user to verify the result. |
| Settings | Guide describes Windows taskbar settings, custom instructions, shortcuts and action speed. | Target, provider, model, key and workflow controls. | Tray menu, optional session shortcut presets, preferences and Deliberate, Balanced and Fast delays (800, 200 and 0 ms before planned actions). No account sync, model speed tiers or arbitrary shortcut editor. |
| Sidebar and replies | The Windows guide describes text answers and a sidebar Stop control. The precise text panel was not observed. | One status line. | Optional right-side session view with requests, edits, progress, results, clear, hide and Stop. A model can end Run or Guide with a plain-text reply. No links or automatic speech of model text. No chat continuity between tasks. |
| Safety and privacy | Product introduction describes real-time safeguards and reviews. | Scoped targets, policy checks, masking and approvals. | Consent per destination, explicit local model discovery, approval checks and input interruption. The proprietary review system and hosted retention policy cannot be reproduced. Check the provider's own data policy. |
| Usage and accounts | Guide describes workspace access, model speed, usage notices, a confirmation threshold and credit handling. | Bring your own provider. | No ChatGPT entitlement, billing, quota polling, credit spending or workspace integration. Provider access and error handling are documented separately. |
| Platform integration | Guide distinguishes Windows tray from Mac Dock, permissions, shortcuts and feedback. | Windows client. | Windows only. No Mac implementation, linked ChatGPT or Codex conversations, automatic client update or feedback submission. |
| Startup and errors | Guide describes optional microphone setup. Exact reference loading and error screens unverified. | Automatic speech initialization, basic error text and approval card. | Kept speech status, text fallback, masked cloud opt-in and approval. Invalid edits retain the draft and show recovery guidance. No reference onboarding, entitlement or quota screens. |

## Orange Windows interface

The measured reference was the compact working state with a blue orb above a roughly 132 × 27 pixel charcoal task pill. Skyfall uses an original orange orb and a 28 logical pixel pill with width determined by the current step. The step label avoids displaying the user's full task. Expanded, setup, settings, help and error layouts are original interpretations. Their visual match to Skydive remains unverified.

The Windows bar includes Help, voice status, a task field, a local command button and a model access shortcut. Connect AI opens a separate setup page. The tools menu describes choosing an app, drawing on screen, using offline commands, getting guidance, changing microphone preferences and recording or replaying steps. A scrollable panel keeps the destination, model, shared data and consent control accessible when space is limited. Dismissing the introduction stores a local preference. Model consent expires on exit.

The orange assistant cursor is a short-lived, click-through indicator after input on a visible target. For drags it marks the endpoint. It skips private input and stale updates. Control actions can use Windows accessibility APIs without warping the mouse. The native helper still uses Windows SendInput for coordinate clicks, drags, scroll and hover. Hover can move the pointer without a confirmation. The other three require approval. Mouse takeover can pause a Run, but cannot retract an action already dispatched. No second hardware mouse, independent desktop, or live reference cursor behavior was verified.

For repeatable native rendering, run `tests/test_desktop_setup.py` with Qt's Windows platform and optionally set `SKYFALL_RENDER_DIR` to an output folder. The tests use temporary settings, simulated speech and target windows, and a loopback model fixture. They never need a real provider key.

The optional Windows global shortcut uses a user-selected preset and is off by default. Typing during Run now raises the same pause event as mouse takeover. No key text crosses the helper protocol. Mouse movement during approval remains exempt from planning pauses. Skyfall waits for explicit resumption.

The sidebar stores up to 64 in-memory entries, displays untrusted model output literally and can be cleared locally. Model tool `reply` is available with Controls only. It produces no desktop input and uses the same serialized GUI commit as annotations. The sidebar is excluded from capture where supported by Windows. Assistant labels accept independent `text_color` and `background_color` on placement or selection transform.

## Annotation comparison

The public [Skydive guide](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) describes clearing by request and an upper-left close control on hover. The exact reference palette, widths, marker rendering, eraser behavior and selection gestures could not be verified. The following are original Skyfall choices.

| Interaction | Skyfall implementation and limits |
| --- | --- |
| Draw and label | Draw captures one freehand stroke on the bar's display. Pin note places up to 240 characters from the text field. Right-click or Escape cancels placement. The temporary capture layer also closes after 60 seconds. Marks stay on screen until removed or the app exits. They do not follow a moving window. |
| Color, width and marker | Settings offers blue, red, green, yellow and purple, with 2, 4, 8, 16 and 24 logical pixel widths. Pen has a white outline. Marker is translucent. New manual notes use a yellow background. |
| Manual erase and edit | Hover for ×. Click with Eraser to remove one mark, or drag to cut ink using the chosen width. Select then drag moves a mark. Select then click edits note text and color or applies current ink. Group encloses whole marks in a rectangle. Drag inside to move or drag the blue lower-right handle to resize. Edits transfer affected generated marks to manual ownership. Escape or right-click cancels placement. No undo, rotation or cross-monitor dragging. |
| Assistant editing | Based on the user's description of Skydive's eraser and outline gestures. Skyfall's `list_annotations` returns assistant mark types and bounds without note text. `erase_path` sweeps 2–96 pixels wide, cutting a vector gap in touched strokes and deleting touched labels. Disconnected ink becomes independently selectable fragments with the original window ownership. `select_outline` requires a closed polygon and selects fully enclosed marks. `transform_selection` moves and scales the group about its upper-left corner, with independent 10–400% width and height and optional recoloring. Line thickness stays fixed. Each transform consumes the selection. Operations are limited to assistant marks in the same window and visible region. Selection is rejected if the binding or observed region changes. No rotation or arbitrary document edits. |
| Planner | Run and Guide offer `draw_stroke` with 2–128 ordered x/y points, `place_label` with plain text, and `clear_annotations`. The first two accept color, and strokes accept pen or marker plus width 2–24 physical pixels. A stroke must fit one display. Placement uses physical coordinates relative to the inspected region. Labels display exact requested text. A label accepts size 10–64 physical pixels and a boolean background. The default uses a tinted card and 15 logical pixels. Ownership is kept separately. At most 32 generated overlays remain active. No OS pointer input or workflow step is generated. |
| Clear | The planner defaults to assistant marks for the current window binding. Explicit `scope=screen` clears manual and generated marks and Guide on the display containing the target region's center. The local Clear screen button acts on the bar's display. Draw or add a note → Clear assistant marks removes generated items on that display across windows. A mark belongs to the display containing its center. Clearing is immediate. |
| Takeover | The helper reports outside movement via a session-specific Windows event. Pointer motion during a confirmation is expected. Existing in-flight actions can still finish or be interrupted. A pause between actions requires explicit resume. Other automation tools can also trigger takeover. Hardware, driver and hook failure behavior remains unverified. |

## Interruption and verification

A pause or update changes the instruction revision. A proposal from an older revision is discarded without charging a step, including on the last available step. The engine checks again after approval and before input. The native pipe writer and tile operation serialize commitment with instruction changes. An action already committed cannot be recalled. A provider request already sent may finish before the update or cancellation takes effect. Approval rejection still stops the task.

| Test | Result |
| --- | --- |
| Qt construction, local command, mic toggle, settings, compact view, annotation clearing and Stop | Passed with simulated speech and window discovery. |
| Enter and Run with blank input, unavailable engine, non-run task, disabled cloud or pending approval | Passed for both signals, including draft retention and recovery. |
| Run to compact view, pause, change access, recover and redirect by keyboard or voice | Passed with the real Qt bar and engine, simulated planner and helper, and injected speech text. |
| Spoken resume while editing | Passed. Disabled cloud access and pending approval preserve the draft and pause. Success clears the draft, hides the resume control, collapses to the orb and replans the unchanged request. Guide, local and replay voice controls retain their separate pause and resume path. |
| Final-step update and pause, approval races for UIA and pointer actions, tile validation, native frame serialization and ordinary step limit | Passed with controlled fixtures. |
| Manual ink, freehand erasure, independent fragments, moving and resizing groups, editing, hover removal and scoped clearing | Passed with Qt events and simulated note dialog responses. Pixel and hit tests cover long and short cuts, partially erased dots, round endpoints and widening one fragment without affecting its sibling. |
| Planner to overlay for both provider formats in both modes | Simulated HTTP replies exercise schema generation, validation, worker, GUI rendering and both clear scopes. Tests assert no desktop input and preserve manual marks for the narrow scope. |
| Assistant editing tests | Gemini and OpenAI Chat response fixtures exercised listing, cutting, closed selection, movement, scaling, recoloring and clearing in Run and Guide. A rendered-pixel test verifies that a sweep crossing a two-point line preserves the ends and that the gap survives resizing. Exact label rendering, cancellation and ownership transfer are covered. Invalid group moves leave every mark unchanged. |
| Queued overlay race | Tests interrupt strokes, labels, erases, selections, transforms and both clears before GUI delivery or during foreground validation. Pending changes, cancellation and mouse takeover suppress stale rendering. The worker holds no steering lock while waiting for Qt. |
| Takeover | Rust tests pass marked and unmarked motion through the named event notification code. Qt tests signal a Windows event during planning. A separate worker test interrupts before dispatch without GUI polling. The release helper started and closed with monitoring enabled. No physical mouse event was injected. |
| Provider configuration | See the [model guide](MODEL_PROVIDERS.md). Tested simulated hosted requests and real HTTP to a loopback fixture. |
| Side-by-side live tasks, physical speech, actual cloud providers, mixed-DPI desktop input, packaging and tray behavior on hardware | Unverified. |

Run the regression suite from the repository root in PowerShell.

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
```

For a future paired check, use a disposable editor window with sample text and no private data. Compare guidance to the same visible control, clearing it, a short text edit, a correction while planning, Stop and recovery after a missing target. Record actual document changes separately from reported completion. See the [licensing review](LICENSING_REVIEW.md) for release gaps.

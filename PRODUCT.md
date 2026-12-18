# Product scope

Skyfall targets the interactive Windows desktop of one signed-in user. It requires Windows Graphics Capture, an accessible UI Automation tree and, for images and spatial input, a usable Windows OCR language. Speech uses an English Vosk model and Windows SAPI output. No cloud key is required for local shortcuts, discovery, window arrangement or deterministic replay.

## What the controls do

- **Run** requests one structured model action per observation. **Guide** shows a temporary click-through highlight for an identified control without dispatching that proposed action.
- **Record** samples clicks and a small subset of chords in selected windows. **Add control** binds explicit actions, variables or secret references. Review before saving. Replay resolves selectors again and stops on ambiguity. Automatic capture can miss short events or record the state after a click. Workflow authoring, file selection and initial credential enrollment still need the graphical interface.
- Voice controls support named windows, numbered window/workflow disambiguation, named click / right-click / double-click targets, center-window scrolling (`scroll up/down/left/right`), short dictation, shortcut sequences separated by “then”, named Premiere shortcuts, `guide` highlights and single-input workflow `replay`. Multi-parameter or secret-prompting workflows still require the desktop UI. A loaded Credential Manager workflow reference can be requested with “Skyfall use secret” followed by its name for an ordinary edit control. Never dictate a password.
- The control bar can stay above other windows. Move it out of the target area. Covered pixels and overlapping windows can prevent safe pointer dispatch.

## Professional applications

Premiere transport and edit mappings include play, reverse, play pause, razor, selection tool, cut here, export media and ripple trims. They assume default key assignments and the correct focused panel. The helper can move, drag, scroll and click in inspected window coordinates. OCR labels and screenshots provide visual clues for canvas regions. Pixel changes cannot establish the accuracy of an edit, a rendered export or an order.

There is no broker integration, account verification, financial transaction guarantee or general protection against a site's custom hotkeys. Do not use this build to trade or move funds. Live trading, real payment and real messaging tests were excluded. The assistant cannot operate Windows Hello, secure desktops, protected password fields or arbitrary inaccessible applications. Full voice-only installation, shutdown and recovery are unsupported.

# Skyfall for Windows

Skyfall is an experimental Windows 11 x64 desktop assistant. It can listen locally, work with accessible controls, show a Guide highlight and replay selected workflows. It is not a dependable sole access method for someone who cannot use a keyboard or mouse. Keep an independent Windows accessibility method available, particularly for setup, sign-in and recovery.

## Getting started

Install the development MSI from a trusted local build. It is unsigned. Windows may require administrator approval. The package includes Python, Qt, the Rust helper and an offline English speech model. Launch Skyfall from Start. Windows must already permit desktop microphone access. The microphone starts automatically and stays active until the app exits.

1. Say **Skyfall help** or **Skyfall list windows**. Wait for the spoken response.
2. Say **Skyfall switch to Chrome**, **Skyfall open Excel**, **Skyfall tile Chrome left and Excel right**, **Skyfall list workflows** or **Skyfall replay invoice with sample**. Only uniquely matched windows, installed apps and workflows are selected.
3. Say **Skyfall press tab**, **Skyfall click Draft**, **Skyfall right click Draft**, **Skyfall double click Draft**, **Skyfall scroll down** or **Skyfall type sample text**. Text entry uses accessible `Edit` controls, and falls back to scoped Unicode keystrokes on `#32770` file dialogs and focused `Edit` fields without `ValuePattern` (such as Excel's Formula Bar). Transcription normalizes case and may change names, symbols or single letters.
4. Choose an API provider or local model server in **Settings**, supply a model ID, review data access and grant permission. Say **Skyfall guide** to highlight a target, or **Skyfall model task** to run a task. See [model and API setup](docs/MODEL_PROVIDERS.md) and [security limits](SECURITY.md).
5. Say **Skyfall continuous mode** to omit the wake phrase, then **Skyfall wake mode** to require it again. **Pause**, **resume**, **cancel** and **stop** are local commands. Stop cancels the current session and exits continuous mode. **Skyfall quit Skyfall** exits the application.

## Windows controls

- Type a command such as `list windows` and select **Local**. **Run** or Enter starts a task with the authorized model. **Guide** highlights a target without performing the proposed action.
- Select **−** to minimize to the orb. During a model run, expand the orb to pause and edit. Press Enter or say “Skyfall update” followed by a correction to change direction. **Discard edit and resume original task** and “Skyfall resume” both discard the unsent draft and continue the original task. Both require model access and a resolved approval request.
- Click the microphone control to mute recognition or restore it. Choose **Settings** on the bar or from the tray for microphone mode, action speed and session instructions. The audio stream can stay open while muted.
- Choose **Draw** and drag once, or type a note, choose **Pin note** and click to place it. Right-click or Escape cancels placement. Pick pen, marker, width and color in **Settings**. Use **Select** to drag a mark, click a stroke to restyle it or click a note to edit. Use **Group** to box marks, then drag inside to move or drag the blue corner to resize. **Eraser** removes a mark on click or cuts ink on drag. You can edit each disconnected piece separately.
- Use **Clear screen** for all marks on the bar's display or **Settings → Clear assistant marks** for generated marks only. Voice equivalents are “Skyfall clear screen” and “Skyfall clear assistant marks”. Hover over a mark to remove it with ×. Marks last until removed or Skyfall exits.
- In Run or Guide, ask for a drawing or label at a visible location. The assistant can erase part of its ink, select its marks with a closed outline, move, resize or recolor the group, remove its marks for the current target or explicitly clear the entire target screen, including manual notes. Annotation tools do not drive the mouse.
- With the rebuilt helper, moving the mouse during Run can pause planning. Say “Skyfall resume” or expand the orb to continue. Input already sent may complete.

See the [Windows comparison and test coverage](docs/SKYDIVE_COMPARISON.md) and [licensing review](docs/LICENSING_REVIEW.md) for the reference observations, implementation choices and remaining gaps.

## Evidence

[Measured runs](BENCHMARKS.md) distinguish local execution, real model proposals, synthetic speech and blocked cases. [Product scope](PRODUCT.md) lists limitations. See [architecture](ARCHITECTURE.md) and [developer instructions](CONTRIBUTING.md) for the build and test procedures. The [MIT notices](LICENSE) cover retained portions of prior work.

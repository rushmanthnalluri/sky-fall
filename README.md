# Skyfall for Windows

Skyfall is an experimental Windows 11 x64 desktop assistant. It can listen locally, work with accessible controls, show a Guide highlight and replay selected workflows. It is not a dependable sole access method for someone who cannot use a keyboard or mouse. Keep an independent Windows accessibility method available, particularly for setup, sign-in and recovery.

## Getting started

**Start safely.** Open **… → Practice and view run history** or say **“Skyfall practice”**. Preview the sample, press **Stop**, preview again, then choose **Plan offline**. Reject the first proposal. Start again to approve the field click and greeting separately. See [the walkthrough and setup report](docs/PRACTICE.md).

**Using this checkout on a prepared PC?** Double-click [Skyfall.cmd](Skyfall.cmd). It opens the orange interface from source when the project's Python environment and release helper are available. An older Start menu installation stays separate. If the checkout is incomplete, the launcher explains what is missing.

**Using the portable Windows build?** Open `Skyfall.exe` inside its folder. Keep the adjacent `_internal` directory with it. No MSI or separate Python installation is needed. This unsigned local build leaves an older Start menu shortcut unchanged. Check for **Connect AI** in the orange bar.

**Try it without an account.** Select **List my open apps** on the welcome panel or type `list windows` and press Enter. Open **… → Help and examples** to explore commands. The microphone opens automatically if Windows allows it. Click the microphone to mute recognition. Wait until you see **Listening locally** before speaking.

**Use AI.** Choose **Connect AI**, pick the service that issued your key, then select **Add API key**. Keep the suggested model unless your account needs a different one. Review what will be shared, allow access for this session and choose **Use this model**. No task is sent until you ask. For local servers or a custom endpoint, see [model setup](docs/MODEL_PROVIDERS.md).

For Google or NVIDIA, **List models** and **Test** are optional. Testing sends generated samples and can use your quota. On Gemini and NVIDIA, **Review each task request and input** starts enabled. Drag over private image areas before sending. Always inspect the separate text payload, including your task and previous steps. Choose **Stop** if uncertain.

1. Wait for the greeting to finish. Say **Skyfall help** or **Skyfall list windows**. If the wake phrase is missed, press **Hold to talk**, say **help**, then release. The orange level meter beside the microphone responds to sound. If it stays flat, check the Windows default microphone and microphone privacy settings. Help runs locally without an API key.
2. Say **Skyfall switch to Chrome**, **Skyfall open Excel**, **Skyfall tile Chrome left and Excel right**, **Skyfall list workflows** or **Skyfall replay invoice with sample**. Only uniquely matched windows, installed apps and workflows are selected.
3. Say **Skyfall press tab**, **Skyfall click Draft**, **Skyfall right click Draft**, **Skyfall double click Draft**, **Skyfall scroll down** or **Skyfall type sample text**. Text entry uses accessible `Edit` controls, and falls back to scoped Unicode keystrokes on `#32770` file dialogs and focused `Edit` fields without `ValuePattern` (such as Excel's Formula Bar). Transcription normalizes case and may change names, symbols or single letters.
4. Say **Skyfall guide** to highlight a target, or **Skyfall model task** to run a task. See [model and API setup](docs/MODEL_PROVIDERS.md) and [security limits](SECURITY.md).
5. Say **Skyfall continuous mode** to omit the wake phrase, then **Skyfall wake mode** to require it again. **Pause**, **resume**, **cancel** and **stop** are local commands. Stop cancels the current session and exits continuous mode. **Skyfall quit Skyfall** exits the application.

## Windows controls

- Select the sidebar icon beside **Connect AI**, right-click the compact orb, select **Conversation** in the tray, or say **Skyfall show conversation**. Read submitted tasks, updates, replies and progress. **Stop task** cancels the active task. **Clear** removes the local history. Closing the sidebar hides it until reopened or a new model reply arrives.
- **… → Microphone and preferences** offers optional global shortcuts for opening or minimizing the bar. They last until exit. With the current native helper, typing or moving the mouse during Run can pause work. Resume explicitly after checking the target.

- Select **Connect AI** to choose a provider. For a running local server, choose **Find local models**, select one or type its ID, review the permission and choose **Use this model**. The orange arrow or Enter starts a task with the authorized model. **Show me where to click** highlights a target without performing the proposed action.
- The orange **Skyfall** cursor marks recent actions without accepting clicks. Windows still uses the shared mouse for coordinate clicks, hover, scroll and drag. Choose **Exclude screenshots and mouse actions** to exclude model-driven mouse actions and image sharing. Manual and voice commands can still use your mouse.
- Select **−** to minimize to the orb. During a model run, expand the orb to pause and edit. Press Enter or say “Skyfall update” followed by a correction to change direction. **Discard edit and resume original task** and “Skyfall resume” both discard the unsent draft and continue the original task. Both require model access and a resolved approval request.
- Click the microphone control to mute recognition or restore it. Choose **… → Microphone and preferences** for microphone mode, action speed and session instructions. The audio stream can stay open while muted.
- Open **… → Draw or add a note**. Choose **Draw** and drag once, or type a note, choose **Pin note** and click to place it. Right-click or Escape cancels placement. Pick pen, marker, width and color on the drawing panel. Use **Select** to drag a mark, click a stroke to restyle it or click a note to edit. Use **Group** to box marks, then drag inside to move or drag the blue corner to resize. **Eraser** removes a mark on click or cuts ink on drag. You can edit each disconnected piece separately.
- Use **Clear screen** for all marks on the bar's display or **Draw or add a note → Clear assistant marks** for generated marks only. Voice equivalents are “Skyfall clear screen” and “Skyfall clear assistant marks”. Hover over a mark to remove it with ×. Marks last until removed or Skyfall exits.
- In Run or Guide, ask for a drawing or label at a visible location. The assistant can erase part of its ink, select its marks with a closed outline, move, resize or recolor the group, remove its marks for the current target or explicitly clear the entire target screen, including manual notes. Annotation tools do not drive the mouse.
- With the rebuilt helper, moving the mouse during Run can pause planning. Say “Skyfall resume” or expand the orb to continue. Input already sent may complete.

See the [Windows comparison and test coverage](docs/SKYDIVE_COMPARISON.md) and [licensing review](docs/LICENSING_REVIEW.md) for the reference observations, implementation choices and remaining gaps.

## Evidence

[Measured runs](BENCHMARKS.md) distinguish local execution, real model proposals, synthetic speech and blocked cases. [Product scope](PRODUCT.md) lists limitations. See [architecture](ARCHITECTURE.md) and [developer instructions](CONTRIBUTING.md) for the build and test procedures. The [MIT notices](LICENSE) cover retained portions of prior work.

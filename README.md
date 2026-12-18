# Skyfall for Windows

Skyfall is an experimental Windows 11 x64 desktop assistant. It can listen locally, work with accessible controls, show a Guide highlight and replay selected workflows. It is not a dependable sole access method for someone who cannot use a keyboard or mouse. Keep an independent Windows accessibility method available, particularly for setup, sign-in and recovery.

## Getting started

Install the development MSI from a trusted local build. It is unsigned. Windows may require administrator approval. The package includes Python, Qt, the Rust helper and an offline English speech model. Launch Skyfall from Start. Windows must already permit desktop microphone access. The microphone starts automatically and stays active until the app exits.

1. Say **Skyfall help** or **Skyfall list windows**. Wait for the spoken response.
2. Say **Skyfall switch to Chrome**, **Skyfall open Excel**, **Skyfall tile Chrome left and Excel right**, **Skyfall list workflows** or **Skyfall replay invoice with sample**. Only uniquely matched windows, installed apps and workflows are selected.
3. Say **Skyfall press tab**, **Skyfall click Draft**, **Skyfall right click Draft**, **Skyfall double click Draft**, **Skyfall scroll down** or **Skyfall type sample text**. Text entry uses accessible `Edit` controls, and falls back to scoped Unicode keystrokes on `#32770` file dialogs and focused `Edit` fields without `ValuePattern` (such as Excel's Formula Bar). Transcription normalizes case and may change names, symbols or single letters.
4. Say **Skyfall guide** followed by a task to highlight a target without acting, or **Skyfall cloud task** followed by an instruction for single-provider planning (default Gemini `gemini-3.1-flash-lite` via **Store key** or matching provider environment variable). Read [security limits](SECURITY.md) first.
5. Say **Skyfall continuous mode** to omit the wake phrase, then **Skyfall wake mode** to require it again. **Pause**, **resume**, **cancel** and **stop** are local commands. Stop cancels the current session and exits continuous mode. **Skyfall quit Skyfall** exits the application.

## Evidence

[Measured runs](BENCHMARKS.md) distinguish local execution, real model proposals, synthetic speech and blocked cases. [Product scope](PRODUCT.md) lists limitations. See [architecture](ARCHITECTURE.md) and [developer instructions](CONTRIBUTING.md) for the build and test procedures. The [MIT notices](LICENSE) cover retained portions of prior work.

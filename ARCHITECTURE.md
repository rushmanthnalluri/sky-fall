# Windows runtime

The Qt bar in `src/skyfall/desktop/window.py` starts an offline listener, a local speech output thread and per-task workers. The listener processes 16 kHz mono audio in 40 ms blocks. Adaptive energy detection, buffered onset and a bounded silence window feed a local Vosk decoder. Recognition quality depends on the microphone, ambient speech and accent. The command router resolves local actions or explicitly requested cloud tasks.

The Python runtime owns session grants, tool schemas, provider requests, policy and verification. A task selects one provider. Gemini uses native function declarations. OpenAI uses chat tool calls. The runtime limits work to 20–96 proposals based on instruction length and carries the last twelve operation summaries. Only pre-dispatch refusals can cause a bounded replan. A completion message is the model's assessment.

The native child uses anonymous pipes and one-use grants. It binds HWND, PID, process creation time and physical geometry. UIA inspection surrounds WGC acquisition. Protected fields and pinned rectangles are masked before local OCR. Pattern matches extend the masks before JPEG encoding and tree filtering. No usable OCR engine means no image. The protocol is documented in [protocol](protocol/README.md).

The helper checks a fresh UIA fingerprint immediately before dispatch. After planner latency, ordinary text entry additionally requires one matching editor and the same document context. Geometry checks use DWM frame bounds and per-window DPI. Verification uses field readback, UIA state, local image comparisons or observed bounds depending on the action. A foreground change usually stops execution. Immediate same-process owned standard dialogs can be admitted. Other popups require explicit selection.

Workflows store DPAPI-encrypted semantic steps. Credential Manager holds keys and named secret values. A missing eligible selector can request one cropped repair from the configured planner if cloud access was allowed. Ambiguity, secrets and uncertain outcomes stop replay.

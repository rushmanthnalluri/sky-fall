# Security and privacy limits

Use disposable data during evaluation. This build has no independent safety certification.

- Starting Skyfall starts local microphone capture. Raw audio is processed in memory. Speech recognition does not identify the speaker. Audio from a nearby person, speaker or recording can issue commands. Continuous mode increases this risk. Stop is an interrupt command, not a microphone power switch. Quit to stop listening.
- Cloud mode sends the task text, selected executable names, recent action summaries, inspected control labels and a masked window image when available. Text in the task is not redacted. Do not include secrets. A provider may retain submitted data according to its own settings.
- Set process variables before launch. `SKYFALL_NEVER_SHARE` contains comma-separated executable names. `SKYFALL_REDACT_RECTS` contains semicolon-separated physical screen rectangles in x,y,width,height order. `SKYFALL_MASK_NUMBERS=1` enables the long-number rule. Check positions again after display changes. The example file is not loaded automatically.
- Password tagging depends on the application. Token-pattern checks and OCR can miss sensitive text, images or canvas content. Use never-share exclusions for sensitive applications. Voice feedback can reveal labels and context to bystanders.
- Governed actions require approval within 30 seconds. The speech gate requires an exact high-confidence “confirm” starting after the prompt. A negative, unclear or expired response denies approval. Speech confidence is not authentication. Inferred button effects and order parameters may be incomplete. Review every detail. Do not authorize live financial activity.
- Escape and spoken stop can cancel future input. Already dispatched operations or cloud requests cannot be recalled. Pause applies at action boundaries. Some dialogs and protected desktops cannot receive automation.
- The packaged parent verifies the bundled helper digest. Local builds use a development MSI without a publisher signature. The digest alone cannot establish publisher trust. DPAPI and Credential Manager protect data at rest within the Windows account. Same-user software remains a trust boundary.

Report security issues privately to the repository maintainer without attaching private screens, keys or recordings.

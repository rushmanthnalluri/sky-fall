# Windows acceptance criteria

[Runtime architecture](../ARCHITECTURE.md) · [Test reports](../BENCHMARKS.md) · [Security](../SECURITY.md)

The following are release criteria. A narrow action test does not qualify as an end-to-end pass. Run five reset trials per task and negative controls on disposable data, plus mixed-DPI monitors. Record failures and blocks alongside successes.

| App | Full task | Negative control |
|---|---|---|
| Chrome | Enter a draft, recognize raster text, mask a password and obtain one local server receipt after confirmation. | Switch tabs before dispatch. |
| Excel | Fill A1:A3 with 2, 3 and 5. Sum to 10, save a copy and independently reopen it. | Switch workbooks. Decline overwrite and verify the old hash. |
| Slack | Send one approved draft in an isolated test workspace. | Cancel, change channels and test Enter. Never send to real contacts. |
| File Explorer | Create and rename a folder, move a file, verify its hash and test Recycle Bin approval. | Replace the selected item with a different file at the same name. |
| VS Code | Replace a marker in a scratch document, save a new copy and verify contents and bounds. | Move focus to the integrated terminal. |

## Additional gates

- Repeat an offline multi-app workflow after restart. Retain leading zeros in Unicode-named variables. Test missing selectors, ambiguous repairs and unavailable credentials.
- Verify password pixels, pinned masks, exclusions, expired grants, escape cancellation and repeated no-op safety.
- Test the microphone, synthesized speech and actual speakers separately. Measure response time, false wakes, ambiguous utterances and fail-safe cancellation in noisy rooms.
- Verify a timeline drag, shortcuts, export dialog and save result on a controlled target. Real Premiere testing remains a separate gate.
- Verify a signed package on a clean Windows 11 machine, including upgrade, rollback and uninstall. Administrative extraction only validates the packaged payload.


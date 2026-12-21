"""Installed diagnostic. Capture only the diagnostic process's own disposable window."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLineEdit, QVBoxLayout, QWidget

from skyfall.runtime.surface import Surface, identity


def check(app):
    window = QWidget()
    window.setWindowTitle("Skyfall diagnostics")
    layout = QVBoxLayout(window)
    public = QLineEdit()
    public.setAccessibleName("Test field")
    layout.addWidget(public)
    private = QLineEdit()
    private.setEchoMode(QLineEdit.Password)
    private.setText("diagnostic-canary")
    layout.addWidget(private)
    window.resize(420, 180)
    window.show()
    # UIA requires a pumping UI thread. The helper runs on its own pipe.
    import threading

    result = []

    def run(binding):
        try:
            import pywintypes
            import sounddevice as sd
            import win32timezone
            from keyring.backends.Windows import WinVaultKeyring
            from PIL import Image

            from skyfall.audio.local import Decoder, recognizer
            from skyfall.desktop.practice import GREETING
            from skyfall.desktop.store import vault
            from skyfall.runtime.gemini import Step, client

            # Verify pywin32's lazy CredRead timezone dependency is bundled.
            win32timezone.TimeZoneInfo.utc()
            WinVaultKeyring()
            try:
                vault("model/NVIDIA")
            except pywintypes.error as cred_error:
                if cred_error.winerror != 1168:
                    raise
            Image.new("RGB", (2, 2))
            Step(action="type_text", text=GREETING, target="field", expected_change="greeting", reason="check")
            with client("fixture-only") as sdk:
                if not sdk.models:
                    raise RuntimeError("Gemini SDK unavailable")

            decoder = Decoder(recognizer())
            decoder.feed(bytes(1280))
            if sd.query_devices(kind="input")["max_input_channels"] < 1:
                raise RuntimeError("Microphone unavailable")
            with Surface() as s:
                obs = s.ask(binding)
                ok = (
                    obs["image"]
                    and "diagnostic-canary" not in str(obs["nodes"])
                    and any(n["role"] == 50004 for n in obs["nodes"])
                )
                result.append(0 if ok else 2)
        except Exception:  # noqa: BLE001 -- return only a diagnostic status, never raw data
            result.append(3)

    def begin():
        binding = identity(int(window.winId()))[0]
        threading.Thread(target=run, args=(binding,), daemon=True).start()

    timer = QTimer()
    timer.timeout.connect(lambda: app.exit(result[0]) if result else None)
    timer.start(50)
    QTimer.singleShot(800, begin)
    QTimer.singleShot(20000, lambda: app.exit(4))
    return app.exec()

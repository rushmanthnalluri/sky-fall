"""Keep desktop history and personal model credentials out of test runs."""

import pytest


@pytest.fixture(autouse=True)
def isolated_model_settings(monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings

    from skyfall.desktop import artifacts, window

    monkeypatch.setattr(artifacts, "folder", lambda: tmp_path / "history")
    monkeypatch.setattr(window, "QSettings", lambda *_: QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    for name in (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "NVIDIA_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

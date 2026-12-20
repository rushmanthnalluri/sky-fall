"""Exercise the real speech loop with deterministic audio and no hardware."""

from unittest.mock import MagicMock, Mock

import sounddevice

from skyfall.audio import local


def test_spoken_aliases_stay_narrow():
    from skyfall.audio.commands import command, shortcut

    assert command("sky falls show conversation") == "show conversation"
    assert command("sky falls type test") == ""
    assert command("sky falls confirm") == ""
    assert command("sky fall type control us") == "type control us"
    assert shortcut("sample.exe", command("sky fall press control us")) == "Ctrl+S"
    assert command("press control us") == ""


def test_mic_trial_is_local_and_does_not_authorize_commands(monkeypatch):
    import threading

    monkeypatch.setattr(threading.Thread, "start", lambda self: None)
    speech = local.Speech(Mock(), Mock(), Mock())
    speech.threads[1].is_alive = Mock(return_value=True)
    decoder = Mock()
    monkeypatch.setattr(local, "recognizer", Mock())
    monkeypatch.setattr(local, "Decoder", lambda model: decoder)
    decoder.rec.FinalResult.return_value = '{"text":"confirm","result":[{"conf":1}]}'
    stream = MagicMock()
    stream.return_value.__enter__.return_value.read.return_value = (b"\x00\x08" * 640, False)
    monkeypatch.setattr(sounddevice, "RawInputStream", stream)
    messages = []

    def result(message):
        messages.append(message)
        speech.stopped.set()

    speech.test_microphone(result)
    speech.listen()
    assert len(messages) == 1 and "Sound detected" in messages[0] and "confirm" not in messages[0]
    speech.held.assert_not_called()
    speech.heard.assert_not_called()
    assert not speech.testing.is_set()
    assert "Almost no sound" in local.voice_diagnosis({}, 0)
    assert "Passed" in local.voice_diagnosis({"text": "sky fall help", "result": [{"conf": 0.85}]}, 900)
    assert "Hold to talk" in local.voice_diagnosis({"text": "help", "result": [{"conf": 0.95}]}, 900)


def test_release_delivers_only_held_words_then_restores_wake(monkeypatch):
    monkeypatch.setattr(local.threading.Thread, "start", lambda self: None)
    heard, held = Mock(), Mock()
    speech = local.Speech(heard, Mock(), held)
    decoder = Mock(frames=0, started=0)
    decoder.rec.AcceptWaveform.return_value = False
    decoder.rec.FinalResult.return_value = '{"text":"help","result":[{"conf":0.97}]}'
    decoder.feed.return_value = ("ambient", 0.83, 4)
    monkeypatch.setattr(local, "recognizer", Mock())
    monkeypatch.setattr(local, "Decoder", lambda model: decoder)
    stream = MagicMock()
    monkeypatch.setattr(sounddevice, "RawInputStream", stream)
    frames = iter(["muted", "press", "release", "ambient"])

    def read(count):
        frame = next(frames)
        speech.mode = "muted" if frame == "muted" else "wake"
        speech.set_ptt(frame in ("muted", "press"))
        if frame == "ambient":
            speech.stopped.set()
        return b"\x00\x08" * count, False

    stream.return_value.__enter__.return_value.read.side_effect = read
    speech.listen()
    assert speech.level > 0
    decoder.rec.AcceptWaveform.assert_called_once()
    decoder.rec.FinalResult.assert_called_once()
    held.assert_called_once_with("help", 0.97, decoder.started)
    heard.assert_called_once_with("ambient", 0.83, 4)

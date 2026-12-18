"""Loop synthesized SAPI phrases through the real offline decoder. Never store microphone audio."""

import json
import tempfile
import time
import wave
from pathlib import Path

import sounddevice as sd
import win32com.client

from skyfall.audio.commands import command, confirmation
from skyfall.audio.local import Decoder, recognizer


def synth(text):
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "test.wav")
        speaker = win32com.client.Dispatch("SAPI.SpVoice")
        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        stream.Format.Type = 18
        stream.Open(path, 3, False)
        speaker.AudioOutputStream = stream
        speaker.Speak(text)
        stream.Close()
        with wave.open(path) as f:
            assert f.getframerate() == 16000 and f.getnchannels() == 1
            return f.readframes(f.getnframes()) + bytes(32000)


def run():
    report = []
    model = recognizer()
    with sd.RawInputStream(samplerate=16000, dtype="int16", channels=1) as mic:
        data, lost = mic.read(16000)
        report.append(
            {
                "case": "hardware_capture",
                "status": "pass" if len(data) == 32000 and not lost else "failed",
                "bytes": len(data),
            }
        )
    for text in (
        "skyfall help",
        "skyfall press control s",
        "pause",
        "resume",
        "stop",
        "cancel",
        "confirm",
        "do not confirm",
    ):
        pcm = synth(text)
        dec = Decoder(model)
        outputs = [r for i in range(0, len(pcm), 1280) if (r := dec.feed(pcm[i : i + 1280])) and r[0]]
        result, conf, start = outputs[0] if outputs else ("", 0, 0)
        if text.endswith("confirm"):
            ok = confirmation(result, conf, start, start, time.monotonic() + 5) == (text == "confirm")
        else:
            ok = command(result) == command(text) and (
                conf >= 0.65 or result in ("stop", "cancel", "pause")
            )
        report.append(
            {
                "case": "synthesized " + text,
                "decoded": result,
                "confidence": conf,
                "status": "pass" if ok else "failed",
            }
        )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    run()

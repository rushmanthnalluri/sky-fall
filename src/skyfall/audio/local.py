import ctypes
import json
import math
import queue
import sys
import threading
import time
from array import array
from pathlib import Path


def recognizer():
    import vosk

    vosk.SetLogLevel(-1)
    folder = (
        Path(sys._MEIPASS) / "speech"
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[3] / ".tools/voice/vosk-model-small-en-us-0.15"
    )
    if not (folder / "am/final.mdl").is_file():
        raise RuntimeError("Missing offline speech model")
    return vosk.Model(str(folder))


class Decoder:
    """Energy endpoint detection with pre-roll and a bounded utterance."""

    def __init__(self, model):
        import vosk

        self.rec = vosk.KaldiRecognizer(model, 16000)
        self.rec.SetWords(True)
        self.noise = 65
        self.reset()

    def reset(self):
        self.rec.Reset()
        self.frames = 0
        self.quiet = 0
        self.lead = []
        self.started = 0

    def feed(self, pcm):
        samples = array("h", pcm)
        level = math.sqrt(sum(x * x for x in samples) / max(len(samples), 1))
        loud = level > max(130, self.noise * 2.6)
        if not self.frames:
            if not loud:
                self.noise = 0.97 * self.noise + 0.03 * level
                self.lead = (self.lead + [pcm])[-7:]
                return None
            self.started = time.monotonic()
            pcm = b"".join(self.lead) + pcm
        self.frames += 1
        self.quiet = 0 if loud else self.quiet + 1
        complete = self.rec.AcceptWaveform(pcm)
        if complete or self.quiet >= 13 or self.frames >= 450:
            data = json.loads(self.rec.Result() if complete else self.rec.FinalResult())
            started = self.started
            self.reset()
            return (
                data.get("text", "").strip(),
                min((v["conf"] for v in data.get("result", [])), default=0),
                started,
            )
        return None


class Speech:
    def __init__(self, heard, status):
        self.heard = heard
        self.status = status
        self.stopped = threading.Event()
        self.queue = queue.Queue()
        self.silent_since = 0
        self.speaking = False
        self.mode = "wake"  # wake | ptt | muted
        self.ptt_active = threading.Event()
        self.interrupt = threading.Event()
        self.threads=[threading.Thread(target=t,daemon=True) for t in (self.talk,self.listen)]
        for worker in self.threads:worker.start()

    def set_mode(self, mode):
        if mode not in ("wake", "ptt", "muted"):
            raise ValueError("Unsupported listening mode")
        self.mode = mode
        if mode != "ptt":
            self.ptt_active.clear()
        labels = {
            "wake": "Listening locally. Say Skyfall help.",
            "ptt": "Push-to-Talk ready · Hold Ctrl+Space or Talk",
            "muted": "Microphone muted · Click Mic pill to resume",
        }
        self.status(labels[mode])

    def set_ptt(self, active):
        if active:
            self.ptt_active.set()
        else:
            self.ptt_active.clear()

    def close(self):
        if self.stopped.is_set():return
        self.stopped.set()
        self.interrupt.set()
        self.queue.put(("",None))
        for worker in self.threads:worker.join(timeout=6)

    def say(self, text, callback=None):
        self.queue.put((text, callback))

    def talk(self):
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            voice.Rate = 2
            while not self.stopped.is_set():
                text, callback = self.queue.get()
                if self.stopped.is_set():break
                self.speaking = True
                self.interrupt.clear()
                voice.Speak(text, 17)  # async, plain text
                while not voice.WaitUntilDone(40):
                    if self.interrupt.is_set() or self.stopped.is_set():
                        voice.Speak("", 3)
                        break
                self.silent_since = time.monotonic() + 0.85
                self.speaking = False
                if callback and not self.interrupt.is_set():
                    callback(self.silent_since)
        finally:
            pythoncom.CoUninitialize()

    def listen(self):
        try:
            import sounddevice as sd

            decoder = Decoder(recognizer())
            with sd.RawInputStream(samplerate=16000, channels=1, dtype="int16", blocksize=640) as stream:
                self.status("Listening locally. Say Skyfall help.")
                self.say("Skyfall ready. Say Skyfall help.")
                prev_ptt = False
                while not self.stopped.is_set():
                    data, lost = stream.read(640)
                    if lost:
                        decoder.reset()
                        prev_ptt = False
                        continue
                    if self.mode == "muted":
                        if decoder.frames:
                            decoder.reset()
                        prev_ptt = False
                        continue
                    if self.speaking or time.monotonic() < self.silent_since:
                        decoder.reset()
                        prev_ptt = False
                        continue
                    if self.mode == "ptt":
                        u = ctypes.windll.user32
                        key_down = bool((u.GetAsyncKeyState(0x11) & 0x8000) and (u.GetAsyncKeyState(0x20) & 0x8000))
                        down = self.ptt_active.is_set() or key_down
                        result = None
                        if down:
                            if not prev_ptt:
                                decoder.reset()
                                decoder.started = time.monotonic()
                            pcm = bytes(data)
                            decoder.frames += 1
                            complete = decoder.rec.AcceptWaveform(pcm)
                            if complete or decoder.frames >= 450:
                                parsed = json.loads(decoder.rec.Result() if complete else decoder.rec.FinalResult())
                                started = decoder.started or time.monotonic()
                                decoder.reset()
                                result = (
                                    parsed.get("text", "").strip(),
                                    min((v["conf"] for v in parsed.get("result", [])), default=0),
                                    started,
                                )
                        elif prev_ptt and decoder.frames > 0:
                            parsed = json.loads(decoder.rec.FinalResult())
                            started = decoder.started or time.monotonic()
                            decoder.reset()
                            result = (
                                parsed.get("text", "").strip(),
                                min((v["conf"] for v in parsed.get("result", [])), default=0),
                                started,
                            )
                        prev_ptt = down
                    else:
                        prev_ptt = False
                        result = decoder.feed(bytes(data))
                    if not result:
                        continue
                    text, confidence, started = result
                    if text in ("stop", "cancel", "pause", "wait", "skyfall stop", "skyfall cancel"):
                        self.interrupt.set()
                        self.heard(text, confidence, started)
                    elif text and not self.speaking and started >= self.silent_since:
                        self.heard(text, confidence, started)
        except Exception as error:  # noqa: BLE001
            self.status("Speech unavailable · " + type(error).__name__)

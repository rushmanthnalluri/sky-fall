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


_LENIENT_PREFIXES = (
    "open ",
    "switch to ",
    "focus ",
    "restore ",
    "minimize ",
    "maximize ",
    "read ",
    "scroll ",
    "volume ",
    "speak ",
)
_LENIENT_EXACT = (
    "list windows",
    "list workflows",
    "repeat",
    "quiet",
    "stop talking",
    "help",
    "show conversation",
    "hide conversation",
    "page up",
    "page down",
)
_STRICT_PREFIXES = (
    "confirm",
    "type",
    "dictate",
    "use secret",
    "click",
    "double click",
    "right click",
    "replay",
    "quit",
    "save",
    "cut",
    "delete",
    "paste",
    "send draft",
    "run draft",
    "close",
    "guide",
    "model task",
    "cloud task",
    "cloud guide",
)
_INTERRUPT_PHRASES = (
    "stop",
    "cancel",
    "pause",
    "wait",
    "quiet",
    "stop talking",
    "skyfall stop",
    "sky fall stop",
    "skyfall cancel",
    "sky fall cancel",
    "skyfall pause",
    "sky fall pause",
    "skyfall wait",
    "sky fall wait",
    "skyfall quiet",
    "sky fall quiet",
    "skyfall stop talking",
    "sky fall stop talking",
)


def phrase_confidence(data, continuous=False):
    from .commands import command

    words = data.get("result", [])
    if not words:
        return 0
    text = data.get("text", "").strip()
    cmd = command(text, continuous=continuous)
    is_strict = any(cmd == p or cmd.startswith(p + " ") for p in _STRICT_PREFIXES)
    is_lenient = not is_strict and (cmd.startswith(_LENIENT_PREFIXES) or cmd in _LENIENT_EXACT)
    if is_lenient and len(words) >= 3 and all(v["conf"] >= 0.40 for v in words):
        return sum(v["conf"] for v in words) / len(words)
    return min(v["conf"] for v in words)


class Decoder:
    """Energy endpoint detection with pre-roll and a bounded utterance."""

    def __init__(self, model, quiet_frames=22):
        import vosk

        self.rec = vosk.KaldiRecognizer(model, 16000)
        self.rec.SetWords(True)
        self.quiet_frames = quiet_frames
        self.noise = 65
        self.reset()

    def reset(self):
        self.rec.Reset()
        self.frames = 0
        self.quiet = 0
        self.lead = []
        self.started = 0

    def feed(self, pcm, level=None):
        if level is None:
            level = rms(pcm)
        loud = level > max(130, self.noise * 2.6)
        if not self.frames:
            if not loud:
                self.noise = min(400.0, 0.97 * self.noise + 0.03 * level)
                self.lead = (self.lead + [pcm])[-7:]
                return None
            self.started = time.monotonic()
            pcm = b"".join(self.lead) + pcm
        self.frames += 1
        self.quiet = 0 if loud else self.quiet + 1
        complete = self.rec.AcceptWaveform(pcm)
        if complete or self.quiet >= self.quiet_frames or self.frames >= 450:
            data = json.loads(self.rec.Result() if complete else self.rec.FinalResult())
            started = self.started
            self.reset()
            return (
                data.get("text", "").strip(),
                phrase_confidence(data),
                started,
            )
        return None


def rms(pcm):
    samples = array("h", pcm)
    return math.sqrt(sum(x * x for x in samples) / max(len(samples), 1))


class Speech:
    def __init__(self, heard, status, held=None, initial_mode="wake"):
        if initial_mode not in ("wake", "ptt", "muted"):
            raise ValueError("Unsupported listening mode")
        self.heard = heard
        self.held = held or heard
        self.level = 0
        self.status = status
        self.stopped = threading.Event()
        self.queue = queue.Queue()
        self.silent_since = 0
        self.speaking = False
        self.mode = initial_mode  # wake | ptt | muted
        self.rate = 2
        self.last_spoken = ""
        self.ptt_active = threading.Event()
        self.testing = threading.Event()
        self.test_result = None
        self.device_name = ""
        self.interrupt = threading.Event()
        self.threads = [threading.Thread(target=t, daemon=True) for t in (self.talk, self.listen)]
        for worker in self.threads:
            worker.start()

    def set_mode(self, mode):
        if mode not in ("wake", "ptt", "muted"):
            raise ValueError("Unsupported listening mode")
        self.mode = mode
        if mode != "ptt":
            self.ptt_active.clear()
        labels = {
            "wake": "Listening locally. Say Skyfall help.",
            "ptt": "Push-to-Talk ready · Hold Ctrl+Space or Talk",
            "muted": "Microphone muted · Click the microphone to resume",
        }
        self.status(labels[mode])

    def set_ptt(self, active):
        if active:
            self.ptt_active.set()
        else:
            self.ptt_active.clear()

    def test_microphone(self, callback):
        if self.mode == "muted":
            raise RuntimeError("Unmute the microphone before testing.")
        if not self.threads[1].is_alive():
            raise RuntimeError("Microphone unavailable. Check Windows input settings and restart Skyfall.")
        if self.speaking or time.monotonic() < self.silent_since:
            raise RuntimeError("Wait for Skyfall to finish speaking, then test again.")
        self.test_result = callback
        self.testing.set()

    def hush(self, clear_queue=True):
        self.interrupt.set()
        if clear_queue:
            keep = []
            while True:
                try:
                    item = self.queue.get_nowait()
                except queue.Empty:
                    break
                if item == ("", None):
                    keep.append(item)
            for item in keep:
                self.queue.put(item)

    def repeat(self):
        if not self.last_spoken:
            return False
        self.say(self.last_spoken)
        return True

    def set_rate(self, delta):
        self.rate = max(-4, min(6, self.rate + int(delta)))
        return self.rate

    def close(self):
        if self.stopped.is_set():
            return
        self.stopped.set()
        self.hush(clear_queue=True)
        self.queue.put(("", None))
        for worker in self.threads:
            worker.join(timeout=6)

    def say(self, text, callback=None):
        self.queue.put((text, callback))

    def talk(self):
        pythoncom = None
        com_initialized = False
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            com_initialized = True
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            voice.Rate = self.rate
            while not self.stopped.is_set():
                text, callback = self.queue.get()
                if self.stopped.is_set() or (text == "" and callback is None):
                    break
                self.speaking = True
                self.interrupt.clear()
                try:
                    if text:
                        self.last_spoken = text
                    voice.Rate = self.rate
                    voice.Speak(text, 17)  # async, plain text
                    while not voice.WaitUntilDone(40):
                        if self.interrupt.is_set() or self.stopped.is_set():
                            voice.Speak("", 3)
                            break
                    self.silent_since = time.monotonic() + 0.85
                except Exception as error:  # noqa: BLE001
                    self.status("Speech output unavailable · " + type(error).__name__)
                    callback = None
                finally:
                    self.speaking = False
                if callback and not self.interrupt.is_set() and not self.stopped.is_set():
                    callback(self.silent_since)
        except Exception as error:  # noqa: BLE001
            self.status("Speech output unavailable · " + type(error).__name__)
        finally:
            self.speaking = False
            if com_initialized and pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception as error:  # noqa: BLE001
                    self.status("Speech cleanup warning · " + type(error).__name__)

    def listen(self):
        try:
            import sounddevice as sd

            decoder = Decoder(recognizer())
        except Exception as error:  # noqa: BLE001
            self.level = 0
            if self.testing.is_set():
                self.testing.clear()
                self.test_result("Microphone test failed. Check Windows input settings.")
            self.status("Speech unavailable · " + type(error).__name__)
            return
        attempts = 0
        ready = False
        while not self.stopped.is_set():
            try:
                decoder.reset()
                with sd.RawInputStream(samplerate=16000, channels=1, dtype="int16", blocksize=640) as stream:
                    attempts = 0
                    if isinstance(getattr(stream, "device", None), int):
                        self.device_name = sd.query_devices(stream.device)["name"]
                    if self.mode == "wake" and not ready:
                        self.status("Starting voice · Wait for the greeting to finish.")
                        self.say("Skyfall ready. Say Skyfall help.")
                    elif not ready:
                        ready = True
                        self.status(
                            "Push-to-Talk ready · Hold Ctrl+Space or Talk"
                            if self.mode == "ptt"
                            else "Microphone muted · Click the microphone to resume"
                        )
                    elif self.mode == "wake":
                        self.status("Listening locally. Say Skyfall help.")
                    prev_ptt = False
                    trial = []
                    while not self.stopped.is_set():
                        data, lost = stream.read(640)
                        if self.testing.is_set():
                            prev_ptt = False
                            if not trial:
                                decoder.reset()
                            if lost or self.mode == "muted" or self.speaking:
                                message = "Test interrupted. Unmute and try again after Skyfall stops speaking."
                            else:
                                frame = bytes(data)
                                self.level = min(100, int(math.sqrt(rms(frame)) * 1.5))
                                trial.append(frame)
                                if len(trial) < 100:
                                    continue
                                decoder.rec.AcceptWaveform(b"".join(trial))
                                message = voice_diagnosis(
                                    json.loads(decoder.rec.FinalResult()), max(map(rms, trial))
                                )
                                del frame
                            trial.clear()
                            decoder.reset()
                            self.testing.clear()
                            self.test_result(message)
                            continue
                        if lost or self.mode == "muted" or self.speaking or time.monotonic() < self.silent_since:
                            self.level = 0
                            decoder.reset()
                            prev_ptt = False
                            continue
                        if not ready and self.mode == "wake" and self.queue.empty():
                            ready = True
                            self.status("Listening locally. Say Skyfall help.")
                        down = self.ptt_active.is_set()
                        if self.mode == "ptt":
                            u = ctypes.windll.user32
                            down = down or bool(
                                (u.GetAsyncKeyState(0x11) & 0x8000) and (u.GetAsyncKeyState(0x20) & 0x8000)
                            )
                            if not down and not prev_ptt:
                                self.level = 0
                                if decoder.frames or decoder.lead:
                                    decoder.reset()
                                continue
                        pcm = bytes(data)
                        level = rms(pcm)
                        self.level = max(int(self.level * 0.82), min(100, int(math.sqrt(level) * 1.5)))
                        held = down or prev_ptt
                        if held:
                            result = None
                            if down:
                                if not prev_ptt:
                                    decoder.reset()
                                    decoder.started = time.monotonic()
                                decoder.frames += 1
                                complete = decoder.rec.AcceptWaveform(pcm)
                                if complete or decoder.frames >= 450:
                                    parsed = json.loads(
                                        decoder.rec.Result() if complete else decoder.rec.FinalResult()
                                    )
                                    started = decoder.started or time.monotonic()
                                    decoder.reset()
                                    result = (
                                        parsed.get("text", "").strip(),
                                        phrase_confidence(parsed, continuous=True),
                                        started,
                                    )
                            elif prev_ptt and decoder.frames > 0:
                                parsed = json.loads(decoder.rec.FinalResult())
                                started = decoder.started or time.monotonic()
                                decoder.reset()
                                result = (
                                    parsed.get("text", "").strip(),
                                    phrase_confidence(parsed, continuous=True),
                                    started,
                                )
                            prev_ptt = down
                        else:
                            prev_ptt = False
                            result = decoder.feed(pcm, level)
                        if not result:
                            continue
                        text, confidence, started = result
                        if " ".join(text.lower().split()) in _INTERRUPT_PHRASES:
                            self.hush()
                            self.heard(text, confidence, started)
                        elif (text or held) and not self.speaking and started >= self.silent_since:
                            (self.held if held else self.heard)(text, confidence, started)
            except Exception as error:  # noqa: BLE001
                self.level = 0
                if self.testing.is_set():
                    self.testing.clear()
                    self.test_result("Microphone test failed. Check Windows input settings.")
                    return
                if self.stopped.is_set():
                    return
                attempts += 1
                if attempts > 5:
                    self.status("Speech unavailable · " + type(error).__name__)
                    return
                self.status(f"Microphone disconnected · Reconnecting ({attempts}/5)…")
                self.stopped.wait(min(2.0, 0.4 * attempts))


def voice_diagnosis(parsed, peak):
    from .commands import command

    text = parsed.get("text", "")
    confidence = min((w["conf"] for w in parsed.get("result", [])), default=0)
    if command(text) == "help" and confidence >= .65:
        return "Passed · Heard Skyfall help. You can use hands-free commands."
    if text == "help" and confidence >= .65:
        return "Heard help without the wake phrase. Use Hold to talk and say help."
    if peak < 130:
        return "Almost no sound. Check Windows Settings → System → Sound → Input and restart Skyfall."
    return "Sound detected, but the phrase was unclear. Move closer or use Hold to talk and say help."

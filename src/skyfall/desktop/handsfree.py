"""One explicit Windows voice-control session with local end-of-speech detection."""

from __future__ import annotations

import asyncio
from contextlib import aclosing
from importlib import import_module
import re

from .. import instant
from ..act.interrupt import UserInputMonitor
from ..audio.voice import VoicePipeline
from ..decide.local import LocalDecider
from ..audio import local_speech
from ..audio.sources import mic_chunks
from ..audio.utterance import clean_transcript, is_stop
from ..audio.vad import EnergyVAD
from .session import Session, transcribe

RATE = 16000
IDLE_SECONDS = 60
SESSION_SECONDS = 600
MAX_PHRASE = 30


class Navigation:
    """Emit one local navigation action through the same planner gate as model output."""

    name = "local:navigation"
    supports_images = True

    def __init__(self, intent):
        self.intent = intent
        self.sent = False

    @classmethod
    def match(cls, task):
        intent = instant.match(task, platform="windows")
        if intent and (
            intent.kind == "scroll"
            or (
                intent.kind == "press"
                and intent.keys in {("control", "tab"), ("control", "shift", "tab"), ("control", "="), ("control", "-")}
            )
        ):
            return cls(intent)
        return None


async def listen(stop, sources, phase, pipeline=None):
    """Close the microphone before inference. Never turn a cut-off utterance into a task."""
    vad = EnergyVAD(rate=RATE, hangover_ms=750, noise_escape_ms=950, max_utterance_s=MAX_PHRASE)
    phase("Listening")
    loop = asyncio.get_running_loop()
    idle = loop.time() + IDLE_SECONDS
    talking = False
    async with asyncio.TaskGroup() as group, aclosing(sources(RATE)) as chunks:
        pending = None
        preview_at = loop.time() + 1.2

        async def preview(pcm):
            try:
                snippet = await pipeline.preview(pcm, RATE)
                if snippet and not stop.stopped:
                    from ..redact import redact

                    phase(redact(snippet)[:36] + "…")
            except Exception:
                pass  # Partial recognition never controls dispatch.

        while not stop.stopped:
            if not talking and loop.time() >= idle:
                stop.trigger("No speech for one minute.")
                return None
            try:
                async with asyncio.timeout(3):
                    frame, hz = await anext(chunks)
            except StopAsyncIteration:
                stop.trigger("Microphone disconnected.")
                return None
            except TimeoutError:
                raise RuntimeError("No microphone input. Check your recording device.") from None
            if hz != RATE:
                raise RuntimeError("Unexpected microphone sample rate.")
            for event in vad.feed(frame, emit_speech=False):
                if event.kind == "start":
                    talking = True
                    phase("Hearing you")
                elif event.kind == "end":
                    if len(event.pcm) >= MAX_PHRASE * RATE * 2:
                        stop.trigger("Request too long. Try a shorter command.")
                        return None
                    if pending:
                        pending.cancel()
                    return event.pcm
            if pipeline and talking and loop.time() >= preview_at and (pending is None or pending.done()):
                preview_at = loop.time() + 1.2
                pending = group.create_task(preview(vad.utterance()))
    return None


def command(text):
    """Filter non-speech tags and common silent-audio transcripts before dispatch."""
    words = clean_transcript(text)
    normalized = re.sub(r"[^\w]+", " ", words.casefold()).strip()
    if normalized in {"thank you", "thanks", "thank you for watching", "thanks for watching", "music", "silence"}:
        return ""
    return words


def stop_command(text):
    return is_stop(text) or text.casefold().strip(" .!?") in {"stop listening", "end voice drive", "stop voice drive"}


_ALLOW_WORDS = {"allow", "yes", "yeah", "yep", "confirm", "now", "approve", "proceed", "ok", "okay", "continue"}
_CANCEL_WORDS = {"cancel", "no", "nope", "deny", "reject", "abort", "dont", "don't"}


def approval_choice(text):
    words = text.casefold().strip(" .!?,")
    if words in _ALLOW_WORDS:
        return True
    if words in _CANCEL_WORDS:
        return False
    return None


async def drive(session: Session, phase, *, sources=None, transcriber=None, monitor_factory=None):
    """Run one task at a time. Pause cancels the active plan. Resume requires a fresh screen."""
    if not session.live or session.demo or session.screen is None:
        raise ValueError("Voice Drive requires an approved model and display.")
    stop = session.stop
    monitor = (monitor_factory or UserInputMonitor)(stop)
    session.voice_monitor = monitor
    limit = asyncio.timeout(SESSION_SECONDS)
    try:
        monitor.start()
        if monitor.error:
            raise RuntimeError(f"Voice Drive needs the emergency stop. {monitor.error}")
        speech = transcriber or local_speech.LocalTranscription(session.voice_model, session.cfg.stt_language)
        # Whisper decodes a full audio window even for partial previews.
        # A cancelled worker still holds the model lock and delays the final command.
        pipeline = None
        if transcriber is None and not session.voice_model.startswith("whisper:"):
            pipeline = VoicePipeline(speech, LocalDecider(), act_threshold=0.5)
        pending_question = ""
        last_task = ""
        async with limit:
            if session.voice_stop:
                # A cold import of the local server can block the event loop
                # past the microphone watchdog on the first spoken request.
                phase("Preparing Voice Drive")
                await asyncio.to_thread(import_module, ".wire", __package__)
                if stop.stopped:
                    return
            if transcriber is None and session.voice_model.startswith("whisper:"):
                phase("Loading speech model")
                await speech.warm()
            while not stop.stopped:
                listen_phase = (
                    (lambda p: phase("Answer question" if p == "Listening" else p)) if pending_question else phase
                )
                pcm = await listen(stop, sources or mic_chunks, listen_phase, pipeline)
                if not pcm or stop.stopped:
                    break
                phase("Transcribing")
                text = command(await transcribe(speech, pcm, RATE))
                del pcm
                if stop.stopped:
                    break
                if not text:
                    continue
                if stop_command(text):
                    stop.trigger("Voice Drive ended by voice.")
                    break
                if pending_question:
                    action, replacement = steering(text)
                    previous = instant.youtube_request(last_task)
                    if action == "replace":
                        session.task = replacement
                    elif previous and previous[1]:
                        # A song clarification must stay on the same restricted route.
                        if approval_choice(text) is False or instant.withdrawn(text):
                            pending_question = ""
                            continue
                        answer = text.rstrip(" .!?")
                        retry = text
                        if not instant.youtube_request(text):
                            if re.match(
                                r"(?i)^(?:open|launch|send|type|write|delete|search|find|share|press|click)\b",
                                instant.windows_request(text),
                            ):
                                phase("Say the song and artist, or say change task to…")
                                continue
                            retry = f"Play {answer} on YouTube"
                        media = instant.youtube_request(retry)
                        if not media or not media[1] or approval_choice(text) is not None:
                            phase("Say the song and artist, or say no")
                            continue
                        session.task = retry
                    else:
                        session.task = f"{last_task}\nQuestion asked: {pending_question}\nUser answer: {text}"
                    pending_question = ""
                else:
                    session.task = text
                session.result = None
                session("voice request: " + text)
                phase("Working")
                if session.voice_stop:
                    code = await run_with_stop(session, speech, sources or mic_chunks, phase)
                else:
                    code = await session.run()
                if (
                    stop.stopped
                    or code
                    or not session.result
                    or session.result.status not in ("done", "asked", "issued")
                ):
                    stop.trigger("Task interrupted. Check the activity before starting again.")
                    break
                if session.result.status == "asked":
                    last_task = session.task
                    pending_question = getattr(session.result, "summary", "") or "Please clarify"
    except TimeoutError:
        if not limit.expired():
            raise
        stop.trigger("Voice Drive ended after ten minutes.")
    finally:
        monitor.stop()
        session.voice_monitor = None


def steering(text):
    words = text.casefold().strip(" .!?")
    if words in {"pause", "pause task", "skyfall pause", "wait", "hold on"}:
        return "pause", ""
    if words in {"resume", "resume task", "skyfall resume"}:
        return "resume", ""
    match = re.fullmatch(r"(?:skyfall )?change task to[,:]?\s+(.+)", text.strip(), re.IGNORECASE)
    if match:
        return "replace", match[1].strip()
    return "", ""


async def run_with_stop(session, speech, sources, phase=lambda _: None):
    """Cancel the old plan before listening for a separate resume command."""
    stop = session.stop

    async def watch():
        resolver = None
        vad = EnergyVAD(rate=RATE, hangover_ms=300, max_utterance_s=MAX_PHRASE)
        try:
            async with aclosing(sources(RATE)) as chunks:
                while not stop.stopped:
                    async with asyncio.timeout(3):
                        pcm, rate = await anext(chunks)
                    if rate != RATE:
                        raise RuntimeError("Unexpected microphone sample rate.")
                    for event in vad.feed(pcm, emit_speech=False):
                        if event.kind == "start":
                            resolver = getattr(session, "resolve_approval", None)
                        elif event.kind == "end":
                            text = command(await transcribe(speech, event.pcm, RATE))
                            choice = approval_choice(text)
                            if (
                                resolver is not None
                                and choice is not None
                                and resolver is getattr(session, "resolve_approval", None)
                            ):
                                resolver(choice)
                                continue
                            if stop_command(text):
                                stop.trigger("Voice Drive ended by voice.")
                                return None
                            action, replacement = steering(text)
                            if action in {"pause", "replace"}:
                                return replacement
        except TimeoutError:
            stop.trigger("Voice stop timed out waiting for microphone audio.")
        except Exception:
            stop.trigger("Voice stop unavailable. Check your microphone.")
        return None

    while not stop.stopped:
        session.input_started = False
        listener = asyncio.create_task(watch())
        work = asyncio.create_task(session.run())
        try:
            await asyncio.wait((listener, work), return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                return work.result()
            replacement = listener.result()
        finally:
            listener.cancel()
            work.cancel()
            await asyncio.gather(listener, work, return_exceptions=True)
        if replacement is None or stop.stopped:
            return 1
        # A partially executed task must never be silently replayed from step one.
        while not stop.stopped:
            status = (
                "Paused · say resume" if replacement or not session.input_started else "Paused · say change task to…"
            )
            phase(status)
            pcm = await listen(stop, sources, lambda _: None)
            if not pcm or stop.stopped:
                return 1
            text = command(await transcribe(speech, pcm, RATE))
            if stop_command(text):
                stop.trigger("Voice Drive ended by voice.")
                return 1
            action, value = steering(text)
            if action == "replace":
                replacement = value
            elif action == "resume" and (replacement or not session.input_started):
                session.task = replacement or session.task
                session.result = None
                session("voice request: " + session.task)
                phase("Working")
                break
    return 1

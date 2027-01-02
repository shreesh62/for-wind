"""Sounddevice audio loop: mic frames -> VoicePipeline -> speaker.

16kHz mono int16, 512-sample frames (Silero window). The stream
factory is injectable: VM tests feed fake frames through the exact
loop; on the PC sounddevice RawInputStream/RawOutputStream bind.
Toggle-off or kill stops the loop.

Playback is interruptible and non-blocking (streaming.py): the
pipeline's play() enqueues synthesized audio and returns at once,
so the mic thread keeps feeding frames while JARVIS speaks and
barge-in can actually happen. When the pipeline leaves the
speaking state mid-reply, the loop cuts the speaker queue.
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger("jarvis.voice")
from typing import Iterable, List, Optional

from friday.voice.interfaces import redact_bounded
from friday.voice.pipeline import _explicit_failure

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512
FRAME_BYTES = FRAME_SAMPLES * 2


class VoiceLoop:
    def __init__(self, pipeline, *, stream_factory=None,
                 play_factory=None, kill=None) -> None:
        self.pipeline = pipeline
        self._stream_factory = stream_factory
        self._play_factory = play_factory
        self.kill = kill
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.frames_fed = 0
        self.commands: List[str] = []
        self.error = ""
        self.overflows = 0
        self.speaker = None  # InterruptibleSpeaker once attached
        self._was_speaking = False
        self._start_lock = threading.Lock()
        self.attach_speaker()

    def _kill_tripped(self) -> bool:
        """Canonical strict reading (friday.kill_control):
        only a real False is clear; corrupt/unknown and
        contradictory kill state fail closed.  kill=None is
        unwired standalone construction and stays clear;
        production always wires the panel switch."""
        from friday.kill_control import kill_value_blocked
        return kill_value_blocked(self.kill)

    def _enabled(self) -> bool:
        try:
            return self.pipeline.enabled is True
        except Exception:
            return False

    # -- interruptible playback --------------------------------------
    def attach_speaker(self):
        """Route pipeline TTS through the interruptible speaker.

        Pipeline speak() synthesizes sentence by sentence and calls
        play(audio); enqueue-and-return keeps the mic thread free.
        Sentence text is recovered by the speaker only when say()
        is used directly; here audio chunks are queued with a
        placeholder label, heard-tracking is per chunk.
        """
        from friday.voice.streaming import InterruptibleSpeaker
        self.speaker = InterruptibleSpeaker(
            synthesize=lambda audio: audio,
            play=self._play_chunked)
        self.pipeline.play = self._enqueue_audio
        self.pipeline.speaker_busy = lambda: bool(
            self.speaker and self.speaker.speaking)
        self.pipeline.on_interrupt = lambda: (
            self.speaker.interrupt() if self.speaker else None)
        return self.speaker

    def _enqueue_audio(self, audio: bytes) -> bool:
        if not isinstance(audio, (bytes, bytearray, memoryview)) \
                or not audio or len(audio) > 2_000_000:
            return False
        if self._kill_tripped() or not self._enabled():
            return False
        # Only a real True is accepted; a corrupt/truthy-string
        # speaker result must not read as heard.
        accepted = self.speaker.say(bytes(audio)) is True
        if not accepted:
            # Speaker cap dropped a sentence the pipeline thinks
            # was spoken; surface it instead of silent loss.
            log.warning("voice speaker cap dropped audio chunk "
                        "bytes=%d", len(audio))
        return accepted

    def play_preview(self, audio: bytes) -> bool:
        """Explicit panel preview playback (the greeting).

        Preview is the user tapping Play to hear the voice
        before enabling listening: it must sound with the
        voice_listening toggle OFF, and must not enable
        listening/autostart to do so.  The kill switch still
        wins, at enqueue and again at play time (tag lane).
        Pipeline speech keeps the toggle gate in
        _enqueue_audio/_play_chunked."""
        if not isinstance(audio, (bytes, bytearray, memoryview)) \
                or not audio or len(audio) > 2_000_000:
            return False
        if self._kill_tripped():
            return False
        accepted = self.speaker.say(
            bytes(audio), tag="preview") is True
        if not accepted:
            log.warning("voice preview dropped by speaker cap "
                        "bytes=%d", len(audio))
        return accepted

    def _play_chunked(self, audio, stop_event, tag=None) -> None:
        if not isinstance(audio, (bytes, bytearray, memoryview)) \
                or not audio or len(audio) > 2_000_000:
            raise ValueError("no usable audio to play")
        # Kill/opt-in are re-checked at play time, not only at
        # enqueue: a chunk queued before the kill must not sound.
        # The explicit preview lane is the one exception to the
        # opt-in check (never to kill): hearing the greeting
        # must not require turning listening on first.
        if self._kill_tripped() or (
                tag != "preview" and not self._enabled()):
            raise ValueError("voice killed/off; chunk not played")
        if stop_event is not None:
            _stopped = stop_event.is_set()
            if _stopped is True:
                return
            if _stopped is not False:
                raise ValueError(
                    "stop state unknown; chunk not played")
        if self._play_factory is not None:
            result = self._play_factory(bytes(audio))
            if _explicit_failure(result):
                raise ValueError("playback refused audio")
            return
        import sounddevice as sd  # lazy, PC only
        import numpy as np
        audio = bytes(audio)
        audio = audio[:len(audio) - (len(audio) % 2)]
        samples = np.frombuffer(audio, dtype=np.int16)
        # ~64ms slices so barge-in stops sound within a slice,
        # not at the end of a whole sentence.
        step = SAMPLE_RATE // 16
        with sd.OutputStream(samplerate=SAMPLE_RATE, channels=1,
                             dtype="int16") as stream:
            for i in range(0, len(samples), step):
                if stop_event.is_set():
                    stream.abort()
                    return
                stream.write(samples[i:i + step])

    def _feed_one(self, frame: bytes) -> Optional[str]:
        was = getattr(self.pipeline, "_speaking", False) is True
        text = self.pipeline.feed_frame(frame)
        now = getattr(self.pipeline, "_speaking", False) is True
        if was and not now and self.speaker is not None \
                and self.speaker.speaking:
            # Barge-in (or reply ended early): cut queued audio.
            self.speaker.interrupt()
        return text

    # -- fake-frame path (tests + any frame source) ------------------
    def feed_frames(self, frames: Iterable[bytes]) -> List[str]:
        out = []
        if isinstance(frames, (str, bytes, dict, set,
                               frozenset)) or frames is None:
            return out
        for frame in frames:
            # Toggle-off and kill stop every frame source, not
            # just the real mic path.
            if self._stop.is_set() or self._kill_tripped() \
                    or not self._enabled():
                break
            if not isinstance(frame, (bytes, bytearray,
                                      memoryview)):
                continue
            self.frames_fed += 1
            text = self._feed_one(bytes(frame[:8192]))
            if isinstance(text, str) and text:
                text = text[:2000]
                # Stored history is redacted; the caller/brain
                # already received the transcript itself.
                self.commands.append(redact_bounded(text, 500))
                del self.commands[:-50]  # bounded continuous use
                out.append(text)
        return out

    def play(self, audio: bytes) -> bool:
        if not isinstance(audio, (bytes, bytearray, memoryview)) \
                or not audio or len(audio) > 2_000_000 \
                or self._kill_tripped() or not self._enabled():
            return False
        audio = bytes(audio)
        audio = audio[:len(audio) - (len(audio) % 2)]
        if not audio:
            return False
        if self._play_factory is not None:
            result = self._play_factory(audio)
            return not _explicit_failure(result)
        import sounddevice as sd  # lazy, PC only
        import numpy as np
        samples = np.frombuffer(audio, dtype=np.int16)
        sd.play(samples, samplerate=SAMPLE_RATE, blocking=True)
        return True

    # -- real sounddevice loop ----------------------------------------
    def start(self) -> dict:
        with self._start_lock:
            return self._start_locked()

    def _start_locked(self) -> dict:
        if self._thread and self._thread.is_alive():
            if self._stop.is_set():
                return {"status": "stopping", "running": True}
            return {"status": "already_running", "running": True}
        if self._kill_tripped():
            log.info("voice loop start skipped kill_tripped")
            return {"status": "kill_tripped", "running": False,
                    "detail": "kill switch is tripped"}
        if not self._enabled():
            log.info("voice loop start skipped toggle_off")
            return {"status": "toggle_off",
                    "detail": "voice_listening toggle is off"}
        if self._stream_factory is None:
            # Real mic needs the full input chain; opening the mic
            # with only TTS (old any() check) listened forever and
            # could never wake/transcribe.
            comps = self.pipeline.status().get("components", {})
            missing = [k for k in ("wake", "vad", "stt", "tts")
                       if not isinstance(comps.get(k), str)
                       or comps.get(k).strip().lower()
                       in ("", "false", "0", "none")]
            if missing:
                log.info("voice loop start skipped models_missing %s",
                         missing)
                return {"status": "models_missing",
                        "missing": missing,
                        "detail": "voice models not downloaded yet; "
                                  "open Voice in the panel and "
                                  "download them (chat works "
                                  "without voice)"}
        self._stop.clear()
        self.commands = []  # no stale commands across restarts
        self.frames_fed = 0
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="jarvis-voice-loop")
        self.error = ""
        self._thread.start()
        log.info("voice loop started")
        return {"status": "started", "running": True}

    def _run(self) -> None:
        try:
            if self._stream_factory is not None:
                frames = self._stream_factory()
                if isinstance(frames, (str, bytes, dict)) \
                        or frames is None:
                    raise ValueError(
                        "stream factory returned no frame iterable")
                self.feed_frames(frames)
                return
            import sounddevice as sd
            with sd.RawInputStream(
                    samplerate=SAMPLE_RATE, channels=1,
                    dtype="int16", blocksize=FRAME_SAMPLES) as stream:
                while not self._stop.is_set():
                    if self._kill_tripped() or not self._enabled():
                        break
                    data, overflow = stream.read(FRAME_SAMPLES)
                    if overflow is True:
                        self.overflows += 1
                        if self.overflows in (1, 10, 100) or \
                                self.overflows % 1000 == 0:
                            log.warning(
                                "voice mic overflow count=%d "
                                "(frames lost while STT/brain/TTS "
                                "blocked the mic thread)",
                                self.overflows)
                    text = self._feed_one(bytes(data[:8192]))
                    self.frames_fed += 1
                    if isinstance(text, str) and text:
                        self.commands.append(
                            redact_bounded(text, 500))
                        del self.commands[:-50]
        except Exception as exc:  # mic absent is data, not crash
            self.error = (f"{type(exc).__name__}: "
                          + redact_bounded(str(exc)))
            log.warning("voice loop error: %s", self.error)

    def stop(self) -> dict:
        self._stop.set()
        try:
            if self.speaker is not None:
                # Stop is final (prod28-d): cut audio
                # must not resume after the stop.
                final = getattr(self.speaker,
                                "interrupt_final", None)
                if callable(final):
                    final()
                else:
                    self.speaker.interrupt()
        except Exception as exc:  # stop must still reset
            self.error = (f"{type(exc).__name__}: "
                          + redact_bounded(str(exc)))
        try:
            if hasattr(self.pipeline, "reset_transient"):
                self.pipeline.reset_transient()
        except Exception as exc:
            self.error = (f"{type(exc).__name__}: "
                          + redact_bounded(str(exc)))
        thread = self._thread
        if thread is not None and thread.is_alive() \
                and thread is not threading.current_thread():
            thread.join(0.05)  # brief: report, never hang the panel
        running = bool(thread and thread.is_alive())
        log.info("voice loop stop frames=%d overflows=%d running=%s",
                 self.frames_fed, self.overflows, running)
        return {"status": "stopping" if running else "stopped",
                "running": running,
                "frames_fed": self.frames_fed,
                "commands": list(self.commands),
                "error": redact_bounded(self.error),
                "overflows": self.overflows}

    def status(self) -> dict:
        return {"running": bool(self._thread
                                and self._thread.is_alive()),
                "frames_fed": self.frames_fed,
                "commands": [redact_bounded(c, 500)
                             for c in (list(self.commands)[-10:]
                                       if isinstance(
                                           self.commands,
                                           (list, tuple))
                                       else [])],
                "error": redact_bounded(self.error),
                "overflows": self.overflows,
                "speaker_speaking": bool(
                    self.speaker and self.speaker.speaking is True),
                "speaker_errors": [redact_bounded(e)
                                   for e in list(getattr(
                                       self.speaker, "errors",
                                       []))[-5:]],
                "pipeline": self.pipeline.status()}

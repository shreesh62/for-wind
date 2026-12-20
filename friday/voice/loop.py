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
from typing import Callable, Iterable, List, Optional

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
        self.attach_speaker()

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
        if not audio:
            return False
        accepted = self.speaker.say(audio)  # bytes pass through
        if not accepted:
            # Speaker cap dropped a sentence the pipeline thinks
            # was spoken; surface it instead of silent loss.
            log.warning("voice speaker cap dropped audio chunk "
                        "bytes=%d", len(audio))
        return accepted

    def _play_chunked(self, audio, stop_event) -> None:
        if not audio:
            return
        if self._play_factory is not None:
            self._play_factory(audio)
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
        was = bool(getattr(self.pipeline, "_speaking", False))
        text = self.pipeline.feed_frame(frame)
        now = bool(getattr(self.pipeline, "_speaking", False))
        if was and not now and self.speaker is not None \
                and self.speaker.speaking:
            # Barge-in (or reply ended early): cut queued audio.
            self.speaker.interrupt()
        return text

    # -- fake-frame path (tests + any frame source) ------------------
    def feed_frames(self, frames: Iterable[bytes]) -> List[str]:
        out = []
        for frame in frames:
            if self._stop.is_set() or (
                    self.kill is not None
                    and getattr(self.kill, "tripped", False)):
                break
            self.frames_fed += 1
            text = self._feed_one(frame)
            if text:
                self.commands.append(text)
                del self.commands[:-50]  # bounded continuous use
                out.append(text)
        return out

    def play(self, audio: bytes) -> None:
        if self._play_factory is not None:
            self._play_factory(audio)
            return
        import sounddevice as sd  # lazy, PC only
        import numpy as np
        samples = np.frombuffer(audio, dtype=np.int16)
        sd.play(samples, samplerate=SAMPLE_RATE, blocking=True)

    # -- real sounddevice loop ----------------------------------------
    def start(self) -> dict:
        if self._thread and self._thread.is_alive():
            return {"status": "already_running"}
        if not self.pipeline.enabled:
            log.info("voice loop start skipped toggle_off")
            return {"status": "toggle_off",
                    "detail": "voice_listening toggle is off"}
        if self._stream_factory is None:
            # Real mic needs the full input chain; opening the mic
            # with only TTS (old any() check) listened forever and
            # could never wake/transcribe.
            comps = self.pipeline.status().get("components", {})
            missing = [k for k in ("wake", "vad", "stt", "tts")
                       if not comps.get(k)]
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
        self._thread.start()
        log.info("voice loop started")
        return {"status": "started"}

    def _run(self) -> None:
        try:
            if self._stream_factory is not None:
                frames = self._stream_factory()
                self.feed_frames(frames)
                return
            import sounddevice as sd
            with sd.RawInputStream(
                    samplerate=SAMPLE_RATE, channels=1,
                    dtype="int16", blocksize=FRAME_SAMPLES) as stream:
                while not self._stop.is_set():
                    if self.kill is not None and getattr(
                            self.kill, "tripped", False):
                        break
                    if not self.pipeline.enabled:
                        break
                    data, overflow = stream.read(FRAME_SAMPLES)
                    if overflow:
                        self.overflows += 1
                        if self.overflows in (1, 10, 100) or \
                                self.overflows % 1000 == 0:
                            log.warning(
                                "voice mic overflow count=%d "
                                "(frames lost while STT/brain/TTS "
                                "blocked the mic thread)",
                                self.overflows)
                    text = self._feed_one(bytes(data))
                    self.frames_fed += 1
                    if text:
                        self.commands.append(text)
                        del self.commands[:-50]
        except Exception as exc:  # mic absent is data, not crash
            self.error = f"{type(exc).__name__}: {exc}"
            log.exception("voice loop error: %s", self.error)

    def stop(self) -> dict:
        self._stop.set()
        if self.speaker is not None:
            self.speaker.interrupt()
        if hasattr(self.pipeline, "reset_transient"):
            self.pipeline.reset_transient()
        log.info("voice loop stopped frames=%d overflows=%d",
                 self.frames_fed, self.overflows)
        return {"status": "stopped", "frames_fed": self.frames_fed,
                "commands": list(self.commands), "error": self.error,
                "overflows": self.overflows}

    def status(self) -> dict:
        return {"running": bool(self._thread
                                and self._thread.is_alive()),
                "frames_fed": self.frames_fed,
                "commands": list(self.commands)[-10:],
                "error": self.error,
                "overflows": self.overflows,
                "speaker_speaking": bool(
                    self.speaker and self.speaker.speaking),
                "speaker_errors": list(
                    getattr(self.speaker, "errors", []))[-5:],
                "pipeline": self.pipeline.status()}

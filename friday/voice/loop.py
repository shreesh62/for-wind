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

import threading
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
        return self.speaker

    def _enqueue_audio(self, audio: bytes) -> None:
        if audio:
            self.speaker.say(audio)  # bytes pass through synthesize

    def _play_chunked(self, audio, stop_event) -> None:
        if self._play_factory is not None:
            self._play_factory(audio)
            return
        import sounddevice as sd  # lazy, PC only
        import numpy as np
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
        comps0 = self.pipeline.status().get("components", {})
        if self._stream_factory is None and not any(comps0.values()):
            return {"status": "models_missing",
                    "detail": "voice models not downloaded yet; "
                              "open Voice in the panel and download "
                              "them (chat works without voice)"}
        if self._thread and self._thread.is_alive():
            return {"status": "already_running"}
        if not self.pipeline.enabled:
            return {"status": "toggle_off",
                    "detail": "voice_listening toggle is off"}
        comps = self.pipeline.status().get("components", {})
        if self._stream_factory is None and not any(comps.values()):
            return {"status": "models_missing",
                    "detail": "voice models not downloaded yet; "
                              "open Voice in the panel and download "
                              "them (chat works without voice)"}
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="jarvis-voice-loop")
        self._thread.start()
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
                    data, _overflow = stream.read(FRAME_SAMPLES)
                    text = self._feed_one(bytes(data))
                    self.frames_fed += 1
                    if text:
                        self.commands.append(text)
        except Exception as exc:  # mic absent is data, not crash
            self.error = f"{type(exc).__name__}: {exc}"

    def stop(self) -> dict:
        self._stop.set()
        if self.speaker is not None:
            self.speaker.interrupt()
        return {"status": "stopped", "frames_fed": self.frames_fed,
                "commands": list(self.commands), "error": self.error}

    def status(self) -> dict:
        return {"running": bool(self._thread
                                and self._thread.is_alive()),
                "frames_fed": self.frames_fed,
                "commands": list(self.commands)[-10:],
                "error": self.error,
                "pipeline": self.pipeline.status()}

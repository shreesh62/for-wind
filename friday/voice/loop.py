"""Sounddevice audio loop: mic frames -> VoicePipeline -> speaker.

16kHz mono int16, 512-sample frames (Silero window). The stream
factory is injectable: VM tests feed fake frames through the exact
loop; on the PC sounddevice RawInputStream/RawOutputStream bind.
Toggle-off or kill stops the loop; barge-in is the pipeline's job.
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

    # -- fake-frame path (tests + any frame source) ------------------
    def feed_frames(self, frames: Iterable[bytes]) -> List[str]:
        out = []
        for frame in frames:
            if self._stop.is_set() or (
                    self.kill is not None
                    and getattr(self.kill, "tripped", False)):
                break
            self.frames_fed += 1
            text = self.pipeline.feed_frame(frame)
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
                    text = self.pipeline.feed_frame(bytes(data))
                    self.frames_fed += 1
                    if text:
                        self.commands.append(text)
        except Exception as exc:  # mic absent is data, not crash
            self.error = f"{type(exc).__name__}: {exc}"

    def stop(self) -> dict:
        self._stop.set()
        return {"status": "stopped", "frames_fed": self.frames_fed,
                "commands": list(self.commands), "error": self.error}

    def status(self) -> dict:
        return {"running": bool(self._thread
                                and self._thread.is_alive()),
                "frames_fed": self.frames_fed,
                "commands": list(self.commands)[-10:],
                "error": self.error,
                "pipeline": self.pipeline.status()}

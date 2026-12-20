"""Streaming-cascade duplex mechanisms, CPU-feasible (2026-12-20).

Verified against Gemini's full-duplex claims: end-to-end speech
models (MiniCPM-o 4.5, Moshi, PersonaPlex, Nemotron VoiceChat) need
consumer/datacentre GPUs and are English/Chinese-only, so none run
on a Ryzen 5 7520U / 15.3GB / no-GPU laptop or speak Hinglish. The
adoptable part is the *mechanisms* Pipecat/LiveKit/HF
speech-to-speech use, reimplemented licence-clean here:

- InterruptibleSpeaker: synthesis + playback on their own threads
  behind a queue, so the mic loop never blocks on TTS and barge-in
  frames actually reach the pipeline while JARVIS is speaking
  (previously speak() blocked the single mic thread, making
  barge-in unreachable in production). interrupt() flushes queued
  sentences and stops the current chunk; only fully-heard sentences
  count as heard, so the brain never assumes unheard text landed.
- False-interruption resume: a cough/echo barge-in that produces
  no real utterance within a short window resumes the remaining
  sentences instead of losing the reply.
- SentenceStreamer: token stream -> sentences as soon as each
  completes, so first audio starts before the brain finishes
  (preemptive generation's cheap cousin).
- BargeInGate: sustained-speech + energy gate so TTS echo through
  speakers does not self-interrupt; headphones still recommended
  (no AEC here, stated honestly).

No model downloads, no network, stdlib only.
"""
from __future__ import annotations

import queue
import re
import threading
import time
from typing import Callable, Iterable, List, Optional

_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")


def frame_energy(frame: bytes) -> float:
    """RMS of int16 mono frame, 0..1. Cheap echo guard input."""
    if len(frame) < 2:
        return 0.0
    import struct
    n = len(frame) // 2
    samples = struct.unpack("<%dh" % n, frame[: n * 2])
    return (sum(s * s for s in samples) / n) ** 0.5 / 32768.0


class BargeInGate:
    """Sustained speech while JARVIS talks = real interruption.

    Requires `frames_needed` consecutive speech frames above an
    energy floor (higher while speaking, since the mic hears the
    speakers). One echo/click frame never interrupts.
    """

    def __init__(self, frames_needed: int = 4,
                 energy_floor: float = 0.02) -> None:
        self.frames_needed = max(1, frames_needed)
        self.energy_floor = energy_floor
        self._run = 0

    def feed(self, frame: bytes, is_speech: bool) -> bool:
        if is_speech and frame_energy(frame) >= self.energy_floor:
            self._run += 1
        else:
            self._run = 0
        if self._run >= self.frames_needed:
            self._run = 0
            return True
        return False

    def reset(self) -> None:
        self._run = 0


class SentenceStreamer:
    """Incremental token/text chunks -> complete sentences."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, chunk: str) -> List[str]:
        self._buf += chunk
        parts = _SENTENCE_END.split(self._buf)
        if len(parts) == 1:
            return []
        *done, self._buf = parts
        return [p.strip() for p in done if p.strip()]

    def flush(self) -> List[str]:
        rest, self._buf = self._buf.strip(), ""
        return [rest] if rest else []


class InterruptibleSpeaker:
    """Queue-backed TTS playback that can be cut mid-sentence.

    `synthesize(text)->bytes` and `play(audio, stop_event)` are
    injected. play() must return promptly when stop_event sets
    (chunked output stream on the PC; fakes in tests). Sentences
    are synthesized ahead on a worker so playback gaps vanish.
    """

    def __init__(self, synthesize: Callable[[str], bytes],
                 play: Callable[[bytes, threading.Event], None],
                 *, resume_window_s: float = 2.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._synthesize = synthesize
        self._play = play
        self.resume_window_s = resume_window_s
        self._clock = clock
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._stop_current = threading.Event()
        self._lock = threading.Lock()
        self._heard: List[str] = []
        self._pending: List[str] = []     # queued, not yet heard
        self._current: Optional[str] = None
        self._interrupted_at: Optional[float] = None
        self._interrupted_rest: List[str] = []
        self._thread: Optional[threading.Thread] = None
        self._generation = 0  # interrupt fencing
        self.errors: List[str] = []

    # -- lifecycle ---------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="jarvis-speaker")
        self._thread.start()

    def shutdown(self) -> None:
        self.interrupt()
        self._queue.put(None)

    @property
    def speaking(self) -> bool:
        with self._lock:
            return self._current is not None or bool(self._pending)

    @property
    def heard_text(self) -> str:
        with self._lock:
            return " ".join(h for h in self._heard if isinstance(h, str))

    # -- input ---------------------------------------------------------
    def say(self, text) -> None:
        """Enqueue one sentence (non-blocking). Bytes are accepted
        as pre-synthesized audio chunks (pipeline play() path)."""
        if isinstance(text, str) and not text.strip():
            return
        if isinstance(text, (bytes, bytearray)) and not text:
            return
        self.start()
        with self._lock:
            self._pending.append(text)
            self._interrupted_rest = []
            self._interrupted_at = None
        self._queue.put(text)

    def say_stream(self, chunks: Iterable[str]) -> int:
        """Token stream -> sentences enqueued as they complete.
        Returns sentence count; first audio need not wait for the
        brain to finish generating."""
        streamer = SentenceStreamer()
        count = 0
        for chunk in chunks:
            for sentence in streamer.feed(chunk):
                self.say(sentence)
                count += 1
        for sentence in streamer.flush():
            self.say(sentence)
            count += 1
        return count

    def interrupt(self) -> List[str]:
        """Barge-in: stop current chunk, drop queued sentences.
        Returns the unheard remainder (for false-interruption
        resume); heard_text keeps only completed sentences."""
        with self._lock:
            rest = ([self._current] if self._current else []) \
                + list(self._pending)
            self._pending = []
            self._interrupted_rest = list(rest)
            self._interrupted_at = self._clock()
            self._generation += 1
        self._stop_current.set()
        # Drain queue so the worker does not speak stale sentences.
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is None:
                self._queue.put(None)
                break
        return rest

    def maybe_resume(self) -> bool:
        """False interruption (cough/echo, no utterance followed):
        resume the unheard remainder inside the window."""
        with self._lock:
            if not self._interrupted_rest or \
                    self._interrupted_at is None:
                return False
            if self._clock() - self._interrupted_at \
                    > self.resume_window_s:
                self._interrupted_rest = []
                self._interrupted_at = None
                return False
            rest, self._interrupted_rest = \
                self._interrupted_rest, []
            self._interrupted_at = None
        for sentence in rest:
            self.say(sentence)
        return True

    def wait_idle(self, timeout: float = 5.0) -> bool:
        deadline = self._clock() + timeout
        while self._clock() < deadline:
            if not self.speaking:
                return True
            time.sleep(0.005)
        return not self.speaking

    # -- worker --------------------------------------------------------
    def _run(self) -> None:
        while True:
            text = self._queue.get()
            if text is None:
                return
            with self._lock:
                if text in self._pending:
                    self._pending.remove(text)
                self._current = text
                generation = self._generation
            self._stop_current = threading.Event()
            with self._lock:
                if generation != self._generation:
                    self._stop_current.set()  # interrupted pre-play
            try:
                audio = self._synthesize(text)
                if not self._stop_current.is_set():
                    self._play(audio, self._stop_current)
            except Exception as exc:  # TTS hiccup is data
                self.errors.append(f"{type(exc).__name__}: {exc}")
            with self._lock:
                if not self._stop_current.is_set():
                    self._heard.append(text)
                self._current = None

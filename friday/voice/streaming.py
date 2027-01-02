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

from friday.voice.interfaces import redact_bounded


from friday.verdict import STREAMING_FAILURE_WORDS
from friday.verdict import strict_number as _strict_number
from friday.verdict import explicit_failure as _explicit_failure_shared


def _explicit_failure(value, _depth=0) -> bool:
    return _explicit_failure_shared(
        value, _depth, failure_words=STREAMING_FAILURE_WORDS,
        negative_count_failure=True)


_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")


def frame_energy(frame: bytes) -> float:
    """RMS of int16 mono frame, 0..1. Cheap echo guard input."""
    if not isinstance(frame, (bytes, bytearray, memoryview)):
        return 0.0
    import struct
    frame = bytes(frame[:32768])
    n = len(frame) // 2
    if not n:
        return 0.0
    squares = sum(v * v for (v,) in
                  struct.iter_unpack("<h", frame[:n * 2]))
    return min(1.0, (squares / n) ** 0.5 / 32768.0)


class BargeInGate:
    """Sustained speech while JARVIS talks = real interruption.

    Requires `frames_needed` consecutive speech frames above an
    energy floor (higher while speaking, since the mic hears the
    speakers). One echo/click frame never interrupts.
    """

    def __init__(self, frames_needed: int = 4,
                 energy_floor: float = 0.02) -> None:
        needed = _strict_number(frames_needed)
        self.frames_needed = (max(1, min(64, int(needed)))
                              if needed is not None else 4)
        floor = _strict_number(energy_floor)
        self.energy_floor = (max(0.001, min(1.0, floor))
                             if floor is not None else 0.02)
        self._run = 0

    def feed(self, frame: bytes, is_speech: bool) -> bool:
        # Revalidate at use: mutated 0/negative/corrupt
        # thresholds must not interrupt on one echo frame.
        needed = _strict_number(self.frames_needed)
        needed = (int(needed) if needed is not None
                  and 1 <= needed <= 64 else 4)
        floor = _strict_number(self.energy_floor)
        floor = (floor if floor is not None
                 and 0.001 <= floor <= 1.0 else 0.02)
        if not isinstance(self._run, int) or \
                isinstance(self._run, bool) or self._run < 0:
            self._run = 0
        if is_speech is True and frame_energy(frame) >= floor:
            self._run += 1
        else:
            self._run = 0
        if self._run >= needed:
            self._run = 0
            return True
        return False

    def reset(self) -> None:
        self._run = 0


class SentenceStreamer:
    """Incremental token/text chunks -> complete sentences.

    Bounded: a runaway stream with no sentence end emits capped
    pieces instead of buffering forever (memory + quadratic regex).
    """

    MAX_BUFFER = 4000
    MAX_CHUNK = 8000

    def __init__(self) -> None:
        self._buf = ""
        self.truncated = False

    def feed(self, chunk: str) -> List[str]:
        if not isinstance(chunk, str):
            raise TypeError("sentence stream chunks must be text")
        if len(chunk) > self.MAX_CHUNK:
            self.truncated = True
        self._buf += chunk[:self.MAX_CHUNK]
        # "Mr. Sharma" is one sentence, not two TTS chunks.
        protected = re.sub(
            r"\b(Mr|Mrs|Ms|Dr|St|vs|approx|e\.g|i\.e)\.\s+",
            lambda m: m.group(0).replace(". ", ".\x00"),
            self._buf, flags=re.I)
        parts = _SENTENCE_END.split(protected)
        if len(parts) == 1:
            done, rest = [], protected
        else:
            *done, rest = parts
        clean_done = [p.replace("\x00", " ").strip()
                      for p in done if p.strip()]
        if len(clean_done) > 100 or any(
                len(p) > self.MAX_BUFFER for p in clean_done):
            self.truncated = True
        out = [p[:self.MAX_BUFFER] for p in clean_done][:100]
        rest = rest.replace("\x00", " ")
        while len(rest) > self.MAX_BUFFER:
            cut = rest.rfind(" ", 0, self.MAX_BUFFER)
            cut = cut if cut > 0 else self.MAX_BUFFER
            piece, rest = rest[:cut].strip(), rest[cut:].lstrip()
            if piece:
                if len(out) >= 100:
                    self.truncated = True
                    rest = ""
                    break
                out.append(piece)
        self._buf = rest
        return out

    def flush(self) -> List[str]:
        raw = self._buf.strip()
        if len(raw) > self.MAX_BUFFER:
            self.truncated = True
        rest, self._buf = raw[:self.MAX_BUFFER], ""
        return [rest] if rest else []


class InterruptibleSpeaker:
    """Queue-backed TTS playback that can be cut mid-sentence.

    `synthesize(text)->bytes` and `play(audio, stop_event)` are
    injected. play() must return promptly when stop_event sets
    (chunked output stream on the PC; fakes in tests). Sentences
    are synthesized ahead on a worker so playback gaps vanish.
    """

    MAX_PENDING = 8  # hard cap: runaway brain/TTS cannot queue forever

    def __init__(self, synthesize: Callable[[str], bytes],
                 play: Callable[[bytes, threading.Event], None],
                 *, resume_window_s: float = 2.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._synthesize = synthesize
        self._play = play
        window = _strict_number(resume_window_s)
        self.resume_window_s = (max(0.0, min(30.0, window))
                                if window is not None else 2.0)
        self._clock = clock if callable(clock) else time.monotonic
        self._shutdown = False
        self._queue: "queue.Queue" = queue.Queue(
            maxsize=self.MAX_PENDING + 2)
        self._stop_current = threading.Event()
        self._lock = threading.Lock()
        self._heard: List[str] = []
        # Queue entries carry a unique token: identical sentences
        # are distinct items, never removed/cleared by equality.
        self._pending: list = []          # [(token, item, tag)]
        self._current = None              # (token, item, tag) or None
        # Play callbacks may accept the item tag (preview lane
        # in the loop); plain (audio, stop) callbacks keep the
        # old contract.  Decided once from the signature, never
        # by catching a TypeError the callback itself raised.
        import inspect as _inspect
        try:
            _params = list(
                _inspect.signature(play).parameters.values())
            self._play_accepts_tag = any(
                q.kind == _inspect.Parameter.VAR_POSITIONAL
                for q in _params) or len([
                    q for q in _params
                    if q.kind in (
                        _inspect.Parameter.POSITIONAL_ONLY,
                        _inspect.Parameter.POSITIONAL_OR_KEYWORD)]) >= 3
        except (TypeError, ValueError):
            self._play_accepts_tag = False
        self._next_token = 0
        self.last_stream_truncated = False
        self._interrupted_at: Optional[float] = None
        self._interrupted_rest: List[str] = []
        self._interrupted_tags: list = []
        self._thread: Optional[threading.Thread] = None
        self._generation = 0  # interrupt fencing
        # Per-lane fencing: cancelling one tagged lane
        # (preview) must not drop another lane's queued
        # speech sharing this speaker (run70 selectivity).
        self._tag_generations: dict = {}
        self.errors: List[str] = []
        self.last_queue_error = ""

    # -- lifecycle ---------------------------------------------------
    def start(self) -> None:
        if self._shutdown:
            return  # shutdown is final; say() must not resurrect
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="jarvis-speaker")
        self._thread.start()

    def shutdown(self) -> bool:
        """Final. True only when the worker actually exited."""
        with self._lock:
            self._shutdown = True
        self.interrupt(resumable=False)
        # Drain first so the sentinel always lands and the worker
        # actually exits (a full queue used to leak the thread).
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            self.last_queue_error = "queue.Full: stop sentinel not queued"
        thread = self._thread
        if thread is not None and thread.is_alive() and \
                thread is not threading.current_thread():
            thread.join(0.05)
        return not (thread is not None and thread.is_alive())

    @property
    def speaking(self) -> bool:
        with self._lock:
            return self._current is not None or bool(self._pending)

    @property
    def heard_text(self) -> str:
        with self._lock:
            heard = list(self._heard) if isinstance(
                self._heard, (list, tuple)) else []
        # Heard text is evidence other surfaces may show/log:
        # secret-labelled content never echoes raw.
        return redact_bounded(
            " ".join(h for h in heard if isinstance(h, str)),
            limit=1000)

    # -- input ---------------------------------------------------------
    def say(self, text, tag=None) -> bool:
        """Enqueue one sentence (non-blocking). Bytes are accepted
        as pre-synthesized audio chunks (pipeline play() path).
        Returns False when the hard pending cap drops excess.
        ``tag`` is an opaque lane label carried to a tag-aware
        play callback (explicit preview vs pipeline speech);
        a corrupt tag is dropped, never a lane of its own."""
        if not isinstance(tag, str) or not tag or len(tag) > 32:
            tag = None
        if isinstance(text, str):
            if not text.strip() or len(text) > 2000:
                return False
        elif isinstance(text, (bytes, bytearray, memoryview)):
            if not text or len(text) > 2_000_000:
                return False
            text = bytes(text)
        else:
            return False
        with self._lock:
            if self._shutdown:
                return False
            if len(self._pending) + (1 if self._current else 0) \
                    >= self.MAX_PENDING:
                return False
            self._next_token += 1
            token = self._next_token
            self._pending.append((token, text, tag))
            self._interrupted_rest = []
            self._interrupted_tags = []
            self._interrupted_at = None
            generation = self._generation
            tag_generation = self._tag_generations.get(tag, 0)
            # Enqueue under the same lock that shutdown() and
            # interrupt() mutate state under. Putting after
            # releasing it let a shutdown drain + sentinel land
            # first, after which say() queued behind the sentinel
            # and returned True for speech that could never play
            # (pending forever, speaking stuck True). put_nowait
            # never blocks, so holding the lock here is safe.
            # Generation-tagged: an item dequeued just before an
            # interrupt must not play after it.
            try:
                self._queue.put_nowait(
                    (generation, token, text, tag,
                     tag_generation))
            except queue.Full:
                self._pending = [entry for entry in self._pending
                                 if entry[0] != token]
                return False
        self.start()
        return True

    def say_stream(self, chunks: Iterable[str]) -> int:
        """Token stream -> sentences enqueued as they complete.
        Returns sentence count; first audio need not wait for the
        brain to finish generating."""
        if isinstance(chunks, (str, bytes, bytearray, dict,
                               set, frozenset)) \
                or chunks is None:
            return 0
        streamer = SentenceStreamer()
        count = 0
        self.last_stream_truncated = False
        try:
            for index, chunk in enumerate(chunks):
                if index >= 10000:
                    self.last_stream_truncated = True
                    break
                for sentence in streamer.feed(chunk):
                    if not self.say(sentence):
                        self.last_stream_truncated = True
                        return count  # cap full: stop consuming
                    count += 1
        except Exception:
            # A corrupt chunk ends the stream honestly; sentences
            # already queued still count, nothing is fabricated.
            self.last_stream_truncated = True
            return count
        if streamer.truncated:
            self.last_stream_truncated = True
        for sentence in streamer.flush():
            if self.say(sentence):
                count += 1
            else:
                self.last_stream_truncated = True
        return count

    def interrupt(self, *, resumable: bool = True) -> List[str]:
        """Barge-in: stop current chunk, drop queued sentences.
        Returns the unheard remainder (for false-interruption
        resume); heard_text keeps only completed sentences.
        ``resumable=False`` is the kill/stop-all lane
        (prod28-d): audio cut by a kill must never
        resurrect through maybe_resume after the kill,
        exactly like a deliberate preview cancel."""
        with self._lock:
            rest = ([self._current[1]] if self._current else []) \
                + [item for _token, item, _tag in self._pending]
            # Tags ride along for resume: a preview chunk cut by
            # a false interruption must resume as preview, not
            # fall into the toggle-gated pipeline lane.
            self._interrupted_tags = (
                [self._current[2]] if self._current else []) \
                + [tag for _token, _item, tag in self._pending]
            self._pending = []
            if not resumable:
                self._interrupted_tags = []
            self._interrupted_rest = list(rest) \
                if resumable else []
            try:
                now = _strict_number(self._clock())
            except Exception:
                now = None
            self._interrupted_at = now if resumable else None
            self._generation += 1
        self._stop_current.set()
        # Drain queue so the worker does not speak stale sentences.
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is None:
                try:
                    self._queue.put_nowait(None)
                except queue.Full:
                    self.last_queue_error = (
                        "queue.Full: stop sentinel not re-queued")
                break
        return rest

    def interrupt_final(self) -> List[str]:
        """Kill/stop-all cut: nothing resumable remains."""
        return self.interrupt(resumable=False)

    def interrupt_tag(self, tag) -> List[str]:
        """Cut only one tagged lane (e.g. preview).

        Queued items of other lanes keep their place and a
        currently-playing item of another lane is not
        stopped: cancelling a preview must not silence an
        unrelated reply sharing the speaker.  Returns the
        dropped items of this lane; they are not resumable
        (a deliberate cancel is not a false interruption).
        """
        if not isinstance(tag, str) or not tag \
                or len(tag) > 32:
            return []
        with self._lock:
            self._tag_generations[tag] = \
                self._tag_generations.get(tag, 0) + 1
            dropped = [item for _t, item, tg in self._pending
                       if tg == tag]
            self._pending = [entry for entry in self._pending
                             if entry[2] != tag]
            current_matches = bool(
                self._current and self._current[2] == tag)
            if current_matches:
                dropped = [self._current[1]] + dropped
            # A cancelled lane must not resurrect through a
            # pending false-interruption resume either.
            if self._interrupted_rest:
                kept = [(item, tg) for item, tg in zip(
                    self._interrupted_rest,
                    self._interrupted_tags
                    + [None] * len(self._interrupted_rest))
                    if tg != tag]
                self._interrupted_rest = [i for i, _ in kept]
                self._interrupted_tags = [t for _, t in kept]
                if not self._interrupted_rest:
                    self._interrupted_at = None
        if current_matches:
            self._stop_current.set()
        return dropped

    def maybe_resume(self) -> bool:
        """False interruption (cough/echo, no utterance followed):
        resume the unheard remainder inside the window."""
        with self._lock:
            if not self._interrupted_rest or \
                    self._interrupted_at is None:
                return False
            try:
                now = _strict_number(self._clock())
            except Exception:
                now = None
            _window = _strict_number(self.resume_window_s)
            _window = (max(0.0, min(30.0, _window))
                       if _window is not None else 2.0)
            if now is None or now - self._interrupted_at \
                    > _window or \
                    now < self._interrupted_at:
                self._interrupted_rest = []
                self._interrupted_at = None
                return False
            capacity = self.MAX_PENDING - len(self._pending) \
                - (1 if self._current else 0)
            if self._shutdown or len(self._interrupted_rest) \
                    > capacity:
                return False  # retain remainder; never partial
            rest, self._interrupted_rest = \
                self._interrupted_rest, []
            self._interrupted_at = None
        _tags = list(getattr(self, "_interrupted_tags", []))
        if all(self.say(sentence, tag=(
                _tags[i] if i < len(_tags) else None))
               for i, sentence in enumerate(rest)):
            return True
        # A concurrent shutdown/cap race must not leave a partial
        # resume sounding: flush it and retain the full remainder.
        self.interrupt()
        with self._lock:
            self._interrupted_rest = list(rest)
            try:
                self._interrupted_at = _strict_number(
                    self._clock())
            except Exception:
                self._interrupted_at = None
        return False

    def wait_idle(self, timeout: float = 5.0) -> bool:
        # Bounded poll on the injected clock: no overshoot past
        # the deadline, non-finite timeout cannot wait forever
        # (poll14).  Already-idle returns at once even with a
        # zero timeout, as before.
        from friday.polling import poll_until
        outcome = poll_until(
            lambda: (not self.speaking, None),
            timeout_s=timeout, interval_s=0.005,
            clock=self._clock, sleep=lambda s: time.sleep(s))
        return outcome.met

    # -- worker --------------------------------------------------------
    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            generation, token, text, tag, tag_gen = item
            with self._lock:
                if generation != self._generation or \
                        tag_gen != self._tag_generations.get(
                            tag, 0):
                    continue  # interrupted before dequeue: never play
                self._pending = [entry for entry in self._pending
                                 if entry[0] != token]
                self._current = (token, text, tag)
            stop = threading.Event()
            self._stop_current = stop
            with self._lock:
                if generation != self._generation or \
                        tag_gen != self._tag_generations.get(
                            tag, 0):
                    stop.set()  # interrupted pre-play
            played = False
            try:
                audio = self._synthesize(text)
                with self._lock:
                    stale = generation != self._generation or \
                        tag_gen != self._tag_generations.get(
                            tag, 0)
                if not stop.is_set() and not stale:
                    if not isinstance(audio, (bytes, bytearray,
                                              memoryview)) \
                            or not audio:
                        raise ValueError(
                            "synthesis returned no audio")
                    if len(audio) > 2_000_000:
                        raise ValueError(
                            "synthesis returned oversized audio")
                    result = self._play(
                        bytes(audio), stop, tag) \
                        if self._play_accepts_tag else \
                        self._play(bytes(audio), stop)
                    if _explicit_failure(result):
                        raise ValueError("playback refused audio")
                    played = True
            except Exception as exc:  # TTS hiccup is data
                self.errors.append(
                    (f"{type(exc).__name__}: "
                     + redact_bounded(str(exc), 260))[:300])
                del self.errors[:-20]  # bounded in continuous use
            with self._lock:
                # Heard means actually played: a failed/empty
                # synthesis must not enter heard_text.
                if played and not stop.is_set() and \
                        generation == self._generation and \
                        tag_gen == self._tag_generations.get(
                            tag, 0):
                    self._heard.append(text)
                    del self._heard[:-50]
                if self._current is not None \
                        and self._current[0] == token:
                    self._current = None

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

import math
import queue
import re
import unicodedata
import threading
import time
from typing import Callable, Iterable, List, Optional

from friday.voice.interfaces import redact_bounded


_FAILURE_WORDS = (
    "false", "0", "failed", "failure", "fail", "error", "refused",
    "denied", "cancelled", "canceled", "killed", "timeout",
    "timed_out", "aborted", "abort", "cancel", "no", "off",
    "not_done", "incomplete", "partial", "skipped", "unknown",
    "pending", "blocked", "unverified", "not_verified",
    "not_heard", "not_delivered", "not_completed", "not_ok",
    "unsuccessful", "rejected", "declined", "errored",
    "not_approved", "not_accepted", "not_played", "not_spoken",
    "not_finished", "truncated", "unable", "unavailable",
    "queued", "running", "in_progress", "not_started", "dropped",
    "partially_complete", "partially_completed", "not_succeeded",
    "not_sent", "not_landed", "not_confirmed", "not_passed",
    "undelivered", "uncompleted", "notdone", "timedout")

_SUCCESS_WORDS = (
    "true", "yes", "1", "on", "ok", "done", "success",
    "successful", "completed", "complete", "verified", "heard",
    "delivered", "approved", "accepted", "played", "spoken",
    "finished", "succeeded", "passed", "sent", "landed",
    "confirmed")

_SUCCESS_KEYS = (
    "ok", "success", "verified", "heard", "delivered",
    "completed", "done", "approved", "accepted", "played",
    "spoken", "complete", "finished", "succeeded", "passed",
    "sent", "landed", "confirmed", "is_ok", "is_success",
    "is_done", "is_completed", "was_sent", "was_delivered",
    "has_completed", "has_succeeded")

_FAILURE_FLAG_KEYS = (
    "failed", "refused", "denied", "cancelled", "canceled",
    "killed", "timeout", "timed_out", "aborted", "blocked",
    "skipped", "truncated", "partial", "incomplete", "unknown",
    "pending", "unverified", "not_verified", "errored",
    "rejected", "declined", "unsuccessful", "not_ok", "has_error",
    "is_failed", "queued", "running", "error_occurred",
    "has_failed")

_ERROR_KEYS = ("error", "errors", "exception", "failure",
               "error_message", "err", "traceback",
               "exception_type")
_COUNT_KEYS = ("failed_count", "failure_count", "error_count",
               "errors_count", "steps_failed", "remaining_steps",
               "failures", "failed_steps",
               "remaining_count")
_CODE_KEYS = ("rc", "returncode", "return_code", "exit_code",
              "exit_status", "error_code", "errno")
_NESTED_KEYS = ("result", "outcome", "data", "detail",
                "payload", "response", "details", "sub_result",
                "inner_result", "inner")
_STATUS_KEYS = ("status", "state", "verdict", "phase",
                "status_code", "http_status")


def _verdict_word(value):
    """Normalised verdict word, or None for non-text."""
    if isinstance(value, (bytes, bytearray)):
        if len(value) > 64:
            return None  # truncated verdict is unknown
        try:
            value = bytes(value).decode("ascii", "strict")
        except (UnicodeDecodeError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    if len(value) > 200:
        return None  # verdict past the scan cap is unknown
    value = unicodedata.normalize("NFKC", value)
    value = "".join(ch for ch in value
                    if unicodedata.category(ch) != "Cf")
    word = re.sub(r"[\s\-]+", "_", value.strip().lower())
    return word.strip("_.!?()[]{}\"'`,;:*")


def _word_failure(word) -> bool:
    if word in _FAILURE_WORDS:
        return True
    if word in ("no_error", "no_errors", "error_free",
                "errors_none", "not_failed", "no_failure"):
        return False
    # "error: timeout" carries the failure word as a prefix.
    head = re.split(r"[:=]", word, maxsplit=1)[0].strip("_")
    if head in _FAILURE_WORDS and head not in ("no", "off"):
        return True
    tokens = [t for t in word.split("_") if t]
    if len(tokens) < 2:
        return False
    if tokens[0] in ("not", "never", "no") and \
            tokens[1] in ("failed", "failure", "error",
                          "refused", "denied", "rejected",
                          "blocked", "cancelled", "canceled"):
        return False  # negated failure is not failure
    if tokens[0] == "not" and tokens[1] in _SUCCESS_WORDS:
        return True
    # "never sent" / "no delivery" / "without success" /
    # "delivery not confirmed": negation anywhere before a
    # success noun is failure, not a success mention.
    if tokens[0] in ("never", "no", "without", "zero") and \
            any(t in _SUCCESS_WORDS or t in (
                "delivery", "completion", "confirmation")
                for t in tokens[1:]):
        return True
    if "not" in tokens[:-1] and tokens[-1] in _SUCCESS_WORDS:
        return True
    if tokens[:2] in (["could", "not"], ["can", "not"],
                      ["partially", "complete"],
                      ["partially", "completed"]):
        return True
    if "unable" in tokens or "cannot" in tokens:
        return True
    if tokens[0] in _FAILURE_WORDS and \
            tokens[0] not in ("no", "off", "partial"):
        return True
    return tokens[-1] in (
        "failed", "failure", "error", "refused", "denied",
        "rejected", "blocked", "timeout", "aborted",
        "cancelled", "canceled", "unavailable", "dropped")


def _flag_failure(flag) -> bool:
    """Failure-flag value: only an explicit clear is clean;
    a corrupt flag value is unknown, never cleared."""
    if flag is None or flag is False:
        return False
    if isinstance(flag, (int, float)) and not isinstance(flag, bool):
        return flag != flag or flag not in (0, 0.0) \
            or flag in (float("inf"), float("-inf"))
    word = _verdict_word(flag)
    if word is not None:
        return word not in ("", "false", "no", "off", "0")
    return True


def _success_failure(value, _depth) -> bool:
    """A present done/heard/approved-style field must say yes
    in a recognised form; corrupt/empty/None is not success."""
    if value is True:
        return False
    if value is None or value is False:
        return True
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # Only a real 1 is a yes; 2/-1/0.5 are corrupt verdicts.
        return value != 1
    word = _verdict_word(value)
    if word is not None:
        return word not in _SUCCESS_WORDS
    if isinstance(value, (list, tuple, set, frozenset, dict)):
        return not value or _explicit_failure(value, _depth + 1)
    return True


def _norm_key(key):
    """Dict/object field name normalised for verdict lookup:
    case, camelCase, bytes, spacing and obfuscation must not
    hide a failure field beside a success claim."""
    if isinstance(key, (bytes, bytearray)):
        try:
            key = bytes(key).decode("ascii", "strict")
        except (UnicodeDecodeError, ValueError):
            return ""
    if not isinstance(key, str) or len(key) > 128:
        return ""
    key = unicodedata.normalize("NFKC", key)
    key = "".join(ch for ch in key
                  if unicodedata.category(ch) != "Cf")
    key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key.strip())
    key = re.sub(r"[^A-Za-z0-9]+", "_", key).strip("_").lower()
    return {"isok": "is_ok", "issuccess": "is_success"}.get(key, key)


def _status_failure(status, _depth) -> bool:
    if isinstance(status, bool):
        return status is not True
    if isinstance(status, (int, float)):
        # HTTP-style / exit-style status: 0, negative and
        # 4xx/5xx are failure beside any ok claim.
        return status != status or status <= 0 or status >= 400 \
            or status in (float("inf"), float("-inf"))
    if isinstance(status, (str, bytes, bytearray, list, tuple,
                           set, frozenset, dict)):
        return _explicit_failure(status, _depth + 1)
    return True


def _code_failure(value) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return value != 0
    word = _verdict_word(value)
    if word is not None and re.fullmatch(r"-?\d+", word):
        return int(word) != 0
    return True  # corrupt code beside a success claim


def _count_failure(value) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return value != value or value > 0
    word = _verdict_word(value)
    if word is not None and re.fullmatch(r"-?\d+", word):
        return int(word) > 0
    return True


def _entry_failure(key, value, _depth) -> bool:
    if key in _ERROR_KEYS:
        return bool(value)
    if key in _FAILURE_FLAG_KEYS:
        return _flag_failure(value)
    if key in _SUCCESS_KEYS:
        return _success_failure(value, _depth)
    if key in _CODE_KEYS:
        return _code_failure(value)
    if key in _COUNT_KEYS:
        return _count_failure(value)
    if key in ("message", "reason"):
        word = _verdict_word(value)
        return word is not None and _word_failure(word)
    if key in _NESTED_KEYS:
        return value is not None and _explicit_failure(
            value, _depth + 1)
    if key in _STATUS_KEYS:
        return value is not None and _status_failure(
            value, _depth)
    return False


def _explicit_failure(value, _depth=0) -> bool:
    """Explicit refusal values. None/True are the success
    contract (append-style fakes return None); False/0/"no"/
    "partial"/"unknown", error containers, failure-flag fields
    and nested result/status saying no must never read as
    heard/delivered, even beside a success-looking status.
    Corrupt present verdict fields fail closed."""
    if value is False:
        return True
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return value == 0 or value != value \
            or value in (float("inf"), float("-inf"))
    if isinstance(value, (bytes, bytearray, str)):
        word = _verdict_word(value)
        if word is None:
            return True  # unreadable verdict is not success
        return _word_failure(word)
    if _depth > 4:
        return True  # nesting past audit depth: unknown
    if isinstance(value, (list, tuple, set, frozenset)):
        if len(value) > 256:
            return True  # failure past the scan cap is unknown
        return any(_explicit_failure(v, _depth + 1) for v in value)
    if isinstance(value, dict):
        if len(value) > 1024:
            return True  # failure past the scan cap is unknown
        return any(_entry_failure(_norm_key(k), v, _depth)
                   for k, v in value.items())
    if value is None or value is True:
        return False
    # Result objects: a present verdict attribute saying no
    # (or corrupt) is failure, exactly as in a dict.
    try:
        fields = vars(value)
    except Exception:
        fields = None
    if isinstance(fields, dict) and fields:
        if len(fields) > 1024:
            return True
        if any(_entry_failure(_norm_key(k), v, _depth)
               for k, v in fields.items()
               if v is not None and not callable(v)
               and not (isinstance(k, str)
                        and k.startswith("_"))):
            return True
    for key in (_ERROR_KEYS + _FAILURE_FLAG_KEYS + _SUCCESS_KEYS
                + _CODE_KEYS + _COUNT_KEYS + _STATUS_KEYS):
        if not hasattr(value, key):
            continue
        try:
            flag = getattr(value, key)
        except Exception:
            return True
        if callable(flag) or flag is None:
            continue
        if key in _SUCCESS_KEYS and flag is None:
            continue
        if _entry_failure(key, flag, _depth):
            return True
    return False


def _strict_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None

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
        self._pending: list = []          # [(token, item)]
        self._current = None              # (token, item) or None
        self._next_token = 0
        self.last_stream_truncated = False
        self._interrupted_at: Optional[float] = None
        self._interrupted_rest: List[str] = []
        self._thread: Optional[threading.Thread] = None
        self._generation = 0  # interrupt fencing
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
        self.interrupt()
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
    def say(self, text) -> bool:
        """Enqueue one sentence (non-blocking). Bytes are accepted
        as pre-synthesized audio chunks (pipeline play() path).
        Returns False when the hard pending cap drops excess."""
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
            self._pending.append((token, text))
            self._interrupted_rest = []
            self._interrupted_at = None
            generation = self._generation
        self.start()
        # Generation-tagged: an item dequeued just before an
        # interrupt must not play after it (the old worker read
        # the generation after dequeue, so it matched the new
        # generation and spoke the interrupted sentence).
        try:
            self._queue.put_nowait((generation, token, text))
        except queue.Full:
            with self._lock:
                self._pending = [entry for entry in self._pending
                                 if entry[0] != token]
            return False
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

    def interrupt(self) -> List[str]:
        """Barge-in: stop current chunk, drop queued sentences.
        Returns the unheard remainder (for false-interruption
        resume); heard_text keeps only completed sentences."""
        with self._lock:
            rest = ([self._current[1]] if self._current else []) \
                + [item for _token, item in self._pending]
            self._pending = []
            self._interrupted_rest = list(rest)
            try:
                now = _strict_number(self._clock())
            except Exception:
                now = None
            self._interrupted_at = now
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
        if all(self.say(sentence) for sentence in rest):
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
            generation, token, text = item
            with self._lock:
                if generation != self._generation:
                    continue  # interrupted before dequeue: never play
                self._pending = [entry for entry in self._pending
                                 if entry[0] != token]
                self._current = (token, text)
            stop = threading.Event()
            self._stop_current = stop
            with self._lock:
                if generation != self._generation:
                    stop.set()  # interrupted pre-play
            played = False
            try:
                audio = self._synthesize(text)
                with self._lock:
                    stale = generation != self._generation
                if not stop.is_set() and not stale:
                    if not isinstance(audio, (bytes, bytearray,
                                              memoryview)) \
                            or not audio:
                        raise ValueError(
                            "synthesis returned no audio")
                    if len(audio) > 2_000_000:
                        raise ValueError(
                            "synthesis returned oversized audio")
                    result = self._play(bytes(audio), stop)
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
                        generation == self._generation:
                    self._heard.append(text)
                    del self._heard[:-50]
                if self._current is not None \
                        and self._current[0] == token:
                    self._current = None

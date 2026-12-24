"""Voice state machine: streaming cascade, orb-state driven.

Wake -> Silero VAD endpointing -> STT -> brain -> sentence TTS.
This is the CPU-feasible shape of "full duplex" on a Ryzen laptop:
end-to-end speech models (Moshi/PersonaPlex/MiniCPM-o/Nemotron
VoiceChat) need datacentre/consumer GPUs and are English-only;
the cascade keeps Hinglish, local privacy and barge-in.
Endpointing uses VAD probability hysteresis (start >=0.5, end
after ~640ms below 0.35), pre-roll so first syllables survive,
min-speech and max-utterance guards, no-speech timeout, and an
energy gate so silence never reaches STT. Barge-in needs
consecutive speech frames so TTS echo cannot self-interrupt.
Optional turn_detector(audio)->bool (SmartTurn-style, BSD-2) can
veto an endpoint when the speaker sounds mid-sentence.
States: idle -> listening -> thinking -> acting/speaking -> idle.
Inert unless the profile Voice listening toggle is on. Audio
capture/playback are injected callables for unit tests.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
import time
from enum import Enum

log = logging.getLogger("jarvis.voice")
from typing import Callable, List, Optional

from friday.profile.model import Profile
from friday.voice.interfaces import (
    clean_transcript, is_silence, redact_bounded, sentence_chunks)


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


def _strict_prob(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        return None
    return number


def _err(name: str, exc: Exception) -> str:
    return (f"{name}: {type(exc).__name__}: "
            + redact_bounded(str(exc), 240))[:300]


def _valid_audio(audio) -> bool:
    return isinstance(audio, (bytes, bytearray, memoryview)) \
        and 0 < len(audio) <= 2_000_000

FRAME_MS = 32               # 512 samples @16kHz
START_PROB = 0.5
END_PROB = 0.35
HANGOVER_FRAMES = 20        # ~640ms pause ends the turn
MIN_SPEECH_FRAMES = 8       # ~256ms; shorter = cough/click
MAX_FRAMES = 938            # ~30s hard cap per utterance
NO_SPEECH_FRAMES = 156      # ~5s after wake with no speech -> idle
PREROLL_FRAMES = 10         # ~320ms kept before speech onset
BARGE_FRAMES = 6            # ~192ms sustained speech to interrupt
BARGE_PROB = 0.7            # higher bar while speaking (echo guard)
COOLDOWN_FRAMES = 47        # ~1.5s deaf after speaking (echo tail)
MAX_SPOKEN_SENTENCES = 6    # speaker cap per reply
MAX_SPOKEN_CHARS = 600      # total spoken chars per reply (hard)
ECHO_WINDOW_S = 60.0        # echo-transcript guard expiry
POST_SPEECH_WAKE_GUARD_S = 15.0  # ignore wake on own TTS echo tail
SHORT_GARBLE_WINDOW_S = 20.0    # drop 1-2 token garble after speaking
_KEEP_SHORT = {"stop", "ruko", "yes", "no", "haan", "han", "nahi",
               "cancel", "pause", "resume"}
WAKE_CONFIRM_HITS = 2       # hits within window, or one very strong
WAKE_CONFIRM_WINDOW = 6     # frames (~192ms)
WAKE_STRONG_SCORE = 0.85
ONSET_FRAMES = 3            # consecutive VAD speech frames to start


class OrbState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    WAITING = "waiting"      # waiting for human (approval/CAPTCHA/2FA)
    ERROR = "error"
    OFFLINE = "offline"
    BACKGROUND_BUSY = "background_busy"  # working, zero focus theft


class VoicePipeline:
    def __init__(
        self,
        profile: Profile,
        *,
        wake=None,
        vad=None,
        stt=None,
        tts=None,
        on_command: Optional[Callable[[str], Optional[str]]] = None,
        on_command_stream=None,
        play: Optional[Callable[[bytes], None]] = None,
        on_state: Optional[Callable[[OrbState], None]] = None,
        turn_detector: Optional[Callable[[bytes], bool]] = None,
        kill_checker=None,
    ) -> None:
        self.profile = profile
        self.wake = wake
        self.vad = vad
        self.stt = stt
        self.tts = tts
        self.on_command = on_command
        self.on_command_stream = on_command_stream
        # No play wired is not spoken success: speak() fails
        # honestly until a real sink is attached (loop does).
        self.play = play
        self.on_state = on_state
        self.turn_detector = turn_detector
        # Optional kill fence for direct pipeline use. The loop
        # still owns its kill switch; when a checker is wired
        # here, only an explicit False is clear.
        self.kill_checker = kill_checker
        self.last_speak_truncated = False
        self._stream_consumed = False
        self.state = OrbState.IDLE
        self._buffer: List[bytes] = []
        self._preroll: List[bytes] = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._wait_frames = 0
        self._barge_frames = 0
        self._speaking = False
        self._cooldown = 0
        self.last_spoken = ""
        self.speaker_busy = None  # callable -> bool, set by loop
        self.on_interrupt = None  # callable -> None, set by loop
        self._pending_listen = False  # barge -> listen after cooldown
        self._turn_vetoed = False     # Smart Turn may extend once only
        self._wake_hits = []          # frame indices of wake hits
        self._frame_index = 0
        self._onset_frames = 0
        self._since_clear_frames = 0
        self._last_spoken_at = None   # monotonic; None = unset/direct
        self._component_error_logged = set()
        self.last_error = ""
        self.history: List[OrbState] = [self.state]

    # -- state ---------------------------------------------------------
    def _set(self, state: OrbState) -> None:
        self.state = state
        self.history.append(state)
        if len(self.history) > 200:  # continuous use must not grow RAM
            del self.history[:-200]
        if self.on_state is not None:
            try:
                self.on_state(state)
            except Exception as exc:  # UI callback must not wedge voice
                log.warning("voice on_state failed %s",
                            _err("on_state", exc))

    @property
    def enabled(self) -> bool:
        """Explicit opt-in only, strictly typed.

        A preset cell never opens the mic, and a corrupt persisted
        level (True/"1"/1.9/"false"/out-of-range) is off, never
        coerced on and never a crash in the frame loop. Levels
        1..3 (ASK..FREE) are the legitimate persisted record.
        """
        levels = getattr(self.profile, "toggle_levels", None)
        if not isinstance(levels, dict):
            return False
        level = levels.get("voice_listening")
        return isinstance(level, int) and \
            not isinstance(level, bool) and 1 <= level <= 3

    def status(self) -> dict:
        wake_phrase = getattr(self.profile, "wake_phrase", "")
        language = getattr(self.profile, "language", "")
        cooldown = self._cooldown if isinstance(
            self._cooldown, int) and not isinstance(
            self._cooldown, bool) else 0
        return {
            "enabled": self.enabled,
            "state": self.state.value
            if isinstance(self.state, OrbState) else "unknown",
            "wake_phrase": redact_bounded(wake_phrase, 100)
            if isinstance(wake_phrase, str) else "",
            "language": language[:20]
            if isinstance(language, str) else "",
            "cooldown_frames": max(0, min(10000, cooldown)),
            "pending_listen": self._pending_listen is True,
            "speaking": self._speaking is True,
            "speak_truncated": self.last_speak_truncated is True,
            "last_error": redact_bounded(self.last_error),
            "components": {
                "wake": type(self.wake).__name__ if self.wake is not None else None,
                "vad": type(self.vad).__name__ if self.vad is not None else None,
                "stt": type(self.stt).__name__ if self.stt is not None else None,
                "tts": type(self.tts).__name__ if self.tts is not None else None,
            },
        }

    def _kill_blocked(self) -> bool:
        checker = getattr(self, "kill_checker", None)
        if checker is None:
            return False
        try:
            if isinstance(checker, bool):
                return checker is not False
            if callable(checker):
                return checker() is not False
            seen = False
            for attr in ("tripped", "killed", "is_set",
                         "paused", "kill_unknown",
                         "paused_unknown", "unknown",
                         "stopped", "halted", "cancelled",
                         "canceled"):
                if hasattr(checker, attr):
                    seen = True
                    value = getattr(checker, attr)
                    if callable(value):
                        value = value()
                    # Contradictory kill state (tripped=False
                    # beside killed=True) is not clear: every
                    # present field must be exactly False.
                    if value is not False:
                        return True
            if seen:
                return False
        except Exception:
            return True
        return True  # wired but unreadable kill state: fail closed

    def _note_spoken(self, text: str) -> None:
        if isinstance(text, str) and text.strip():
            self.last_spoken = text.strip()[:MAX_SPOKEN_CHARS]
            self._last_spoken_at = time.monotonic()
        self._cooldown = COOLDOWN_FRAMES

    def _spoken_age(self):
        at = self._last_spoken_at
        if at is None:
            return None
        if isinstance(at, bool) or not isinstance(at, (int, float)) \
                or not math.isfinite(float(at)):
            return 0.0  # corrupt clock record: assume just spoke
        return max(0.0, time.monotonic() - float(at))

    def reset_transient(self) -> None:
        """Clear cooldown/pending/barge (toggle off, loop stop) so a
        later re-enable cannot suddenly listen to stale state."""
        self._cooldown = 0
        self._pending_listen = False
        self._barge_frames = 0
        self._speaking = False
        self._preroll = []
        self._buffer = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._wait_frames = 0
        self._turn_vetoed = False
        self._wake_hits = []
        self._onset_frames = 0
        self._since_clear_frames = 0
        if not isinstance(self.state, OrbState):
            self._set(OrbState.IDLE)
        elif self.state in (OrbState.LISTENING, OrbState.ERROR,
                          OrbState.ACTING, OrbState.THINKING,
                          OrbState.WAITING, OrbState.OFFLINE):
            self._set(OrbState.IDLE)

    def is_echo_transcript(self, text: str) -> bool:
        """Own TTS heard by mic -> transcript overlaps last spoken.
        Token containment >0.6 (or wake phrase + overlap) = echo."""
        if not isinstance(text, str):
            return False
        text = text[:2000]
        age0 = self._spoken_age()
        if age0 is not None and age0 > ECHO_WINDOW_S:
            return False  # a repeat minutes later is a real command
        import re as _re
        # Unicode tokens: Devanagari Hindi echo must match too
        # ([a-z0-9] stripped it, so Hindi TTS could retrigger).
        norm = lambda t: set(_re.findall(
            r"[^\W_]+", t.lower())) if isinstance(t, str) else set()
        heard, said = norm(text), norm(
            self.last_spoken[:MAX_SPOKEN_CHARS]
            if isinstance(self.last_spoken, str) else "")
        if not heard:
            return False
        # Live PC 2026-12-20: echo tail re-woke JARVIS and STT
        # garbled it to one token ("KJavas"), which bypassed the
        # >=3-overlap rule and ran as a command. Short garble soon
        # after speaking is echo, not intent (stop/yes/no kept).
        age = self._spoken_age()
        if age is not None and age <= SHORT_GARBLE_WINDOW_S \
                and len(heard) <= 2 and not (heard & _KEEP_SHORT):
            import difflib
            targets = said | norm(getattr(
                self.profile, "wake_phrase", "")) | {"jarvis"}
            for tok in heard:
                if tok in targets or any(
                        len(tok) >= 4 and len(t) >= 4 and
                        difflib.SequenceMatcher(None, tok, t).ratio() >= 0.55
                        for t in targets):
                    return True
            if len(heard) == 1:
                return True  # lone garble token right after TTS
        # Live retest 2026-12-20: echo re-woke ~10s after answer
        # ("A Jarvis, Hello", then "Pijavas, waters hello in Hindi").
        # Wake phrase is consumed before STT, so a short transcript
        # containing a Jarvis-like token soon after speaking is the
        # room echoing the wake/answer, not a fresh command. A real
        # follow-up repeats Hey Jarvis after the 15s guard and its
        # command transcript normally has no Jarvis token.
        if age is not None and age <= ECHO_WINDOW_S and len(heard) <= 6:
            import difflib
            if any(len(tok) >= 5 and difflib.SequenceMatcher(
                    None, tok, "jarvis").ratio() >= 0.6 for tok in heard):
                return True
        if not said:
            return False
        overlap = len(heard & said) / max(1, len(heard))
        return overlap >= 0.6 and len(heard & said) >= 3

    # -- input ---------------------------------------------------------
    def _prob(self, frame: bytes) -> float:
        if self.vad is None:
            return 0.0
        try:
            if hasattr(self.vad, "probability"):
                prob = _strict_prob(self.vad.probability(frame))
                if prob is None:
                    raise ValueError("VAD returned invalid probability")
            else:
                prob = 1.0 if self.vad.is_speech(frame) is True else 0.0
        except Exception as exc:  # a VAD hiccup must not kill the loop
            self._log_component_error("vad", exc)
            return 0.0
        return prob

    def _log_component_error(self, name: str, exc: Exception) -> None:
        # Typed + redacted + bounded; log.exception would leak the
        # raw exception message (secrets) into the log file.
        self.last_error = _err(name, exc)
        if name not in self._component_error_logged:
            self._component_error_logged.add(name)
            log.warning("voice %s", self.last_error)

    def _speaker_busy(self) -> bool:
        if self.speaker_busy is None:
            return False
        try:
            result = self.speaker_busy()
        except Exception as exc:
            self._log_component_error("speaker_busy", exc)
            return True  # unknown: fail closed, no echo wake
        if result is True:
            return True
        if result is False:
            return False
        return True  # corrupt state is unknown, not "not busy"

    def _begin_listening(self, seed: Optional[List[bytes]] = None):
        self._buffer = [bytes(f)[:8192] for f in (seed or [])
                        if isinstance(f, (bytes, bytearray,
                                          memoryview))][:PREROLL_FRAMES]
        self._preroll = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._wait_frames = 0
        self._barge_frames = 0
        self._turn_vetoed = False
        self._onset_frames = 0
        self._since_clear_frames = 0
        if self.vad is not None and hasattr(self.vad, "reset"):
            try:
                self.vad.reset()
            except Exception as exc:
                self._log_component_error("vad_reset", exc)
        self._set(OrbState.LISTENING)

    def feed_frame(self, frame: bytes) -> Optional[str]:
        """One audio frame in. Returns transcribed command when an
        utterance completes, else None. No-op when toggle is off."""
        if not self.enabled:
            if self._pending_listen or self._cooldown or \
                    self._speaking or \
                    self.state == OrbState.LISTENING:
                self.reset_transient()
            return None
        if self._kill_blocked():
            # Kill gates the mic path too, not only speech: a
            # tripped/corrupt kill state must never wake, listen,
            # transcribe, or dispatch a command. Drop any
            # buffered audio so nothing stale fires on clear.
            self.reset_transient()
            return None
        if not isinstance(frame, (bytes, bytearray, memoryview)):
            return None
        frame = bytes(frame[:8192])  # slice before copying
        self._frame_index += 1
        busy = self._speaking is True or self._speaker_busy()
        if busy:
            self._cooldown = COOLDOWN_FRAMES
            if self._pending_listen:
                # Already hard-stopped; speaker still draining.
                # Do not re-interrupt every 6 echo frames (spam /
                # stuck-speaker loop) - wait for busy to clear,
                # then cooldown, then pending listen.
                return None
            # Barge-in: sustained loud speech interrupts TTS;
            # speaker echo of own voice must not.
            if self._prob(frame) >= BARGE_PROB:
                self._barge_frames += 1
                self._preroll = (self._preroll + [frame])[-PREROLL_FRAMES:]
                if self._barge_frames >= BARGE_FRAMES:
                    # Hard stop first. Never capture while queued
                    # TTS may still play: that records own voice and
                    # retriggers the brain (PC loop 2026-12-20).
                    # Discard echo preroll, cool down deaf, THEN
                    # auto-listen for the interrupting command
                    # (barge-listening preserved, safely sequenced).
                    if self.on_interrupt is not None:
                        try:
                            result = self.on_interrupt()
                            if _explicit_failure(result):
                                raise ValueError(
                                    "interrupt refused")
                        except Exception as exc:
                            # TTS may still be playing: no pending
                            # listen on a fabricated hard stop.
                            # Stay busy; next sustained speech
                            # retries the interrupt.
                            self._log_component_error(
                                "interrupt", exc)
                            self._barge_frames = 0
                            self._preroll = []
                            return None
                    self._speaking = False
                    self._barge_frames = 0
                    self._preroll = []
                    self._buffer = []
                    self._cooldown = COOLDOWN_FRAMES
                    log.info("voice barge-in hard stop")
                    self._pending_listen = True
                    self._set(OrbState.IDLE)
            else:
                self._barge_frames = 0
                self._preroll = []
            return None
        if not isinstance(self._cooldown, int) or \
                isinstance(self._cooldown, bool):
            self._cooldown = 0
        if self._cooldown > 0:
            # Echo tail: deaf briefly after speaking, drop preroll
            # so own voice cannot wake/listen/transcribe itself.
            self._cooldown -= 1
            self._preroll = []
            if self._cooldown == 0 and self._pending_listen:
                self._pending_listen = False
                self._begin_listening()
            return None
        if self.state == OrbState.ERROR:
            # Recoverable: one STT/TTS/brain failure must not deafen
            # JARVIS until restart (feed_frame used to fall through
            # forever in ERROR/THINKING).
            log.info("voice recovering from error state")
            self._set(OrbState.IDLE)
        if self.state == OrbState.IDLE:
            age = self._spoken_age()
            if age is not None and age <= POST_SPEECH_WAKE_GUARD_S:
                # Own TTS echo tail in the room must not re-wake.
                # Barge-in pending-listen bypasses this (it enters
                # LISTENING directly); a real follow-up repeats
                # the wake phrase after the guard.
                return None
            woke = False
            try:
                if self.wake is not None:
                    score_fn = getattr(self.wake, "score", None)
                    if callable(score_fn):
                        score = _strict_prob(score_fn(frame))
                        threshold = _strict_prob(getattr(
                            self.wake, "threshold", 0.5))
                        if threshold is None or \
                                not 0.05 <= threshold <= 0.95:
                            threshold = 0.5
                        hit = score is not None and \
                            score >= threshold
                        strong = score is not None and \
                            score >= WAKE_STRONG_SCORE
                    else:
                        hit = self.wake.detect(frame) is True
                        strong = False
                    if hit:
                        self._wake_hits = [i for i in self._wake_hits
                            if self._frame_index - i < WAKE_CONFIRM_WINDOW]
                        self._wake_hits.append(self._frame_index)
                        woke = strong or len(self._wake_hits) >= WAKE_CONFIRM_HITS
                        if woke:
                            self._wake_hits = []
            except Exception as exc:
                self._log_component_error("wake", exc)
                woke = False
            if woke:
                log.info("voice wake detected")
                self._begin_listening()
            return None
        if self.state == OrbState.LISTENING:
            prob = self._prob(frame)
            if not self._speech_frames:
                # Pre-roll: keep recent frames so onset survives.
                self._preroll = (self._preroll + [frame])[-PREROLL_FRAMES:]
                self._wait_frames += 1
                if prob >= START_PROB:
                    self._onset_frames += 1
                    if self._onset_frames >= ONSET_FRAMES:
                        self._buffer = list(self._preroll)
                        self._preroll = []
                        self._speech_frames = self._onset_frames
                        self._silence_frames = 0
                        self._onset_frames = 0
                elif prob < END_PROB:
                    self._onset_frames = 0
                if not self._speech_frames and \
                        self._wait_frames >= NO_SPEECH_FRAMES:
                    self._buffer = []
                    self._preroll = []
                    self._onset_frames = 0
                    self._set(OrbState.IDLE)
                return None
            self._buffer.append(frame)
            if prob >= 0.65:
                self._speech_frames += 1
                self._silence_frames = 0
                self._since_clear_frames = 0
            elif prob >= END_PROB:
                self._speech_frames += 1
                self._silence_frames = max(0, self._silence_frames - 1)
                self._since_clear_frames += 1
            else:
                self._silence_frames += 1
                self._since_clear_frames += 1
            if len(self._buffer) >= MAX_FRAMES or \
                    sum(len(f) for f in self._buffer) >= \
                    MAX_FRAMES * 1024:
                return self._finish_utterance()
            if self._silence_frames >= HANGOVER_FRAMES or \
                    self._since_clear_frames >= HANGOVER_FRAMES * 2:
                if self._speech_frames < MIN_SPEECH_FRAMES:
                    # Cough/click, not a command: drop, keep waiting
                    # briefly for real speech after wake.
                    self._buffer = []
                    self._speech_frames = 0
                    self._silence_frames = 0
                    # Keep _wait_frames: repeated coughs/noise must
                    # not hold the mic open forever without a wake.
                    self._turn_vetoed = False
                    return None
                if self.turn_detector is not None:
                    try:
                        # Only a real True completes; "false"/1
                        # vetoes once like an incomplete turn.
                        complete = self.turn_detector(
                            b"".join(self._buffer)) is True
                    except Exception as exc:
                        self._log_component_error("smart_turn", exc)
                        complete = True
                    if not complete and not self._turn_vetoed:
                        # Mid-sentence pause: extend ONCE, recheck,
                        # then finish regardless. (Repeated veto
                        # wedged listening in silence to the 30s cap.)
                        self._turn_vetoed = True
                        self._silence_frames = HANGOVER_FRAMES // 2
                        return None
                return self._finish_utterance()
            return None
        return None

    def _finish_utterance(self) -> Optional[str]:
        if self._kill_blocked():
            self.reset_transient()
            return None
        audio = b"".join(self._buffer)
        self._buffer = []
        self._speech_frames = 0
        self._silence_frames = 0
        if is_silence(audio):
            self._set(OrbState.IDLE)
            return None
        self._set(OrbState.THINKING)
        _t0 = time.monotonic()
        language = getattr(self.profile, "language", "en")
        try:
            raw_text = self.stt.transcribe(
                audio, language=language
                if isinstance(language, str) else "en") \
                if self.stt is not None else ""
        except Exception as exc:
            self.last_error = _err("stt", exc)
            log.warning("voice %s", self.last_error)
            self._set(OrbState.ERROR)
            return None
        if not isinstance(raw_text, str):
            self.last_error = "stt: ValueError: non-text transcript"
            log.warning("voice %s", self.last_error)
            self._set(OrbState.ERROR)
            return None
        # Every STT path gets the same gate: whitespace/control/
        # repetition/hallucination/bounds, not just whisper.cpp.
        text = clean_transcript(raw_text, audio)
        log.info("voice stt %.2fs audio=%.2fs chars=%d",
                 time.monotonic() - _t0, len(audio) / 32000.0,
                 len(text))
        if not text:
            log.info("voice transcript empty")
            self._set(OrbState.IDLE)
            return None
        if self._kill_blocked() or not self.enabled:
            # Kill/voice-off landed while STT ran: the
            # transcript is never dispatched as a command.
            log.info("voice kill/off during STT; "
                     "command dropped")
            self.reset_transient()
            return None
        if self.is_echo_transcript(text):
            log.info("voice echo transcript dropped chars=%d",
                     len(text))
            self._set(OrbState.IDLE)
            return None
        log.info("voice transcript chars=%d", len(text))
        if self.on_command_stream is not None:
            try:
                stream = self.on_command_stream(text)
            except Exception as exc:  # noqa: BLE001
                # The producer ran and may have acted before
                # raising; a sync re-run would duplicate it.
                # Only an explicit None means "not streamable,
                # sync is the first execution".
                self.last_error = _err("command_stream", exc)
                log.warning("voice %s", self.last_error)
                if self.state in (OrbState.ERROR, OrbState.ACTING,
                                  OrbState.THINKING):
                    self._set(OrbState.IDLE)
                return text
            if isinstance(stream, (str, bytes, dict, set,
                                   frozenset)):
                # A reply is not a token stream, but the
                # producer already ran: speak a text reply,
                # never re-execute through the sync path.
                if isinstance(stream, str) and stream.strip():
                    self.speak(stream)
                if self.state in (OrbState.ERROR, OrbState.ACTING,
                                  OrbState.THINKING):
                    self._set(OrbState.IDLE)
                return text
            if stream is not None:
                if self.speak_stream(stream):
                    return text
                if getattr(self, "_stream_consumed", False) \
                        or self._kill_blocked() or not self.enabled:
                    # The stream producer already ran (and may
                    # have acted / partly spoken), or kill/off
                    # landed mid-stream: re-running the command
                    # through the sync path would duplicate it
                    # or execute it past the kill switch.
                    log.info("voice stream consumed/killed; "
                             "no sync re-run")
                    if self.state in (OrbState.ERROR,
                                      OrbState.ACTING,
                                      OrbState.THINKING):
                        self._set(OrbState.IDLE)
                    return text
                # Stream never consumed (no TTS wired): sync
                # path is the first and only execution.
                log.info("voice stream no speech, sync fallback")
                if self.state in (OrbState.ERROR, OrbState.ACTING):
                    self._set(OrbState.THINKING)
        if self._kill_blocked() or not self.enabled:
            # Kill/voice-off landed in the stream producer:
            # the sync path must not execute past it.
            if self.state in (OrbState.ERROR, OrbState.ACTING,
                              OrbState.THINKING):
                self._set(OrbState.IDLE)
            return text
        try:
            reply = self.on_command(text) if self.on_command else None
        except Exception as exc:  # brain failure must not kill loop
            self.last_error = _err("brain", exc)
            log.warning("voice %s", self.last_error)
            self._set(OrbState.ERROR)
            return text
        if not isinstance(reply, str) or not reply.strip() \
                or not self.speak(reply):
            # No reply, or TTS unavailable/interrupted: never wedge
            # in THINKING (PC pipeline proof ended stuck there).
            if self.state == OrbState.THINKING:
                self._set(OrbState.IDLE)
        return text

    # -- output --------------------------------------------------------
    def _play_sentence(self, sentence: str) -> None:
        """Synthesize + play one sentence or raise.

        Empty/bad synthesis and a refused enqueue are failures,
        never spoken success.
        """
        audio = self.tts.synthesize(sentence)
        if not _valid_audio(audio):
            raise ValueError("TTS returned no usable audio")
        if not callable(self.play):
            raise ValueError("no speaker wired; nothing was heard")
        if _explicit_failure(self.play(bytes(audio))):
            raise ValueError("speaker refused audio")

    def speak(self, text: str) -> bool:
        """Sentence-chunked TTS. Returns False if interrupted/off."""
        if not self.enabled or not self.tts \
                or not isinstance(text, str):
            return False
        chunks = [c for c in sentence_chunks(text) if c.strip()]
        self.last_speak_truncated = bool(
            len(text) > 20000
            or len(chunks) > MAX_SPOKEN_SENTENCES
            or sum(len(c) for c in chunks) > MAX_SPOKEN_CHARS)
        if not chunks or self._kill_blocked():
            return False
        self._speaking = True
        self._set(OrbState.ACTING)
        _t0 = time.monotonic()
        spoken = []
        try:
            spoken_chars = 0
            for chunk in chunks[:MAX_SPOKEN_SENTENCES]:
                if self._speaking is not True or not self.enabled \
                        or self._kill_blocked():
                    self._speaking = False
                    self._note_spoken(" ".join(spoken))
                    if self.state == OrbState.ACTING:
                        self._set(OrbState.IDLE)
                    return False
                room = MAX_SPOKEN_CHARS - spoken_chars
                if room <= 0:
                    self.last_speak_truncated = True
                    break
                if len(chunk) > room:  # hard total cap, word-safe
                    self.last_speak_truncated = True
                    chunk = chunk[:room].rsplit(" ", 1)[0].strip()
                    if not chunk:
                        break
                # Tentative echo record while audio is in flight;
                # only a successful play joins `spoken`.
                self._note_spoken(" ".join(spoken + [chunk]))
                self._play_sentence(chunk)
                spoken.append(chunk)
                spoken_chars += len(chunk)
            log.info("voice tts sentences=%d chars=%d %.2fs",
                     len(spoken), spoken_chars, time.monotonic() - _t0)
        except Exception as exc:
            self.last_error = _err("tts", exc)
            log.warning("voice %s", self.last_error)
            self._speaking = False
            self._note_spoken(" ".join(spoken))
            self._set(OrbState.ERROR)
            return False
        self._speaking = False
        if not spoken:
            self._set(OrbState.IDLE)
            return False
        self._last_spoken_at = time.monotonic()
        self._cooldown = COOLDOWN_FRAMES
        self._set(OrbState.IDLE)
        return True

    def speak_stream(self, chunks) -> bool:
        """Token stream -> sentence TTS as sentences complete.
        First audio before the brain finishes; barge-in/kill
        checked between sentences and stops consuming. Cap
        truncation is reported on ``last_speak_truncated``; the
        legacy boolean only says whether anything was heard."""
        self._stream_consumed = False
        if not self.enabled or not self.tts \
                or isinstance(chunks, (str, bytes, dict, set,
                                       frozenset)) \
                or chunks is None or self._kill_blocked():
            self.last_speak_truncated = False
            return False
        from friday.voice.streaming import SentenceStreamer
        self._speaking = True
        self.last_speak_truncated = False
        self._set(OrbState.ACTING)
        streamer = SentenceStreamer()
        spoke = False
        _spoken_parts = []
        _queue = []
        try:
            _iterator = iter(chunks)
        except Exception as exc:  # noqa: BLE001
            # Producer returned a non-stream: it already ran,
            # so this counts as consumed (no sync duplicate).
            self._stream_consumed = True
            self.last_error = _err("tts_stream", exc)
            self._speaking = False
            self._set(OrbState.ERROR)
            return False
        _exhausted = False
        _chunk_index = 0

        def _next_sentence():
            nonlocal _exhausted, _chunk_index
            while not _queue and not _exhausted:
                if _chunk_index >= 10000:
                    self.last_speak_truncated = True
                    _exhausted = True
                    break
                # Mark consumed before pulling: a producer
                # that acts then raises on next()/feed() has
                # already run; a sync re-run would duplicate.
                self._stream_consumed = True
                try:
                    chunk = next(_iterator)
                except StopIteration:
                    self._stream_consumed = True
                    _exhausted = True
                    _queue.extend(streamer.flush())
                    break
                _chunk_index += 1
                _queue.extend(streamer.feed(chunk))
            if streamer.truncated:
                self.last_speak_truncated = True
            return _queue.pop(0) if _queue else None

        def _say(sentence: str) -> bool:
            nonlocal spoke
            room = MAX_SPOKEN_CHARS - sum(
                len(p) for p in _spoken_parts)
            if len(_spoken_parts) >= MAX_SPOKEN_SENTENCES \
                    or room <= 0:
                self.last_speak_truncated = True
                return False
            if len(sentence) > room:
                self.last_speak_truncated = True
                sentence = sentence[:room].rsplit(" ", 1)[0].strip()
                if not sentence:
                    return False
            self._note_spoken(" ".join(_spoken_parts + [sentence]))
            self._play_sentence(sentence)  # raises on failure
            _spoken_parts.append(sentence)
            spoke = True
            return True

        try:
            while True:
                if self._speaking is not True or not self.enabled \
                        or self._kill_blocked():
                    self._speaking = False
                    self._note_spoken(" ".join(_spoken_parts))
                    if self.state == OrbState.ACTING:
                        self._set(OrbState.IDLE)
                    return False
                sentence = _next_sentence()
                if sentence is None:
                    break
                if not sentence.strip():
                    continue
                if not _say(sentence):
                    break
                if len(_spoken_parts) >= MAX_SPOKEN_SENTENCES \
                        or sum(len(p) for p in _spoken_parts) \
                        >= MAX_SPOKEN_CHARS:
                    # One-sentence lookahead distinguishes an
                    # exact-cap stream from a truncated one,
                    # without draining a runaway stream.
                    if _next_sentence() is not None:
                        self.last_speak_truncated = True
                    log.info("voice tts stream capped sentences=%d",
                             len(_spoken_parts))
                    break
            self._note_spoken(" ".join(_spoken_parts))
        except Exception as exc:
            self.last_error = _err("tts_stream", exc)
            log.warning("voice %s", self.last_error)
            self._speaking = False
            self._note_spoken(" ".join(_spoken_parts))
            self._set(OrbState.ERROR)
            return False
        self._speaking = False
        self._last_spoken_at = time.monotonic()
        self._cooldown = COOLDOWN_FRAMES
        self._set(OrbState.IDLE)
        return spoke

    def set_waiting(self) -> None:
        self._set(OrbState.WAITING)

    def set_offline(self) -> None:
        self._set(OrbState.OFFLINE)

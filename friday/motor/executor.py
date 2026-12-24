"""Motor executor: replay a plan through a pointer backend.

The rules that make this safe to point at a real desktop:

- Release guard: whatever happens -- abort, exception, backend
  failure mid-stroke -- a held button is released. A stuck
  button dragging the user's files around is the worst failure
  this layer can produce, so it is defended in a finally, not
  by care. (agent-desktop's release-guard mechanism, Apache-2.0,
  reimplemented.)
- Abort is checked before every sample; on abort the button
  comes up where it is and no further step runs. Cancel is
  honest: the result says how many strokes completed.
- Held-button samples are never skipped. Travel (button up) may
  skip late frames to stay on schedule (Jiwa glide rule); a
  drawing stroke emits every sample even if the clock is
  behind, because a skipped sample is a gap in the line.
- Correction hooks: before each stroke (and at observe steps)
  the caller may re-observe the target. If the canvas/window
  moved, the hook returns a fresh transform rect and remaining
  strokes map through it; if the target is gone, it raises and
  the plan stops with the button up. Approved/exact work never
  silently follows a moved target -- the hook decides, and the
  result records every correction.
- Virtual cursor sync: every sample is reported to an optional
  progress callback, so the JARVIS cursor the user watches is
  at the same point as the real pointer doing the drawing.
  Foreground is labelled foreground; nothing here pretends to
  be background.
- Latency: planning is done before execution starts; the first
  backend call happens immediately (first_action_ms in the
  result), with no artificial pre-delay.
"""
from __future__ import annotations

import logging
import math
import re
import unicodedata
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence

from friday.motor.coords import canvas_to_screen, require_on_monitor
from friday.motor.paths import Point, plan_samples, travel_samples
from friday.motor.plan import (
    AbortToken, MotorPlan, MotorRefusal, MotorStep, Stroke)
from friday.overlay.geometry import Monitor, Rect
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

_BUTTONS = ("left", "right", "middle")


def _fin(value) -> bool:
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _checked_point(x, y) -> Point:
    if not all(_fin(v) for v in (x, y)):
        raise MotorRefusal("non-finite pointer point")
    return (float(x), float(y))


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

explicit_failure = _explicit_failure


def _win_ok(value) -> bool:
    return value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value != 0)


def _checked_button(button) -> str:
    if button not in _BUTTONS:
        raise MotorRefusal("unknown button")
    return button


class MotorAborted(Exception):
    pass


@dataclass
class MotorResult:
    ok: bool
    plan: str
    delivery: str
    steps_done: int = 0
    steps_total: int = 0
    strokes_done: int = 0
    samples_sent: int = 0
    first_action_ms: Optional[float] = None
    elapsed_ms: float = 0.0
    corrections: List[str] = field(default_factory=list)
    evidence: str = ""
    error: str = ""
    aborted: bool = False

    def to_dict(self) -> dict:
        # Serialized evidence is strict/bounded/redacted even
        # if fields were mutated after construction: a corrupt
        # ok must not serialize as success-shaped, and labels/
        # errors must not carry secrets or unbounded text.
        from friday.secrets_text import redact

        def _text(value, limit):
            return redact(value[:4000])[:limit] \
                if isinstance(value, str) else ""

        def _count(value):
            return max(0, min(10_000_000, value)) \
                if isinstance(value, int) \
                and not isinstance(value, bool) else 0

        def _ms(value):
            return float(value) if _fin(value) \
                and 0 <= float(value) <= 86_400_000 else 0.0

        corrections = self.corrections \
            if isinstance(self.corrections, (list, tuple)) else []
        _done = _count(self.steps_done)
        _total = _count(self.steps_total)
        if _total:
            _done = min(_done, _total)
        return {
            # Ok beside an error/abort is contradictory and
            # never serialises as success.
            "ok": self.ok is True
            and (self.error is None
                 or (isinstance(self.error, str)
                     and not _text(self.error, 500)))
            and self.aborted is False,
            "plan": _text(self.plan, 200),
            "delivery": _text(self.delivery, 64),
            "steps_done": _done,
            "steps_total": _total,
            "strokes_done": _count(self.strokes_done),
            "samples_sent": _count(self.samples_sent),
            "first_action_ms": (
                _ms(self.first_action_ms)
                if self.first_action_ms is not None else None),
            "elapsed_ms": _ms(self.elapsed_ms),
            "corrections": [_text(c, 300)
                            for c in corrections[:20]],
            "evidence": _text(self.evidence, 500),
            "error": _text(self.error, 500),
            "aborted": self.aborted is True,
        }


class RecordingBackend:
    """VM backend: records every call, moves nothing. The event
    log is the evidence tests assert on (button balance, sample
    spacing, order)."""

    delivery = "foreground"

    def __init__(self, start: Point = (0.0, 0.0)):
        self.position = _checked_point(start[0], start[1])
        self.events: List[tuple] = []
        self.buttons_held: set = set()

    def _record(self, event) -> None:
        self.events.append(event)
        if len(self.events) > 100000:
            del self.events[:-100000]

    def move(self, x: float, y: float) -> None:
        self.position = _checked_point(x, y)
        self._record(("move", round(self.position[0], 2),
                      round(self.position[1], 2)))

    def button_down(self, button: str = "left") -> None:
        _checked_button(button)
        self.buttons_held.add(button)
        self._record(("down", button, self.position))

    def button_up(self, button: str = "left") -> None:
        _checked_button(button)
        self.buttons_held.discard(button)
        self._record(("up", button, self.position))

    def click(self, button: str = "left") -> None:
        self.button_down(button)
        self.button_up(button)

    def key(self, key: str) -> None:
        # Only allowlisted key shapes are recorded verbatim;
        # anything else is length-only (it may be secret text).
        import re as _re
        _part = (r"(?:ctrl|alt|shift|win|cmd|meta|enter|esc|"
                 r"escape|tab|space|backspace|delete|insert|home|"
                 r"end|pageup|pagedown|up|down|left|right|"
                 r"f[1-9]|f1[0-2]|[a-z0-9])")
        safe = key if isinstance(key, str) and _re.fullmatch(
            _part + r"(?:[+\-]" + _part + r")*",
            key.strip().lower()) else \
            f"<key:{len(key) if isinstance(key, str) else 0}>"
        self._record(("key", safe))

    def type_text(self, text: str) -> None:
        # Record length, not content: typed text may be private.
        self._record(("type", len(text)
                      if isinstance(text, str) else 0))

    def get_position(self) -> Point:
        return self.position


class Win32PointerBackend:
    """Real pointer via SendInput absolute moves over the whole
    virtual desktop (MOUSEEVENTF_VIRTUALDESK), so negative-origin
    monitors work. Foreground by definition: the caller owns
    focus, pointer-return and the user's consent to move their
    mouse. Windows-only; construction refuses elsewhere."""

    delivery = "foreground"
    _FLAGS = {"left": (0x0002, 0x0004),     # LEFTDOWN, LEFTUP
              "right": (0x0008, 0x0010),
              "middle": (0x0020, 0x0040)}

    def __init__(self, monitors: Sequence[Monitor] = (),
                 *, user32=None):
        if user32 is None:
            import sys
            if sys.platform != "win32":
                raise MotorRefusal(
                    "Win32 pointer backend needs Windows "
                    f"(this is {sys.platform}); use the "
                    "recording/virtual backend here")
            import ctypes
            user32 = ctypes.windll.user32
            # Per-monitor DPI awareness so physical coordinates
            # mean physical pixels (DeskDive mechanism).
            try:
                user32.SetThreadDpiAwarenessContext(-4)
            except Exception as exc:  # noqa: BLE001
                # Coordinates may be scaled, not physical:
                # recorded on the backend, never silent.
                self.dpi_error = exc_note(exc)
                logger.warning("motor DPI awareness failed: %s",
                               self.dpi_error)
        self._user32 = user32
        if not hasattr(self, "dpi_error"):
            self.dpi_error = ""
        self.monitors = list(monitors)[:64] \
            if isinstance(monitors, (list, tuple)) else []
        self.buttons_held: set = set()

    def _send(self, flags: int, x: int = 0, y: int = 0) -> None:
        import ctypes

        class _MouseInput(ctypes.Structure):
            _fields_ = [("dx", ctypes.c_long),
                        ("dy", ctypes.c_long),
                        ("mouseData", ctypes.c_ulong),
                        ("dwFlags", ctypes.c_ulong),
                        ("time", ctypes.c_ulong),
                        ("dwExtraInfo", ctypes.c_void_p)]

        class _Input(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [("mi", _MouseInput)]
            _anonymous_ = ("u",)
            _fields_ = [("type", ctypes.c_ulong), ("u", _U)]

        inp = _Input()
        inp.type = 0  # INPUT_MOUSE
        inp.mi = _MouseInput(x, y, 0, flags, 0, None)
        sent = self._user32.SendInput(
            1, ctypes.byref(inp), ctypes.sizeof(inp))
        if isinstance(sent, bool) or sent != 1:
            raise MotorRefusal(
                f"SendInput refused (flags=0x{flags:04x}); "
                "input may be UIPI-blocked by an elevated window")

    def move(self, x: float, y: float) -> None:
        x, y = _checked_point(x, y)
        if self.monitors:
            require_on_monitor((x, y), self.monitors)
            from friday.motor.coords import sendinput_absolute
            ax, ay = sendinput_absolute((x, y), self.monitors)
        else:
            # No layout known: SetCursorPos takes physical
            # virtual-screen pixels directly.
            if not _win_ok(self._user32.SetCursorPos(
                    int(round(x)), int(round(y)))):
                raise MotorRefusal(
                    "SetCursorPos refused; pointer did not move")
            return
        # MOVE | ABSOLUTE | VIRTUALDESK
        self._send(0x0001 | 0x8000 | 0x4000, ax, ay)

    def button_down(self, button: str = "left") -> None:
        _checked_button(button)
        self._send(self._FLAGS[button][0])
        self.buttons_held.add(button)

    def button_up(self, button: str = "left") -> None:
        _checked_button(button)
        self._send(self._FLAGS[button][1])
        self.buttons_held.discard(button)

    def click(self, button: str = "left") -> None:
        self.button_down(button)
        self.button_up(button)

    def key(self, key: str) -> None:
        raise MotorRefusal(
            "pointer backend does not press keys; the surface "
            "owns keyboard input (allowlisted chords)")

    def type_text(self, text: str) -> None:
        raise MotorRefusal(
            "pointer backend does not type; the surface owns "
            "text input")

    def get_position(self) -> Point:
        import ctypes

        class _Pt(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = _Pt()
        if not _win_ok(self._user32.GetCursorPos(ctypes.byref(pt))):
            raise MotorRefusal(
                "GetCursorPos refused; pointer position unknown")
        return (float(pt.x), float(pt.y))


class MotorExecutor:
    def __init__(self, backend, *,
                 canvas_rect: Optional[Rect] = None,
                 monitors: Sequence[Monitor] = (),
                 abort: Optional[AbortToken] = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleeper: Callable[[float], None] = time.sleep,
                 on_event: Optional[Callable[[dict], None]] = None,
                 reobserve: Optional[Callable[[str], Optional[Rect]]]
                 = None,
                 select: Optional[Callable[[str, str], None]] = None,
                 key: Optional[Callable[[str], None]] = None,
                 type_text: Optional[Callable[[str], None]] = None,
                 fps: float = 120.0,
                 reduced_motion: bool = False,
                 return_pointer: bool = True,
                 leave_cursor: bool = False):
        """``reobserve(checkpoint)`` -> fresh canvas rect or None
        (unchanged); raise to stop the plan. ``select(kind,
        value)`` handles tool/colour/size steps on the surface.
        ``key``/``type_text`` default to the backend's."""
        self.backend = backend
        self.canvas_rect = canvas_rect
        self.monitors = list(monitors)[:64] \
            if isinstance(monitors, (list, tuple)) else []
        self.abort = abort if abort is not None else AbortToken()
        self._clock = clock
        self._sleep = sleeper
        self._on_event = on_event
        self._reobserve = reobserve
        self._select = select
        self._key = key if key is not None else backend.key
        self._type = type_text if type_text is not None \
            else backend.type_text
        try:
            _fps_ok = not isinstance(fps, bool) and \
                isinstance(fps, (int, float)) and \
                math.isfinite(float(fps))
        except OverflowError:
            _fps_ok = False
        if not _fps_ok:
            raise MotorRefusal("fps must be a finite number")
        self.fps = max(10.0, min(480.0, float(fps)))
        self.reduced_motion = reduced_motion is True
        # Foreground plans return the real pointer to where the
        # user left it -- on success, failure and abort alike --
        # unless the task explicitly leaves the cursor
        # (leave_cursor) or the user grabbed it mid-plan.
        self.return_pointer = return_pointer is True
        self.leave_cursor = leave_cursor is True
        self._held: Optional[str] = None
        self._last_commanded: Optional[Point] = None
        self.pointer_returned = False
        self.pointer_user_moved = False
        self._release_failed = False
        self.last_error: str = ""
        self.last_emit_error: str = ""

    # ---------------------------------------------------------- helpers
    def _emit(self, event: dict) -> None:
        if self._on_event is not None:
            if isinstance(event.get("label"), str):
                from friday.overlay.privacy import safe_text
                event = {**event,
                         "label": safe_text(event["label"], limit=90)}
            try:
                self._on_event(event)
            except Exception as exc:  # noqa: BLE001
                # Presentation never breaks input, but a dead
                # progress callback is recorded, not silent.
                self.last_emit_error = exc_note(exc)
                logger.warning("motor emit failed: %s",
                               self.last_emit_error)

    def _check_abort(self) -> None:
        # Only an explicit False is clear; a corrupt abort
        # state must not let input continue.
        if getattr(self.abort, "aborted", None) is not False:
            raise MotorAborted(self.abort.reason or "cancelled")

    def _map(self, point: Point, space: str) -> Point:
        if space == "canvas_norm":
            if self.canvas_rect is None:
                raise MotorRefusal(
                    "canvas_norm plan without a canvas rect; "
                    "discover the canvas before drawing")
            return canvas_to_screen(point, self.canvas_rect)
        if space != "screen":
            raise MotorRefusal(f"unknown plan space {space!r}")
        return _checked_point(point[0], point[1])

    def _fresh_canvas(self, checkpoint):
        fresh = self._reobserve(checkpoint)
        if fresh is None:
            return None
        try:
            vals = (fresh.x, fresh.y, fresh.w, fresh.h)
        except AttributeError:
            raise MotorRefusal(
                "re-observed canvas rect is unknown") from None
        if not all(_fin(v) for v in vals) or fresh.w <= 0 \
                or fresh.h <= 0 or abs(fresh.x) > 1_000_000 \
                or abs(fresh.y) > 1_000_000 \
                or fresh.w > 1_000_000 or fresh.h > 1_000_000:
            raise MotorRefusal(
                "re-observed canvas rect is not finite/positive")
        return fresh

    def _guard_monitor(self, point: Point) -> None:
        if self.monitors:
            require_on_monitor(point, self.monitors)

    def _move(self, x: float, y: float) -> None:
        _expected = getattr(self, "_expected_delivery", None)
        if _expected is not None and getattr(
                self.backend, "delivery", None) != _expected:
            raise MotorRefusal(
                "backend delivery changed mid-plan")
        point = _checked_point(x, y)
        self._guard_monitor(point)
        self._last_commanded = point
        if _explicit_failure(
                self.backend.move(point[0], point[1])):
            raise MotorRefusal("pointer move refused by backend")

    def _release(self) -> bool:
        if self._held is None:
            return True
        button, self._held = self._held, None
        try:
            if _explicit_failure(self.backend.button_up(button)):
                raise MotorRefusal("button release refused")
            return True
        except Exception as exc:  # noqa: BLE001
            self._release_failed = True
            self.last_error = ("button release failed: " + exc_note(exc))
            logger.warning("motor %s", self.last_error)
            return False

    def _wait_until(self, due: float) -> None:
        if due != due or due in (float("inf"), float("-inf")):
            # A corrupt due time must fail typed, not pin the
            # motor loop forever (poll14).
            raise ValueError(f"wait due time invalid: {due!r}")
        iterations = 0
        while True:
            iterations += 1
            if iterations > 200000:
                raise ValueError("wait exceeded iteration bound")
            self._check_abort()
            now = self._clock()
            if not _fin(now):
                raise ValueError("clock returned non-finite time")
            delay = due - now
            if delay <= 0:
                return
            requested = min(delay, 0.05)
            self._sleep(requested)
            after = self._clock()
            if not _fin(after):
                raise ValueError("clock returned non-finite time")
            if after - now < requested * 0.5:
                # No-op sleeper (simulated surfaces): the
                # clock will never advance, so looping
                # would busy-spin for the whole duration.
                return

    def _sleep_checked(self, seconds: float) -> None:
        if seconds != seconds \
                or seconds in (float("inf"), float("-inf")):
            raise ValueError(
                f"sleep seconds invalid: {seconds!r}")
        if seconds > 0:
            self._wait_until(self._clock() + seconds)

    def _travel_to(self, target: Point, result: MotorResult,
                   label: str) -> None:
        try:
            start = self.backend.get_position()
        except Exception as exc:  # noqa: BLE001
            # Unknown start: travel degrades to a direct move;
            # record it instead of pretending a glide happened.
            start = target
            result.corrections.append(
                f"pointer position unknown before {label!r} "
                f"({type(exc).__name__}); direct move used")
            self.last_error = ("get_position failed: " + exc_note(exc))
        try:
            start = _checked_point(start[0], start[1])
        except Exception:
            start = target
            result.corrections.append(
                f"pointer position invalid before {label!r}; "
                "direct move used")
        target = _checked_point(target[0], target[1])
        if self.reduced_motion or math.hypot(
                target[0] - start[0], target[1] - start[1]) <= 2:
            self._check_abort()
            self._move(*target)
            result.samples_sent += 1
            self._emit({"kind": "move", "x": target[0],
                        "y": target[1], "label": label,
                        "phase": "moving"})
            return
        samples = travel_samples(start, target, fps=self.fps,
                                 fast=True)
        t0 = self._clock()
        for i, s in enumerate(samples):
            self._check_abort()
            due = t0 + s.t_ms / 1000.0
            # Late travel frames skip (never queue a backlog);
            # the final frame always lands exactly.
            if self._clock() - due > 0.024 \
                    and i < len(samples) - 1:
                continue
            self._wait_until(due)
            self._check_abort()
            self._move(s.x, s.y)
            result.samples_sent += 1
            self._emit({"kind": "move", "x": s.x, "y": s.y,
                        "label": label, "phase": "moving"})

    def _run_stroke(self, step, plan: MotorPlan,
                    result: MotorResult, space=None) -> None:
        stroke = step.stroke
        if self._reobserve is not None:
            fresh = self._fresh_canvas(
                step.checkpoint or stroke.label or "stroke")
            if fresh is not None and fresh != self.canvas_rect:
                result.corrections.append(
                    f"canvas moved before {stroke.label!r}; "
                    f"remapped {self.canvas_rect} -> {fresh}")
                self.canvas_rect = fresh
        _stroke_snapshot = (
            list(stroke.points), stroke.label, stroke.button,
            stroke.profile, stroke.speed_px_s,
            stroke.duration_ms, stroke.closed,
            stroke.hold_down_ms, stroke.hold_up_ms,
            stroke.style.key())
        points = [self._map(p, space if space is not None
                            else plan.space)
                  for p in stroke.points]
        for p in points:
            self._guard_monitor(p)
        self._travel_to(points[0], result, stroke.label)
        Stroke.__post_init__(stroke)
        if (list(stroke.points), stroke.label, stroke.button,
                stroke.profile, stroke.speed_px_s,
                stroke.duration_ms, stroke.closed,
                stroke.hold_down_ms, stroke.hold_up_ms,
                stroke.style.key()) != _stroke_snapshot:
            raise MotorRefusal(
                "stroke mutated during travel; not pressed")
        # Sample spacing tied to brush size: no dotted gaps.
        samples = plan_samples(
            points, duration_ms=stroke.duration_ms,
            profile=stroke.profile, fps=self.fps,
            speed_px_s=stroke.speed_px_s,
            max_step_px=max(1.0, stroke.style.size_px * 0.75))
        self._check_abort()
        # Track before pressing: a backend that presses then
        # raises must still get its release attempt.
        self._held = stroke.button
        if _explicit_failure(
                self.backend.button_down(stroke.button)):
            # Explicit refusal means not pressed: releasing here
            # could release a button the user is holding.
            self._held = None
            raise MotorRefusal("button press refused by backend")
        self._emit({"kind": "stroke_start", "label": stroke.label,
                    "x": points[0][0], "y": points[0][1],
                    "phase": "draw"})
        try:
            if stroke.hold_down_ms:
                self._sleep_checked(stroke.hold_down_ms / 1000.0)
            t0 = self._clock()
            for s in samples:
                self._check_abort()
                self._wait_until(t0 + s.t_ms / 1000.0)
                self._check_abort()
                # Every held sample is emitted, late or not.
                self._move(s.x, s.y)
                result.samples_sent += 1
                self._emit({"kind": "stroke_point",
                            "label": stroke.label, "x": s.x,
                            "y": s.y, "phase": "draw"})
            if stroke.hold_up_ms:
                self._sleep_checked(stroke.hold_up_ms / 1000.0)
        finally:
            released = self._release()
        if not released:
            raise MotorRefusal(
                "button release failed after stroke "
                f"{stroke.label!r}; stopping with button "
                "state unknown")
        result.strokes_done += 1
        self._emit({"kind": "stroke_done", "label": stroke.label,
                    "x": points[-1][0], "y": points[-1][1],
                    "phase": "draw"})

    def _return_pointer(self, origin) -> None:
        """Move the pointer back to ``origin`` unless the user
        moved it meanwhile: current position far from both the
        last commanded point and the origin means a human hand
        is on the mouse, and fighting it is worse than leaving
        the cursor where the user put it."""
        try:
            current = self.backend.get_position()
        except Exception as exc:  # noqa: BLE001
            current = None
            self.last_error = ("pointer return position unknown: " + exc_note(exc))
            logger.warning("motor %s", self.last_error)
        try:
            origin = _checked_point(origin[0], origin[1])
            if self.monitors:
                require_on_monitor(origin, self.monitors)
        except Exception as exc:
            self.last_error = ("pointer origin invalid; not "
                               "returned: " + exc_note(exc))
            return
        if current is not None:
            try:
                current = _checked_point(current[0], current[1])
            except Exception:
                # Unknown current position: do not seize the
                # pointer back on a guess.
                self.last_error = (
                    "pointer current position invalid; not returned")
                return
        last = self._last_commanded
        if current is not None and last is not None:
            def _far(a, b):
                return (abs(a[0] - b[0]) > 3
                        or abs(a[1] - b[1]) > 3)
            if _far(current, last) and _far(current, origin):
                self.pointer_user_moved = True
                return
        try:
            if _explicit_failure(
                    self.backend.move(origin[0], origin[1])):
                raise MotorRefusal("pointer return move refused")
            # Read back: a move that silently did not land is
            # not a restored pointer.
            landed = _checked_point(
                *self.backend.get_position())
            if abs(landed[0] - origin[0]) > 3 or \
                    abs(landed[1] - origin[1]) > 3:
                raise MotorRefusal(
                    "pointer did not land back at origin "
                    f"(at {landed}, wanted {origin})")
            self.pointer_returned = True
        except Exception as exc:  # noqa: BLE001
            # Never mask the plan result; pointer_returned
            # stays False and the failure is recorded.
            self.last_error = ("pointer return failed: " + exc_note(exc))
            logger.warning("motor %s", self.last_error)

    # -------------------------------------------------------------- run
    def execute(self, plan: MotorPlan) -> MotorResult:
        plan.validate()
        # Snapshot the validated plan: callbacks/backend hooks
        # mutating plan.steps/delivery/space mid-run must not
        # add unvalidated work or change delivery under us.
        steps = list(plan.steps)
        delivery, space, name = plan.delivery, plan.space, plan.name
        # Snapshot every step up front: a backend/emit hook
        # mutating a later step must not smuggle unvalidated
        # work into the run.
        def _step_snapshot(step):
            stroke = step.stroke
            return (step.kind, step.label, step.text, step.point,
                    step.wait_ms, step.checkpoint, id(stroke),
                    None if stroke is None else (
                        list(stroke.points), stroke.label,
                        stroke.button, stroke.profile,
                        stroke.speed_px_s, stroke.duration_ms,
                        stroke.closed, stroke.hold_down_ms,
                        stroke.hold_up_ms, stroke.style.key()))
        _snapshots = [_step_snapshot(s) for s in steps]
        declared = plan.declared_steps
        self._release_failed = False
        if getattr(self.backend, "delivery", None) not in (
                "foreground", "virtual") or \
                delivery != getattr(self.backend, "delivery",
                                    "foreground"):
            raise MotorRefusal(
                f"plan delivery {delivery!r} does not "
                f"match backend delivery "
                f"{getattr(self.backend, 'delivery', '?')!r}; "
                "a virtual preview must not run on the real "
                "pointer and vice versa")
        self._expected_delivery = delivery
        result = MotorResult(
            ok=False, plan=name, delivery=delivery,
            steps_total=declared or len(steps))
        started = self._clock()
        origin = None
        if delivery == "foreground" and self.return_pointer \
                and not self.leave_cursor:
            try:
                origin = _checked_point(
                    *self.backend.get_position())
                if self.monitors:
                    require_on_monitor(origin, self.monitors)
            except Exception as exc:  # noqa: BLE001
                origin = None
                self.last_error = ("pointer origin unknown: " + exc_note(exc))
                result.corrections.append(
                    "pointer origin unknown "
                    f"({type(exc).__name__}); pointer will not "
                    "be returned")
        first = [None]

        def note_first():
            if first[0] is None:
                first[0] = (self._clock() - started) * 1000.0

        orig_move = self._move

        def tracked_move(x, y):
            note_first()
            return orig_move(x, y)
        self._move = tracked_move
        try:
            for _index, step in enumerate(steps):
                self._check_abort()
                if getattr(self.backend, "delivery", None) \
                        != delivery:
                    raise MotorRefusal(
                        "backend delivery changed mid-plan")
                # Re-validate current step values: an earlier
                # hook may have mutated kind/text/geometry
                # after plan validation.
                if not isinstance(step, MotorStep) or \
                        _step_snapshot(step) != _snapshots[_index]:
                    raise MotorRefusal("motor step mutated")
                MotorStep.__post_init__(step)
                if step.stroke is not None:
                    Stroke.__post_init__(step.stroke)
                if delivery == "virtual" and step.kind in (
                        "stroke", "click", "key", "type",
                        "text_box"):
                    raise MotorRefusal(
                        "virtual-delivery plan contains input "
                        "steps; preview plans may only move/"
                        "observe")
                _snapshot = (
                    step.kind, step.label, step.text, step.point,
                    step.wait_ms, step.checkpoint,
                    id(step.stroke))
                self._emit({"kind": "step", "label": step.label
                            or step.kind, "phase": "moving"})
                # The emit hook itself may have mutated this
                # step; dispatch only the snapshot values, and
                # refuse a changed step whole.
                MotorStep.__post_init__(step)
                if step.stroke is not None:
                    Stroke.__post_init__(step.stroke)
                if (step.kind, step.label, step.text, step.point,
                        step.wait_ms, step.checkpoint,
                        id(step.stroke)) != _snapshot:
                    raise MotorRefusal(
                        "motor step mutated during emit")
                if getattr(self.backend, "delivery", None) \
                        != delivery:
                    raise MotorRefusal(
                        "backend delivery changed mid-plan")
                if delivery == "virtual" and step.kind in (
                        "stroke", "click", "key", "type",
                        "text_box"):
                    raise MotorRefusal(
                        "virtual-delivery plan contains input "
                        "steps; preview plans may only move/"
                        "observe")
                if step.kind == "stroke":
                    self._run_stroke(step, plan, result, space=space)
                elif step.kind == "move":
                    target = self._map(step.point, space)
                    self._guard_monitor(target)
                    self._travel_to(target, result, step.label)
                elif step.kind == "click":
                    target = self._map(step.point, space)
                    self._guard_monitor(target)
                    self._travel_to(target, result, step.label)
                    self._check_abort()
                    # Atomic backend click: adapters may
                    # implement activation semantics here
                    # (simulated surfaces) that raw down/up
                    # would bypass.  Track held first so a
                    # press-then-raise still gets release.
                    self._held = "left"
                    try:
                        if _explicit_failure(
                                self.backend.click("left")):
                            raise MotorRefusal(
                                "click refused by backend")
                        self._held = None
                    except Exception:
                        held = getattr(self.backend,
                                       "buttons_held", None)
                        if held is None or "left" in held:
                            self._release()
                        else:
                            self._held = None
                        raise
                    self._emit({"kind": "click", "x": target[0],
                                "y": target[1],
                                "label": step.label,
                                "phase": "click"})
                elif step.kind == "wait":
                    self._sleep_checked(step.wait_ms / 1000.0)
                elif step.kind == "observe":
                    if self._reobserve is not None:
                        fresh = self._fresh_canvas(
                            step.checkpoint or step.label)
                        if fresh is not None and \
                                fresh != self.canvas_rect:
                            result.corrections.append(
                                f"canvas moved at "
                                f"{step.checkpoint!r}; remapped")
                            self.canvas_rect = fresh
                elif step.kind in ("select_tool", "select_color",
                                   "select_size"):
                    if self._select is None:
                        raise MotorRefusal(
                            f"{step.kind} step but no surface "
                            "selector wired; refusing to draw "
                            "with an unselected tool")
                    self._check_abort()
                    if _explicit_failure(
                            self._select(step.kind, step.text)):
                        raise MotorRefusal(
                            f"{step.kind} refused by surface")
                elif step.kind == "key":
                    self._check_abort()
                    if _explicit_failure(self._key(step.text)):
                        raise MotorRefusal("key press refused")
                elif step.kind == "type":
                    self._check_abort()
                    if _explicit_failure(self._type(step.text)):
                        raise MotorRefusal("typing refused")
                elif step.kind == "text_box":
                    # Drag a text box (stroke geometry in
                    # step.stroke), then type step.text. The
                    # surface's text tool must already be
                    # selected by a select_tool step.
                    if step.stroke is None:
                        raise MotorRefusal(
                            "text_box step without box geometry")
                    self._run_stroke(step, plan, result, space=space)
                    self._check_abort()
                    if _explicit_failure(self._type(step.text)):
                        raise MotorRefusal("typing refused")
                else:  # validate() should have refused this
                    raise MotorRefusal(
                        f"unknown motor step {step.kind!r}")
                result.steps_done += 1
            result.ok = True
            result.evidence = (
                f"{result.strokes_done} strokes, "
                f"{result.samples_sent} pointer samples, "
                f"delivery={delivery}")
        except MotorAborted as exc:
            result.aborted = True
            result.error = f"aborted: {exc_note(exc)}"
            result.evidence = (
                f"stopped after {result.strokes_done} strokes; "
                "button released")
        except Exception as exc:
            result.error = exc_note(exc)
            result.evidence = (
                f"failed after {result.strokes_done} strokes; "
                "button released")
        finally:
            released = self._release()
            if not released or self._release_failed:
                result.ok = False
                note = "button release FAILED"
                result.error = (result.error + "; " + note) \
                    if result.error else note
                result.evidence = result.evidence.replace(
                    "button released", note)
            if origin is not None:
                self._return_pointer(origin)
            self._move = orig_move
            self._expected_delivery = None
            result.first_action_ms = first[0]
            result.elapsed_ms = (self._clock() - started) * 1000.0
        return result

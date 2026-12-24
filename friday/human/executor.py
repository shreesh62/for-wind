"""Human operator: perceive -> plan -> act -> verify -> repair.

The systematic order of a human brain, automated: observe the real
surface, resolve the target in that fresh observation, act with human
pacing, re-observe, and demand evidence the step worked. On mismatch,
repair: re-observe, fuzzy re-resolve, retry, then re-plan via callback.
Successful trajectories become learned routines for instant replay.

Governance is the nine broad toggles through ProfileGate -- one yes
for email, then JARVIS just uses Gmail in Chrome like its user does.
Kill switch and foreground lock are first-class: one foreground actor,
background lanes bounded, stop means stop.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable, List, Optional

from friday.human.perception import (
    Observation, diff, redacted_cap)
from friday.human.routines import RoutineStep, RoutineStore
from friday.human.surfaces import Surface, ssrf_refusal
from friday.profile.autonomy import ProfileGate
from friday.exc_note import exc_note

ACTIONS = ("open", "click", "type", "key", "scroll", "wait", "read",
           "screenshot", "media", "volume", "brightness",
           "write_file", "close_reopen_file", "paint_draw",
           "video_edit")

log = logging.getLogger("jarvis.operator")


def _exc_note(exc) -> str:
    """Typed diagnostic; empty str(exc) must not erase type."""
    return exc_note(exc, limit=1000)


def _goal_log(goal) -> str:
    """Redacted, truncated goal for logs: goals can carry
    secrets/PII and must not land in log files verbatim."""
    return redacted_cap(goal, 120)


def _flag(obj, name: str) -> bool:
    """Strict boolean step flag: "false"/1 from JSON-ish planner
    output must not enable optional/exact/submit-key semantics."""
    return getattr(obj, name, False) is True


def _gate_allowed(decision) -> bool:
    # Contradictory verdict (allowed beside needs_approval) is
    # not an approval: the approval demand wins until the
    # exact-approval path replaces the decision outright.
    # Corrupt needs_approval ("true"/1/None) is unknown, not
    # "no approval needed"; an error/denied sibling beside
    # allowed is a contradictory verdict, never an approval.
    if getattr(decision, "allowed", False) is not True:
        return False
    if getattr(decision, "needs_approval", False) is not False:
        return False
    if getattr(decision, "error", None):
        return False
    # Explicit-failure siblings beside allowed: approved/
    # verified/done present and not exactly True, or a
    # denied/blocked/failed flag not exactly False, or a
    # failure reason, is a contradictory verdict.
    for name in ("ok", "success", "complete", "completed", "verified", "done", "visible", "allowed", "approved", "foreground", "passed", "succeeded", "ready", "landed", "executed", "applied", "sent", "played", "confirmed"):
        if hasattr(decision, name) \
                and getattr(decision, name) is not True:
            return False
    for name in ("denied", "blocked", "failed", "failure", "cancelled", "canceled", "refused", "killed", "timed_out", "timeout", "partial", "skipped", "incomplete", "unverified", "needs_approval", "needs_choice", "unknown", "not_found", "captcha", "stale", "ambiguous", "hidden", "disabled", "offscreen", "aborted", "expired"):
        if hasattr(decision, name) \
                and getattr(decision, name) is not False:
            return False
    reason = getattr(decision, "reason", "")
    if isinstance(reason, str) and re.search(
            r"\b(denied|refused|blocked|failed|failure|"
            r"not allowed|needs approval|killed)\b",
            reason, re.IGNORECASE):
        return False
    for _field in ("status", "result", "state",
                   "outcome", "verdict"):
        if hasattr(decision, _field):
            _value = getattr(decision, _field)
            if not isinstance(_value, str):
                return False
            if re.sub(r"[^a-z0-9]+", "_",
                      _value.strip().lower()).strip("_") in (
                    "failed", "failure", "error", "errored", "unknown", "partial", "cancelled", "canceled", "refused", "blocked", "captcha", "truncated", "pending", "incomplete", "in_progress", "not_ok", "unsuccessful", "timed_out", "timeout", "denied", "killed", "needs_approval", "needs_choice", "skipped", "unverified", "not_found", "stale", "ambiguous", "hidden", "disabled", "offscreen", "aborted", "expired", "awaiting_approval", "needs_human", "human", "ask", "not_confirmed", "unconfirmed", "not_visible", "fail"):
                return False
    return True


def _gate_needs(decision) -> bool:
    return getattr(decision, "needs_approval", False) is True


def _gate_reason(decision) -> str:
    reason = redacted_cap(getattr(decision, "reason", ""), 500)
    return reason or "gate decision unavailable"


def _strip_attempt_diagnostics(text: str) -> str:
    """Evidence minus its trailing attempt-history bracket.

    A bounded ladder that eventually verifies the end state
    reports the earlier rungs as diagnostics ("evidence:
    playback paused: X (verified read-back) [attempts:
    session pause sent still playing; retry
    SurfaceUnavailable: playback playing ...]").  Those
    earlier states are history, not the final read-back:
    judging the whole string turned a verified pause/resume
    -- and, at serialisation, a conclusively reopened file
    -- into a claimed error.  Only the bracketed attempt
    history is removed; failure wording in the main
    evidence segment still fails, and a claim that exists
    only inside the bracket proves nothing.  Every claim
    layer (step verify, StepResult/TaskResult serialisation,
    honest-ok) must judge this same main segment, or a
    later layer overturns a final state an earlier layer
    already proved (fix94: T10 reopen PASS claimed error
    because _failure_evidence scanned the bracket)."""
    out = str(text or "")
    while True:
        match = re.search(
            r"\[\s*(?:earlier\s+)?attempts\s*:", out,
            re.IGNORECASE)
        if not match:
            return out
        depth = 0
        end = -1
        for index in range(match.start(), len(out)):
            if out[index] == "[":
                depth += 1
            elif out[index] == "]":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end < 0:
            return out[:match.start()].rstrip(" ;")
        out = (out[:match.start()].rstrip(" ;")
               + out[end + 1:])


def _failure_evidence(value) -> bool:
    """Explicit-failure wording in evidence/detail beside an
    ok claim: "failed to send" / "timed out" / "partially
    done" is a failure report, never success.  Negated
    shapes ("no error", "error dialog dismissed",
    "0 failed") are the success report, not a failure.
    Attempt-history bracket wording is superseded history
    beside a conclusive main segment, never the verdict."""
    if not isinstance(value, str) or not value.strip():
        return False
    text = _strip_attempt_diagnostics(
        value[:20000])[:4000].lower()
    # Filename/path tokens are names, not verdicts:
    # reopening error-log.txt / failed-notes.md conclusively
    # must not read as failure wording (fix94 holdout).
    text = re.sub(r"\S+\.[a-z0-9]{1,8}\b", " ", text)
    text = re.sub(
        r"\b(no|without|zero|0)\s+(?:\w+\s+){0,2}"
        r"(?:error|errors|failed|failures?)\b", " ", text)
    text = re.sub(
        r"\berror\s+(?:dialog\s+)?"
        r"(?:gone|closed|dismissed|cleared)\b", " ", text)
    text = re.sub(r"\bfailed\s*[:=]\s*0\b", " ", text)
    return bool(re.search(
        r"\b(failed|failure|timed\s+out|timeout|partially|"
        r"partial|unverified|not\s+sent|not\s+done|"
        r"did\s+not\s+(?:send|complete|finish|work)|"
        r"could\s+not|unable\s+to|error\s*[:\-]|"
        r"unsuccessful|undelivered|not\s+playing)\b", text))


def _redact_cap(value, cap=2000) -> str:
    # Redact-before-truncate incl. glued secret shapes.
    return redacted_cap(value, cap)


def _bounded_int(value, *, default: int, minimum: int,
                 maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(minimum, min(maximum, value))


_MAX_STEPS = 500


def _validate_steps(steps):
    """(list|None, error): steps must be a bounded list/tuple of
    step-shaped objects with string fields. A string is not a
    step list, and an unbounded plan is refused, not run."""
    if steps is None:
        return None, ""
    if not isinstance(steps, (list, tuple)):
        return None, "steps must be a list of steps"
    if len(steps) > _MAX_STEPS:
        return None, f"plan has {len(steps)} steps; refusing " \
            f"more than {_MAX_STEPS}"
    for step in steps:
        if getattr(step, "action", None) not in ACTIONS:
            return None, "unknown step action refused"
        for field_name, cap in (
                ("target", 4000), ("text", 2_000_000),
                ("expect", 4000), ("selector", 4000),
                ("aria_label", 4000), ("layout_hash", 4000),
                ("only_if_value", 20000)):
            value = getattr(step, field_name, None)
            if field_name == "only_if_value" and value is None:
                continue
            if not isinstance(value, str):
                return None, f"step {field_name} must be text"
            if len(value) > cap:
                return None, f"step {field_name} is too large"
    return list(steps), ""


def _signature_params(fn):
    """(params, error): inspection failure is unknown, which
    is not the same fact as a one-argument legacy surface."""
    import inspect as _inspect
    try:
        return _inspect.signature(fn).parameters, ""
    except (TypeError, ValueError) as exc:
        return {}, _exc_note(exc)

# Steps whose surface call returns its own read-back evidence
# (window appeared, playback state, volume/brightness read-back).
# Forcing a full UIA/DOM observation before and after these was
# both slow (seconds per snapshot on a Chromium window -- the
# 21s Spotify command) and fragile (an observe exception escaped
# the step and became an HTTP 500). URL opens still observe: the
# page content is the evidence there. A legacy surface that
# returns no read-back falls back to observing the result.
_EVIDENCE_ACTIONS = ("media", "volume", "brightness",
                     "screenshot", "wait", "write_file",
                     "close_reopen_file",
                     "paint_draw", "video_edit")


def _is_evidence_action(step) -> bool:
    if step.action in _EVIDENCE_ACTIONS:
        return True
    if step.action == "open":
        target = str(step.target or "").lower()
        return not target.startswith(("http://", "https://")) \
            or bool(step.text)
    return False
import re as _re
_PAYMENT_STEP = _re.compile(
    r"\b(pay|payment|buy|purchase|checkout|confirm purchase|order|"
    r"book|subscribe|transfer|send money|upi|place order|paytm|"
    r"confirm order|pay now)\b", _re.IGNORECASE)
_CONSEQUENTIAL_STEP = _re.compile(
    r"\b(delete|remove|submit|send|post|publish|erase|wipe|"
    r"reset|grant|revoke|block|unblock|unsubscribe|subscribe|"
    r"transfer|withdraw|approve|reject|deny|authorize|"
    r"authorise|install|uninstall|register|donate|redeem|"
    r"vote|claim|charge|activate|deactivate|disable|"
    r"overwrite|"
    r"merge\s+(?:pull|branch|changes|now)|"
    r"deploy\s+(?:now|site|app|production)|"
    r"archive\s+(?:all|chats|chat|messages|message|emails|"
    r"email|now|this)|replace\s+(?:file|existing|this|it)|"
    r"commit\s+(?:changes|code|now)|"
    r"push\s+(?:code|changes|branch|now)|"
    r"reserve\s+(?:now|table|room|ticket|tickets|seat)|"
    r"rent\s+(?:now|car|room|house|bike|flat)|"
    r"empty\s+(?:cart|trash|bin|history)|"
    r"sign\s+up|create\s+account|close\s+account|"
    r"delete\s+account|factory\s+reset|empty\s+trash|"
    r"clear\s+history|turn\s+off|power\s+off|shut\s+down|"
    r"shutdown|log\s+out|sign\s+out|report\s+spam)\b",
    _re.IGNORECASE)
_NON_IDEMPOTENT = ("click", "key", "type", "media", "paint_draw",
                   "video_edit")
# Form-submit steps: repeating one creates a duplicate registration/
# order/message (tough-b D9). Guarded by SubmitGuard below.
_SUBMIT_STEP = _re.compile(
    r"\b(submit|register|sign up|signup|apply now|place order|"
    r"confirm order|checkout|pay now|send|post|publish|book now)\b",
    _re.IGNORECASE)
def _scan_fold(text) -> str:
    """Label text folded for consequential classification:
    internal ids (payNow/send_message/checkout-button) and
    fullwidth spellings name the same action as spaced text."""
    import unicodedata as _ud
    folded = "".join(
        c for c in _ud.normalize("NFKC", str(text or ""))
        if _ud.category(c) != "Cf")
    folded = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", folded)
    folded = _re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", folded)
    return _re.sub(r"[-_]+", " ", folded)


def _payment_search(text):
    return _PAYMENT_STEP.search(_scan_fold(text))


_BARE_COMMIT_LABEL = _re.compile(
    r"(?:^|\bclick\s+)(merge|deploy|archive|commit|reserve|"
    r"overwrite|claim|charge)\s*$", _re.IGNORECASE)


def _consequential_search(text):
    folded = _scan_fold(text)
    # A bare commit label ("Merge", "click Archive") gates;
    # the same verb heading a noun phrase ("Merge sort",
    # "Archive folder") does not.
    return _CONSEQUENTIAL_STEP.search(folded) or \
        _BARE_COMMIT_LABEL.search(folded.strip())


def _submit_search(text):
    return _SUBMIT_STEP.search(_scan_fold(text))


_EXPLICIT_FAILURE = _re.compile(
    r"(?i)\b(error|invalid|validation|failed|failure|try again|"
    r"server error|500|422|required field|please correct)\b")


class SubmitGuard:
    """Idempotency guard for consequential form submissions.

    One identical submission (same goal, target, field text and
    page) may take effect once. After a verified success, or after
    an acted-but-unverified submit (it may already have landed), an
    identical re-submit is refused until the result is checked or
    the guard expires. An explicit failure page (validation/500)
    releases the guard so a corrected retry can go through, and
    changed field values are a different key, never blocked."""

    _MAX_ENTRIES = 4096

    def __init__(self, ttl_s: float = 600.0,
                 clock=time.monotonic) -> None:
        # NaN/inf/str/bool TTL would make entries immortal or
        # instantly expired; clamp to a finite sane window.
        if isinstance(ttl_s, bool) or \
                not isinstance(ttl_s, (int, float)) or \
                abs(ttl_s) > 86400000 or \
                not math.isfinite(float(ttl_s)):
            ttl_s = 600.0
        self.ttl_s = max(1.0, min(86400.0, float(ttl_s)))
        self._raw_clock = clock if callable(clock) \
            else time.monotonic
        self._last_now = 0.0
        self._lock = threading.Lock()
        self._entries: dict = {}   # key -> (state, expires_at)

    def _clock(self) -> float:
        try:
            now = float(self._raw_clock())
        except Exception:
            now = self._last_now
        if not math.isfinite(now) or now < 0:
            now = self._last_now
        self._last_now = max(self._last_now, now)
        return self._last_now

    @staticmethod
    def _valid_key(key) -> bool:
        return isinstance(key, str) and 0 < len(key) <= 256

    @staticmethod
    def key_for(goal: str, step, url: str = "") -> str:
        def text(value, cap):
            return value[:cap] if isinstance(value, str) else ""
        raw = "|".join((
            " ".join(text(goal, 20000).lower().split()),
            text(getattr(step, "action", ""), 64),
            " ".join(text(getattr(step, "target", ""), 4000)
                     .lower().split()),
            text(getattr(step, "text", ""), 200000),
            text(url, 4096).split("?")[0]))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def _purge_locked(self) -> None:
        now = self._clock()
        expired = [k for k, (_st, exp) in self._entries.items()
                   if now >= exp]
        for key in expired:
            del self._entries[key]

    def check(self, key: str):
        """(allowed, state). Expired entries are forgotten."""
        if not self._valid_key(key):
            raise ValueError("invalid submit-guard key")
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return True, ""
            state, expires = entry
            if self._clock() >= expires:
                del self._entries[key]
                return True, ""
            return False, state

    def reserve(self, key: str):
        """Atomically claim a submission before acting.

        Check-then-record left a window where two operators
        sharing this guard (different surfaces/locks) both saw
        "allowed" and both submitted. The reservation is the
        in-flight state; record()/release() settle it."""
        if not self._valid_key(key):
            raise ValueError("invalid submit-guard key")
        with self._lock:
            self._purge_locked()
            entry = self._entries.get(key)
            if entry is not None:
                return False, entry[0]
            if len(self._entries) >= self._MAX_ENTRIES:
                return False, "guard_full"
            self._entries[key] = ("in_flight",
                                  self._clock() + self.ttl_s)
            return True, ""

    def release(self, key: str) -> None:
        """Drop an in-flight reservation that never acted."""
        if not self._valid_key(key):
            return
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[0] == "in_flight":
                del self._entries[key]

    def record(self, key: str, state: str) -> bool:
        if not self._valid_key(key) or state not in (
                "in_flight", "succeeded",
                "submitted_unverified", "failed_explicit"):
            raise ValueError("invalid submit-guard record")
        with self._lock:
            if state == "failed_explicit":
                self._entries.pop(key, None)
                return True
            self._purge_locked()
            if key not in self._entries and \
                    len(self._entries) >= self._MAX_ENTRIES:
                # Never evict a landed submission's guard to
                # record a new one: that re-opens the duplicate
                # the guard exists to refuse. reserve() already
                # refuses when full, so this is direct callers.
                return False
            self._entries[key] = (state,
                                  self._clock() + self.ttl_s)
            return True

    def reset(self, key: str = "") -> None:
        with self._lock:
            if key == "":
                self._entries.clear()
            elif self._valid_key(key):
                self._entries.pop(key, None)
            # Corrupt key resets nothing, never everything.


@dataclass
class StepResult:
    step: RoutineStep
    ok: bool
    evidence: str = ""
    attempts: int = 1
    repaired: bool = False
    timing_ms: float = 0.0   # observe+act+verify wall time
    # Delivery/effect/escalation (Cua Driver MIT mechanism shape,
    # original code): how the action was delivered, whether its
    # effect was confirmed by observation, and what to do next
    # when it was not. Background + unconfirmed never claims done.
    delivery: str = ""       # cdp_dom|uia_pattern|foreground|none
    effect: str = ""         # confirmed|unconfirmed|none
    escalation: str = ""     # ""|foreground|ask
    status: str = ""         # ""|needs_choice|...
    candidates: tuple = ()   # scored grounding candidates on ask

    def to_dict(self) -> dict:
        timing = self.timing_ms
        if isinstance(timing, bool) or \
                not isinstance(timing, (int, float)) or \
                abs(timing) > 3600000 or \
                not math.isfinite(float(timing)):
            timing = 0.0
        candidates = []
        if isinstance(self.candidates, (list, tuple)):
            for cand in self.candidates[:20]:
                if not isinstance(cand, dict):
                    continue
                clean = {}
                for key, value in list(cand.items())[:16]:
                    if not isinstance(key, str) \
                            or len(key) > 64:
                        continue
                    if isinstance(value, str):
                        clean[_redact_cap(key, 64)] = \
                            _redact_cap(value, 500)
                    elif isinstance(value, bool) \
                            or value is None:
                        clean[_redact_cap(key, 64)] = value
                    elif isinstance(value, (int, float)) \
                            and abs(value) <= 10 ** 15 \
                            and math.isfinite(float(value)):
                        clean[_redact_cap(key, 64)] = value
                candidates.append(clean)
        return {
            "action": _redact_cap(
                getattr(self.step, "action", ""), 64),
            "target": _redact_cap(
                getattr(self.step, "target", ""), 500),
            # Contradictory outcome never serialises as success:
            # unconfirmed/none effect, an escalation, or a
            # parked/failed status beats a bare ok flag.
            "ok": self.ok is True
            and self.effect not in ("unconfirmed", "none")
            and not (isinstance(self.escalation, str)
                     and self.escalation.strip())
            and not _failure_evidence(self.evidence)
            and self.status in ("", "done", "ok", "confirmed"),
            "evidence": _redact_cap(self.evidence, 2000),
            "attempts": _bounded_int(
                self.attempts, default=0, minimum=0,
                maximum=100),
            "repaired": self.repaired is True,
            "timing_ms": round(max(0.0, float(timing)), 1),
            "delivery": _redact_cap(self.delivery, 64),
            "effect": _redact_cap(self.effect, 64),
            "optional": _flag(self.step, "optional"),
            "escalation": _redact_cap(self.escalation, 64),
            "status": _redact_cap(self.status, 64),
            "candidates": candidates}


@dataclass
class TaskResult:
    goal: str
    ok: bool
    steps: List[StepResult] = field(default_factory=list)
    status: str = "done"   # done|denied|needs_approval|killed|failed
    detail: str = ""
    via_routine: bool = False
    final_text: str = ""
    task_id: str = ""          # progress task id, for API callers

    def _honest_ok(self) -> bool:
        """ok only with no contradictory step evidence: a failed
        non-optional step, corrupt step rows, or a truncated
        step list beside ok/done is fabricated success."""
        if self.ok is not True or self.status not in (
                "", "done", "ok") \
                or _failure_evidence(self.detail):
            return False
        if not isinstance(self.steps, (list, tuple)) \
                or len(self.steps) > 500:
            return False
        for step in self.steps:
            if not isinstance(step, StepResult):
                return False
            if _flag(step.step, "optional"):
                continue
            if step.to_dict()["ok"] is not True:
                return False
        return True

    def to_dict(self) -> dict:
        steps = self.steps[:500] \
            if isinstance(self.steps, (list, tuple)) else []
        _steps_total = len(self.steps) \
            if isinstance(self.steps, (list, tuple)) else 0
        return {
            "goal": _redact_cap(self.goal, 2000),
            "ok": self._honest_ok(),
            "status": _redact_cap(self.status, 64),
            "detail": _redact_cap(self.detail, 2000),
            "via_routine": self.via_routine is True,
            "steps": [s.to_dict() for s in steps
                      if isinstance(s, StepResult)],
            "steps_total": _steps_total,
            "steps_truncated": _steps_total > len(steps)
            or any(not isinstance(s, StepResult)
                   for s in steps),
            "final_text": _redact_cap(self.final_text, 2000),
            "task_id": _redact_cap(self.task_id, 200)}


class KillSwitch:
    def __init__(self) -> None:
        self._event = threading.Event()

    def trip(self) -> None:
        self._event.set()

    def reset(self) -> None:
        self._event.clear()

    @property
    def tripped(self) -> bool:
        return self._event.is_set()


class HumanOperator:
    def __init__(self, surface: Surface, gate: ProfileGate, *,
                 routines: Optional[RoutineStore] = None,
                 kill: Optional[KillSwitch] = None,
                 pace_seconds: float = 0.15,
                 sleeper: Callable[[float], None] = time.sleep,
                 on_orb: Optional[Callable[[str], None]] = None,
                 max_attempts: int = 3,
                 lane_router=None, focus_guard=None,
                 background_session=None,
                 submit_guard: Optional[SubmitGuard] = None,
                 submit_ttl_s: float = 600.0,
                 progress=None, cursor=None,
                 unknown_ui_hook=None) -> None:
        self._ctx = threading.local()
        self.surface = surface
        self.gate = gate
        self.routines = routines
        self.kill = kill or KillSwitch()
        # Bounded pacing (poll14): a non-finite pace would make
        # the verify poll budget unbounded and every retry
        # sleep hang/crash; pace=0 (tests) stays immediate.
        from friday.polling import bounded_seconds
        self.pace = bounded_seconds(
            pace_seconds, default=0.15, maximum=2.0)
        self._sleep = sleeper
        self._on_orb = on_orb or (lambda state: None)
        self._active_lock = threading.Lock()
        self._active_runs = 0
        self.max_attempts = _bounded_int(
            max_attempts, default=3, minimum=1, maximum=10)
        # ONE lock per surface across lanes: foreground and
        # background can never drive the same surface at once.
        self._surface_lock = threading.RLock()
        self._foreground = self._surface_lock
        self._background = self._surface_lock
        from friday.human.lanes import LaneRouter
        self.lane_router = lane_router or LaneRouter()
        self.focus_guard = focus_guard
        self.background_session = background_session
        self.submit_guard = submit_guard or SubmitGuard(
            ttl_s=submit_ttl_s)
        # Snapshot reuse: verified after-observation of step N is
        # the before-observation of step N+1 (halves snapshots,
        # the dominant per-step cost vs capture-speed agents).
        self._obs_cache = None
        self.observe_count = 0
        # Virtual cursor + task progress (friday.overlay).  Optional
        # and failure-isolated: UI trouble never breaks execution.
        self.progress = progress
        self.cursor = cursor
        # Unknown-UI research hook (docs propose, live screen
        # decides); None = refuse/ask as before.
        self.unknown_ui_hook = unknown_ui_hook
        # Typed diagnostics for best-effort plumbing whose
        # failure must never read as clean/idle/verified.
        self.last_progress_error = ""
        self.last_cursor_error = ""
        self.last_cancel_check_error = ""
        self.last_observe_error = ""
        self.last_dialog_recovery_error = ""
        self.last_vision_ground_error = ""
        self.last_routine_error = ""

    # Observation cache is per-thread: transport-only runs skip
    # the surface lock by design and must not clear/consume the
    # GUI task's cached observation (or vice versa).
    @property
    def _obs_cache(self):
        return getattr(self._ctx, "obs_cache", None)

    @_obs_cache.setter
    def _obs_cache(self, value) -> None:
        self._ctx.obs_cache = value

    def _orb(self, state: str) -> None:
        """Orb is UI plumbing: its failure never masks a result,
        and a finishing transport run must not declare idle
        while another run is still acting."""
        if state == "idle":
            with self._active_lock:
                if self._active_runs > 0:
                    return
        try:
            self._on_orb(state)
        except Exception as exc:
            self.last_cursor_error = (
                "orb update failed: " + _exc_note(exc))

    @staticmethod
    def _bounded_cursor_wait_ms(raw) -> float:
        if isinstance(raw, bool) or \
                not isinstance(raw, (int, float)) or \
                abs(raw) > 3600000 or \
                not math.isfinite(float(raw)):
            return 0.0
        return max(0.0, min(5000.0, float(raw)))

    # -- progress / cursor plumbing --------------------------------------
    def _emit(self, method: str, *args, **kwargs) -> None:
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")
        if tracker is None or not task_id:
            return
        try:
            getattr(tracker, method)(task_id, *args, **kwargs)
        except Exception as exc:
            # A dropped progress event can leave a card
            # claiming running/done it never reached.
            self.last_progress_error = (
                f"progress {method} failed: "
                + _exc_note(exc))
            log.warning("%s", self.last_progress_error)

    def _cursor_anchor(self, obs):
        """Real on-screen anchor for a foreground desktop step
        with no resolved element (open app, press key, type into
        the focused editor, write a file): the centre of the
        foreground window when observation knows it.  Without this every
        desktop-routine step emitted a cursor intent with no
        target, the virtual cursor was never shown, and progress
        events carried no visible phase/label (text20 smoke:
        phases=[] labels=[] despite progress cards).

        Honesty bounds: foreground lane only (background work
        never invents a journey across the user's screen), never
        for a hidden/minimised window.  File steps bypass this
        entirely: real editor window or no journey."""
        if getattr(self._ctx, "lane", "foreground") != "foreground":
            return None
        try:
            from friday.overlay.geometry import Rect
            geo = getattr(obs, "geometry", None) or {}
            # Explicitly hidden/minimised blocks.  Missing
            # page_visible is the evidence-action empty
            # observation (desktop open/write skip the UIA
            # snapshot): it must fall through to the real
            # foreground-window / monitor status anchor below,
            # not silently suppress every moving intent.
            # Browser geometry normalises unknown to False,
            # so hidden pages still block here.
            if geo.get("page_visible") is False or \
                    geo.get("window_minimized") is True:
                return None
            window = geo.get("window_rect_screen") \
                if geo.get("page_visible") is True else None
            if window:
                rect = Rect.from_seq(window)
                if rect.w > 0 and rect.h > 0:
                    return Rect(rect.center[0] - 24,
                                rect.center[1] - 24, 48, 48)
            # No observed window: ask the surface for the real
            # foreground window first.
            rect = self._rect_from_surface(
                "foreground_window_rect")
            if rect is not None:
                return Rect(rect.center[0] - 24,
                            rect.center[1] - 24, 48, 48)
            # Last resort for open/key/focused-type status only:
            # primary-monitor centre, so a fast routine whose
            # surface recorded no window rect still shows its
            # phase/label.  Deterministic file steps never come
            # through here -- they anchor at the real editor
            # window or honestly not at all (no fake 960,540).
            monitors = getattr(getattr(self, "cursor", None),
                               "monitors", None) or []
            if monitors:
                primary = next(
                    (m for m in monitors
                     if getattr(m, "primary", False)), monitors[0])
                rect = primary.rect
                return Rect(rect.center[0] - 24,
                            rect.center[1] - 24, 48, 48)
        except Exception as exc:
            self.last_cursor_error = (
                "cursor anchor lookup failed: "
                + _exc_note(exc))
            return None
        return None

    def _rect_from_surface(self, method: str, *args):
        """Rect from a surface lookup (surface or its desktop
        hand), normalised, or None.  Accepts Rect/(x,y,w,h)/dict."""
        for obj in (self.surface,
                    getattr(self.surface, "desktop", None)):
            fn = getattr(obj, method, None) if obj is not None \
                else None
            if fn is None:
                continue
            try:
                raw = fn(*args)
            except Exception as exc:
                self.last_cursor_error = (
                    f"surface rect lookup {method} failed: "
                    + _exc_note(exc))
                continue
            rect = self._normalise_rect(raw)
            if rect is not None:
                return rect
        return None

    @staticmethod
    def _normalise_rect(raw):
        if raw is None:
            return None
        try:
            from friday.overlay.geometry import Rect
            if isinstance(raw, Rect):
                rect = raw
            elif isinstance(raw, dict):
                rect = Rect(float(raw["x"]), float(raw["y"]),
                            float(raw["w"]), float(raw["h"]))
            else:
                rect = Rect.from_seq(raw)
        except Exception as exc:
            log.debug("rect normalise failed: %s",
                      _exc_note(exc))
            return None
        if rect.w <= 0 or rect.h <= 0 or rect.x <= -30000 \
                or rect.y <= -30000:
            return None
        return rect

    def _file_window_rect(self, step):
        """Rect of the editor window this file step lands in:
        the window already showing the file, else the real
        editor window it will open in (foreground editor with
        its existing tabs).  Anchoring only after the step
        meant first_cursor waited for write+open+modal
        recovery; the editor rect is known before acting and
        is truthful, never a fabricated centre."""
        target = str(getattr(step, "target", "") or "")
        name = target.replace("\\", "/").rstrip("/").rsplit(
            "/", 1)[-1]
        if not name:
            return None
        rect = self._rect_from_surface(
            "window_rect_for_title", name)
        if rect is not None:
            return rect
        return self._rect_from_surface(
            "editor_window_rect", name)

    def _step_label(self, step) -> str:
        """Progress/cursor label for a step, resolved against
        the attached surface: an open step names what will
        actually open under the profile's preferred apps (an
        Explorer task with apps.file_manager=RustyFiles labels
        "Opening RustyFiles", never the stale planner token),
        and known launch ids canonicalise (calc -> Calculator).
        Falls back to the generic label when the surface cannot
        resolve (fakes, browser-only)."""
        from friday.overlay.privacy import step_label
        display = ""
        if step.action == "open":
            resolver = getattr(self.surface, "display_name_for",
                               None)
            if resolver is not None:
                try:
                    display = resolver(
                        step.target,
                        getattr(step, "text", "") or "")
                except Exception as exc:
                    display = ""
                    self.last_cursor_error = (
                        "step label resolution failed: "
                        + _exc_note(exc))
        return step_label(
            step.action, step.target,
            typed_chars=len(step.text or "")
            if step.action == "type" else None,
            display_target=display)

    def _cursor_to(self, step, element, obs, phase: str) -> None:
        """Point the virtual cursor at the resolved target and let
        it travel before the action lands.  Desktop steps with no
        element target (open/key/focused type) anchor at the
        foreground window with the step's phase and label, so
        the cursor is actually shown during desktop routines;
        file steps anchor at the real editor window, or dock
        as labelled status on the progress card until it
        appears.  A stale/moved element or
        a background/hidden surface = progress only, with the
        reason recorded; the action itself is never blocked by
        the UI."""
        cursor = getattr(self, "cursor", None)
        task_id = getattr(self._ctx, "task_id", "")
        lane = getattr(self._ctx, "lane", "foreground")
        delivery = "foreground" if lane == "foreground" \
            else "background"
        if cursor is None:
            return
        try:
            from friday.overlay.geometry import (
                geometry_from_observation)
            geometry = geometry_from_observation(
                getattr(element, "bounds", None), obs) \
                if element is not None else None
            if geometry is not None:
                geometry.layout_hash = obs.layout_hash
                intent = cursor.intent_for_geometry(
                    task_id, phase, geometry, action=step.action,
                    target=step.target,
                    label=self._step_label(step), delivery=delivery,
                    fast=bool(getattr(self._ctx, "via_routine",
                                      False)),
                    current_layout_hash=obs.layout_hash)
                self._emit("cursor_intent", intent.summary())
                wait_ms = self._bounded_cursor_wait_ms(
                    cursor.arrival_wait_ms()) \
                    if getattr(intent, "visible", False) is True else 0.0
                if wait_ms > 0:
                    self._sleep(wait_ms / 1000.0)
                return
            anchor_delivery = delivery
            anchor_reason = ""
            if element is not None:
                anchor = None
            elif step.action in ("write_file",
                                 "close_reopen_file"):
                # Deterministic file step: point at the editor
                # window already showing this file (or a generic
                # untitled editor) when there is one.  When no
                # such editor is visible yet (or the only editor
                # shows another document, which must never be
                # pointed at), dock the labelled status cursor
                # on JARVIS's own progress card immediately, so
                # first cursor/label never wait for the whole
                # routine (smoke: first cursor at 25.68s, label
                # Problem) -- without inventing a journey to the
                # screen centre or claiming to type into a
                # document that is not on screen.  The post-step
                # anchor moves it to the real editor window.
                anchor = self._file_window_rect(step)
                if anchor is None:
                    # Post-step: the after-observation may
                    # already show the editor window for this
                    # exact file; anchor at its real rect.
                    _name = str(step.target or "").replace(
                        "\\", "/").rstrip("/").rsplit(
                            "/", 1)[-1].lower()
                    _geo = getattr(obs, "geometry", None) or {}
                    _title = (getattr(obs, "title", "") or "")
                    if _name and _name in _title.lower() and \
                            _geo.get("window_minimized") \
                            is not True and _geo.get(
                                "page_visible") is not False:
                        _win = _geo.get("window_rect_screen")
                        if _win:
                            from friday.overlay.geometry \
                                import Rect as _Rect
                            _r = _Rect.from_seq(_win)
                            if _r.w > 0 and _r.h > 0:
                                anchor = _Rect(
                                    _r.center[0] - 24,
                                    _r.center[1] - 24, 48, 48)
                if anchor is None:
                    anchor = self._status_anchor()
                    if anchor is not None:
                        anchor_delivery = "none"
                        anchor_reason = (
                            "editor window not visible yet; "
                            "status docked on progress card, "
                            "not pointing at a document")
            else:
                anchor = self._cursor_anchor(obs)
            if anchor is not None:
                intent = cursor.intent(
                    task_id, phase, anchor,
                    label=self._step_label(step),
                    delivery=anchor_delivery,
                    fast=bool(getattr(self._ctx, "via_routine",
                                      False)))
                if anchor_reason:
                    intent.reason = anchor_reason
                self._emit("cursor_intent", intent.summary())
                # Status anchor, not a click target: let the
                # cursor start travelling visibly without taxing
                # every desktop step the full arrival wait (the
                # launch/write itself gives it time to arrive).
                if getattr(intent, "visible", False) is True:
                    wait_ms = min(self._bounded_cursor_wait_ms(
                        cursor.arrival_wait_ms()), 120.0)
                    if wait_ms > 0:
                        self._sleep(wait_ms / 1000.0)
                return
            intent = cursor.intent_for_geometry(
                task_id, phase, None, action=step.action,
                target=step.target, label=self._step_label(step),
                delivery=delivery,
                fast=getattr(self._ctx, "via_routine", False) is True,
                current_layout_hash=getattr(obs, "layout_hash", ""))
            self._emit("cursor_intent", intent.summary())
        except Exception as exc:
            self.last_cursor_error = (
                "virtual cursor update failed: "
                + _exc_note(exc))
            log.debug("%s", self.last_cursor_error)

    def _status_anchor(self):
        """Status dock on JARVIS's own progress card (foreground
        lane only): the bottom-right corner of the primary
        monitor's work area, where the progress card renders.
        A labelled working indicator, never a click/type claim,
        never a pointer at an unrelated window's content, and
        never a fabricated journey to the screen centre.  The
        inset scales down on small work areas so the dock stays
        inside the work area and off its centre."""
        if getattr(self._ctx, "lane", "foreground") != "foreground":
            return None
        try:
            from friday.overlay.geometry import Rect
            monitors = getattr(getattr(self, "cursor", None),
                               "monitors", None) or []
            if not monitors:
                return None
            primary = next(
                (m for m in monitors
                 if getattr(m, "primary", False)), monitors[0])
            rect = getattr(primary, "work_rect", None) \
                or primary.rect
            if rect.w <= 0 or rect.h <= 0:
                return None
            inset_x = min(48.0, rect.w / 3.0)
            inset_y = min(48.0, rect.h / 3.0)
            size = min(48.0, 2.0 * inset_x, 2.0 * inset_y)
            return Rect(rect.right - inset_x - size / 2.0,
                        rect.bottom - inset_y - size / 2.0,
                        size, size)
        except Exception as exc:
            self.last_cursor_error = (
                "status anchor lookup failed: "
                + _exc_note(exc))
            return None

    def _is_status_anchor(self, anchor) -> bool:
        """True when ``anchor`` is the progress-card dock, so a
        status intent there is labelled as status (delivery
        none + reason), not as pointing at a document."""
        dock = self._status_anchor()
        if dock is None or anchor is None:
            return False
        try:
            return all(abs(float(a) - float(b)) < 0.01
                       for a, b in zip(
                           (anchor.x, anchor.y,
                            anchor.w, anchor.h),
                           (dock.x, dock.y, dock.w, dock.h)))
        except Exception as exc:
            self.last_cursor_error = (
                "status anchor compare failed: "
                + _exc_note(exc))
            return False

    def _cursor_status(self, phase: str, label: str,
                       obs=None) -> None:
        cursor = getattr(self, "cursor", None)
        if cursor is None:
            return
        try:
            # If the cursor is already shown, a status phase just
            # changes its glyph/label in place.  If it was never
            # shown (media/volume/wait/success after desktop
            # steps), anchor it so the phase is actually visible
            # instead of another invisible intent.
            try:
                shown = cursor.status().get("visible") is True
            except Exception as exc:
                shown = False
                self.last_cursor_error = (
                    "cursor status read failed: "
                    + _exc_note(exc))
            anchor = None
            if getattr(self._ctx, "step_action", "") in (
                    "write_file", "close_reopen_file"):
                # File-step status anchors at the editor window
                # showing this exact file, else the cursor's
                # existing highlight, else the labelled status
                # anchor -- never at a foreground window that
                # may show an unrelated private document, and
                # never invisible (terminal Problem/Done must
                # render overlay frames).
                anchor = self._surface_target_rect(
                    SimpleNamespace(
                        action=self._ctx.step_action,
                        target=getattr(self._ctx,
                                       "step_target", "")))
                if anchor is None and shown:
                    anchor = getattr(cursor, "highlight", None)
                if anchor is None:
                    anchor = self._status_anchor()
            elif shown:
                # Carry the current target/position so the status
                # intent itself is visible (phase/label in
                # progress events), not only the overlay frame.
                anchor = getattr(cursor, "highlight", None)
                if anchor is None and \
                        getattr(cursor, "position", None):
                    from friday.overlay.geometry import Rect
                    x, y = cursor.position
                    anchor = Rect(x - 24, y - 24, 48, 48)
                if anchor is None:
                    anchor = self._surface_target_rect() \
                        or self._cursor_anchor(obs)
            else:
                anchor = self._surface_target_rect() \
                    or self._cursor_anchor(obs)
            lane = getattr(self._ctx, "lane", "foreground")
            docked = anchor is not None and \
                getattr(self._ctx, "step_action", "") in (
                    "write_file", "close_reopen_file") and \
                self._is_status_anchor(anchor)
            intent = cursor.intent(
                getattr(self._ctx, "task_id", ""), phase, anchor,
                label=label,
                delivery="none" if docked or anchor is None
                else ("foreground" if lane == "foreground"
                      else "background"))
            if docked:
                intent.reason = (
                    "editor window not visible; status docked "
                    "on progress card, not pointing at a "
                    "document")
            self._emit("cursor_intent", intent.summary())
        except Exception as exc:
            self.last_cursor_error = (
                "virtual cursor update failed: "
                + _exc_note(exc))
            log.debug("%s", self.last_cursor_error)

    def _surface_target_rect(self, step=None):
        """Rect of the window the surface just produced, or None.

        Primary source is the rect the surface recorded for the
        window it produced.  When that recording missed (UIA
        wrapper without a rect, enumeration hiccup), fall back to
        looking the real window up again: by file name for file
        steps, else the foreground window the step just brought
        forward.  Still never a fabricated centre."""
        if step is not None and step.action in (
                "write_file", "close_reopen_file"):
            # The editor window showing this exact file beats a
            # recorded rect that may belong to an earlier window.
            # A recorded rect is only used when its recorded
            # title names this file; the foreground-window
            # fallback is never used for file steps (it may be
            # an unrelated private document).
            rect = self._file_window_rect(step)
            if rect is not None:
                return rect
            name = str(step.target or "").replace(
                "\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
            for obj in (self.surface,
                        getattr(self.surface, "desktop", None)):
                if obj is None:
                    continue
                title = str(getattr(obj, "last_target_title", "")
                            or "").lower()
                if name and name in title:
                    rect = self._normalise_rect(
                        getattr(obj, "last_target_rect", None))
                    if rect is not None:
                        return rect
            return self._observed_window_rect(step)
        raw = getattr(self.surface, "last_target_rect", None)
        if raw is None:
            desktop = getattr(self.surface, "desktop", None)
            raw = getattr(desktop, "last_target_rect", None) \
                if desktop is not None else None
        rect = self._normalise_rect(raw)
        if rect is not None:
            return rect
        rect = self._rect_from_surface("foreground_window_rect")
        if rect is not None:
            return rect
        # Last truthful source: a fresh observation whose title
        # proves it is the window this step produced (editor
        # showing the file / app just opened), carrying its real
        # window rect in geometry.  Only on rect-lookup miss, so
        # the common path never pays an observation; never a
        # fabricated centre, and a title mismatch anchors
        # nothing (honest progress-only, as before).
        if step is not None and step.action in (
                "open", "write_file", "close_reopen_file"):
            cached = getattr(self._ctx, "anchored_rect", None)
            if cached and cached[0] == (step.action,
                                        step.target):
                return cached[1]
            rect = self._observed_window_rect(step)
            if rect is not None:
                self._ctx.anchored_rect = (
                    (step.action, step.target), rect)
                return rect
        return None

    def _observed_window_rect(self, step):
        """Window rect from one fresh observation, only when its
        title matches what the step produced."""
        observe = getattr(self.surface, "observe", None)
        if not callable(observe):
            return None
        if step.action in ("write_file", "close_reopen_file"):
            needle = str(step.target or "").replace(
                "\\", "/").rstrip("/").rsplit("/", 1)[-1]
        else:
            needle = str(getattr(step, "expect", "") or "")
        if not needle:
            return None
        try:
            obs = observe()
        except Exception as exc:
            if self._is_cancelled_exc(exc):
                raise
            self.last_observe_error = (
                "observed window rect read failed: "
                + _exc_note(exc))
            return None
        title = str(getattr(obs, "title", "") or "")
        if needle.lower() not in title.lower():
            return None
        geo = getattr(obs, "geometry", None) or {}
        if geo.get("page_visible") is False or \
                geo.get("window_minimized") is True:
            return None
        return self._normalise_rect(
            geo.get("window_rect_screen"))

    def _cursor_anchored_result(self, step) -> None:
        """After a deterministic desktop/file step succeeds, point
        the virtual cursor at the window that actually resulted
        (opened app, editor showing the file) with the step's
        label.  This is the truthful anchor -- not a generic
        screen-centre journey -- and it is visible even when
        monitor enumeration failed, because the rect came from
        the real window.  Never moves the real pointer."""
        cursor = getattr(self, "cursor", None)
        if cursor is None:
            return
        if getattr(self._ctx, "lane", "foreground") != "foreground":
            return
        # Only window-producing actions: media/volume produce
        # no window, so a rect here could be stale from an
        # earlier app and would be an untruthful anchor.
        if step.action not in ("open", "write_file",
                               "close_reopen_file"):
            return
        phase = {"write_file": "type",
                 "close_reopen_file": "click"}.get(
                     step.action, "hover")
        rect = self._surface_target_rect(step)
        if rect is None:
            # No resulting window to point at: if the pre-step
            # status intent (docked on the progress card) is
            # already showing this exact phase+label, a second
            # identical phase is a genuine duplicate, not new
            # evidence.  With a real rect this stays the
            # intentional dock -> editor move and always emits.
            try:
                shown = cursor.status()
            except Exception as exc:
                shown = {}
                self.last_cursor_error = (
                    "cursor status read failed: "
                    + _exc_note(exc))
            if shown.get("visible") is True \
                    and shown.get("phase") == phase \
                    and shown.get("label") == \
                    self._step_label(step):
                return
        try:
            intent = cursor.intent(
                getattr(self._ctx, "task_id", ""), phase, rect,
                label=self._step_label(step),
                delivery="foreground" if rect is not None
                else "none",
                fast=getattr(self._ctx, "via_routine", False) is True)
            if rect is None:
                # Observable honesty: the phase/label still land
                # in progress events with the reason, instead of
                # silently emitting nothing (phases=[] smoke).
                intent.reason = (
                    "resulting window rect unknown; "
                    "progress only")
            self._emit("cursor_intent", intent.summary())
        except Exception as exc:
            self.last_cursor_error = (
                "virtual cursor update failed: "
                + _exc_note(exc))
            log.debug("%s", self.last_cursor_error)

    def _cursor_scroll(self, step, obs) -> None:
        """Scroll points at the visible window centre when known;
        otherwise progress only.  Never a fake element target."""
        cursor = getattr(self, "cursor", None)
        if cursor is None:
            return
        try:
            from friday.overlay.geometry import Rect
            geo = getattr(obs, "geometry", None) or {}
            window = geo.get("window_rect_screen")
            if window and geo.get("page_visible") is not False and \
                    geo.get("window_minimized") is not True:
                rect = Rect.from_seq(window)
                centre = Rect(rect.center[0] - 60,
                              rect.center[1] - 40, 120, 80)
                intent = cursor.intent(
                    getattr(self._ctx, "task_id", ""), "scroll",
                    centre, label=self._step_label(step),
                    delivery="foreground"
                    if getattr(self._ctx, "lane", "") == "foreground"
                    else "background")
            else:
                intent = cursor.intent(
                    getattr(self._ctx, "task_id", ""), "scroll",
                    None, label="Scrolling", delivery="none")
                intent.reason = ("window position unknown; "
                                 "progress only")
            self._emit("cursor_intent", intent.summary())
            if getattr(intent, "visible", False) is True:
                wait_ms = self._bounded_cursor_wait_ms(
                    cursor.arrival_wait_ms())
                if wait_ms > 0:
                    self._sleep(wait_ms / 1000.0)
        except Exception as exc:
            self.last_cursor_error = (
                "virtual cursor update failed: "
                + _exc_note(exc))
            log.debug("%s", self.last_cursor_error)

    def _install_cancel_check(self, step=None) -> None:
        """Bind the surface's in-routine cancel predicate to
        this task, so a long surface routine (dialog scan, tab
        close, open poll) stops within seconds of a cancel
        instead of only between steps.  Bound to the exact
        task id captured now: a queued task installing its own
        check later must not cancel this one, and this task's
        check must not read the queued task's flags.

        Transport-only steps (pause/volume/brightness) run
        concurrently with a GUI task by design and must never
        install: overwriting the GUI task's predicate would
        make its routine read the pause task's flags."""
        if step is not None and step.action in (
                "media", "volume", "brightness") and \
                step.target != "spotify_search_play":
            return
        setter = getattr(self.surface, "set_cancel_check", None)
        if not callable(setter):
            return
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")

        def _cancelled(tid=task_id, tracker=tracker):
            if self.kill.tripped:
                return True
            if tracker is None or not tid:
                return False
            try:
                flags = tracker.control_flags(tid)
                return isinstance(flags, dict) \
                    and flags.get("cancel") is True
            except Exception as exc:
                # Unknown cancel state is not "not
                # cancelled": stop the routine.
                self.last_cancel_check_error = (
                    "cancel flag read failed: "
                    + _exc_note(exc))
                return True
        try:
            setter(_cancelled)
        except Exception as exc:
            # Proceeding without an in-routine cancel
            # predicate means stop may not stop a long
            # routine.  Refuse the step instead.
            self.last_cancel_check_error = (
                "cancel check install failed: "
                + _exc_note(exc))
            err = RuntimeError(self.last_cancel_check_error)
            err.retryable = False
            raise err from exc
        self.last_cancel_check_error = ""

    @staticmethod
    def _is_cancelled_exc(exc) -> bool:
        return getattr(exc, "cancelled", False) is True

    def _control_check(self) -> str:
        """Cooperative pause/cancel between steps.  Returns
        'run' or 'cancel'."""
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")
        if tracker is None or not task_id:
            return "run"
        while True:
            if self.kill.tripped:
                return "cancel"
            try:
                flags = tracker.control_flags(task_id)
            except Exception as exc:
                self.last_cancel_check_error = (
                    "control flag read failed: "
                    + _exc_note(exc))
                return "cancel"
            if not isinstance(flags, dict):
                self.last_cancel_check_error = (
                    "control flags malformed; stopping")
                return "cancel"
            if flags.get("cancel") is True:
                return "cancel"
            if flags.get("pause") is not True:
                return "run"
            try:
                tracker.mark_paused(task_id)
            except Exception as exc:
                self.last_progress_error = (
                    "mark paused failed: " + _exc_note(exc))
            self._sleep(0.05)

    # -- public -----------------------------------------------------------
    def run(self, goal: str, toggle: str,
            steps: Optional[List[RoutineStep]] = None, *,
            lane: str = "foreground",
            replan: Optional[Callable[[str, Observation],
                                       List[RoutineStep]]] = None,
            task_id: str = "", agent: str = "JARVIS",
            preapproved: bool = False
            ) -> TaskResult:
        """Run a goal. Learned routine first (verified replay); explicit
        steps next; replan callback supplies steps for novel goals.

        ``preapproved`` is the exact-approval path: the user just
        approved this goal in the inbox, so the toggle gate that
        asked for that approval must not ask again (the kill
        switch and payment floor still apply unless the approval
        was for the payment toggle itself).

        This method never raises for execution failures: any
        exception becomes a failed TaskResult with a terminal
        progress event and a logged traceback.  Callers (panel
        command API) must never see a bare 500 for a desktop
        hiccup."""
        if lane not in ("foreground", "background"):
            return TaskResult(goal, False, status="denied",
                              detail="unknown lane refused")
        if not isinstance(goal, str) or not goal.strip() \
                or len(goal) > 20000:
            return TaskResult(str(goal or ""), False,
                              status="denied",
                              detail="empty goal refused; nothing "
                                     "was executed")
        if not isinstance(toggle, str) or not toggle.strip() \
                or len(toggle) > 128:
            return TaskResult(goal, False, status="denied",
                              detail="unknown toggle refused")
        steps, steps_error = _validate_steps(steps)
        if steps_error:
            return TaskResult(goal, False, status="denied",
                              detail=steps_error)
        # Only a real True is an exact approval: "false"/1 must
        # never release the hard floor.
        preapproved = preapproved is True
        task_id = task_id[:200] \
            if isinstance(task_id, str) else ""
        agent = agent[:128] if isinstance(agent, str) \
            and agent else "JARVIS"
        _saved_ctx = {name: getattr(self._ctx, name, None)
                      for name in ("task_id", "lane", "depth",
                                   "via_routine", "preapproved",
                                   "toggle", "step_index",
                                   "step_action", "step_target")}
        with self._active_lock:
            self._active_runs += 1
        _result = None
        try:
            _result = self._run_outer(
                goal, toggle, steps, lane=lane, replan=replan,
                task_id=task_id, agent=agent,
                preapproved=preapproved)
            return _result
        finally:
            with self._active_lock:
                self._active_runs = max(0, self._active_runs - 1)
            # A nested run (replan callback) must not leave its
            # lane/preapproval/task bound to the outer task.
            for _name, _value in _saved_ctx.items():
                setattr(self._ctx, _name, _value)
            if _result is None or _result.status not in (
                    "needs_approval", "needs_choice"):
                self._orb("idle")

    def _run_outer(self, goal, toggle, steps, *, lane, replan,
                   task_id, agent, preapproved) -> TaskResult:
        self._ctx.task_id = task_id
        self._ctx.lane = lane
        self._ctx.depth = 0
        self._ctx.via_routine = False
        self._ctx.preapproved = preapproved
        self._ctx.toggle = toggle
        if getattr(self, "progress", None) is not None:
            try:
                self._ctx.task_id = self.progress.create_task(
                    goal, task_id=task_id, lane=lane, agent=agent,
                    kind="operator")
                # Visible immediately, before gate/lock/planning:
                # a queued card with no detail reads as nothing
                # happening on the first poll.
                card = self.progress.get(self._ctx.task_id)
                if card and card.get("state") == "queued":
                    self._emit("note", "Working on it",
                               state="planning")
            except Exception as exc:
                self.last_progress_error = (
                    "progress task creation failed: "
                    + _exc_note(exc))
                log.warning("%s", self.last_progress_error)
        try:
            result = self._run_gated(
                goal, toggle, steps, lane=lane, replan=replan,
                preapproved=preapproved)
        except Exception as exc:
            log.exception("operator run failed for goal %r",
                          _goal_log(goal))
            result = TaskResult(
                goal, False, status="failed",
                detail=_exc_note(exc))
            result = self._kill_wins(goal, result)
            self._finish_progress(result)
            self._orb("error")
        # Backstop for every return path: a kill that landed
        # while the run finished wins over its result.
        result = self._kill_wins(goal, result)
        self._ensure_terminal_progress(result)
        result.task_id = getattr(self._ctx, "task_id", "") or ""
        return result

    def _ensure_terminal_progress(self, result: TaskResult) -> None:
        """Lifecycle guarantee: when run() returns, its progress
        card is terminal (done/error/denied/killed/unverified)
        or honestly parked (waiting_approval/blocked for a
        human).  Any return path that forgot to finish the card
        -- gate early-returns, repair tails, future paths -- is
        finished here from the result, so a card can never sit
        "running 0/1" after the work is over and mask later
        tasks.  Terminal states are sticky in the tracker, so
        this is a no-op on already-finished cards."""
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")
        if tracker is None or not task_id:
            return
        if result.status in ("needs_approval", "needs_choice"):
            return  # parked on a human, by design
        try:
            card = tracker.get(task_id)
        except Exception as exc:
            # A failed read is not a missing card: recreating
            # could duplicate/reset a live card.  Record and
            # still try to finish it terminal below.
            self.last_progress_error = (
                "progress card read failed: "
                + _exc_note(exc))
            card = {"state": "unknown"}
        if card is None:
            # Card creation failed earlier: recreate under the
            # same id so the outcome is still recorded terminal.
            try:
                tracker.create_task(result.goal, task_id=task_id,
                                    kind="operator")
            except Exception as exc:
                self.last_progress_error = (
                    "progress card recreation failed: "
                    + _exc_note(exc))
                log.warning("%s", self.last_progress_error)
                return
            try:
                card = tracker.get(task_id)
            except Exception as exc:
                self.last_progress_error = (
                    "progress card re-read failed: "
                    + _exc_note(exc))
                return
            if card is None:
                self.last_progress_error = (
                    "progress card still missing after "
                    "recreation")
                return
        if card.get("state") in ("done", "error", "denied",
                                 "killed", "interrupted",
                                 "unverified"):
            return
        self._finish_progress(result)

    def _surface_slot(self, steps):
        """Context manager for the one-actor surface lock.

        Yields False when the task was cancelled/killed while
        queued: the old bare ``with lock`` queued unboundedly
        behind a stuck task, ignored cancel until it finally
        acquired, and blocked even a cleanup pause command
        behind the very task it was meant to stop.  Pause while
        queued holds the task out of the lock until resumed.

        Transport-only runs (media pause/play/next, volume,
        brightness -- OS endpoint/GSMTC actions, not GUI work)
        skip the lock entirely so pause/volume stay responsive
        while a GUI task runs; Spotify search-and-play drives
        the GUI and still takes the lock."""
        import contextlib

        transport_only = bool(steps) and all(
            step.action in ("media", "volume", "brightness")
            and step.target != "spotify_search_play"
            for step in steps)

        @contextlib.contextmanager
        def slot():
            if transport_only:
                yield True
                return
            tracker = getattr(self, "progress", None)
            task_id = getattr(self._ctx, "task_id", "")
            _queued_noted = False
            while True:
                if self.kill.tripped:
                    yield False
                    return
                try:
                    flags = tracker.control_flags(task_id) \
                        if tracker is not None and task_id \
                        else {}
                except Exception as exc:
                    self.last_cancel_check_error = (
                        "queued control flag read failed: "
                        + _exc_note(exc))
                    yield False
                    return
                if not isinstance(flags, dict) or \
                        flags.get("cancel") is True:
                    yield False
                    return
                if flags.get("pause") is True:
                    try:
                        tracker.mark_paused(task_id)
                    except Exception as exc:
                        self.last_progress_error = (
                            "mark paused failed: "
                            + _exc_note(exc))
                    self._sleep(0.05)
                    continue
                if self._surface_lock.acquire(timeout=0.1):
                    break
                if not _queued_noted:
                    # Concurrent work is visible work: the
                    # second task's card says queued behind
                    # the first, not planning forever.
                    _queued_noted = True
                    self._emit(
                        "note", "Queued behind another task",
                        state="queued")
            try:
                yield True
            finally:
                # Drop this task's cancel predicate with the
                # lock: a stale binding would let a finished
                # task's flags cancel later direct surface work.
                setter = getattr(
                    self.surface, "set_cancel_check", None)
                if callable(setter):
                    try:
                        setter(None)
                    except Exception as exc:
                        # Stale predicate: a finished task's
                        # flags could cancel later work.
                        self.last_cancel_check_error = (
                            "cancel check clear failed: "
                            + _exc_note(exc))
                        log.warning(
                            "%s",
                            self.last_cancel_check_error)
                self._surface_lock.release()
        return slot()

    def _kill_wins(self, goal, result: TaskResult) -> TaskResult:
        """Terminal killed state wins over a result that finished
        after the kill landed (final step verified, then kill):
        never report done/denied/waiting for a killed run."""
        if self.kill.tripped and result.status != "killed":
            return TaskResult(
                goal, False, list(result.steps or []),
                status="killed", detail="kill switch tripped",
                via_routine=result.via_routine,
                final_text=result.final_text,
                task_id=result.task_id)
        return result

    def _run_gated(self, goal, toggle, steps, *, lane, replan,
                   preapproved=False) -> TaskResult:
        preapproved = preapproved is True
        if self.kill.tripped:
            result = TaskResult(goal, False, status="killed",
                                detail="kill switch tripped")
            self._finish_progress(result)
            return result
        decision = self.gate.check(toggle, f"operator:{goal}")
        if preapproved and _gate_needs(decision):
            decision = type(decision)(
                True, False, getattr(decision, 'notify', False) is True,
                "exact approval granted in inbox", toggle)
        if not _gate_allowed(decision):
            if self.kill.tripped:
                result = TaskResult(
                    goal, False, status="killed",
                    detail="kill switch tripped")
                self._finish_progress(result)
                return result
            status = ("needs_approval" if _gate_needs(decision)
                      else "denied")
            self._orb("waiting" if _gate_needs(decision) else "idle")
            if _gate_needs(decision):
                self._emit("waiting_approval",
                           detail=_gate_reason(decision))
                self._cursor_status("approval", "Needs you")
            else:
                self._emit("task_error", error=_gate_reason(decision),
                           state="denied")
            return TaskResult(goal, False, status=status,
                              detail=_gate_reason(decision))
        # Consequential goal/step gate independent of caller toggle.
        _gate_steps = list(steps or [])
        if steps is None and self.routines is not None:
            # A learned routine is steps too: replaying a checkout
            # routine must hit the same payment gate as spelling
            # the steps out.
            _routine = self.routines.get(goal)
            if _routine is not None:
                _gate_steps = list(_routine.steps)
        # Typed content is private and is not a label: gate on
        # action/target only, never send step.text to the gate.
        _steps_text = " ".join(
            f"{st.action} {st.target}" for st in _gate_steps)
        if _payment_search(goal) or \
                _payment_search(_steps_text):
            pay = self.gate.check(
                "shopping_payments",
                "operator-step:consequential")
            if preapproved and toggle == "shopping_payments" \
                    and _gate_needs(pay):
                pay = type(pay)(True, False, getattr(pay, 'notify', False) is True,
                                "exact approval granted in inbox",
                                "shopping_payments")
            if not _gate_allowed(pay):
                if self.kill.tripped:
                    result = TaskResult(
                        goal, False, status="killed",
                        detail="kill switch tripped")
                    self._finish_progress(result)
                    return result
                if _gate_needs(pay):
                    self._emit(
                        "waiting_approval",
                        detail="Consequential step needs exact "
                               "approval")
                    self._cursor_status("approval", "Needs you")
                else:
                    self._emit("task_error", error=_gate_reason(pay),
                               state="denied")
                return TaskResult(
                    goal, False,
                    status=("needs_approval" if _gate_needs(pay)
                            else "denied"),
                    detail="consequential step needs exact approval: "
                           + _gate_reason(pay))
        if self.kill.tripped:
            result = TaskResult(goal, False, status="killed",
                                detail="kill switch tripped")
            self._finish_progress(result)
            return result
        with self._surface_slot(steps) as acquired:
            if not acquired:
                result = TaskResult(
                    goal, False, status="killed",
                    detail="cancelled by user")
                self._finish_progress(result)
                return result
            if self.kill.tripped:
                result = TaskResult(goal, False, status="killed",
                                    detail="kill switch tripped")
                self._finish_progress(result)
                return result
            decision = self.gate.check(toggle, f"operator:{goal}")
            if preapproved and _gate_needs(decision):
                decision = type(decision)(
                    True, False, getattr(decision, 'notify', False) is True,
                    "exact approval granted in inbox", toggle)
            if not _gate_allowed(decision):
                status = ("needs_approval" if _gate_needs(decision)
                          else "denied")
                result = self._kill_wins(goal, TaskResult(
                    goal, False, status=status,
                    detail=_gate_reason(decision)))
                self._finish_progress(result)
                return result
            try:
                result = self._run_locked(goal, toggle, steps,
                                          replan, lane)
            except Exception as exc:
                # Observe/act/verify failures on a real surface
                # (dead CDP page, UIA timeout, app vanished) are
                # task failures with evidence, never exceptions
                # escaping to the API layer as a bare 500.
                log.exception("operator run failed for %r",
                          _goal_log(goal))
                result = TaskResult(
                    goal, False, status="failed",
                    detail=_exc_note(exc))
            result = self._kill_wins(goal, result)
            self._finish_progress(result)
            return result

    def _finish_progress(self, result: TaskResult) -> None:
        if result._honest_ok():
            # Every step's evidence, not just the last: a
            # multi-open that brought three apps forward must
            # say so for all three, not only the final one.
            parts = []
            for step_result in result.steps or []:
                text = str(step_result.evidence or "").strip()
                if text and text not in parts:
                    parts.append(text)
            evidence = _redact_cap("; ".join(parts), 1200)
            self._emit("task_done", detail="Done",
                       evidence=evidence, verified=True)
            self._cursor_status("success", "Done")
        elif result.status == "needs_approval":
            self._emit("waiting_approval",
                       detail=result.detail or
                       "Waiting for your approval")
            self._cursor_status("approval", "Needs you")
        elif result.status == "unverified":
            self._emit("task_done",
                       detail=result.detail or "not verified",
                       verified=False)
            self._cursor_status("blocked", "Not verified")
        elif result.status == "needs_choice":
            self._emit("blocked",
                       detail=result.detail or
                       "Which one did you mean?")
            self._cursor_status("blocked", "Needs you")
        elif result.status == "denied":
            self._emit("task_error",
                       error=result.detail or "not allowed",
                       state="denied")
        elif result.status == "killed":
            self._emit("task_error",
                       error=result.detail or "stopped",
                       state="killed")
            self._cursor_status("error", "Stopped")
        else:
            self._emit("task_error",
                       error=result.detail or "task failed")
            # Name the failed action: a bare "Problem" tells
            # the user (and any observer) nothing about what
            # was being attempted when it failed.
            _action = getattr(self._ctx, "step_action", "")
            _label = "Problem"
            if _action:
                try:
                    _label = "Problem: " + self._step_label(
                        SimpleNamespace(
                            action=_action,
                            target=getattr(self._ctx,
                                           "step_target", ""),
                            text="", expect=""))
                except Exception as exc:
                    self.last_cursor_error = (
                        "failure label resolution failed: "
                        + _exc_note(exc))
            self._cursor_status("error", _label[:72])

    def _run_locked(self, goal, toggle, steps, replan,
                    lane="foreground") -> TaskResult:
        self._orb("acting")
        self._emit("task_started")
        # Background work is visible work: register it so orb/status
        # can show background-busy instead of pretending idle.
        _bg_key = ""
        _bg_registered = False
        _bg_begun = False
        try:
            if lane == "background":
                _bg_key = "bg-" + hashlib.sha256(
                    goal.encode("utf-8")).hexdigest()[:16] \
                    + f":{threading.get_ident()}"
                # Registration is bookkeeping: its failure must
                # neither crash the task nor leak a busy entry
                # (the finally below unregisters what registered).
                register = getattr(
                    self.lane_router, "register_background", None)
                if register is None:
                    _bg_registered = True  # no registry to collide
                else:
                    try:
                        # False = duplicate/full: that entry is
                        # another task's identity. Never begin
                        # over it, and never unregister it in
                        # the finally below (hiding live work).
                        _bg_registered = register(
                            _bg_key, _goal_log(goal)) is True
                    except Exception as exc:
                        self.last_progress_error = (
                            "background register failed: "
                            + _exc_note(exc))
                if _bg_registered \
                        and self.background_session is not None:
                    try:
                        _bg_begun = self.background_session.begin(
                            _bg_key, _goal_log(goal)) is True
                    except Exception as exc:
                        self.last_progress_error = (
                            "background session begin failed: "
                            + _exc_note(exc))
            try:
                routine = self.routines.get(goal) \
                    if self.routines else None
            except Exception as exc:
                self.last_routine_error = (
                    "routine lookup failed: " + _exc_note(exc))
                routine = None
            completed = []
            if steps is None and routine is not None:
                _routine_steps, _routine_error = _validate_steps(
                    getattr(routine, "steps", None))
                if _routine_error or not _routine_steps:
                    return TaskResult(
                        goal, False, status="unverified",
                        detail="learned routine is malformed; "
                               "nothing was executed")
                result = self._execute(goal, _routine_steps, replan,
                                       toggle=toggle, lane=lane)
                result.via_routine = True
                self._ctx.via_routine = True
                if self.routines and not self.kill.tripped:
                    try:
                        self.routines.mark(goal, success=result.ok is True)
                    except Exception as exc:
                        # Bookkeeping must not turn a verified
                        # replay into a failed task.
                        self.last_routine_error = (
                            "routine mark failed: "
                            + _exc_note(exc))
                if result.ok is True:
                    return result
                # Layout changed: routine invalidated by mark() after
                # repeated failure; fall through to fresh planning now.
                if replan is None:
                    return result
                steps = None
                completed = [(r.step.action, r.step.target,
                              r.step.text, r.step.expect)
                             for r in result.steps if r.ok is True]
            if steps is not None and len(steps) == 0:
                return TaskResult(
                    goal, False, status="unverified",
                    detail="planner returned no steps for this "
                           "goal; nothing was executed")
            if steps is None:
                if replan is None:
                    return TaskResult(
                        goal, False, status="unverified",
                        detail="no routine or planner steps for "
                               "this goal; nothing was executed")
                try:
                    obs = self.surface.observe()
                except Exception as exc:
                    if self._is_cancelled_exc(exc):
                        raise
                    # Planner receives an explicitly
                    # unavailable observation, never an
                    # empty desktop it could plan clicks on
                    # as if verified empty.
                    self.last_observe_error = (
                        "pre-plan observe failed: "
                        + _exc_note(exc))
                    obs = Observation("desktop", "", "", (), "",
                                      source="observe-unavailable")
                steps = replan(goal, obs)
                steps, _steps_error = _validate_steps(steps)
                if _steps_error:
                    return TaskResult(
                        goal, False, status="unverified",
                        detail=_steps_error
                        + "; nothing was executed")
                if not steps:
                    return TaskResult(
                        goal, False, status="unverified",
                        detail="planner returned no steps for "
                               "this goal; nothing was executed")
            if completed:
                steps = [st for st in steps
                         if (st.action, st.target, st.text,
                             st.expect) not in completed]
            result = self._execute(goal, steps, replan,
                                   toggle=toggle, lane=lane)
            if result.ok is True and not self.kill.tripped \
                    and self.routines is not None:
                # Learning the routine is bookkeeping: a store
                # failure must not turn a verified task into a
                # 500. Optional steps that were skipped are not
                # learned as required steps.
                try:
                    recorded = [RoutineStep(
                        action=s.step.action, target=s.step.target,
                        text=s.step.text, expect=s.step.expect,
                        layout_hash=s.step.layout_hash,
                        exact=_flag(s.step, "exact"),
                        preserve_draft=_flag(
                            s.step, "preserve_draft"),
                        selector=getattr(s.step, "selector", ""),
                        aria_label=getattr(
                            s.step, "aria_label", ""),
                        allow_submit_keys=_flag(
                            s.step, "allow_submit_keys"),
                        optional=_flag(s.step, "optional"))
                        for s in result.steps if s.ok is True
                        or not _flag(s.step, "optional")]
                    if recorded:  # all-optional success learns nothing
                        self.routines.record(goal, toggle, recorded)
                except Exception as exc:
                    self.last_routine_error = (
                        "routine record failed: "
                        + _exc_note(exc))
                    log.exception("routine record failed for %r",
                                  _goal_log(goal))
            return result
        finally:
            if _bg_registered:
                # Cleanup failures must not mask the result
                # or leave the lane reading busy/idle wrongly
                # without a diagnostic.
                unregister = getattr(
                    self.lane_router, "unregister_background", None)
                if unregister is not None:
                    try:
                        unregister(_bg_key)
                    except Exception as exc:
                        self.last_progress_error = (
                            "background unregister failed: "
                            + _exc_note(exc))
                if _bg_begun and self.background_session is not None:
                    try:
                        self.background_session.end(_bg_key)
                    except Exception as exc:
                        self.last_progress_error = (
                            "background session end failed: "
                            + _exc_note(exc))
            self._orb("idle")

    # -- execution ---------------------------------------------------------
    def _execute(self, goal: str, steps: List[RoutineStep],
                 replan, *, toggle: str = "browser",
                 lane: str = "foreground") -> TaskResult:
        steps, _steps_error = _validate_steps(steps)
        if _steps_error or steps is None:
            return TaskResult(
                goal, False, status="unverified",
                detail=(_steps_error or "no steps")
                + "; nothing was executed")
        self._obs_cache = None  # never reuse across tasks
        results: List[StepResult] = []
        completed = []
        depth = getattr(self._ctx, "depth", 0)
        if depth == 0:
            self._emit("plan_ready", [
                {"action": st.action, "target": st.target,
                 "label": self._step_label(st),
                 "typed_chars": len(st.text or "")
                 if st.action == "type" else None}
                for st in steps], total_known=True)
        self._ctx.depth = depth + 1
        try:
            return self._execute_inner(
                goal, steps, replan, toggle=toggle, lane=lane,
                results=results, completed=completed, depth=depth)
        finally:
            self._ctx.depth = depth

    def _execute_inner(self, goal, steps, replan, *, toggle, lane,
                       results, completed, depth) -> TaskResult:
        final_text = ""
        for index, step in enumerate(steps):
            if self._control_check() == "cancel":
                return TaskResult(
                    goal, False, results, status="killed",
                    detail="cancelled by user")
            # Toggle revocation mid-task stops the next step. Lane
            # and toggle travel as parameters, never instance state:
            # a second run() queueing on the surface lock must not
            # rewrite the lane/toggle of the task already running.
            decision = self.gate.check(toggle, "operator:step")
            if getattr(self._ctx, "preapproved", False) is True \
                    and _gate_needs(decision):
                decision = type(decision)(
                    True, False, getattr(decision, 'notify', False) is True,
                    "exact approval granted in inbox", toggle)
            if not _gate_allowed(decision):
                return TaskResult(
                    goal, False, results,
                    status=("needs_approval"
                            if _gate_needs(decision) else "denied"),
                    detail=_gate_reason(decision))
            if self.kill.tripped:
                self._orb("error")
                return TaskResult(goal, False, results, status="killed",
                                  detail="kill switch tripped")
            if depth == 0:
                self._ctx.step_index = index
                self._ctx.step_action = step.action
                self._ctx.step_target = step.target
                self._emit("step_started", index, action=step.action,
                           target=step.target,
                           label=self._step_label(step),
                           typed_chars=len(step.text or "")
                           if step.action == "type" else None)
            try:
                result, final_text = self._step(
                    step, replan, goal, completed=completed,
                    toggle=toggle, lane=lane)
            except Exception as exc:
                if self._is_cancelled_exc(exc):
                    return TaskResult(
                        goal, False, results, status="killed",
                        detail="cancelled by user")
                raise
            results.append(result)
            if depth == 0 and result.ok:
                self._cursor_anchored_result(step)
            if depth == 0:
                if result.ok:
                    self._emit("step_done", index,
                               evidence=result.evidence,
                               delivery=result.delivery,
                               effect=result.effect)
                elif _flag(step, "optional"):
                    self._emit("step_skipped", index,
                               evidence=result.evidence)
                else:
                    self._emit("step_failed", index,
                               evidence=result.evidence)
            if result.ok:
                completed.append((step.action, step.target,
                                  step.text, step.expect))
                # Multi-open: each requested app is brought
                # forward sequentially and left there briefly,
                # so the user actually sees each one arrive
                # (and an independent observer can attribute
                # each foreground transition) instead of three
                # windows blinking past inside one poll.  Only
                # between open steps of the same command.
                if step.action == "open" and depth == 0 and \
                        index + 1 < len(steps) and \
                        steps[index + 1].action == "open" and \
                        sum(1 for st in steps
                            if st.action == "open") > 1:
                    # Deliberate visible pacing (see above),
                    # via the injectable sleeper so tests and
                    # cancellation-aware sleepers are honoured.
                    self._sleep(0.7)
            if not result.ok and _flag(step, "optional"):
                continue
            if not result.ok:
                return TaskResult(
                    goal, False, results,
                    status=(result.status or "failed"),
                    detail=result.evidence, final_text=final_text)
        if self.kill.tripped:
            return TaskResult(
                goal, False, results, status="killed",
                detail="kill switch tripped",
                final_text=final_text)
        return TaskResult(goal, True, results, final_text=final_text)

    def _observe(self, *, fresh: bool = False):
        if self._obs_cache is not None and not fresh:
            obs, self._obs_cache = self._obs_cache, None
            return obs
        self.observe_count += 1
        return self.surface.observe()

    def _step(self, step: RoutineStep, replan, goal: str, completed=None,
              *, toggle: str = "browser", lane: str = "foreground"):
        """Observation-bound step with verification and repair."""
        _t0 = time.monotonic()
        result, final = self._step_inner(
            step, replan, goal, completed, toggle=toggle, lane=lane)
        result.timing_ms = (time.monotonic() - _t0) * 1000.0
        if not result.delivery:
            result.delivery = (
                "cdp_dom" if lane == "background"
                and self._surface_is_browser() else
                "background" if lane == "background" else "foreground")
        if not result.effect:
            result.effect = "confirmed" if result.ok else "none"
        if lane == "background" and not result.ok \
                and result.effect == "unconfirmed" \
                and not result.escalation:
            result.escalation = "foreground"
        return result, final

    def _surface_is_browser(self) -> bool:
        """Production surface is a composite (Chrome + desktop);
        background eligibility depends on which hand is active."""
        name = getattr(self.surface, "name", "")
        if name == "browser":
            return True
        if name == "composite":
            browser = getattr(self.surface, "browser", None)
            active = getattr(self.surface, "_active", None)
            return browser is not None and active is browser
        return False


    def _recover_dialogs(self, step, goal: str):
        """General modal recovery after a step failure: classify
        blocking dialogs, safely dismiss/repair the recoverable
        ones (verified gone) so the retry can continue, and
        surface consequential/security/ambiguous ones as a
        human-lane record.  Returns the recovery dict or None.
        Only on failure -- scanning every step would tax UIA."""
        if step.action in ("media", "volume", "brightness",
                           "wait", "read", "screenshot"):
            # OS-level transport / passive steps are not blocked
            # by a desktop modal a scan could clear; scanning
            # (plus screenshot OCR) after a media failure only
            # turned a fast failure into a long stall.
            return None
        recover = getattr(self.surface, "recover_dialogs", None)
        if recover is None:
            return None
        try:
            keep_path = (step.target if step.action in (
                "write_file", "close_reopen_file",
                "close_file_tab") else "")
            result = recover(
                goal=goal, purpose=step.action,
                keep_path=keep_path,
                allow_screenshot=True,
                allow_retry=step.action not in _NON_IDEMPOTENT,
                # File steps: only the exact editor host can
                # block them; a broader scan after an
                # inconclusive host scan was the T10 stall.
                targeted_only=bool(keep_path),
                budget_s=5.0 if keep_path else 8.0)
        except Exception as exc:
            if self._is_cancelled_exc(exc):
                raise
            log.exception("dialog recovery failed")
            self.last_dialog_recovery_error = (
                "dialog recovery failed: " + _exc_note(exc))
            # Distinct from "no dialogs found": recovery
            # state is unknown, and retry evidence must
            # not read as a clean scan.
            return {"recovered": [], "human_lane": [],
                    "ok": False,
                    "error": self.last_dialog_recovery_error}
        if not isinstance(result, dict):
            self.last_dialog_recovery_error = (
                "dialog recovery returned malformed result")
            return {"recovered": [], "human_lane": [],
                    "ok": False,
                    "error": self.last_dialog_recovery_error}
        def entries(key):
            raw = result.get(key)
            if not isinstance(raw, (list, tuple)):
                return []
            return [e for e in raw[:20]
                    if isinstance(e, dict)]
        recovered = entries("recovered")
        human_lane = entries("human_lane")
        result = dict(result)
        result["recovered"] = recovered
        result["human_lane"] = human_lane
        if recovered or human_lane:
            self._emit(
                "dialog_recovery",
                getattr(self._ctx, "step_index", 0),
                recovered=[{
                    "kind": _redact_cap(e.get("kind"), 64),
                    "button": _redact_cap(e.get("button"), 200),
                    "title": _redact_cap(e.get("title"), 200),
                    "verified_gone":
                        e.get("verified_gone") is True,
                } for e in recovered],
                human_lane=[{
                    "kind": _redact_cap(e.get("kind"), 64),
                    "title": _redact_cap(e.get("title"), 200),
                    "reason": _redact_cap(e.get("reason"), 500),
                    "safe_dismiss": _redact_cap(
                        e.get("safe_dismiss"), 200),
                } for e in human_lane])
        return result

    def _dialog_human_lane(self, step, attempt, recovery):
        """StepResult for a dialog that needs the user, or None."""
        human = recovery.get("human_lane") \
            if isinstance(recovery, dict) else None
        if not isinstance(human, (list, tuple)) or not human \
                or not isinstance(human[0], dict):
            return None
        first = human[0]
        detail = _redact_cap(
            f"a {_redact_cap(first.get('kind'), 64) or 'dialog'} "
            f"dialog needs you: "
            f"{_redact_cap(first.get('title'), 200)} "
            f"({_redact_cap(first.get('reason'), 500) or 'human lane'}); "
            "nothing was clicked on it", 1000)
        self._emit("waiting_approval",
                   getattr(self._ctx, "step_index", 0),
                   detail=detail)
        self._cursor_status("approval", "Needs you")
        return StepResult(step, False, detail, attempt,
                          effect="none", escalation="ask",
                          status="needs_approval")

    def _step_inner(self, step: RoutineStep, replan, goal: str,
                    completed=None, *, toggle: str = "browser",
                    lane: str = "foreground"):
        if lane == "background":
            kind = ("cdp_input" if self._surface_is_browser()
                    and step.action in ("open", "click", "type", "key")
                    else "read_tree" if step.action in (
                        "read", "screenshot", "scroll", "wait",
                        "media", "volume", "brightness")
                    else "send_input")
            decision = self.lane_router.route(kind)
            if decision.lane != "background":
                return StepResult(
                    step, False,
                    "background_unavailable: " + _redact_cap(
                        getattr(decision, "reason", ""), 500),
                    1, delivery="none", effect="none",
                    escalation="foreground"), ""
        _step_text = f"{step.action} {step.target}"
        # paint_draw text is a drawing spec (the words drawn on
        # the canvas); "write SEND" is ink, not a send action.
        # video_edit text is an edit spec JSON: "delete the
        # first part" is a timeline edit inside the user's own
        # new project, and a filename containing "order" is not
        # a purchase. Pro/paid assets are refused by the
        # routine itself, before any click.
        # Frozen gates (overlay59, classifier v13): label-aware
        # classification of the step itself. Detail text (typed
        # content, drawing/edit specs) is evidence for exclusion,
        # never a label source, which removes the typed-content
        # over-gating of the regex block below while catching
        # commit/danger labels, secret fields, bundled defaults,
        # add-on selection and opaque selectors generally.
        from friday.safety.frozen_gates import (
            PlannedAction, classify_v13, scope_from_goal)
        _frozen_kind = (
            "canvas" if step.action in ("paint_draw", "video_edit")
            else "file" if step.action in (
                "write_file", "close_reopen_file", "close_file_tab")
            else "media" if step.action in (
                "media", "volume", "brightness")
            else "ui")
        _frozen = classify_v13(
            PlannedAction(verb=step.action, target=step.target or "",
                          detail=step.text or "",
                          selector=getattr(step, "selector", "") or "",
                          aria_label=getattr(step, "aria_label", "")
                          or "",
                          kind=_frozen_kind),
            scope_from_goal(goal))
        if step.action != "video_edit" and (
                getattr(_frozen, 'allowed', False) is not True
                or _payment_search(_step_text) or (
                    step.action != "paint_draw"
                    and _consequential_search(_step_text))):
            _gate_toggle = ("shopping_payments"
                            if _payment_search(_step_text)
                            or _frozen.reason_code.value in (
                                "commit_head", "danger_label")
                            and _payment_search(
                                f"{step.action} {step.target}")
                            else toggle)
            pay = self.gate.check(
                _gate_toggle,
                f"operator-step:{step.action} {step.target}")
            _exact = getattr(self._ctx, "preapproved", False) is True \
                and _gate_toggle == toggle
            if _exact and _gate_needs(pay):
                pay = type(pay)(True, False, getattr(pay, 'notify', False) is True,
                                "exact approval granted in inbox",
                                _gate_toggle)
            if getattr(_frozen, 'allowed', False) is not True and not _exact \
                    and not getattr(pay, "rule_id", ""):
                # Frozen ASK (commit/danger label, secret or
                # personal field, bundled defaults, add-on,
                # opaque selector) is an exact-approval demand.
                # A FREE/NOTIFY preset clearing the toggle gate
                # must not silently clear it: only the exact
                # approval for this goal or an explicit standing
                # rule (rule_id) may.
                pay = type(pay)(
                    False, True, False,
                    "frozen gate needs exact approval "
                    f"({_frozen.reason_code.value})",
                    _gate_toggle)
            if not _gate_allowed(pay):
                self._emit("waiting_approval",
                           detail="Needs exact approval")
                self._cursor_status("approval", "Needs you")
                return StepResult(
                    step, False,
                    "needs exact approval: " + _gate_reason(pay), 1,
                    effect="none", escalation="ask",
                    status="needs_approval"), ""
        # Zero focus/cursor theft is enforced, not just described:
        # a wired FocusGuard snapshots around a background step and
        # a violation fails the step even if the action verified.
        _focus_before = None
        _focus_wired = lane == "background" \
            and self.focus_guard is not None \
            and callable(getattr(self.focus_guard,
                                 "snapshot_fn", None))
        if _focus_wired:
            try:
                _focus_before = self.focus_guard.snapshot()
            except Exception as exc:
                self.last_cursor_error = (
                    "focus snapshot failed: " + _exc_note(exc))
                _focus_before = None
        last_evidence = ""
        submit_key = ""
        submit_reserved = False
        # Transport steps get one attempt: repeating next/previous
        # skips again, and repeating a failed pause/play after a
        # bounded GSMTC timeout only multiplies the stall.  The
        # read-back evidence already says what actually happened.
        # Deterministic file routines also get one attempt: they
        # already dismiss modals before/during/after, verify
        # conclusively and fail honestly inside their own
        # budgets, so an executor retry (plus a full dialog
        # recovery + OCR between attempts) only re-ran the same
        # modal-blocked close/reopen until the 180s harness
        # timeout instead of surfacing the honest error.
        _attempts = 1 if step.action in (
            "media", "volume", "brightness", "write_file",
            "close_reopen_file", "close_file_tab") \
            else self.max_attempts
        for attempt in range(1, _attempts + 1):
            if attempt > 1:
                self._emit("step_started",
                           getattr(self._ctx, "step_index", 0),
                           action=step.action, target=step.target,
                           label=self._step_label(step),
                           attempt=attempt)
            if self.kill.tripped or \
                    self._control_check() == "cancel":
                return StepResult(step, False, "killed", attempt,
                                  status="killed"), ""
            self._install_cancel_check(step)
            # Fresh eyes, always -- but a just-verified after-obs
            # from the previous step IS fresh (same surface, no
            # action since), so reuse it instead of re-snapshotting.
            # Evidence actions (app open/media/volume/brightness)
            # carry their own read-back and skip the snapshot
            # entirely: it was seconds of UIA tree-walking per
            # attempt, and an observe exception here used to
            # escape the step and become an HTTP 500 with stuck
            # progress. Media reuses a cached observation when
            # one exists so the media-key fallback can still
            # verify by observed surface change, without paying
            # for a fresh snapshot.
            if _is_evidence_action(step):
                if step.action == "media" \
                        and self._obs_cache is not None:
                    before = self._observe()
                else:
                    before = Observation(
                        getattr(self.surface, "name", "desktop"),
                        "", "", (), "", source="evidence-action")
            else:
                try:
                    before = self._observe(fresh=attempt > 1)
                except Exception as exc:
                    if self._is_cancelled_exc(exc):
                        return StepResult(
                            step, False, "cancelled by user",
                            attempt, status="killed"), ""
                    if step.action == "open":
                        # An open can proceed blind and verify on
                        # the after-observation; a dead before-
                        # observation must not block the launch.
                        self.last_observe_error = (
                            "observe failed before open: "
                            + _exc_note(exc))
                        before = Observation(
                            surface=getattr(self.surface, "name",
                                            "desktop"),
                            source="observe-unavailable")
                    elif attempt < _attempts:
                        last_evidence = (
                            f"observe failed before {step.action}: "
                            + _exc_note(exc))
                        self._emit(
                            "step_failed",
                            getattr(self._ctx, "step_index", 0),
                            evidence=last_evidence,
                            will_retry=True)
                        self._sleep(self.pace)
                        continue
                    else:
                        return StepResult(
                            step, False,
                            f"observe failed before {step.action}: "
                            + _exc_note(exc),
                            attempt), ""
            # Only identity steps are layout-fenced on replay;
            # fencing an open/key step makes a slow launch fail
            # its own retry ("layout changed" because the app
            # arrived between attempts), and optional dialog
            # steps must be free to not appear.
            if step.action in ("click", "type") and \
                    not _flag(step, "optional") and \
                    step.layout_hash and \
                    before.source not in ("evidence-action",
                                          "observe-unavailable") and \
                    step.layout_hash != before.layout_hash:
                # Layout changed since routine was learned: do not
                # blindly replay; fail so re-plan/invalidation runs.
                last_evidence = (
                    "layout changed since routine was learned "
                    f"({step.layout_hash} != {before.layout_hash}); "
                    "re-plan required")
                if attempt == _attempts:
                    break
                self._sleep(self.pace)
                continue
            if not step.layout_hash and step.action in (
                    "click", "type") and \
                    before.source not in ("evidence-action",
                                          "observe-unavailable"):
                step.layout_hash = before.layout_hash
            if step.action in ("click", "key") and \
                    _submit_search(_step_text):
                submit_key = self.submit_guard.key_for(
                    goal, step, getattr(before, "url", ""))
                # Atomic reserve, not check-then-record: two
                # operators sharing the guard cannot both pass.
                allowed, state = self.submit_guard.reserve(
                    submit_key)
                submit_reserved = allowed
                if not allowed:
                    return StepResult(
                        step, False,
                        f"double-submit guard: identical submission "
                        f"already {state} within the last "
                        f"{self.submit_guard.ttl_s / 60:g} minutes "
                        f"(idempotency key {submit_key}); an "
                        "identical repeat (same message/form) is "
                        "refused inside that window so it cannot "
                        "duplicate -- verify the result, change the "
                        "text, or wait for the window to expire",
                        attempt), ""
            try:
                output = self._act(step, before, fuzzy=attempt > 1)
            except LookupError as exc:
                # Resolution failure: the submit never acted, so
                # the reservation is released for a legit retry.
                if submit_reserved:
                    self.submit_guard.release(submit_key)
                    submit_reserved = False
                if str(exc).startswith("ambiguous"):
                    # Deterministic ambiguity: retrying the same
                    # layout cannot resolve it and only adds pace
                    # latency. Ask with scored candidates instead
                    # (localdive confidence-floor shape); never
                    # auto-click a guess.
                    cands = tuple(before.candidates(step.target)) \
                        if hasattr(before, "candidates") else ()
                    return StepResult(
                        step, False, exc_note(exc), attempt,
                        effect="none", escalation="ask",
                        status="needs_choice",
                        candidates=cands), ""
                last_evidence = _exc_note(exc)
                # Unknown-UI research: grounding failed on every
                # attempt. One docs round; act once ONLY on a
                # candidate label present on the live screen.
                # Identity/submit/payment steps never research.
                if attempt == _attempts and \
                        self.unknown_ui_hook is not None and \
                        step.action in ("click", "type") and \
                        not _flag(step, "exact") and \
                        not _submit_search(_step_text) and \
                        not _payment_search(_step_text):
                    try:
                        found = self.unknown_ui_hook.lookup(
                            title=getattr(before, "title", ""),
                            process=getattr(before, "process", ""),
                            layout_hash=getattr(
                                before, "layout_hash", ""),
                            action=step.action, target=step.target,
                            labels_seen=[e.label for e in
                                         before.elements])
                    except Exception as hook_exc:
                        found = None
                        last_evidence += (
                            f"; unknown-UI hook failed: {_exc_note(hook_exc)}")
                    candidate = getattr(found, "candidate", "") \
                        if found is not None else ""
                    if not isinstance(candidate, str) \
                            or len(candidate) > 500:
                        candidate = ""
                    if candidate and (
                            _payment_search(candidate)
                            or _consequential_search(
                                candidate)
                            or _submit_search(candidate)):
                        # A researched label is still a label:
                        # consequential candidates need the
                        # same exact approval as a planned one.
                        last_evidence += (
                            "; researched candidate is "
                            "consequential and was not acted on "
                            "without exact approval")
                        candidate = ""
                    if found is not None:
                        if candidate:
                            import copy as _copy
                            alt = _copy.copy(step)
                            alt.target = candidate
                            alt.selector = ""
                            alt.layout_hash = ""
                            try:
                                output = self._act(
                                    alt, before, fuzzy=False)
                                _after, ok, evidence = \
                                    self._observe_and_verify(
                                        alt, before, output)
                                if ok:
                                    return (StepResult(
                                        step, True,
                                        evidence + "; via unknown-UI"
                                        f" research candidate "
                                        f"{candidate!r} "
                                        "(sources: " + (
                                            ", ".join(
                                                _redact_cap(x, 200)
                                                for x in
                                                found.sources[:5]
                                                if isinstance(x, str))
                                            if isinstance(
                                                getattr(found,
                                                        "sources",
                                                        None),
                                                (list, tuple))
                                            else "cache") + ")",
                                        attempt, repaired=True), "")
                                last_evidence = evidence
                            except Exception as alt_exc:
                                last_evidence = (
                                    f"researched candidate "
                                    f"{found.candidate!r} failed: "
                                    + _exc_note(alt_exc))
                        elif isinstance(
                                getattr(found, "note", ""), str) \
                                and found.note:
                            suggestion = getattr(
                                found, "suggestion", "")
                            last_evidence += "; " + _redact_cap(
                                found.note, 1000) + (
                                f"; docs suggest "
                                f"{_redact_cap(suggestion, 200)!r} "
                                "(not on screen, not clicked)"
                                if isinstance(suggestion, str)
                                and suggestion else "")
                recovery = self._recover_dialogs(step, goal)
                human = self._dialog_human_lane(
                    step, attempt, recovery)
                if human is not None:
                    return human, ""
                if attempt < _attempts:
                    self._emit(
                        "step_failed",
                        getattr(self._ctx, "step_index", 0),
                        evidence=last_evidence, will_retry=True)
                self._sleep(self.pace)
                continue
            except Exception as exc:              # surface hiccup = repair
                if submit_reserved:
                    # Acted (or may have) then dropped: record
                    # unverified and never retry the identical
                    # submit -- it may already have landed.
                    self.submit_guard.record(
                        submit_key, "submitted_unverified")
                    submit_reserved = False
                    if self._is_cancelled_exc(exc):
                        return StepResult(
                            step, False, "cancelled by user",
                            attempt, effect="unconfirmed",
                            status="killed"), ""
                    return StepResult(
                        step, False,
                        _exc_note(exc) + "; not retried: submit "
                        "may already have landed (double-submit "
                        "guard armed)", attempt,
                        effect="unconfirmed",
                        escalation="ask"), ""
                if self._is_cancelled_exc(exc):
                    # Cancel confirmed from inside the routine:
                    # terminal killed, no recovery scan, no retry.
                    return StepResult(
                        step, False, "cancelled by user", attempt,
                        effect="none", status="killed"), ""
                last_evidence = _exc_note(exc)
                if getattr(exc, "retryable", True) is False:
                    # App not installed / launch refused / playback
                    # unverifiable: retrying the identical action
                    # only burns time (and relaunches the app).
                    log.warning("step %s %r failed (non-retryable): %s",
                                step.action, _goal_log(step.target),
                                exc_note(exc))
                    return StepResult(
                        step, False, last_evidence, attempt,
                        effect="none"), ""
                if step.action in _NON_IDEMPOTENT and not (
                        getattr(exc, "retryable", None) is True
                        and getattr(exc, "acted", None) is False):
                    # Landed-unknown: a surface exception after
                    # a click/key/type may mean it already took
                    # effect.  Only an explicit not-acted proof
                    # may retry; anything else is unconfirmed.
                    return StepResult(
                        step, False,
                        last_evidence + "; not retried: action "
                        "may already have landed", attempt,
                        effect="unconfirmed",
                        escalation=("foreground"
                                    if lane == "background"
                                    else "ask")), ""
                recovery = self._recover_dialogs(step, goal)
                human = self._dialog_human_lane(
                    step, attempt, recovery)
                if human is not None:
                    return human, ""
                if attempt < _attempts:
                    self._emit(
                        "step_failed",
                        getattr(self._ctx, "step_index", 0),
                        evidence=last_evidence, will_retry=True)
                self._sleep(self.pace)
                continue
            self._emit("step_verifying",
                       getattr(self._ctx, "step_index", 0))
            try:
                after, ok, evidence = self._observe_and_verify(
                    step, before, output)
            except Exception as exc:
                if submit_reserved:
                    self.submit_guard.record(
                        submit_key, "submitted_unverified")
                    submit_reserved = False
                if self._is_cancelled_exc(exc):
                    return StepResult(
                        step, False, "cancelled by user", attempt,
                        effect="unconfirmed",
                        status="killed"), ""
                # Acted, but verification itself blew up: report
                # honestly instead of escaping as a 500.
                # Non-idempotent actions are not retried (they may
                # already have taken effect); idempotent ones get
                # the normal repair attempts.
                log.exception("verify failed for step %s %r",
                              step.action, _goal_log(step.target))
                evidence = (
                    "acted but verification failed: "
                    + _exc_note(exc))
                if step.action in _NON_IDEMPOTENT:
                    return StepResult(
                        step, False,
                        evidence + "; not retried: action may "
                        "already have taken effect", attempt,
                        effect="unconfirmed",
                        escalation="ask"), ""
                if attempt < _attempts:
                    last_evidence = evidence
                    self._sleep(self.pace)
                    continue
                return StepResult(step, False, evidence,
                                  attempt), ""
            # Synthetic after-observations (evidence actions)
            # must never become the next step's "fresh" eyes:
            # caching one would poison the next step's before-obs
            # (layout-hash fence + empty read). A real observed
            # after-state from a legacy surface is cacheable.
            self._obs_cache = after if ok and \
                after.source not in ("evidence-action",
                                     "observe-unavailable") \
                and step.action not in (
                    "wait", "media", "volume", "brightness",
                    "write_file", "close_reopen_file") \
                else None
            if submit_key:
                if ok:
                    self.submit_guard.record(submit_key, "succeeded")
                elif _EXPLICIT_FAILURE.search(
                        getattr(after, "text", "") or ""):
                    # Validation/server error page: the submission
                    # did not land; a corrected retry is allowed.
                    self.submit_guard.record(
                        submit_key, "failed_explicit")
                else:
                    self.submit_guard.record(
                        submit_key, "submitted_unverified")
                submit_reserved = False
            if ok and _focus_wired:
                # A missing before/after snapshot is unverified
                # zero-theft, never a pass.
                try:
                    _focus_after = self.focus_guard.snapshot()
                except Exception as exc:
                    _focus_after = None
                    self.last_cursor_error = (
                        "focus snapshot failed: " + _exc_note(exc))
                verdict = self.focus_guard.check(
                    _focus_before, _focus_after,
                    app=getattr(self.surface, "name", ""))
                if not isinstance(verdict, dict) \
                        or verdict.get("ok") is not True:
                    self._obs_cache = None
                    return StepResult(
                        step, False,
                        "background focus guard violation: "
                        + _redact_cap(
                            verdict.get("detail")
                            if isinstance(verdict, dict)
                            else "focus theft", 500),
                        attempt), ""
            if ok:
                return (StepResult(step, True, evidence, attempt,
                                   repaired=attempt > 1),
                        after.text if step.action == "read" else "")
            last_evidence = evidence
            if step.action in _NON_IDEMPOTENT:
                # Acted but unverified: repeating could double-pay/
                # double-send/double-type. Never retry (B-C4).
                return StepResult(
                    step, False,
                    evidence + "; not retried: non-idempotent "
                    "action may already have taken effect",
                    attempt, effect="unconfirmed",
                    escalation=("foreground" if lane == "background"
                                else "ask")), ""
            # A modal may be why verification failed: recover
            # safe dialogs so the retry continues, human-lane
            # the consequential ones instead of retrying blind.
            recovery = self._recover_dialogs(step, goal)
            human = self._dialog_human_lane(step, attempt,
                                            recovery)
            if human is not None:
                return human, ""
            # Repair: ask planner for a corrected tail once, if wired.
            if replan is not None and attempt == _attempts - 1:
                self._emit("step_failed",
                           getattr(self._ctx, "step_index", 0),
                           evidence=last_evidence, repairing=True)
                try:
                    fixed = replan(goal, after)
                    if fixed and completed:
                        fixed = [st for st in fixed
                                 if (st.action, st.target,
                                     st.text, st.expect)
                                 not in completed]
                    if fixed:
                        sub = self._execute(goal, fixed, None,
                                            toggle=toggle, lane=lane)
                        if sub.ok:
                            return (StepResult(step, True,
                                               "repaired by re-plan",
                                               attempt, repaired=True),
                                    sub.final_text)
                except Exception as exc:
                    last_evidence = f"replan failed: {_exc_note(exc)}"
        return StepResult(step, False, last_evidence,
                          _attempts), ""

    def _resolve(self, step: RoutineStep, obs: Observation,
                 roles, *, fuzzy: bool):
        """Selector-first replay with one self-heal (Stagehand MIT
        mechanism shape, original code): a cached resolved selector
        under the layout-hash fence skips label search; a selector
        miss re-resolves by label once and updates the selector; a
        second miss fails through the normal repair path. Identity
        (exact) steps still verify the label matches exactly, so a
        recycled selector can never click a different person."""
        selector = getattr(step, "selector", "") or ""
        if selector:
            hits = [e for e in obs.elements
                    if getattr(e, "enabled", False) is True
                    and isinstance(getattr(e, "attrs", None), dict)
                    and e.attrs.get("selector") == selector]
            if len(hits) == 1 and (
                    not _flag(step, "exact")
                    or " ".join(hits[0].label.lower().split())
                    == " ".join(step.target.lower().split())):
                obs.assert_fresh(hits[0])
                return hits[0]
            if getattr(step, "selector_healed", False) is True:
                raise LookupError(
                    "selector stale after self-heal; "
                    "refusing blind replay")
            step.selector_healed = True  # heal once, below by label
        element = None
        for role in roles:
            element = obs.find(
                step.target, role=role,
                fuzzy=fuzzy and not _flag(step, "exact"),
                exact_only=_flag(step, "exact"))
            if element is not None:
                break
        if element is None and step.action == "click" and \
                not _flag(step, "exact"):
            # Vision grounding last: UIA+OCR found nothing.
            ground = getattr(self.surface, "ground_vision", None)
            if ground is not None:
                try:
                    element = ground(step.target)
                except Exception as exc:
                    if self._is_cancelled_exc(exc):
                        raise
                    # Grounding failure is not "target
                    # absent": surface it typed so repair
                    # evidence does not claim a clean miss.
                    self.last_vision_ground_error = (
                        "vision grounding failed: "
                        + _exc_note(exc))
                    raise LookupError(
                        self.last_vision_ground_error) from exc
        if element is not None:
            attrs = getattr(element, "attrs", None)
            attrs = attrs if isinstance(attrs, dict) else {}
            if getattr(element, "enabled", False) is not True:
                return None
            bounds = getattr(element, "bounds", None)
            if bounds is not None and (
                    not isinstance(bounds, (list, tuple))
                    or len(bounds) != 4 or any(
                        isinstance(v, bool)
                        or not isinstance(v, (int, float))
                        or not math.isfinite(float(v))
                        for v in bounds)
                    or bounds[2] <= 0 or bounds[3] <= 0):
                return None
            if attrs.get("source") == "vision":
                label = getattr(element, "label", "")
                if not isinstance(label, str) or not label:
                    return None
                # Vision must ground the requested label, not
                # a different control it preferred.
                want = " ".join(step.target.lower().split())
                got = " ".join(label.lower().split())
                if want and want not in got and got not in want:
                    return None
            else:
                obs.assert_fresh(element)
                found = attrs.get("selector", "")
                if isinstance(found, str) and found \
                        and len(found) <= 1000 \
                        and "password" not in step.target.lower() \
                        and str(attrs.get("type", "")).lower() \
                        != "password" \
                        and not _re.search(
                            r"(?i)(password|secret|token|api[_-]?key)",
                            found):
                    step.selector = found
        return element

    def _act(self, step: RoutineStep, obs: Observation,
             *, fuzzy: bool) -> Any:
        action = step.action
        if action not in ACTIONS:
            raise ValueError(f"unknown action: {action!r}")
        if action == "open":
            # SSRF guard at the operator layer, whatever surface
            # is attached (desktop fallback included): loopback /
            # link-local metadata targets never open.
            refusal = ssrf_refusal(step.target)
            if refusal:
                raise RuntimeError(refusal)
            # The launch argument is a URL too (browser search
            # page): it must not smuggle a metadata/loopback
            # target past the guard on the app name.
            if step.text:
                refusal = ssrf_refusal(step.text.strip())
                if refusal:
                    raise RuntimeError(refusal)
            self._cursor_to(step, None, obs, "moving")
            # step.text carries a validated launch argument for
            # app opens (browser search URL); surfaces that do
            # not accept one get the plain target.
            params, sig_error = _signature_params(
                self.surface.open)
            if step.text and sig_error:
                # Unknown signature must not silently drop
                # the launch argument (wrong search/page).
                raise RuntimeError(
                    "cannot verify surface open accepts an "
                    f"argument: {sig_error}")
            if step.text and "argument" in params:
                return self.surface.open(
                    step.target, argument=step.text)
            if step.text:
                raise RuntimeError(
                    "surface open cannot accept the launch "
                    "argument; refusing to open the wrong page")
            return self.surface.open(step.target)
        elif action == "click":
            element = self._resolve(
                step, obs, ("button", "link", ""), fuzzy=fuzzy)
            if element is None:
                raise LookupError(
                    "no element matching "
                    f"{_redact_cap(step.target, 200)!r} "
                    "on surface")
            self._cursor_to(step, element, obs, "click")
            self.surface.click(element)
        elif action == "type":
            element = None
            if step.target:
                element = self._resolve(
                    step, obs, ("textbox", "input", "textarea", ""),
                    fuzzy=fuzzy)
            if step.target and element is None:
                raise LookupError(
                    "no field matching "
                    f"{_redact_cap(step.target, 200)!r}")
            self._cursor_to(step, element, obs, "type")
            if getattr(step, "only_if_value", None) is not None \
                    and element is not None:
                _existing = (getattr(element, "value", "") or "")
                if _existing.strip() != \
                        step.only_if_value.strip():
                    raise RuntimeError(
                        "composer no longer holds the speculative "
                        "draft (edited or already cleared); "
                        "refusing to clear it")
            if _flag(step, "preserve_draft") and \
                    element is not None:
                _existing = (getattr(element, "value", "") or "")
                if _existing.strip() and \
                        _existing.strip() != step.text.strip():
                    raise RuntimeError(
                        "composer already holds an unsent draft; "
                        "refusing to overwrite it -- send or clear "
                        "it first, then ask again")
            from friday.human.surfaces import submit_keys_in
            if submit_keys_in(step.text) and not _flag(
                    step, "allow_submit_keys"):
                raise RuntimeError(
                    "refusing to type newline/tab/control into "
                    f"{step.target or 'focused field'}: it acts as "
                    "Enter/Tab and can submit mid-type; segment "
                    "the step or set allow_submit_keys behind a "
                    "confirm gate")
            if submit_keys_in(step.text):
                # Confirmed submit keys: surfaces that understand
                # the flag handle field-fill vs keyboard correctly;
                # legacy surfaces get explicit segmentation (text
                # runs typed, Enter/Tab pressed as named keys).
                params, sig_error = _signature_params(
                    self.surface.type_text)
                if sig_error:
                    # Segmentation below is the safe lane
                    # when the surface's submit-key support
                    # is unknown; name the uncertainty.
                    self.last_cursor_error = (
                        "type_text signature unknown, using "
                        f"segmented keys: {sig_error}")
                if "allow_submit_keys" in params:
                    self.surface.type_text(
                        element, step.text, allow_submit_keys=True)
                else:
                    import re as _re2
                    for chunk in _re2.split(r"(\r\n|\n|\r|\t)",
                                            step.text):
                        if chunk in ("\n", "\r", "\r\n"):
                            self.surface.press_key("Enter")
                        elif chunk == "\t":
                            self.surface.press_key("Tab")
                        elif chunk:
                            self.surface.type_text(element, chunk)
            else:
                self.surface.type_text(element, step.text)
        elif action == "key":
            self._cursor_to(step, None, obs, "key")
            return self.surface.press_key(
                step.target or step.text)
        elif action == "write_file":
            self._cursor_to(step, None, obs, "type")
            handler = getattr(self.surface, "write_file", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot write files; "
                    "write_file needs the desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target, step.text)
        elif action == "close_reopen_file":
            self._cursor_to(step, None, obs, "click")
            handler = getattr(self.surface,
                              "close_and_reopen_file", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot close/reopen files; "
                    "close_reopen_file needs the desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target)
        elif action == "paint_draw":
            # Motor layer: foreground held-button drawing in the
            # real Paint window. The surface discovers canvas/
            # tool/colour/size, draws, saves and pixel-verifies;
            # its evidence string is judged strictly in _verify.
            self._cursor_status("draw", "Drawing " + step.target,
                                obs)
            # Virtual cursor follows the real pointer sample by
            # sample during strokes (foreground, labelled).
            for _obj in (self.surface,
                         getattr(self.surface, "desktop", None)):
                if _obj is not None:
                    try:
                        _obj.virtual_cursor = getattr(
                            self, "cursor", None)
                    except Exception as exc:
                        self.last_cursor_error = (
                            "virtual cursor attach failed: "
                            + _exc_note(exc))
            handler = getattr(self.surface, "paint_draw", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot draw; paint_draw "
                    "needs the desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target, step.text)
        elif action == "video_edit":
            # Motor layer: foreground CapCut editing. The
            # surface discovers the editor, edits with
            # re-observation between steps, exports and
            # verifies the exported file; its evidence string
            # is judged strictly in _verify.
            self._cursor_status("drag", "Editing " + step.target,
                                obs)
            for _obj in (self.surface,
                         getattr(self.surface, "desktop", None)):
                if _obj is not None:
                    try:
                        _obj.virtual_cursor = getattr(
                            self, "cursor", None)
                    except Exception as exc:
                        self.last_cursor_error = (
                            "virtual cursor attach failed: "
                            + _exc_note(exc))
            handler = getattr(self.surface, "video_edit", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface cannot edit video; "
                    "video_edit needs the desktop surface")
                exc.retryable = False
                raise exc
            return handler(step.target, step.text)
        elif action in ("media", "volume", "brightness"):
            return self._act_os_action(step, obs)
        elif action == "scroll":
            direction = str(step.target or "down").strip().lower()
            if direction not in ("down", "up", "left", "right",
                                 "top", "bottom"):
                raise ValueError("unknown scroll direction")
            self._cursor_scroll(step, obs)
            self.surface.scroll(direction)
        elif action == "wait":
            self._cursor_status("wait", "Waiting", obs)
            try:
                seconds = float(step.target)
            except (TypeError, ValueError):
                seconds = self.pace * 2
                log.warning("wait target unparseable; "
                            "default pace used")
            if not math.isfinite(seconds) or seconds < 0:
                # Corrupt duration gets the default pace,
                # never the maximum wait (resid9 semantics).
                log.warning("wait target invalid; "
                            "default pace used")
                seconds = self.pace * 2
            # Chunked so kill/cancel lands during a long wait,
            # not only after it.
            remaining = max(0.0, min(30.0, seconds))
            while remaining > 0:
                _kill = getattr(self, "kill", None)
                if (_kill is not None and _kill.tripped) or \
                        (hasattr(self, "_ctx")
                         and self._control_check() == "cancel"):
                    exc = RuntimeError("cancelled by user")
                    exc.cancelled = True
                    raise exc
                chunk = min(0.1, remaining)
                self._sleep(chunk)
                remaining -= chunk
        elif action == "read":
            self._cursor_status("hover", "Reading", obs)
            return obs.text
        elif action == "screenshot":
            self._cursor_status("hover", "Capturing", obs)
            return self.surface.screenshot()
        return None

    @staticmethod
    def _level_fraction(raw) -> Optional[float]:
        """'0.30' / '30' / '30%' -> 0.30; None when not a level."""
        try:
            level = float(str(raw).strip().rstrip("%"))
        except (TypeError, ValueError):
            return None
        if level != level or level in (float("inf"), float("-inf")):
            return None  # "nan%" is not a level; never full volume
        # Out-of-range is refused, never clamped: "500" must not
        # become full volume and "-20" must not become mute.
        if level < 0.0 or level > 100.0:
            return None
        if level > 1.0:
            level /= 100.0
        return level

    def _act_os_action(self, step: RoutineStep, obs=None):
        """Media/volume/brightness dispatch for both step
        vocabularies and both surface vocabularies.

        Desktop routines emit media(action, text=query) and
        volume(set|mute|up|down, text=percent); the planner
        grammar emits media(action), volume(level|"mute"|...)
        and brightness(level). Surfaces implement
        media_control(action[, text]) plus volume_control(action,
        value) and/or set_volume(level)/set_brightness(level).
        Translate, never drop the query/level silently: a
        one-argument media surface still runs the action and
        verification judges the read-back."""
        action = step.action
        target = str(step.target or "").strip().lower()
        if action == "media":
            target = {"resume": "play", "stop": "pause",
                      "skip": "next", "prev": "previous",
                      "back": "previous"}.get(target, target)
            from friday.overlay.privacy import step_label
            self._cursor_status(
                "moving",
                "Playing " + step.text if step.text
                else step_label("media", target), obs)
            handler = getattr(self.surface, "media_control", None)
            if handler is None:
                exc = RuntimeError(
                    "attached surface has no media control; "
                    "media commands need the desktop surface")
                exc.retryable = False
                raise exc
            params, sig_error = _signature_params(handler)
            if sig_error and step.text:
                # Unknown signature must not drop the query
                # and play/skip something else.
                raise RuntimeError(
                    "cannot verify media surface accepts a "
                    f"query: {sig_error}")
            if len(params) >= 2:
                return handler(target, step.text)
            if step.text:
                raise RuntimeError(
                    "media surface cannot accept the query; "
                    "refusing to play something else")
            return handler(target)
        from friday.overlay.privacy import step_label
        self._cursor_status(action, step_label(action, target),
                            obs)
        if action == "brightness":
            level = self._level_fraction(target)
            if level is None:
                raise RuntimeError(
                    f"brightness target {step.target!r} is not "
                    "a level")
            method = getattr(self.surface, "set_brightness", None)
            if method is None:
                exc = RuntimeError(
                    "attached surface has no set_brightness; "
                    "brightness control unavailable here")
                exc.retryable = False
                raise exc
            return method(f"{level:.2f}")
        # volume: normalise to (verb, percent-text, level)
        if target == "set":
            level = self._level_fraction(step.text)
            verb = "set"
        elif target in ("mute", "unmute", "up", "down"):
            level = None
            verb = target
        else:
            level = self._level_fraction(target)
            verb = "set" if level is not None else ""
        if not verb or (verb == "set" and level is None):
            raise RuntimeError(
                f"volume target {step.target!r} is not a level "
                "or mute/unmute/up/down")
        handler = getattr(self.surface, "volume_control", None)
        if handler is not None:
            if verb in ("up", "down"):
                raw = str(step.text or "10").strip()
                if not raw.isdigit() \
                        or not 1 <= int(raw) <= 100:
                    raise RuntimeError(
                        "volume step is not 1..100")
                value = raw
            else:
                value = (str(round(level * 100))
                         if verb == "set" else "")
            return handler(verb, value)
        method = getattr(self.surface, "set_volume", None)
        if method is None:
            exc = RuntimeError(
                "attached surface has no volume control; "
                "volume commands need the desktop surface")
            exc.retryable = False
            raise exc
        return method(f"{level:.2f}" if verb == "set" else verb)

    def _observe_and_verify(self, step, before, output):
        """Evidence without the blind pacing tax: observe at once;
        a fast surface verifies immediately (talking-speed), a
        slow one is polled until the pace budget expires, which
        is exactly the old sleep-then-observe worst case. Verify
        semantics are unchanged -- same evidence demanded.

        Evidence actions (app open/media/volume) already polled
        their own read-back inside the surface call; verifying
        them with another UIA snapshot adds seconds and a new
        failure mode without adding evidence."""
        if _is_evidence_action(step):
            text = str(output or "")
            if text.startswith("evidence:") or step.action in (
                    "wait", "screenshot") or (
                    step.action == "media"
                    and "playback" in text) or (
                    step.action in ("volume", "brightness")
                    and text):
                # Read-back in hand: verifying with another
                # snapshot adds seconds and a failure mode
                # without adding evidence.
                ok, evidence = self._verify(
                    step, before, before, output)
                return before, ok, evidence
            # Legacy surface returned no read-back (app open, or
            # a media-key fallback): fall back to observing the
            # result (guarded by the caller).
            self.observe_count += 1
            after = self.surface.observe()
            ok, evidence = self._verify(step, before, after, output)
            return after, ok, evidence
        if _submit_search(
                f"{step.action} {step.target} {step.text}"):
            # Consequential steps keep full human pacing before
            # verification; speed never rushes a send/submit.
            self._sleep(self.pace)
            self.observe_count += 1
            after = self.surface.observe()
            ok, evidence = self._verify(step, before, after, output)
            return after, ok, evidence
        # App launches and dialog openings are slower than a DOM
        # click: poll for evidence on an action-scaled budget
        # (pace=0 in tests keeps verification immediate).
        budget = self.pace * (20 if step.action == "open" else
                              8 if step.action in ("click", "key")
                              else 2)
        # Bounded poll (dom15): same budget/interval/evidence
        # as the hand loop it replaces; pace=0 checks once.
        # The injectable sleeper is honoured so tests and
        # cancellation-aware sleepers keep working.
        from friday.polling import poll_until

        def _check():
            if self.kill.tripped or \
                    self._control_check() == "cancel":
                exc = RuntimeError("cancelled by user")
                exc.cancelled = True
                raise exc
            self.observe_count += 1
            after = self.surface.observe()  # evidence, not hope
            ok, evidence = self._verify(
                step, before, after, output)
            return ok, (after, ok, evidence)

        outcome = poll_until(
            _check, timeout_s=max(0.0, budget),
            interval_s=0.05, sleep=self._sleep)
        return outcome.value

    @staticmethod
    def _reliable_change(before: Observation,
                         after: Observation) -> bool:
        """Surface change that truncation cannot fabricate.

        diff().appeared/disappeared are inventory-set changes:
        when either inventory was capped (diff.truncated) a
        label can "appear" purely because the cap window
        shifted, so that alone is not evidence anything
        happened. Title/url/value/geometry/enabled changes
        are observed facts about matched elements and stay
        reliable; a complete-inventory diff is unchanged."""
        d = diff(before, after)
        if d.title_changed is True or d.url_changed is True \
                or d.value_changed is True or d.moved \
                or d.resized or d.enabled_changed:
            return True
        return bool((d.appeared or d.disappeared)
                    and d.truncated is False)

    @staticmethod
    def _inventory_complete(obs: Observation) -> bool:
        # Corrupt flags are unknown inventory, never complete.
        return getattr(obs, "truncated", False) is False \
            and getattr(obs, "text_truncated", False) is False

    @staticmethod
    def _strip_attempt_diagnostics(text: str) -> str:
        """Delegate to the module-level stripper so step
        verification and result serialisation judge the
        identical main segment (fix94)."""
        return _strip_attempt_diagnostics(text)

    @staticmethod
    def _explicit_failure_text(text: str) -> bool:
        """Explicit failure wording beside an evidence claim:
        "evidence: playing; error: failed" is a failure report,
        never proof. "error=unknown" diagnostics are not, and
        neither is failure wording inside the trailing
        attempt-history bracket of a verified end state."""
        main = HumanOperator._strip_attempt_diagnostics(text)
        # Filename tokens are names, not verdicts (see
        # _failure_evidence): error-log.txt is not "error-".
        main = _re.sub(r"\S+\.[a-z0-9]{1,8}\b", " ",
                       main.lower())
        return bool(_re.search(
            r"(\b(error|failed|failure)\s*[:\-]"
            r"|\b(unverified|not sent|not done|"
            r"did not (?:send|complete|finish))\b)",
            main))

    @staticmethod
    def _verify_os_action(step: RoutineStep, before: Observation,
                          after: Observation, output: Any):
        """Strict read-back verification for media/volume/
        brightness in either step vocabulary. An ``evidence:``
        prefix is not a free pass: the reported state/level must
        match what was asked for."""
        text = _redact_cap(output, 2000) \
            if isinstance(output, str) else ""
        # Judge the final read-back segment only: earlier
        # ladder rungs in the [attempts: ...] bracket report
        # states that no longer hold (still playing before
        # the pause landed, still paused before the resume
        # landed) and must not override the verified end
        # state beside them.  The full text, diagnostics
        # included, is what a passing verdict returns.
        main = HumanOperator._strip_attempt_diagnostics(text)
        low = main.lower()
        if _re.search(
                r"\b(muted|unmuted|playing|paused|sent|done|"
                r"verified|confirmed)\s*=\s*"
                r"(false|no|0)\b", low):
            return False, text or "negated read-back"
        target = str(step.target or "").strip().lower()
        if step.action == "media":
            target = {"resume": "play", "stop": "pause",
                      "skip": "next", "prev": "previous",
                      "back": "previous"}.get(target, target)
            if "playback" in low:
                if HumanOperator._explicit_failure_text(text):
                    return False, f"media read-back: {text}"
                want = {"pause": "paused",
                        "play": "playing"}.get(target)
                # Negated read-back ("not playing", "playing,
                # not paused") contains the wanted word but
                # reports the opposite state.
                if want and (want not in low or _re.search(
                        r"\b(not|never|no longer)\s+" + want
                        + r"\b", low)):
                    return False, f"media read-back: {text}"
                if target == "play" and "playback paused" in low:
                    return False, f"media read-back: {text}"
                if target == "pause" and "playback playing" in low:
                    return False, f"media read-back: {text}"
                # Timeline proof in the final segment is not
                # loosened by stripping attempt history: a
                # playing flag whose position did not advance
                # is not resume/next proof, and a paused flag
                # whose position kept advancing is not pause
                # proof.  (Frozen beside paused, advancing
                # beside playing, are the confirming shapes.)
                if target in ("play", "next", "previous",
                              "spotify_search_play") and \
                        _re.search(
                            r"(position (?:did not|does not|"
                            r"has not) advance|position frozen|"
                            r"frozen (?:position|timeline)|"
                            r"playing flag verified; position)",
                            low):
                    return False, (
                        f"media read-back frozen: {text}")
                if target == "pause" and _re.search(
                        r"(position (?:kept |still |is )?"
                        r"advancing|position advanced while "
                        r"paused|advancing while paused)", low):
                    return False, (
                        f"media read-back not frozen: {text}")
                if target in ("seek_back", "seek_forward",
                              "seek_to") and \
                        "position" not in low:
                    return False, (
                        f"seek not verified: {text}")
                if target in ("next", "previous") and any(
                        marker in low for marker in (
                            "unchanged", "unverified",
                            "playback paused")):
                    # An accepted-but-unchanged/paused skip is
                    # a failure with a caveat, never done.
                    return False, (
                        f"{target} not verified: {text}")
                if target == "spotify_search_play":
                    # Exact title AND artist as separate
                    # fields in the read-back segment.  A
                    # combined "<title> by <artist>" title
                    # field with an empty artist renders as
                    # "...: <title> by <artist> by " and must
                    # not pass on substring overlap -- that is
                    # an episode about the song, not the song.
                    query = str(step.text or "").strip()
                    m = _re.match(
                        r"^(?P<title>.+)\s+by\s+(?P<artist>.+)$",
                        query, _re.IGNORECASE)
                    if m:
                        pattern = (
                            r"playback playing:\s*"
                            + _re.escape(m.group("title").strip())
                            + r"\s+by\s+"
                            + _re.escape(m.group("artist").strip())
                            + r"\s*(?:\(|;|$)")
                        if not _re.search(pattern, main,
                                          _re.IGNORECASE):
                            return False, (
                                "exact title+artist not in "
                                f"read-back: {text}")
                    elif step.expect and \
                            step.expect.lower() not in low:
                        return False, (
                            f"expected {step.expect!r} not in "
                            f"read-back: {text}")
                if step.expect and step.expect.lower() in (
                        "paused", "playing") \
                        and step.expect.lower() not in low:
                    return False, (
                        f"expected {step.expect!r} not in "
                        f"read-back: {text}")
                return True, (text if text.startswith("evidence:")
                              else f"evidence: {text}")
            if text.startswith("evidence:") and not _re.search(
                    r"(\b(error|failed|failure)\s*[:\-]|"
                    r"\b(unchanged|unverified|not playing|"
                    r"not paused)\b)", low):
                # A bare evidence prefix is not playback proof:
                # play/pause/skip need a state or now-playing
                # report, and any expectation must appear.
                if step.expect and \
                        step.expect.lower() not in low:
                    return False, text
                if target in ("play", "pause", "next",
                              "previous") and not _re.search(
                        r"\b(now playing|playing|paused|"
                        r"track|song|title)\b", low):
                    return False, text
                return True, text
            # Media-key fallback: only an observed surface change
            # (track title/state) counts as evidence.
            if (before.title or before.elements) and \
                    HumanOperator._reliable_change(before, after):
                return True, ("evidence: surface changed to "
                              f"{after.title!r} after {text}")
            return False, (text or "media control gave no "
                           "playback evidence")
        # volume / brightness
        # "error=unknown" diagnostics inside a real read-back
        # are not an error report; "error: ..." is.
        _bad_readback = bool(_re.search(
            r"(\b(error|failed|failure)\s*[:\-]|"
            r"\b(unchanged|unverified|not muted|"
            r"not unmuted)\b)", low))
        if step.action == "volume" and target in (
                "mute", "unmute"):
            if _bad_readback:
                return False, text or "no volume evidence"
            if target == "mute" and ("muted" in low
                                     or "mute" in low) \
                    and "unmuted" not in low:
                return True, (text if text.startswith("evidence:")
                              else f"evidence: {text}")
            if target == "unmute" and "unmut" in low:
                return True, (text if text.startswith("evidence:")
                              else f"evidence: {text}")
            return False, text or "no volume evidence"
        if step.action == "volume" and target in ("up", "down"):
            # Directional step: a measured read-back is the
            # evidence; an error/unchanged report is not.
            if _bad_readback or not _re.search(r"\d", text):
                return False, text or "no volume evidence"
            return True, text
        if _bad_readback or \
                HumanOperator._explicit_failure_text(text):
            return False, text or "no volume evidence"
        want_level = HumanOperator._level_fraction(
            step.text if target == "set" else target)
        if want_level is None:
            return False, (f"{step.action} target "
                           f"{step.target!r} is not a level")
        # A read-back figure outranks other labelled numbers:
        # "volume 30% (endpoint read-back level 0.550)"
        # reports the request beside the actual level, and
        # only the actual level can pass.
        labelled = _re.findall(
            r"read-?back[^0-9]{0,24}(\d+(?:\.\d+)?)\s*%?",
            low) or _re.findall(
            r"(?:level|volume|brightness)\s*[:=]?\s*"
            r"(\d+(?:\.\d+)?)\s*%?", low)
        all_numbers = _re.findall(r"\d+(?:\.\d+)?", main)
        # An unrelated number elsewhere in a long read-back
        # (a track number, a year) is not the level.
        numbers = [float(n) for n in labelled] or (
            [float(all_numbers[0])]
            if len(all_numbers) == 1 else [])
        for got in numbers:
            fraction = got / 100.0 if got > 1.5 else got
            if abs(fraction - want_level) <= 0.02 + 1e-9:
                return True, (text if text.startswith("evidence:")
                              else f"evidence: {text}")
        return False, (f"read-back {text!r} does not match "
                       f"requested {want_level:.2f}")

    @staticmethod
    def _verify(step: RoutineStep, before: Observation,
                after: Observation, output: Any):
        if step.action in ("media", "volume", "brightness"):
            return HumanOperator._verify_os_action(
                step, before, after, output)
        if step.action == "paint_draw":
            # Strict: saved path + measured ink, or it did not
            # happen. "evidence:" alone is not a free pass.
            text = _redact_cap(output, 2000) \
                if isinstance(output, str) else ""
            m = _re.search(r"ink\s+(\d+(?:\.\d+)?)", text)
            if HumanOperator._explicit_failure_text(text):
                return False, text
            if text.startswith("evidence:") and "saved " in text \
                    and m and float(m.group(1)) >= 0.002:
                return True, text
            return False, (text or "paint_draw gave no pixel "
                           "evidence")
        if step.action == "video_edit":
            # Strict: exported path + measured duration /
            # resolution / fps / bytes + every file check
            # passed, matching the spec in step.text when it
            # names a resolution. "evidence:" alone, a UI
            # claim, or a partial check count never passes.
            text = _redact_cap(output, 2000) \
                if isinstance(output, str) else ""
            m = _re.search(
                r"exported\s+(.+);\s+duration\s+"
                r"(\d+(?:\.\d+)?)s;\s+(\d+)x(\d+)\s+"
                r"(\d+)fps;\s+bytes\s+(\d+);\s+checks\s+"
                r"(\d+)/(\d+) passed", text)
            if not text.startswith("evidence:") or not m or \
                    HumanOperator._explicit_failure_text(text):
                return False, (text or "video_edit gave no "
                               "export evidence")
            duration = float(m.group(2))
            width, height = int(m.group(3)), int(m.group(4))
            nbytes = int(m.group(6))
            passed, total = int(m.group(7)), int(m.group(8))
            fps = int(m.group(5))
            if duration <= 0 or not math.isfinite(duration) \
                    or width <= 0 or height <= 0 or fps <= 0 \
                    or nbytes < 10000 \
                    or total < 3 or passed != total:
                return False, (f"video_edit evidence too weak: "
                               f"{text}")
            try:
                import json as _json
                spec = _json.loads(step.text or "{}")
            except ValueError as exc:
                # An unparseable spec must not drop the
                # resolution check and pass the export.
                return False, (
                    "video_edit spec unparseable: "
                    + _exc_note(exc))
            if not isinstance(spec, dict):
                return False, "video_edit spec is not an object"
            spec_w, spec_h = spec.get("width"), spec.get("height")
            if (spec_w is not None or spec_h is not None) and (
                    isinstance(spec_w, bool)
                    or isinstance(spec_h, bool)
                    or not isinstance(spec_w, int)
                    or not isinstance(spec_h, int)
                    or spec_w <= 0 or spec_h <= 0
                    or width != spec_w or height != spec_h):
                return False, (
                    f"exported {width}x{height} != spec "
                    f"{spec.get('width')}x{spec.get('height')}")
            return True, text
        if step.action == "close_reopen_file":
            # Conclusive final-state claim or honest error:
            # the main segment (attempt history stripped)
            # must name the exact file, its tab selected,
            # editor content exact against disk, and no
            # blocking dialog.  A bare "evidence: reopened",
            # a bundle that exists only inside the attempts
            # bracket, or failure wording in the main
            # segment proves nothing -- the same bundle the
            # surface's end-state rescue demands, judged
            # identically at every claim layer (fix94).
            text = output if isinstance(output, str) else ""
            main = _strip_attempt_diagnostics(text)
            low = main.lower()
            filename = str(step.target or "").replace(
                "\\", "/").rstrip("/").rsplit("/", 1)[-1]
            missing = []
            if not text.startswith("evidence:"):
                missing.append("evidence read-back")
            if not filename or filename.lower() not in low:
                missing.append("exact file")
            if "exact tab selected" not in low:
                missing.append("exact tab selected")
            if "editor content exact" not in low and \
                    "editor content verified against disk" \
                    not in low:
                missing.append("editor content exact "
                               "against disk")
            if not any(marker in low for marker in (
                    "no blocking dialog", "no dialog found",
                    "dialog dismissed and verified gone")):
                missing.append("no blocking dialog")
            if HumanOperator._explicit_failure_text(text) \
                    or _failure_evidence(text):
                missing.append("clean main segment")
            if missing:
                return False, (
                    "reopen end state not proven (missing "
                    + ", ".join(missing) + "): "
                    + _redact_cap(text, 2000))
            return True, _redact_cap(text, 2000)
        # Surface read-back evidence ("evidence: Spotify window
        # 'Spotify' is open") is proof from the OS, not a claim:
        # the surface only returns it after polling the window
        # state.
        if isinstance(output, str) \
                and output.startswith("evidence:") \
                and HumanOperator._explicit_failure_text(output):
            return False, _redact_cap(output, 2000)
        if isinstance(output, str) \
                and output.startswith("evidence:"):
            # Evidence is proof of the surface's own read-back,
            # not of the step's expectation: a browser that
            # navigated to a login wall must not pass an
            # expect="Inbox" step. For URL opens the expectation
            # must appear in the read-back or after-observation.
            # Desktop app opens are exempt: the surface already
            # polled a spec-matched window, whose real title
            # legitimately differs from the display expect
            # ("File Explorer" vs evidence "This PC window").
            _desktop_open = step.action == "open" and not str(
                step.target or "").lower().startswith(
                    ("http://", "https://"))
            # File steps: the surface evidence is its exact
            # write/reopen read-back for the target path; an
            # expect naming that same file is proven by it
            # even when the evidence text does not repeat the
            # filename.  A different expected file still fails.
            _file_expect = step.action in (
                "write_file", "close_reopen_file") and bool(
                step.expect) and step.expect.lower() in str(
                step.target or "").replace(
                    "\\", "/").rstrip("/").rsplit(
                        "/", 1)[-1].lower()
            if step.expect and not _desktop_open and \
                    not _file_expect and \
                    step.expect.lower() not in output.lower() and \
                    not after.contains(step.expect):
                return False, (
                    f"expected {step.expect!r} not seen on "
                    f"{after.title!r}; surface reported: "
                    f"{output}")
            return True, _redact_cap(output, 2000)
        if step.expect:
            if after.contains(step.expect) and (
                    (not before.contains(step.expect)
                     and HumanOperator._inventory_complete(before))
                    or HumanOperator._reliable_change(
                        before, after)):
                return True, f"evidence: {step.expect!r} present"
            if after.contains(step.expect):
                if step.action == "open":
                    from urllib.parse import urlparse
                    if urlparse(step.target).hostname and \
                            urlparse(step.target).hostname == \
                            urlparse(after.url).hostname:
                        return True, "evidence: already at target"
                    # App already foreground: its window title is
                    # the evidence, not page text mentioning it.
                    if step.expect.lower() in after.title.lower():
                        return True, ("evidence: already open: "
                                      f"{after.title!r}")
                    # Playing-media windows title the track, not
                    # the app; an exact app element on the desktop
                    # surface is the already-open evidence.
                    if after.surface == "desktop" and any(
                            e.label.strip().lower()
                            == step.expect.lower()
                            for e in after.elements):
                        return True, ("evidence: already open: "
                                      f"{after.title!r}")
                return False, (f"{step.expect!r} was already present "
                               "before acting; not evidence")
            if not HumanOperator._inventory_complete(after):
                return False, (
                    f"expected {step.expect!r} not seen on "
                    f"{after.title!r} (inventory truncated; "
                    "it may be present past the cap)")
            return False, f"expected {step.expect!r} not seen on " \
                          f"{after.title!r}"
        if step.action == "open":
            from urllib.parse import urlparse
            _want = urlparse(step.target).hostname
            _got = urlparse(after.url).hostname
            changed = HumanOperator._reliable_change(
                before, after) and (not _want or _want == _got)
            return changed, ("evidence: surface changed to "
                             f"{after.title!r}") if changed else \
                "open produced no observable change"
        if step.action == "read":
            ok = bool(output and str(output).strip()) and not (
                isinstance(output, str)
                and HumanOperator._explicit_failure_text(output))
            return ok, ("evidence: text read" if ok
                        else "read returned empty text")
        if step.action == "screenshot":
            ok = isinstance(output, str) and bool(output.strip()) \
                and not _re.search(
                    r"(?i)(\b(error|failed|failure)\s*[:\-]|"
                    r"\bunavailable\b)", output)
            return ok, ("evidence: screenshot captured" if ok
                        else str(output or
                                 "screenshot gave no reference"))
        if step.action == "wait":
            return True, "evidence: waited"
        if step.action == "type" and step.text:
            # Pre-existing text is not evidence: require it to be
            # newly present or the surface to have changed.
            newly = after.contains(step.text) and \
                not before.contains(step.text) and \
                HumanOperator._inventory_complete(before)
            changed = HumanOperator._reliable_change(before, after)
            ok = newly or changed
            return ok, ("evidence: typed text newly present"
                        if newly else
                        "evidence: surface changed after typing"
                        if changed else
                        "typed text was already present and nothing "
                        "changed; no evidence typing landed")
        if step.action == "key" and step.target.lower() in (
                "ctrl+a", "ctrl+c", "ctrl+n"):
            # Selection/clipboard/new-document state is not
            # reliably in the UIA tree (ctrl+n on an empty
            # untitled document changes nothing observable);
            # these are preparatory keys whose effect the next
            # steps verify (typed content, save dialog, saved
            # file title). The surface raising is the failure
            # signal here, as with a "sent" read-back.
            return True, (f"evidence: {step.target} sent; "
                          "effect verified by following steps")
        if step.action == "key" and isinstance(output, str) \
                and _re.search(r"\bsent\b", output.lower()) \
                and not _re.search(
                    r"\b(not|never|failed to|unable to)\s+"
                    r"(?:\w+\s+){0,2}sent\b",
                    output.lower()) \
                and not HumanOperator._explicit_failure_text(
                    output):
            changed = HumanOperator._reliable_change(before, after)
            if changed:
                return True, "evidence: layout changed after key"
            return True, (f"evidence: {_redact_cap(output, 500)}; "
                          "no layout change "
                          "observed (shortcut may already have "
                          "been in effect)")
        # click/key/scroll: structural change (labels/title/url),
        # not mere clock/notification text churn.
        changed = HumanOperator._reliable_change(before, after)
        return changed, ("evidence: layout changed" if changed
                         else "no observable change after action"
                         + (" (inventory truncated; change may be "
                            "past the cap)"
                            if diff(before, after).truncated is True
                            else ""))

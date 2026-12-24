"""Adapters that feed real executor work into progress + cursor.

Every lane JARVIS works in reports through the same tracker, so the
overlay/panel show one honest picture whether the work is a Chrome
DOM click, a UIA action, a terminal command, a scheduled job, a
sign-in, a DM dry-run, or a file/system operation.  Work with no
visible target (terminal, scheduler, instant answers) deliberately
produces progress-only cards -- no cursor theatre.
"""
from __future__ import annotations

import re
import unicodedata
import threading
from typing import Callable, Optional, Sequence

from friday.overlay.privacy import command_label, safe_text


_current = threading.local()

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


def _explicit_no(value) -> bool:
    return _explicit_failure(value)


def _contradictory_failure(result) -> bool:
    """A success-looking status never overrides fields that say
    no: ok/success/verified/heard/approved/delivered/completed/
    done explicitly false/corrupt, a present error, a failure
    flag, or a nested result/status saying no is failure."""
    return _explicit_failure(result)


def current_task_id() -> str:
    """Progress card id for work running on this thread, so nested
    executors (scheduler -> operator) share one card."""
    return getattr(_current, "task_id", "")


class TrackedTask:
    """Context manager + handle for one unit of executor work."""

    def __init__(self, tracker, goal: str, *, lane: str = "foreground",
                 kind: str = "operator", agent: str = "JARVIS",
                 task_id: str = "", cursor=None):
        self.tracker = tracker
        self.cursor = cursor
        self.id = tracker.create_task(
            goal, task_id=task_id, lane=lane, kind=kind, agent=agent) \
            if tracker is not None else task_id
        self._finished = False

    def __enter__(self) -> "TrackedTask":
        self._previous = getattr(_current, "task_id", "")
        _current.task_id = self.id
        if self.tracker is not None:
            self.tracker.task_started(self.id)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        _current.task_id = getattr(self, "_previous", "")
        if self.tracker and not self._finished:
            if exc is not None:
                from friday.exc_note import exc_note
                self.tracker.task_error(
                    self.id, error=exc_note(exc))
            else:
                # A body that parked the card (waiting on a
                # human, blocked, paused, cancelling) did not
                # finish it: exit must not fabricate done.
                state = ""
                cancel = False
                try:
                    card = self.tracker.get(self.id) or {}
                    state = card.get("state", "")
                    cancel = card.get("cancel_requested") is True
                except Exception:
                    state = "unknown"
                if state not in ("waiting_approval", "blocked",
                                 "paused", "cancelling",
                                 "unknown") and not cancel:
                    self.tracker.task_done(self.id)
        return False

    def plan(self, steps: Sequence[dict], *,
             total_known: bool = True) -> None:
        if self.tracker is not None:
            self.tracker.plan_ready(self.id, steps,
                                    total_known=total_known)

    def step(self, index: int, action: str, target: str = "", **kw):
        if self.tracker is not None:
            self.tracker.step_started(self.id, index, action=action,
                                      target=target, **kw)

    def step_done(self, index: int, **kw):
        if self.tracker is not None:
            self.tracker.step_done(self.id, index, **kw)

    def note(self, detail: str, *, state: str = ""):
        if self.tracker is not None:
            self.tracker.note(self.id, detail, state=state)

    def done(self, **kw):
        self._finished = True
        if self.tracker is not None:
            self.tracker.task_done(self.id, **kw)

    def error(self, error: str, *, state: str = "error"):
        self._finished = True
        if self.tracker is not None:
            self.tracker.task_error(self.id, error=error, state=state)

    def progress_only(self, reason: str, phase: str = "moving"):
        """Record honestly that no cursor will be shown, and why."""
        if self.cursor is not None:
            intent = self.cursor.intent(
                self.id, phase, None, label="", delivery="none")
            intent.reason = safe_text(reason, limit=160)
            if self.tracker is not None:
                self.tracker.cursor_intent(self.id, intent.summary())


def tracked(tracker, goal: str, **kw) -> TrackedTask:
    return TrackedTask(tracker, goal, **kw)


def run_terminal_tracked(tracker, cursor, runner, argv, *,
                         approved: bool = False,
                         timeout_s: Optional[float] = None,
                         task_id: str = "") -> object:
    """Terminal command with progress.  Label is program-only;
    output is never put on the overlay (it can contain anything)."""
    if not isinstance(argv, (list, tuple)) or not argv or \
            not all(isinstance(a, str) for a in argv):
        raise ValueError("argv must be a non-empty list of strings")
    approved = approved is True
    label = command_label(argv)
    task = TrackedTask(tracker, label, lane="terminal",
                       kind="terminal", cursor=cursor,
                       task_id=task_id)
    with task:
        task.plan([{"action": "run", "label": label}])
        task.step(0, "run", label=label)
        task.progress_only(
            "terminal work has no on-screen target; progress only")
        result = runner.run(list(argv), approved=approved,
                            timeout_s=timeout_s) \
            if timeout_s is not None else runner.run(
                list(argv), approved=approved)
        ok = getattr(result, "ok", False) is True and \
            not _contradictory_failure(result)
        classification = getattr(result, "classification", None)
        level = getattr(classification, "level", "")
        if level in ("denied", "refused", "blocked"):
            task.error("command not allowed", state="denied")
            task._finished = True
        elif level == "approval":
            # Approval classification is waiting, never done,
            # even beside a contradictory ok=True.
            if task.tracker is not None:
                task.tracker.waiting_approval(
                    task.id, detail="Waiting for your approval")
            task._finished = True  # stays waiting, not done/error
        elif ok:
            task.step_done(0, evidence="command finished",
                           delivery="terminal", effect="confirmed")
            task.done(detail="Command finished")
        else:
            detail = safe_text(getattr(result, "detail", "")
                               or "command failed")
            task.error(detail)
    return result


def scheduler_job_tracked(tracker, cursor, job, run_fn: Callable,
                          *, task_id: str = "") -> dict:
    """Scheduled job execution with progress (lane: scheduled)."""
    _goal = getattr(job, "goal", "")
    goal = _goal if isinstance(_goal, str) else "Scheduled job"
    task = TrackedTask(tracker, goal, lane="scheduled",
                       kind="scheduler", cursor=cursor,
                       task_id=task_id)
    with task:
        task.note("Scheduled job running")
        task.progress_only(
            "scheduled work runs in the background; progress only")
        result = run_fn(job)
        # Unknown/empty result is not done.
        _raw_status = result.get("status", "unknown") \
            if isinstance(result, dict) else "unknown"
        status = _raw_status.strip().lower()[:64] \
            if isinstance(_raw_status, str) else "unknown"
        detail = safe_text(result.get("detail", "")) \
            if isinstance(result, dict) else ""
        if status in ("done", "ok") and \
                not _contradictory_failure(result):
            task.done(detail=detail or "Scheduled job done")
        elif status in ("queued", "waiting_approval",
                        "needs_approval"):
            if task.tracker is not None:
                task.tracker.waiting_approval(
                    task.id, detail=detail or "Waiting")
            task._finished = True
        elif status == "killed":
            task.error(detail or "kill switch tripped",
                       state="killed")
        elif status == "denied":
            task.error(detail or "not allowed", state="denied")
        else:
            task.error(detail or "scheduled job did not complete")
    return result


def signin_tracked(tracker, cursor, service: str, run_fn: Callable,
                   *, task_id: str = "") -> object:
    """Sign-in with progress.  Service name only -- never username,
    never credential material, cursor only via the operator steps
    the executor itself resolves (password fields get the generic
    secure-field label from privacy.step_label)."""
    label = f"Signing in to {safe_text(service, limit=40)}"
    task = TrackedTask(tracker, label, lane="signin", kind="signin",
                       cursor=cursor, task_id=task_id)
    with task:
        task.plan([
            {"action": "open", "label": f"Opening {safe_text(service, limit=40)}"},
            {"action": "click", "label": "Checking existing session"},
            {"action": "type", "label": "Typing in a secure field"},
            {"action": "click", "label": "Verifying sign-in"},
        ], total_known=False)
        task.step(0, "open",
                  label=f"Opening {safe_text(service, limit=40)}")
        result = run_fn()
        _raw_status = getattr(result, "status", "") or (
            result.get("status") if isinstance(result, dict) else "")
        status = _raw_status.strip().lower()[:64] \
            if isinstance(_raw_status, str) else ""
        if status in ("signed_in", "already_signed_in", "done", "ok") \
                and not _contradictory_failure(result):
            task.done(detail="Signed in", evidence="session verified")
        elif status in ("needs_human", "captcha", "two_factor",
                        "waiting_approval", "needs_approval",
                        "human_lane", "needs_choice",
                        "needs_credential"):
            if task.tracker is not None:
                task.tracker.waiting_approval(
                    task.id,
                    detail="Waiting for you (CAPTCHA / 2FA / approval)")
            task._finished = True
            if cursor is not None:
                cursor.intent(task.id, "approval", None,
                              label="Needs you", delivery="none")
        elif status in ("denied", "refused", "toggle_off",
                        "phishing"):
            task.error("sign-in refused", state="denied")
        elif status == "killed":
            task.error("stopped", state="killed")
        else:
            _detail = result.get("detail", "") \
                if isinstance(result, dict) else getattr(
                    result, "detail", "")
            task.error(safe_text(
                _detail if isinstance(_detail, str) and _detail
                else "sign-in did not complete"))
    return result


def dm_dry_run_tracked(tracker, cursor, plan, *,
                       task_id: str = "") -> dict:
    """DM dry-run: show exactly what *would* happen, send nothing.

    The recipient identity label is shown (that is the point of the
    preview); the message body never is."""
    recipient = safe_text(getattr(plan, "recipient", ""), limit=48)
    app = safe_text(getattr(plan, "app", "messages"), limit=32)
    goal = f"DM preview for {recipient} on {app} (dry run)"
    steps = []
    _raw_steps = getattr(plan, "steps", [])
    if not isinstance(_raw_steps, (list, tuple)):
        _raw_steps = []
    truncated = len(_raw_steps) > 200
    for step in list(_raw_steps)[:200]:
        steps.append({
            "action": getattr(step, "action", ""),
            "target": getattr(step, "target", ""),
            # Non-text step payload: length unknown, never a
            # crash and never a fabricated count.
            "typed_chars": len(step_text)
            if getattr(step, "action", "") == "type"
            and isinstance(step_text := getattr(
                step, "text", ""), str) else None})
    task = TrackedTask(tracker, goal, lane="messaging", kind="dm",
                       cursor=cursor, task_id=task_id)
    with task:
        task.plan(steps, total_known=not truncated)
        for i, step in enumerate(steps):
            task.step(i, step["action"], step["target"],
                      typed_chars=step["typed_chars"])
            task.progress_only(
                "dry run: nothing is clicked or sent")
            task.step_done(i, evidence="preview only, not sent",
                           delivery="none", effect="none")
        if truncated:
            task.done(detail="Dry run preview truncated; "
                             "nothing sent",
                      evidence="preview only", verified=False)
        else:
            task.done(detail="Dry run complete; nothing sent",
                      evidence="preview only")
    return {"dry_run": True, "sent": False, "recipient": recipient,
            "app": app, "steps": len(steps),
            "truncated": truncated, "task_id": task.id}


def instant_answer_tracked(tracker, goal: str, *,
                           task_id: str = "") -> str:
    """Instant/background answer: a brief progress card, no cursor,
    no fake steps.  Returns the task id."""
    task = TrackedTask(tracker, goal, lane="instant", kind="instant",
                       task_id=task_id)
    with task:
        task.note("Answering")
        task.done(detail="Answered")
    return task.id



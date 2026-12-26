"""Adapters that feed real executor work into progress + cursor.

Every lane JARVIS works in reports through the same tracker, so the
overlay/panel show one honest picture whether the work is a Chrome
DOM click, a UIA action, a terminal command, a scheduled job, a
sign-in, a DM dry-run, or a file/system operation.  Work with no
visible target (terminal, scheduler, instant answers) deliberately
produces progress-only cards -- no cursor theatre.
"""
from __future__ import annotations

import threading
from typing import Callable, Optional, Sequence

from friday.overlay.privacy import command_label, safe_text


_current = threading.local()

from friday.verdict import OVERLAY_FAILURE_FLAG_KEYS
from friday.verdict import OVERLAY_FAILURE_WORDS
from friday.verdict import explicit_failure as _explicit_failure_shared


def _explicit_failure(value, _depth=0) -> bool:
    return _explicit_failure_shared(
        value, _depth, failure_words=OVERLAY_FAILURE_WORDS,
        failure_flag_keys=OVERLAY_FAILURE_FLAG_KEYS,
        error_text_clear=True)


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
                         task_id: str = "",
                         approved_preview: Optional[str] = None
                         ) -> object:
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
        _kwargs = {}
        if timeout_s is not None:
            _kwargs["timeout_s"] = timeout_s
        if approved_preview is not None:
            _kwargs["approved_preview"] = approved_preview
        result = runner.run(list(argv), approved=approved,
                            **_kwargs)
        ok = getattr(result, "ok", False) is True and \
            not _contradictory_failure(result)
        classification = getattr(result, "classification", None)
        _level = getattr(classification, "level", "")
        level = _level.strip().lower()[:64] \
            if isinstance(_level, str) else ""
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
        if status in ("done", "ok", "completed", "complete",
                      "success", "succeeded", "finished") and \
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
        if status in ("signed_in", "already_signed_in", "done",
                      "ok", "completed", "success",
                      "succeeded") \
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
                           answer=None,
                           task_id: str = "") -> str:
    """Instant/background answer: a brief progress card, no cursor,
    no fake steps.  Returns the task id.

    Done requires the answer itself as evidence: calling this
    without a non-empty answer used to fabricate an "Answered"
    card for work nobody had done, so that now lands unverified.
    The answer text is not put on the card (it can be private);
    only its existence is recorded."""
    task = TrackedTask(tracker, goal, lane="instant", kind="instant",
                       task_id=task_id)
    with task:
        task.note("Answering")
        if isinstance(answer, str) and answer.strip():
            task.done(detail="Answered",
                      evidence="answer produced")
        else:
            task.done(detail="No answer was produced",
                      evidence="missing answer", verified=False)
    return task.id



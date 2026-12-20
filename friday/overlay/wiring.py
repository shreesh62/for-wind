"""Adapters that feed real executor work into progress + cursor.

Every lane JARVIS works in reports through the same tracker, so the
overlay/panel show one honest picture whether the work is a Chrome
DOM click, a UIA action, a terminal command, a scheduled job, a
sign-in, a DM dry-run, or a file/system operation.  Work with no
visible target (terminal, scheduler, instant answers) deliberately
produces progress-only cards -- no cursor theatre.
"""
from __future__ import annotations

import contextlib
import threading
import time
from typing import Callable, Iterator, Optional, Sequence

from friday.overlay.privacy import command_label, safe_text


_current = threading.local()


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
            if tracker else task_id
        self._finished = False

    def __enter__(self) -> "TrackedTask":
        self._previous = getattr(_current, "task_id", "")
        _current.task_id = self.id
        if self.tracker:
            self.tracker.task_started(self.id)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        _current.task_id = getattr(self, "_previous", "")
        if self.tracker and not self._finished:
            if exc is not None:
                self.tracker.task_error(
                    self.id, error=f"{type(exc).__name__}: {exc}")
            else:
                self.tracker.task_done(self.id)
        return False

    def plan(self, steps: Sequence[dict], *,
             total_known: bool = True) -> None:
        if self.tracker:
            self.tracker.plan_ready(self.id, steps,
                                    total_known=total_known)

    def step(self, index: int, action: str, target: str = "", **kw):
        if self.tracker:
            self.tracker.step_started(self.id, index, action=action,
                                      target=target, **kw)

    def step_done(self, index: int, **kw):
        if self.tracker:
            self.tracker.step_done(self.id, index, **kw)

    def note(self, detail: str, *, state: str = ""):
        if self.tracker:
            self.tracker.note(self.id, detail, state=state)

    def done(self, **kw):
        self._finished = True
        if self.tracker:
            self.tracker.task_done(self.id, **kw)

    def error(self, error: str, *, state: str = "error"):
        self._finished = True
        if self.tracker:
            self.tracker.task_error(self.id, error=error, state=state)

    def progress_only(self, reason: str, phase: str = "moving"):
        """Record honestly that no cursor will be shown, and why."""
        if self.cursor:
            intent = self.cursor.intent(
                self.id, phase, None, label="", delivery="none")
            intent.reason = reason
            if self.tracker:
                self.tracker.cursor_intent(self.id, intent.summary())


def tracked(tracker, goal: str, **kw) -> TrackedTask:
    return TrackedTask(tracker, goal, **kw)


def run_terminal_tracked(tracker, cursor, runner, argv, *,
                         approved: bool = False,
                         timeout_s: Optional[float] = None,
                         task_id: str = "") -> object:
    """Terminal command with progress.  Label is program-only;
    output is never put on the overlay (it can contain anything)."""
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
        ok = bool(getattr(result, "ok", False))
        classification = getattr(result, "classification", None)
        level = getattr(classification, "level", "")
        if level == "approval" and not ok:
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
    goal = getattr(job, "goal", str(job))
    task = TrackedTask(tracker, goal, lane="scheduled",
                       kind="scheduler", cursor=cursor,
                       task_id=task_id)
    with task:
        task.note("Scheduled job running")
        task.progress_only(
            "scheduled work runs in the background; progress only")
        result = run_fn(job)
        status = str((result or {}).get("status", "done"))
        detail = safe_text((result or {}).get("detail", ""))
        if status in ("done", "ok"):
            task.done(detail=detail or "Scheduled job done")
        elif status in ("queued", "waiting_approval",
                        "needs_approval"):
            task.tracker.waiting_approval(
                task.id, detail=detail or "Waiting")
            task._finished = True
        elif status == "killed":
            task.error(detail or "kill switch tripped",
                       state="killed")
        elif status == "denied":
            task.error(detail or "not allowed", state="denied")
        else:
            task.error(detail or f"scheduled job {status}")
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
        task.step(0, "open", label=task.tracker.get(task.id)
                  ["steps"][0]["label"])
        result = run_fn()
        status = str(getattr(result, "status", "")
                     or (result.get("status") if isinstance(result, dict)
                         else ""))
        if status in ("signed_in", "already_signed_in", "done", "ok"):
            task.done(detail="Signed in", evidence="session verified")
        elif status in ("needs_human", "captcha", "two_factor",
                        "waiting_approval", "needs_approval",
                        "human_lane", "needs_choice",
                        "needs_credential"):
            task.tracker.waiting_approval(
                task.id,
                detail="Waiting for you (CAPTCHA / 2FA / approval)")
            task._finished = True
            if cursor:
                cursor.intent(task.id, "approval", None,
                              label="Needs you", delivery="none")
        elif status in ("denied", "refused", "toggle_off",
                        "phishing"):
            task.error("sign-in refused", state="denied")
        elif status == "killed":
            task.error("stopped", state="killed")
        else:
            task.error(safe_text(
                getattr(result, "detail", "") or status
                or "sign-in did not complete"))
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
    for step in getattr(plan, "steps", []) or []:
        steps.append({
            "action": getattr(step, "action", ""),
            "target": getattr(step, "target", ""),
            "typed_chars": len(getattr(step, "text", "") or "")
            if getattr(step, "action", "") == "type" else None})
    task = TrackedTask(tracker, goal, lane="messaging", kind="dm",
                       cursor=cursor, task_id=task_id)
    with task:
        task.plan(steps)
        for i, step in enumerate(steps):
            task.step(i, step["action"], step["target"],
                      typed_chars=step["typed_chars"])
            task.progress_only(
                "dry run: nothing is clicked or sent")
            task.step_done(i, evidence="preview only, not sent",
                           delivery="none", effect="none")
        task.done(detail="Dry run complete; nothing sent",
                  evidence="preview only")
    return {"dry_run": True, "sent": False, "recipient": recipient,
            "app": app, "steps": len(steps), "task_id": task.id}


def system_action_tracked(tracker, cursor, label: str,
                          run_fn: Callable, *, kind: str = "system",
                          lane: str = "system",
                          task_id: str = "") -> object:
    """File/system action (open folder, volume, screenshot...)."""
    task = TrackedTask(tracker, label, lane=lane, kind=kind,
                       cursor=cursor, task_id=task_id)
    with task:
        task.plan([{"action": "run", "label": safe_text(label)}])
        task.step(0, "run", label=safe_text(label))
        task.progress_only(
            "system action has no cursor target; progress only")
        result = run_fn()
        task.step_done(0, evidence="action completed",
                       delivery="system", effect="confirmed")
        task.done(detail=safe_text(label) + " done")
    return result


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


@contextlib.contextmanager
def cooperative_pause(tracker, task_id: str, *,
                      kill_check: Optional[Callable[[], bool]] = None,
                      sleeper: Callable[[float], None] = time.sleep,
                      poll_s: float = 0.05,
                      max_wait_s: Optional[float] = None
                      ) -> Iterator[Callable[[], str]]:
    """Yield a ``check()`` the executor calls between steps.

    Returns "run" normally; blocks while paused (marking the card
    paused), returns "cancel" when cancelled/killed.  Bounded by
    ``max_wait_s`` when given so a forgotten pause cannot wedge a
    lane forever in tests."""
    waited = 0.0

    def check() -> str:
        nonlocal waited
        while True:
            if kill_check and kill_check():
                return "cancel"
            flags = tracker.control_flags(task_id) if tracker \
                else {"cancel": False, "pause": False}
            if flags["cancel"]:
                return "cancel"
            if not flags["pause"]:
                return "run"
            if tracker:
                tracker.mark_paused(task_id)
            if max_wait_s is not None and waited >= max_wait_s:
                return "cancel"
            sleeper(poll_s)
            waited += poll_s

    yield check

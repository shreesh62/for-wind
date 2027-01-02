"""Real task-progress state: executor events in, honest UI out.

Design rules (the anti-fake-progress contract):

- Progress is *derived from executor events only*.  There is no
  timer-driven percentage, no "almost done" theatre.  A step fraction
  is shown only when the executor declared a real step list, and it
  counts verified/completed steps, never elapsed time.
- Unknown-length work (a model call, a terminal command, a wait)
  shows an indeterminate activity state with elapsed time, not a %.
- Every state a human cares about is distinct: queued, planning,
  running, verifying, retrying, repairing, waiting_approval,
  blocked, paused, cancelling, done, error, denied, killed,
  interrupted (after restart).  Terminal states are sticky.
- Concurrent tasks are first-class: each has its own card, lane
  (foreground/background/scheduled/terminal/...) and agent label;
  the snapshot orders active work first and caps finished history so
  the UI stays uncluttered.
- Cancel/pause/resume are cooperative flags the executor polls
  between steps; requesting one is itself an event, and the card
  says "cancelling…" until the executor confirms.  Nothing pretends
  a running step stopped mid-flight.
- Labels/evidence pass through ``privacy`` redaction on the way in,
  so a secret can never reach the overlay, the panel, or a fixture.
- Events carry a monotonic sequence number; a reconnecting UI asks
  for ``since=<seq>`` and replays exactly what it missed.  A bounded
  ring buffer keeps memory flat during soaks.

Original implementation.  Mechanism context (see NOTICE.md):
openSkydive (Apache-2.0) shares one protocol-fixture file across
daemon/frontend/tests -- ``fixtures.jsonl`` beside this module is
that idea, with JARVIS's own event schema.  No code was copied.
"""
from __future__ import annotations

import bisect
import contextlib
import itertools
import re
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

from friday.overlay.privacy import (
    evidence_label, safe_goal, safe_text, step_label)

SCHEMA = "jarvis.progress/1"

TASK_STATES = (
    "queued", "planning", "running", "verifying", "retrying",
    "repairing", "waiting_approval", "blocked", "paused",
    "cancelling", "done", "error", "denied", "killed",
    "interrupted", "unverified",
)
TERMINAL_STATES = frozenset(
    ("done", "error", "denied", "killed", "interrupted",
     "unverified"))
ACTIVE_STATES = frozenset(s for s in TASK_STATES
                          if s not in TERMINAL_STATES)

EVENT_KINDS = (
    "task_queued", "task_started", "plan_ready", "step_started",
    "target_resolved", "cursor_intent", "step_verifying",
    "step_done", "step_failed", "retry", "repair", "waiting_approval",
    "approval_decided", "blocked", "paused", "resumed",
    "cancel_requested", "task_done", "task_error", "task_denied",
    "task_killed", "note",
)

LANES = ("foreground", "background", "scheduled", "terminal",
         "system", "signin", "messaging", "files", "instant")


@dataclass
class StepView:
    index: int
    label: str
    action: str = ""
    status: str = "pending"   # pending|current|done|failed|skipped
    attempts: int = 0
    evidence: str = ""
    delivery: str = ""        # cdp_dom|uia_pattern|foreground|...
    effect: str = ""          # confirmed|unconfirmed|none
    started_at: Optional[float] = None
    finished_at: Optional[float] = None

    def to_dict(self, now: float) -> dict:
        elapsed = None
        if self.started_at is not None:
            end = self.finished_at or now
            import math
            if all(isinstance(v, (int, float))
                   and not isinstance(v, bool)
                   and math.isfinite(float(v))
                   for v in (end, self.started_at)):
                elapsed = round(max(0.0, end - self.started_at), 2)
        # Serialisation boundary: a mutated/corrupt status
        # or label must not serialise verbatim (secret-shaped
        # status reached the panel/overlay raw).
        return {"index": self.index,
                "label": safe_text(self.label, limit=90),
                "action": safe_text(self.action, limit=32),
                "status": self.status if self.status in (
                    "pending", "current", "done", "failed",
                    "skipped") else "unknown",
                "attempts": self.attempts,
                "evidence": evidence_label(self.evidence),
                "delivery": safe_text(self.delivery, limit=32),
                "effect": safe_text(self.effect, limit=32),
                "elapsed_s": elapsed}


@dataclass
class TaskView:
    id: str
    goal: str
    lane: str = "foreground"
    agent: str = "JARVIS"
    kind: str = "operator"    # operator|terminal|scheduler|signin|dm|system|file|instant
    state: str = "queued"
    detail: str = ""
    steps: List[StepView] = field(default_factory=list)
    steps_total_known: bool = False
    current_step: Optional[int] = None
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    approval_id: str = ""
    error: str = ""
    evidence: str = ""
    cancel_requested: bool = False
    pause_requested: bool = False
    queue_position: Optional[int] = None
    cursor: Optional[dict] = None   # latest cursor intent summary
    last_seq: int = 0

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def steps_done(self) -> int:
        # Skipped optional steps (a dialog that never appeared)
        # are completed work, not missing progress.
        return sum(1 for s in self.steps
                   if s.status in ("done", "skipped"))

    def fraction(self) -> Optional[float]:
        """Verified-step fraction, or None when the total is not a
        real declared plan.  Never time-based, never invented."""
        if not self.steps_total_known or not self.steps:
            return None
        if self.state == "done" and all(
                s.status in ("done", "skipped")
                for s in self.steps):
            return 1.0
        # All steps landed is not a finished task until the
        # task itself is verified done: never 1.0 (100%)
        # while running/verifying/unverified/error/killed.
        done = self.steps_done()
        if done == len(self.steps):
            return 0.99
        return round(done / len(self.steps), 4)

    def to_dict(self, now: Optional[float] = None) -> dict:
        now = time.time() if now is None else now
        start = self.started_at or self.created_at
        end = self.finished_at or now
        # One pass over steps: this runs per task per snapshot
        # poll, and previously scanned steps four times
        # (current/next, completed, all, steps_done, fraction).
        step_dicts = []
        completed = []
        done_count = 0
        verified_count = 0
        current = None
        nxt = None
        cur = self.current_step if isinstance(
            self.current_step, int) and not isinstance(
            self.current_step, bool) \
            and 0 <= self.current_step < len(self.steps) else None
        for i, step in enumerate(self.steps):
            d = step.to_dict(now)
            step_dicts.append(d)
            if step.status in ("done", "skipped"):
                done_count += 1
                if step.status == "done":
                    verified_count += 1
                completed.append(d)
            elif step.status == "failed":
                completed.append(d)
            if cur is not None and i == cur:
                # The pointed-at step is current even after it
                # fails: the card must name what just failed.
                current = d
            elif nxt is None and step.status == "pending" \
                    and (cur is None or i > cur):
                # Before any step starts (or after a re-plan
                # replaced the current step) the first pending
                # step IS the next step; showing none hid the
                # declared plan's head.
                nxt = d
        if not self.steps_total_known or not self.steps:
            fraction = None
        elif self.state == "done" and done_count == len(self.steps):
            fraction = 1.0
        elif done_count == len(self.steps):
            # Steps complete != task verified done (see
            # fraction()): cap below 100%.
            fraction = 0.99
        else:
            fraction = round(done_count / len(self.steps), 4)
        from friday.secrets_text import contains_secret

        def _id(value, limit):
            # Ids are system hex: safe_text would mangle
            # them as token-shaped. Only a genuinely
            # secret-shaped mutated id is redacted.
            if not isinstance(value, str):
                return ""
            return "[redacted]" if contains_secret(value) \
                else value[:limit]

        return {
            "id": _id(self.id, 128),
            "goal": safe_goal(self.goal),
            "lane": self.lane if self.lane in LANES
                    else "foreground",
            "agent": safe_text(self.agent, limit=32) or "JARVIS",
            "kind": safe_text(self.kind, limit=24) or "operator",
            "state": self.state if self.state in TASK_STATES
                     else "unknown",
            "detail": safe_text(self.detail),
            "steps": step_dicts,
            "steps_done": done_count,
            # Skipped steps are complete, not verified.
            "steps_verified": verified_count,
            "steps_total": len(self.steps)
            if self.steps_total_known else None,
            "fraction": fraction,
            "current_step": current, "next_step": nxt,
            "completed_steps": completed,
            "elapsed_s": round(max(0.0, end - start), 2)
            if all(isinstance(v, (int, float))
                   and not isinstance(v, bool)
                   for v in (end, start)) else 0.0,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "approval_id": _id(self.approval_id, 256),
            "error": safe_text(self.error),
            "evidence": evidence_label(self.evidence),
            "cancel_requested": self.cancel_requested,
            "pause_requested": self.pause_requested,
            "queue_position": self.queue_position,
            "cursor": self.cursor,
            "can_cancel": self.state in ACTIVE_STATES
            and not self.cancel_requested,
            # Affordances mirror the request_* guards exactly:
            # a card must never offer pause/resume that the
            # tracker will refuse (cancelled, terminal, or
            # already pause-requested work).
            "can_pause": self.state in (
                "running", "verifying", "retrying", "repairing",
                "planning", "queued")
            and not self.cancel_requested
            and not self.pause_requested,
            "can_resume": not self.terminal
            and not self.cancel_requested
            and (self.state == "paused"
                 or self.pause_requested),
            "last_seq": self.last_seq,
        }

@dataclass
class ProgressEvent:
    seq: int
    kind: str
    task_id: str
    at: float
    data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"schema": SCHEMA, "seq": self.seq, "kind": self.kind,
                "task_id": self.task_id, "at": round(self.at, 3),
                "data": self.data}


class ProgressTracker:
    """Thread-safe event sink + task store.  Executors emit; the
    overlay window, panel and Tauri shell read snapshots/events."""

    def __init__(self, *, clock: Callable[[], float] = time.time,
                 max_events: int = 2000, max_finished: int = 30,
                 on_event: Optional[Callable[[ProgressEvent], None]]
                 = None):
        self._clock = clock
        self._lock = threading.RLock()
        self._seq = itertools.count(1)
        self._tasks: Dict[str, TaskView] = {}
        self._order: List[str] = []
        self._events: List[ProgressEvent] = []
        def _cap(value, default, lo, hi):
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)):
                return default
            import math
            try:
                if not math.isfinite(float(value)):
                    return default
            except OverflowError:
                return default
            return max(lo, min(hi, int(value)))
        self._max_events = _cap(max_events, 2000, 100, 10000)
        self._max_finished = _cap(max_finished, 30, 1, 1000)
        self._listeners: List[Callable[[ProgressEvent], None]] = []
        if callable(on_event):
            self._listeners.append(on_event)
        # Events queued for listener dispatch outside the state
        # lock, in seq order (see _guard/_dispatch_pending).
        self._pending_notify: List = []
        self._dispatch_lock = threading.Lock()
        self._dispatch_owner: Optional[int] = None
        # Per-task serialised dict cache for snapshot():
        # {task_id: (field key, dict)}.  The panel polls
        # snapshot ~1.2s and re-serialising every task/step
        # (safe_text redaction battery per field) cost ~20ms
        # at 100 tasks x 20 steps although almost nothing
        # changed between polls.  The key carries every
        # field to_dict reads except `now`; elapsed fields
        # are re-patched on a hit, so a hit is byte-identical
        # to a fresh to_dict(now).  Any field mutation --
        # emitted or direct -- changes the key and misses.
        self._snapshot_cache: Dict[str, tuple] = {}

    def _now(self) -> float:
        """Corrupt clock is unknown time (0.0), never a crash
        in snapshot/elapsed arithmetic."""
        try:
            value = self._clock()
        except Exception:
            return 0.0
        if isinstance(value, bool) or not isinstance(
                value, (int, float)):
            return 0.0
        try:
            import math
            return float(value) if math.isfinite(
                float(value)) else 0.0
        except OverflowError:
            return 0.0

    MAX_LISTENERS = 64
    MAX_ACTIVE_TASKS = 500
    MAX_STEPS = 1000

    # ---------------------------------------------------------- plumbing
    def add_listener(self, fn) -> bool:
        """Register a listener (deduped, capped). False if refused."""
        if not callable(fn):
            return False
        with self._lock:
            if any(existing is fn for existing in self._listeners):
                return True
            if len(self._listeners) >= self.MAX_LISTENERS:
                return False
            self._listeners.append(fn)
            return True

    def remove_listener(self, fn) -> bool:
        """Unregister a listener (SSE stream teardown). False
        when it was not registered; never raises on corrupt
        input, so a finally-block can call it blindly."""
        with self._lock:
            before = len(self._listeners)
            self._listeners = [
                existing for existing in self._listeners
                if existing is not fn]
            return len(self._listeners) != before

    @contextlib.contextmanager
    def _guard(self):
        """State lock + ordered listener dispatch after release.

        Listeners used to run under the lock: a slow listener
        stalled every executor, and one waiting on a thread that
        needed the tracker deadlocked. Events are queued in seq
        order while locked and dispatched by the outermost guard
        exit, so ordering is preserved without holding the lock.
        A listener that re-enters the tracker queues its events
        behind the current batch instead of recursing.
        """
        outermost = not self._lock._is_owned() \
            if hasattr(self._lock, "_is_owned") else True
        with self._lock:
            yield
        if outermost:
            self._dispatch_pending()

    def _dispatch_pending(self) -> None:
        ident = threading.get_ident()
        if self._dispatch_owner == ident:
            return  # outer dispatch loop will pick these up
        if not self._dispatch_lock.acquire(blocking=False):
            return  # another thread is dispatching; it drains
            # until the queue is empty, including our events
        self._dispatch_owner = ident
        try:
            while True:
                with self._lock:
                    batch, self._pending_notify = \
                        self._pending_notify, []
                if not batch:
                    return
                for event, listeners in batch:
                    for fn in listeners:
                        try:
                            fn(event)
                        except Exception as exc:
                            # Broken listener must not break
                            # execution, but failure is named.
                            self.last_listener_error = \
                                type(exc).__name__
        finally:
            self._dispatch_owner = None
            self._dispatch_lock.release()
            # Race: events queued between the empty check and
            # releasing the dispatch lock would otherwise wait
            # for the next emit. Re-check once.
            with self._lock:
                leftover = bool(self._pending_notify)
            if leftover:
                self._dispatch_pending()

    def _emit_locked(self, kind: str, task: TaskView,
                     data: Optional[dict] = None) -> ProgressEvent:
        event = ProgressEvent(seq=next(self._seq), kind=kind,
                              task_id=task.id, at=self._now(),
                              data=data or {})
        task.last_seq = event.seq
        self._events.append(event)
        if len(self._events) > self._max_events:
            del self._events[:len(self._events) - self._max_events]
        # Queue for dispatch outside the lock (see _guard): seq
        # order is preserved, listeners cannot stall or deadlock
        # state mutation. Bounded by the event ring's own churn:
        # dispatch runs on every outermost guard exit.
        self._pending_notify.append((event, list(self._listeners)))
        if len(self._pending_notify) > self._max_events:
            del self._pending_notify[
                :len(self._pending_notify) - self._max_events]
        return event

    def _task(self, task_id: str) -> Optional[TaskView]:
        if not isinstance(task_id, str):
            return None  # unhashable/corrupt id is unknown
        return self._tasks.get(task_id)

    def _set_state(self, task: TaskView, state: str) -> bool:
        if task.terminal and state != task.state:
            return False  # terminal is sticky
        task.state = state
        if state in TERMINAL_STATES and task.finished_at is None:
            task.finished_at = self._now()
        return True

    @staticmethod
    def _parked(task: TaskView) -> bool:
        """Parked on a human/pause/cancel: stale executor
        events (a late step_started, note, mark_paused from
        a previous pause cycle) must not un-park the card.
        Only the resolving action does: approval_decided,
        request_resume, request_cancel, task_error/done
        confirmation, or a terminal transition."""
        return task.state in (
            "paused", "waiting_approval", "blocked",
            "cancelling") or task.cancel_requested is True

    def _prune_finished_locked(self) -> None:
        finished = [tid for tid in self._order
                    if self._tasks[tid].terminal]
        excess = len(finished) - self._max_finished
        if excess <= 0:
            return
        drop = set(finished[:excess])
        for tid in drop:
            del self._tasks[tid]
        self._order = [tid for tid in self._order
                       if tid not in drop]

    def _refresh_queue_positions_locked(self) -> None:
        queued = [self._tasks[tid] for tid in self._order
                  if self._tasks[tid].state == "queued"]
        for i, task in enumerate(queued):
            task.queue_position = i + 1
        for tid in self._order:
            task = self._tasks[tid]
            if task.state != "queued":
                task.queue_position = None

    # ------------------------------------------------------------- tasks
    def create_task(self, goal: str, *, task_id: str = "",
                    lane: str = "foreground", agent: str = "JARVIS",
                    kind: str = "operator",
                    state: str = "queued") -> str:
        with self._guard():
            if isinstance(task_id, str) and task_id:
                tid = task_id
                if tid not in self._tasks:
                    # Identity is exact or refused: truncating /
                    # redacting an id collides distinct tasks
                    # into one card past the cap.  But an id is
                    # not a display label: validating it with
                    # safe_text refused ~2% of generated uuid
                    # hex ids, whose digit runs match the phone
                    # pattern ("b48739947960" -> "b[number]"),
                    # so queued tasks silently lost their card
                    # (crazy171 rotating compound failures).  An
                    # opaque identifier token is valid identity
                    # unless it is itself PII/secret-shaped as a
                    # whole (bare phone-length digit run, email,
                    # secret shape); anything outside the token
                    # charset keeps the old redaction check.
                    if len(task_id) > 128 or \
                            task_id != task_id.strip() or \
                            any(unicodedata.category(ch) in
                                ("Cc", "Cf", "Cs")
                                for ch in task_id):
                        return ""
                    from friday.secrets_text import contains_secret
                    if contains_secret(task_id):
                        return ""
                    if re.fullmatch(
                            r"[A-Za-z0-9][A-Za-z0-9._:\-]*",
                            task_id):
                        _digits = re.sub(r"\D", "", task_id)
                        if re.fullmatch(r"\+?\d[\d\-]*", task_id) \
                                and len(_digits) >= 10:
                            return ""  # bare phone-shaped id
                    elif safe_text(task_id, limit=128) != task_id:
                        return ""
            else:
                tid = uuid.uuid4().hex[:12]
            if tid in self._tasks:
                # Idempotent only for the same task; reusing an id
                # for different work must not fabricate creation.
                _old = self._tasks[tid]
                return tid if _old.goal == safe_goal(goal) \
                    and _old.lane == (lane if lane in LANES
                                      else "foreground") \
                    and _old.kind == (safe_text(kind, limit=24)
                                      or "operator") \
                    and _old.agent == (safe_text(agent, limit=32)
                                       or "JARVIS") else ""
            active = sum(1 for t in self._tasks.values()
                         if not t.terminal)
            if active >= self.MAX_ACTIVE_TASKS:
                # Refuse rather than grow without bound; callers
                # already tolerate unknown ids on later updates.
                return ""
            task = TaskView(
                id=tid, goal=safe_goal(goal),
                lane=lane if lane in LANES else "foreground",
                agent=safe_text(agent, limit=32) or "JARVIS",
                kind=safe_text(kind, limit=24) or "operator",
                # Creation cannot fabricate a terminal outcome,
                # nor a cancelling state nobody requested and
                # no executor will ever confirm (wedged active).
                state=state if state in ACTIVE_STATES
                and state != "cancelling" else "queued",
                created_at=self._now())
            if task.state not in ("queued", "waiting_approval"):
                task.started_at = task.created_at
            self._tasks[tid] = task
            self._order.append(tid)
            self._refresh_queue_positions_locked()
            self._emit_locked("task_queued", task,
                              {"goal": task.goal, "lane": task.lane,
                               "kind": task.kind, "state": task.state})
            return tid

    def get(self, task_id: str) -> Optional[dict]:
        with self._guard():
            task = self._task(task_id)
            return self._task_dict_cached(
                task, self._now()) if task else None

    def task_started(self, task_id: str, *, detail: str = "") -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal or self._parked(task):
                return
            clean_detail = safe_text(detail) if detail else ""
            if task.started_at is not None and \
                    task.state == "running" and \
                    (not clean_detail
                     or clean_detail == task.detail):
                return  # idempotent re-start: no event churn
            if task.started_at is None:
                task.started_at = self._now()
            if task.pause_requested is not True:
                self._set_state(task, "running")
            if clean_detail:
                task.detail = clean_detail
            self._refresh_queue_positions_locked()
            self._emit_locked("task_started", task,
                              {"detail": task.detail})

    def plan_ready(self, task_id: str,
                   steps: Sequence[dict], *,
                   total_known: bool = True) -> None:
        """Declare the real step list.  ``steps`` items:
        {action, target, label?, typed_chars?}.  Labels are built
        here so typed content can never leak through a caller."""
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if not isinstance(steps, (list, tuple)):
                return
            raw_steps = list(steps)
            truncated = len(raw_steps) > self.MAX_STEPS
            views = []
            for i, s in enumerate(raw_steps[:self.MAX_STEPS]):
                if not isinstance(s, dict):
                    s = {"action": ""}  # never str() a corrupt step
                action = safe_text(s.get("action") or "", limit=32)
                label = s.get("label") or step_label(
                    action, s.get("target", ""),
                    typed_chars=s.get("typed_chars"))
                views.append(StepView(
                    index=i, label=safe_text(label, limit=90),
                    action=action))
            # Preserve already-finished steps if a re-plan extends
            # the list mid-task (repair tails).
            for old in task.steps:
                if old.status in ("done", "failed", "skipped") \
                        and 0 <= old.index < len(views) and \
                        views[old.index].label == old.label and \
                        views[old.index].action == old.action:
                    # Only the same step keeps its outcome; a
                    # re-plan replacing it is new work, not
                    # already-done work.
                    views[old.index] = old
            # A re-plan that drops declared steps (shorter
            # list, or a finished step past the new end) makes
            # the total unknown: fraction over the truncated
            # remainder would fabricate completion.
            _dropped = len(views) < len(task.steps) or any(
                old.status in ("done", "failed", "skipped")
                and old.index >= len(views)
                for old in task.steps)
            if task.cancel_requested is True:
                return
            # A re-plan replacing the in-flight step: that
            # step is pending new work, not current, and the
            # detail naming the old step is stale evidence.
            if isinstance(task.current_step, int) and \
                    not isinstance(task.current_step, bool) and \
                    0 <= task.current_step < len(views) and \
                    views[task.current_step].status != "current":
                _old_label = task.steps[task.current_step].label \
                    if task.current_step < len(task.steps) \
                    else ""
                if task.detail == _old_label:
                    task.detail = ""
                task.current_step = None
            task.steps = views
            task.steps_total_known = (
                total_known is True and bool(views)
                and not truncated and not _dropped)
            if task.state in ("queued", "planning") and \
                    task.pause_requested is not True:
                self._set_state(task, "running")
                if task.started_at is None:
                    task.started_at = self._now()
            self._emit_locked("plan_ready", task, {
                "steps": [s.label for s in views],
                "steps_total": len(views)
                if task.steps_total_known else None})

    def step_started(self, task_id: str, index: int, *,
                     action: str = "", target: str = "",
                     label: str = "",
                     typed_chars: Optional[int] = None,
                     attempt: int = 1) -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal or self._parked(task):
                return
            # MAX_STEPS is the memory bound plan_ready already
            # enforces; a sparse index must not materialise
            # 10k placeholder StepViews (and a ~1.5MB snapshot).
            if isinstance(index, bool) or not isinstance(
                    index, int) or not 0 <= index < self.MAX_STEPS:
                return
            if isinstance(attempt, bool) or not isinstance(
                    attempt, (int, float)):
                attempt = 1
            else:
                try:
                    import math as _math
                    attempt = max(1, min(1000, int(attempt))) \
                        if _math.isfinite(float(attempt)) else 1
                except OverflowError:
                    attempt = 1000 if attempt > 0 else 1
            if task.steps_total_known and \
                    index >= len(task.steps):
                return  # beyond the declared plan: no new total
            while len(task.steps) <= index:
                task.steps.append(StepView(
                    index=len(task.steps), label="Working"))
            step = task.steps[index]
            if step.status in ("done", "skipped"):
                return  # landed/skipped work is not restarted
            if action:
                step.action = safe_text(action, limit=32)
            # No new label/target/action: the planned label
            # ("Clicking x") is the evidence; recomputing
            # from empty args degraded it to bare
            # "Clicking", losing WHAT the step acts on.
            if label or target or action or \
                    step.label in ("", "Working"):
                step.label = safe_text(
                    label or step_label(
                        action or step.action, target,
                        typed_chars=typed_chars),
                    limit=90)
            step.status = "current"
            step.attempts = max(step.attempts, attempt)
            if step.started_at is None or attempt > 1:
                step.started_at = self._now()
            step.finished_at = None
            task.current_step = index
            task.detail = step.label
            self._set_state(
                task, "retrying" if attempt > 1 else "running")
            self._emit_locked("step_started", task, {
                "index": index, "label": step.label,
                "action": step.action, "attempt": attempt})

    def cursor_intent(self, task_id: str, intent: dict) -> None:
        """Record where the virtual cursor is going (or why it is
        not: ``visible: false`` + reason = progress-only honesty)."""
        with self._guard():
            task = self._task(task_id)
            if not task:
                return
            if not isinstance(intent, dict):
                return
            if task.terminal and intent.get("phase") not in (
                    "success", "error"):
                # Terminal status may still be shown; stale
                # work phases may not resurrect the cursor.
                return
            def _clean_geometry(value):
                if not isinstance(value, dict):
                    return None
                out = {}
                for key in ("x", "y", "w", "h"):
                    if key not in value:
                        continue
                    if isinstance(value[key], bool) or not isinstance(
                            value[key], (int, float)):
                        return None
                    try:
                        number = float(value[key])
                    except OverflowError:
                        return None
                    if key in ("w", "h") and number < 0:
                        return None
                    if abs(number) > 1_000_000:
                        return None  # corrupt geometry
                    import math
                    if not math.isfinite(number):
                        return None
                    out[key] = round(number, 2)
                return out or None
            clean = {
                "visible": intent.get("visible") is True,
                "phase": safe_text(intent.get("phase", ""), limit=24),
                "label": safe_text(intent.get("label", ""), limit=90),
                "reason": safe_text(intent.get("reason", ""),
                                    limit=160),
                "delivery": safe_text(intent.get("delivery", ""),
                                      limit=32),
                "target": _clean_geometry(intent.get("target")),
                "highlight": _clean_geometry(
                    intent.get("highlight")),
            }
            prev = task.cursor or {}
            # Dedupe only a truly identical intent: the same
            # phase/label at a *new* target (status dock ->
            # real editor window) is new evidence and must
            # land as its own event, or the anchored move is
            # invisible to every observer of the event stream.
            if prev.get("visible") == clean["visible"] and \
                    prev.get("phase") == clean["phase"] and \
                    prev.get("label") == clean["label"] and \
                    prev.get("target") == clean["target"] and \
                    prev.get("highlight") == clean["highlight"] and \
                    prev.get("reason") == clean["reason"] and \
                    prev.get("delivery") == clean["delivery"]:
                task.cursor = clean
                return  # same phase+label consecutively: update, no dup event
            task.cursor = clean
            self._emit_locked("cursor_intent", task, clean)

    def step_verifying(self, task_id: str, index: int) -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal or \
                    isinstance(index, bool) or \
                    not isinstance(index, int) or \
                    not 0 <= index < len(task.steps):
                return
            if task.steps[index].status in (
                    "done", "failed", "skipped"):
                return  # terminal step is not re-verified
            if task.state == "verifying" and \
                    task.detail == "Checking it worked" and \
                    task.current_step == index:
                return
            if self._parked(task):
                return
            self._set_state(task, "verifying")
            task.detail = "Checking it worked"
            self._emit_locked("step_verifying", task,
                              {"index": index})

    def step_done(self, task_id: str, index: int, *,
                  evidence: str = "", delivery: str = "",
                  effect: str = "") -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if isinstance(index, bool) or \
                    not isinstance(index, int) or \
                    not 0 <= index < len(task.steps):
                return  # no step, no fabricated step_done event
            if task.steps[index].status in (
                    "done", "skipped", "failed"):
                return  # terminal step outcome is sticky
            label = evidence_label(evidence)
            if True:
                step = task.steps[index]
                step.status = "done"
                step.evidence = label
                step.delivery = safe_text(delivery, limit=32)
                step.effect = safe_text(effect, limit=24)
                step.finished_at = self._now()
            if task.evidence == "" and evidence:
                task.evidence = label
            if not self._parked(task):
                self._set_state(task, "running")
            self._emit_locked("step_done", task, {
                "index": index,
                "evidence": label,
                "steps_done": task.steps_done(),
                "steps_total": len(task.steps)
                if task.steps_total_known else None})

    def step_failed(self, task_id: str, index: int, *,
                    evidence: str = "", will_retry: bool = False,
                    repairing: bool = False) -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal:
                return
            will_retry = will_retry is True
            repairing = repairing is True
            if isinstance(index, bool) or \
                    not isinstance(index, int) or \
                    not 0 <= index < len(task.steps):
                return
            if task.steps[index].status in ("done", "skipped"):
                return  # a landed step cannot later fail/retry
            if task.steps[index].status == "failed" \
                    and not will_retry and not repairing:
                return
            label = evidence_label(evidence)
            if True:
                step = task.steps[index]
                step.evidence = label
                if not will_retry and not repairing:
                    step.status = "failed"
                    step.finished_at = self._now()
            state = "repairing" if repairing else \
                "retrying" if will_retry else "running"
            if not self._parked(task):
                self._set_state(task, state)
            task.detail = ("Fixing that and trying another way"
                           if repairing else
                           "Trying again" if will_retry else label)
            self._emit_locked(
                "repair" if repairing else
                "retry" if will_retry else "step_failed",
                task, {"index": index, "evidence": label})

    def step_skipped(self, task_id: str, index: int, *,
                     evidence: str = "") -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if isinstance(index, bool) or \
                    not isinstance(index, int) or \
                    not 0 <= index < len(task.steps):
                return
            if task.steps[index].status in (
                    "done", "skipped", "failed"):
                return
            label = evidence_label(evidence)
            if True:
                step = task.steps[index]
                step.status = "skipped"
                step.evidence = label
                step.finished_at = self._now()
            if not self._parked(task):
                self._set_state(task, "running")
            self._emit_locked("step_failed", task, {
                "index": index, "skipped": True,
                "evidence": label})

    def waiting_approval(self, task_id: str, *,
                         approval_id: str = "",
                         detail: str = "") -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal or (
                    self._parked(task)
                    and task.state != "waiting_approval"):
                return
            clean_detail = safe_text(detail) or \
                "Waiting for your approval"
            approval_id = approval_id if isinstance(
                approval_id, str) and len(approval_id) <= 256 \
                and safe_text(approval_id, limit=256) == approval_id \
                else ""  # truncated id collides approvals
            if task.state == "waiting_approval" and \
                    task.approval_id == approval_id and \
                    task.detail == clean_detail:
                return
            task.approval_id = approval_id
            task.detail = clean_detail
            self._set_state(task, "waiting_approval")
            self._emit_locked("waiting_approval", task, {
                "approval_id": approval_id, "detail": task.detail})

    def approval_decided(self, task_id: str, *,
                         approved: bool) -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal or \
                    task.state != "waiting_approval":
                return
            approved = approved is True
            task.approval_id = ""
            # The waiting detail must not survive the decision:
            # a denied card still saying "Waiting for your
            # approval" contradicts its terminal state.
            task.detail = "" if approved else "Approval denied"
            # Approved into a pending pause parks paused, not
            # running-with-a-pause-flag.
            self._set_state(
                task, "paused" if approved and
                task.pause_requested is True else
                "running" if approved else "denied")
            if approved and task.started_at is None:
                task.started_at = self._now()
            self._emit_locked("approval_decided", task,
                              {"approved": approved})
            if not approved:
                self._prune_finished_locked()

    def blocked(self, task_id: str, *, detail: str) -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal or (
                    self._parked(task)
                    and task.state != "blocked"):
                return
            clean_detail = safe_text(detail)
            if task.state == "blocked" and \
                    task.detail == clean_detail:
                return
            task.detail = clean_detail
            self._set_state(task, "blocked")
            self._emit_locked("blocked", task,
                              {"detail": task.detail})

    def note(self, task_id: str, detail: str, *,
             state: str = "") -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal or self._parked(task):
                return
            clean_detail = safe_text(detail)
            # "queued" is a real parked state (behind another
            # task, no surface, paused): callers naming it must
            # see it, not a stale planning/running card.  It
            # never overrides a human/pause/cancel park.
            if state == "queued" and task.state in (
                    "queued", "planning", "running",
                    "verifying", "retrying", "repairing"):
                target_state = "queued"
            else:
                target_state = state if state in ACTIVE_STATES \
                    and state not in (
                        "queued", "waiting_approval",
                        "cancelling", "paused") else task.state
            if task.detail == clean_detail and \
                    task.state == target_state:
                return  # repeated identical note: no churn
            task.detail = clean_detail
            if target_state != task.state:
                self._set_state(task, target_state)
                self._refresh_queue_positions_locked()
            self._emit_locked("note", task,
                              {"detail": task.detail,
                               "state": task.state})

    # ---------------------------------------------- cancel/pause/resume
    def request_cancel(self, task_id: str) -> bool:
        with self._guard():
            task = self._task(task_id)
            if not task or task.state not in ACTIVE_STATES:
                # Unknown/cancelled corrupt state is not
                # live work: cancelling it resurrected the
                # card to "cancelling" (crazy210).
                return False
            if task.cancel_requested is True:
                return True  # already requested; no dup event
            task.cancel_requested = True
            task.pause_requested = False
            self._emit_locked("cancel_requested", task, {})
            if task.state in ("queued", "waiting_approval",
                              "blocked", "paused"):
                # No executor is running this task (it never
                # started, or it is parked on a human), so nobody
                # will ever confirm a cooperative cancel: leaving
                # it "cancelling" wedges the card non-terminal
                # forever and masks every later task's card.
                # Cancel is terminal right here.
                if isinstance(task.current_step, int) and \
                        not isinstance(task.current_step, bool) and \
                        0 <= task.current_step < len(task.steps):
                    step = task.steps[task.current_step]
                    if step.status == "current":
                        step.status = "failed"
                        step.finished_at = self._now()
                task.current_step = None
                # A paused/blocked task DID run: claiming
                # "cancelled before it ran" rewrites its
                # history.  Only a never-started task gets
                # that detail.
                task.error = ("cancelled before it ran"
                              if task.started_at is None
                              else "cancelled")
                task.detail = task.error
                self._set_state(task, "killed")
                self._emit_locked("task_killed", task,
                                  {"error": task.error})
                self._refresh_queue_positions_locked()
                self._prune_finished_locked()
                return True
            self._set_state(task, "cancelling")
            task.detail = "Stopping after the current step"
            return True

    def request_pause(self, task_id: str) -> bool:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal \
                    or task.cancel_requested is True \
                    or task.state not in (
                        "running", "verifying", "retrying",
                        "repairing", "planning", "queued"):
                # Mirror can_pause exactly: waiting/blocked/
                # paused/cancelling cards offer no pause, and
                # the API must not accept one either.
                return False
            if task.pause_requested is True:
                return True
            task.pause_requested = True
            self._emit_locked("paused", task,
                              {"detail": "Pause requested"})
            return True

    def request_resume(self, task_id: str) -> bool:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal or \
                    task.cancel_requested is True or not (
                        task.state == "paused"
                        or task.pause_requested is True):
                return False
            task.pause_requested = False
            if task.state == "paused":
                # A queued task held by pause never started:
                # resume re-queues it, never fabricates
                # running.
                self._set_state(
                    task, "queued" if task.started_at is None
                    else "running")
            task.detail = "Resuming"
            self._emit_locked("resumed", task, {})
            return True

    def mark_paused(self, task_id: str) -> None:
        """Executor confirmation that it is actually holding."""
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if task.cancel_requested is True:
                # A stale pause confirmation racing a cancel
                # must not overwrite "cancelling" with
                # "paused": resume refuses cancelled work and
                # a second cancel is a no-op, so the card
                # would wedge non-terminal forever.
                return
            if task.pause_requested is not True or \
                    task.state in ("waiting_approval",
                                   "blocked", "cancelling"):
                # Stale confirmation (after resume, or racing
                # an approval/block park): pausing here would
                # steal the park and let resume bypass it.
                return
            # Pause loops poll every ~50ms and confirm each
            # pass; only the transition is an event, otherwise
            # a paused task emits 20 events/s forever, churning
            # the ring and waking every listener/overlay.
            if task.state == "paused" and task.detail == "Paused":
                return
            self._set_state(task, "paused")
            task.detail = "Paused"
            self._emit_locked("paused", task, {"detail": "Paused"})

    def control_flags(self, task_id: str) -> Dict[str, bool]:
        with self._guard():
            task = self._task(task_id)
            if not task:
                return {"cancel": False, "pause": False}
            return {"cancel": task.cancel_requested is True,
                    "pause": task.pause_requested is True}

    # ------------------------------------------------------------ finish
    def task_done(self, task_id: str, *, detail: str = "",
                  evidence: str = "", verified: bool = True) -> None:
        verified = verified is True
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if task.state in ("waiting_approval", "blocked",
                              "paused") or \
                    task.pause_requested is True:
                # Parked on a human / pause: a done claim
                # cannot bypass that gate.  "cancelling" is
                # NOT parked: the executor finishing its
                # current step and reporting done is exactly
                # how a cancel-while-running terminalises
                # (as killed, below) -- returning here wedged
                # the card non-terminal forever.
                return
            if task.cancel_requested is True or any(
                    step.status == "failed" for step in task.steps):
                verified = False
            for step in task.steps:
                if step.status == "current":
                    step.status = "done" if verified else "skipped"
                    step.finished_at = self._now()
                elif verified and step.status == "pending":
                    # Verified completion means the declared plan
                    # ran; a terminal card must not sit at a stale
                    # fraction (0/1 steps) because a step_done
                    # event was coalesced on a fast routine.
                    # Unverified completion keeps pending steps
                    # pending: that work was not proved.
                    step.status = "done"
                    step.finished_at = self._now()
            task.current_step = None
            if detail:
                task.detail = safe_text(detail)
            if evidence:
                task.evidence = evidence_label(evidence)
            if task.cancel_requested is True:
                # A cancel request is not completion.
                self._set_state(task, "killed")
                task.error = task.error or "cancelled"
                task.detail = task.error
                verified = False
            elif any(step.status == "failed"
                     for step in task.steps):
                # Verified done beside a failed step is
                # contradictory: unverified, never done.
                self._set_state(task, "unverified")
                verified = False
            else:
                self._set_state(task, "done" if verified
                                else "unverified")
            self._emit_locked("task_done", task, {
                "detail": task.detail, "verified": verified,
                "steps_done": task.steps_done(),
                "steps_total": len(task.steps)
                if task.steps_total_known else None})
            self._refresh_queue_positions_locked()
            self._prune_finished_locked()

    def task_error(self, task_id: str, *, error: str = "",
                   state: str = "error") -> None:
        with self._guard():
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if state not in ("error", "denied", "killed"):
                state = "error"
            if task.cancel_requested is True:
                # Same race as cancel-then-done: the user
                # cancelled, so the terminal state is
                # killed whatever the executor reports
                # last -- never a plain error that reads
                # as if nobody cancelled it.
                state = "killed"
            task.error = safe_text(error) or (
                "cancelled" if state == "killed" else "")
            task.detail = task.error
            if isinstance(task.current_step, int) and \
                    not isinstance(task.current_step, bool) and \
                    0 <= task.current_step < len(task.steps):
                step = task.steps[task.current_step]
                if step.status == "current":
                    step.status = "failed"
                    step.finished_at = self._now()
                    step.evidence = step.evidence or task.error
            self._set_state(task, state)
            kind = {"error": "task_error", "denied": "task_denied",
                    "killed": "task_killed"}[state]
            self._emit_locked(kind, task, {"error": task.error})
            self._refresh_queue_positions_locked()
            self._prune_finished_locked()

    def kill_all_active(self) -> int:
        """Terminalise every non-terminal card as killed.

        Kill cleanup that only walks panel task rows leaves
        progress-only cards (terminal/scheduler lanes)
        running, resurrecting as acting after a kill reset.
        Returns how many cards this call killed; terminal
        cards keep their first outcome.
        """
        killed = 0
        # Passes, not one snapshot: listener dispatch runs
        # after the guard exits, and a listener (or a racing
        # executor) can create a fresh active card while the
        # first pass kills.  Stop-all must stop those too,
        # bounded so a spawner that creates work per kill
        # cannot pin the kill route forever; any remainder
        # stays visibly active for the caller to report.
        for _pass in range(64):
            with self._guard():
                active = [tid for tid in list(self._order)
                          if (task := self._tasks.get(tid))
                          is not None and not task.terminal]
            if not active:
                break
            for tid in active:
                with self._guard():
                    task = self._tasks.get(tid)
                self.task_error(
                    tid, error="kill switch tripped",
                    state="killed")
                # Object ref, not a re-lookup: pruning may
                # already have dropped the killed card.
                if task is not None and task.state == "killed":
                    killed += 1
        return killed

    def active_count(self) -> int:
        """Non-terminal cards right now (kill verification)."""
        with self._guard():
            return sum(1 for task in self._tasks.values()
                       if not task.terminal)

    # ------------------------------------------------------------- reads
    def events_since(self, since_seq: int = 0, *,
                     limit: int = 500) -> dict:
        with self._guard():
            if isinstance(since_seq, bool) or \
                    not isinstance(since_seq, int) or \
                    isinstance(limit, bool) or \
                    not isinstance(limit, int):
                since_seq, limit = 0, 500
            since_seq = max(0, min(since_seq, 10 ** 15))
            limit = max(0, min(5000, limit))
            start = bisect.bisect_right(
                self._events, since_seq, key=lambda e: e.seq)
            events = [e.to_dict()
                      for e in self._events[start:start + limit]]
            oldest = self._events[0].seq if self._events else 0
            latest = self._events[-1].seq if self._events else 0
            return {"schema": SCHEMA, "events": events,
                    "latest_seq": latest,
                    # Partial page truth: more events are
                    # pending past this page, and next_since
                    # is the exact resume cursor (never jump
                    # straight to latest_seq past unseen seqs).
                    "has_more": start + len(events)
                    < len(self._events),
                    "next_since": events[-1]["seq"]
                    if events else since_seq,
                    # True when the caller fell behind the ring
                    # buffer and must take a fresh snapshot.
                    # Also true when since is AHEAD of latest:
                    # a daemon restart resets seq, and a client
                    # holding a pre-restart cursor would
                    # otherwise be starved of every live event
                    # until the new seq caught up to it.
                    "gap": bool(
                        (since_seq and (
                            (oldest and since_seq < oldest - 1)
                            or since_seq > latest))
                        # A zero-limit page delivers nothing
                        # while events are pending: gap, or a
                        # client could jump its cursor to
                        # latest_seq past unseen events.
                        or (not events and latest > since_seq))}

    def _task_dict_cached(self, task: TaskView,
                          now: float) -> dict:
        """task.to_dict(now), reusing the last serialisation
        when every field it reads is unchanged.  Caller holds
        the guard.  Unhashable/corrupt fields bypass the
        cache (to_dict's own defences decide the output)."""
        try:
            cursor = task.cursor
            if isinstance(cursor, dict):
                cursor_key = tuple(sorted(
                    (str(k), repr(v))
                    for k, v in cursor.items()))
            else:
                cursor_key = (type(cursor).__name__,
                              repr(cursor))
            key = (
                task.id, task.goal, task.lane, task.agent,
                task.kind, task.state, task.detail,
                task.steps_total_known, task.current_step,
                task.created_at, task.started_at,
                task.finished_at, task.approval_id,
                task.error, task.evidence,
                task.cancel_requested, task.pause_requested,
                task.queue_position, cursor_key, task.last_seq,
                tuple(
                    (s.index, s.label, s.action, s.status,
                     s.attempts, s.evidence, s.delivery,
                     s.effect, s.started_at, s.finished_at)
                    for s in task.steps))
            hash(key)
        except Exception:  # noqa: BLE001 - cache only
            return task.to_dict(now)
        cache = getattr(self, "_snapshot_cache", None)
        if cache is None:
            cache = self._snapshot_cache = {}
        hit = cache.get(task.id) \
            if isinstance(task.id, str) else None
        if hit is not None and hit[0] == key:
            return self._patch_elapsed(task, hit[1], now)
        fresh = task.to_dict(now)
        if isinstance(task.id, str):
            if len(cache) >= 600:
                cache.clear()
            # Store a copy: the returned dict is the caller's
            # to mutate, the cached one must not change.
            cache[task.id] = (key, self._copy_task_dict(fresh))
        return fresh

    @staticmethod
    def _copy_task_dict(data: dict) -> dict:
        copied = dict(data)
        steps = data.get("steps")
        if isinstance(steps, list):
            by_id = {}
            new_steps = []
            for step in steps:
                step_copy = dict(step) \
                    if isinstance(step, dict) else step
                if isinstance(step, dict):
                    by_id[id(step)] = step_copy
                new_steps.append(step_copy)
            copied["steps"] = new_steps
            for field in ("current_step", "next_step"):
                ref = data.get(field)
                if isinstance(ref, dict) \
                        and id(ref) in by_id:
                    copied[field] = by_id[id(ref)]
            completed = data.get("completed_steps")
            if isinstance(completed, list):
                copied["completed_steps"] = [
                    by_id.get(id(s), s)
                    if isinstance(s, dict) else s
                    for s in completed]
        cursor = data.get("cursor")
        if isinstance(cursor, dict):
            copied["cursor"] = dict(cursor)
        return copied

    def _patch_elapsed(self, task: TaskView, cached: dict,
                       now: float) -> dict:
        """Copy of the cached dict with elapsed fields
        recomputed for `now` (the only to_dict output that
        moves without a field change)."""
        import math
        data = self._copy_task_dict(cached)
        start = task.started_at or task.created_at
        end = task.finished_at or now
        data["elapsed_s"] = round(max(0.0, end - start), 2) \
            if all(isinstance(v, (int, float))
                   and not isinstance(v, bool)
                   for v in (end, start)) else 0.0
        steps = data.get("steps")
        if isinstance(steps, list):
            for step, step_dict in zip(task.steps, steps):
                if not isinstance(step_dict, dict):
                    continue
                if step.started_at is None:
                    step_dict["elapsed_s"] = None
                    continue
                step_end = step.finished_at or now
                step_dict["elapsed_s"] = round(
                    max(0.0, step_end - step.started_at), 2) \
                    if all(isinstance(v, (int, float))
                           and not isinstance(v, bool)
                           and math.isfinite(float(v))
                           for v in (step_end,
                                     step.started_at)) \
                    else None
        return data

    def snapshot(self, *, include_finished: int = 8) -> dict:
        with self._guard():
            now = self._now()
            tasks = [self._tasks[tid] for tid in self._order]
            active = [t for t in tasks if not t.terminal]
            finished = [t for t in tasks if t.terminal]
            # Active first (oldest first: queue order), then most
            # recently finished, capped so the UI stays uncluttered.
            finished.sort(
                key=lambda t: t.finished_at
                if isinstance(t.finished_at, (int, float))
                and not isinstance(t.finished_at, bool) else 0,
                reverse=True)
            import math as _math
            try:
                _ok = not isinstance(include_finished, bool) and \
                    isinstance(include_finished, (int, float)) and \
                    _math.isfinite(float(include_finished))
            except OverflowError:
                _ok = False
            if not _ok:
                include_finished = 8
            include_finished = 8 if include_finished < 0 else \
                min(100, int(include_finished))
            shown = active + finished[:include_finished]
            # Exact per-clause counts + a summary naming every
            # nonzero clause: a mixed partial aggregate (some
            # running, some paused, one failed) must not read
            # as a single state or hide its failed clause
            # behind the active total. Counts cover ALL tasks,
            # not only the capped page shown.
            def _count(states):
                return sum(1 for t in tasks
                           if t.state in states)
            counts = {
                "running": _count(
                    ("running", "planning", "verifying",
                     "retrying", "repairing", "cancelling")),
                "queued": _count(("queued",)),
                "paused": _count(("paused",)),
                "blocked": _count(("blocked",)),
                "waiting_approval": _count(
                    ("waiting_approval",)),
                "done": _count(("done",)),
                "failed": _count(("error",)),
                "denied": _count(("denied",)),
                "stopped": _count(("killed",)),
                "interrupted": _count(("interrupted",)),
                "unverified": _count(("unverified",)),
                # A corrupt state counted active but named
                # by no clause summarised "nothing running"
                # beside a live card.
                "unknown": sum(
                    1 for t in tasks
                    if t.state not in TASK_STATES),
            }
            _words = (
                ("running", "running"), ("queued", "queued"),
                ("paused", "paused"), ("blocked", "blocked"),
                ("waiting_approval", "waiting for approval"),
                ("done", "done"), ("failed", "failed"),
                ("denied", "denied"), ("stopped", "stopped"),
                ("interrupted", "interrupted"),
                ("unverified", "unverified"),
                ("unknown", "unknown"))
            summary = ", ".join(
                f"{counts[key]} {word}"
                for key, word in _words if counts[key]) \
                or "nothing running"
            return {
                "schema": SCHEMA,
                "tasks": [self._task_dict_cached(t, now)
                          for t in shown],
                "active": len(active),
                **counts,
                "summary": summary,
                # Exact totals beside the capped page, so a
                # "showing X of Y" note never understates
                # finished history the snapshot trimmed.
                "total": len(tasks),
                "finished_total": len(finished),
                "returned": len(shown),
                "truncated": len(shown) < len(tasks),
                "latest_seq": self._events[-1].seq
                if self._events else 0,
                "orb_state": self.orb_state_locked(),
            }

    def orb_state_locked(self) -> str:
        """Orb truth from task states. Queued work is not idle
        and a confirmed-paused task is not idle either: priority
        waiting/blocked > acting > paused > queued > idle.
        A pause that is only requested still reads acting until
        the executor confirms it (mark_paused)."""
        waiting = acting = blocked = paused = queued = \
            unknown = False
        all_background = True
        any_active = False
        for tid in self._order:
            task = self._tasks[tid]
            if task.terminal:
                continue
            any_active = True
            if task.lane != "background":
                all_background = False
            if task.state == "waiting_approval":
                waiting = True
            elif task.state in ("running", "verifying", "retrying",
                                "repairing", "planning",
                                "cancelling"):
                acting = True
            elif task.state == "blocked":
                blocked = True
            elif task.state == "paused":
                paused = True
            elif task.state == "queued":
                queued = True
            elif task.state not in TASK_STATES:
                unknown = True
        if waiting or blocked:
            return "waiting"
        if acting:
            return "background_busy" if any_active \
                and all_background else "acting"
        if unknown:
            return "unknown"
        if paused:
            return "paused"
        if queued:
            return "background_busy" if any_active \
                and all_background else "thinking"
        return "idle"

    # ------------------------------------------------- restart / restore
    def export_state(self) -> dict:
        with self._guard():
            now = self._now()
            return {"schema": SCHEMA,
                    "tasks": [self._tasks[tid].to_dict(now)
                              for tid in self._order]}

    def restore_state(self, data: dict) -> int:
        """Restore after a restart.  Anything that was mid-flight is
        honestly marked ``interrupted`` -- it did not finish while
        JARVIS was down, and the card must not claim otherwise.
        Queued/waiting tasks survive as-is."""
        restored = 0
        with self._guard():
            raw_tasks = (data or {}).get("tasks", []) \
                if isinstance(data, dict) else []
            if not isinstance(raw_tasks, list):
                raw_tasks = []
            for raw in raw_tasks[:self.MAX_ACTIVE_TASKS]:
                if not isinstance(raw, dict):
                    continue
                # Only a real, bounded string id restores:
                # str()-coercing or truncating an id can leak
                # object text and collide two distinct tasks
                # into one identity past the cap.
                tid = raw.get("id")
                if not isinstance(tid, str) or not tid \
                        or len(tid) > 128 or tid in self._tasks:
                    continue
                state = raw.get("state") if isinstance(
                    raw.get("state"), str) else "queued"
                def _time(value, default=None):
                    if isinstance(value, bool) or \
                            not isinstance(value, (int, float)):
                        return default
                    try:
                        number = float(value)
                    except OverflowError:
                        return default
                    import math
                    return number if math.isfinite(number) \
                        else default
                lane = raw.get("lane", "foreground")
                task = TaskView(
                    id=tid, goal=safe_goal(raw.get("goal", "")),
                    lane=lane if lane in LANES else "foreground",
                    agent=safe_text(raw.get("agent", "JARVIS"),
                                    limit=32) or "JARVIS",
                    kind=safe_text(raw.get("kind", "operator"),
                                   limit=24) or "operator",
                    state=state if state in TASK_STATES else "queued",
                    detail=safe_text(raw.get("detail", "")),
                    created_at=_time(raw.get("created_at"),
                                     self._now()),
                    started_at=_time(raw.get("started_at")),
                    finished_at=_time(raw.get("finished_at")),
                    approval_id=(raw.get("approval_id")
                                 if isinstance(
                                     raw.get("approval_id"), str)
                                 and len(raw.get(
                                     "approval_id")) <= 256
                                 and safe_text(
                                     raw.get("approval_id"),
                                     limit=256)
                                 == raw.get("approval_id")
                                 else ""))
                raw_steps = raw.get("steps", [])
                # Any dropped/truncated/duplicate step means the
                # restored list is partial: steps_total must stay
                # unknown rather than match the truncated length.
                steps_complete = isinstance(raw_steps, list) \
                    and len(raw_steps) <= self.MAX_STEPS
                if isinstance(raw_steps, list):
                    seen_indexes = set()
                    for s in raw_steps[:self.MAX_STEPS]:
                        if not isinstance(s, dict):
                            steps_complete = False
                            continue
                        if isinstance(s.get("index"), bool) or \
                                isinstance(s.get("attempts"), bool):
                            steps_complete = False
                            continue
                        index = s.get("index", len(task.steps))
                        attempts = s.get("attempts", 0)
                        if isinstance(index, bool) or not isinstance(
                                index, int) or isinstance(
                                attempts, bool) or not isinstance(
                                attempts, int):
                            # "3"/3.9 are corrupt identity, not
                            # step 3.
                            steps_complete = False
                            continue
                        if not 0 <= index < self.MAX_STEPS \
                                or index in seen_indexes:
                            steps_complete = False
                            continue
                        seen_indexes.add(index)
                        task.steps.append(StepView(
                            index=index,
                            label=safe_text(s.get("label", ""),
                                            limit=90),
                            action=safe_text(s.get("action", ""),
                                             limit=32),
                            status=s.get("status", "pending")
                            if s.get("status") in (
                                "pending", "done", "failed",
                                "skipped") else "pending",
                            attempts=max(0, min(1000, attempts)),
                            evidence=evidence_label(
                                s.get("evidence", ""))))
                _st = raw.get("steps_total")
                task.steps_total_known = bool(
                    steps_complete and task.steps
                    and isinstance(_st, int)
                    and not isinstance(_st, bool)
                    and _st == len(task.steps)
                    and [s.index for s in task.steps]
                    == list(range(len(task.steps))))
                task.cancel_requested = \
                    raw.get("cancel_requested") is True
                task.pause_requested = \
                    raw.get("pause_requested") is True
                if task.state == "done" and (
                        task.cancel_requested or any(
                            s.status not in ("done", "skipped")
                            for s in task.steps)):
                    # Done beside failed/pending/cancelled
                    # work is contradictory, never restored
                    # as done.
                    task.state = "unverified"
                if task.terminal and task.finished_at is None:
                    task.finished_at = self._now()
                if task.state in ACTIVE_STATES and task.state not in (
                        "queued", "waiting_approval"):
                    # Paused/blocked/cancelling executors are
                    # gone after a restart too; leaving those
                    # cards active wedges them forever.
                    task.state = "interrupted"
                    task.detail = ("Interrupted by a restart; "
                                   "not completed")
                    task.finished_at = self._now()
                elif task.state == "waiting_approval" \
                        and not task.approval_id \
                        and not task.cancel_requested:
                    # Waiting on an approval that does not
                    # exist can never be decided: interrupted,
                    # not a waiting card (and orb) forever.
                    task.state = "interrupted"
                    task.detail = (
                        "Approval record missing after "
                        "restart; not completed and not run "
                        "automatically")
                    task.finished_at = self._now()
                elif task.cancel_requested and task.state in (
                        "queued", "waiting_approval"):
                    # Cancel was already requested before the
                    # restart and no executor survives to
                    # confirm it: request_cancel would no-op
                    # (already requested) and every affordance
                    # reads False, wedging the card active
                    # forever. The user's cancel is the
                    # terminal truth.
                    task.state = "killed"
                    task.error = "cancelled"
                    task.detail = "cancelled"
                    task.finished_at = self._now()
                if task.terminal:
                    # A terminal card carrying live pause/
                    # cancel requests contradicts itself in
                    # every export and affordance read.  A
                    # cancel that already landed as killed
                    # keeps its requested flag as the record
                    # of why it died.
                    task.pause_requested = False
                    if task.state != "killed":
                        task.cancel_requested = False
                self._tasks[tid] = task
                self._order.append(tid)
                restored += 1
            self._refresh_queue_positions_locked()
            self._prune_finished_locked()
        return restored



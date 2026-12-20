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

import itertools
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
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
            elapsed = round(max(0.0, end - self.started_at), 2)
        return {"index": self.index, "label": self.label,
                "action": self.action, "status": self.status,
                "attempts": self.attempts,
                "evidence": self.evidence,
                "delivery": self.delivery, "effect": self.effect,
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
        return sum(1 for s in self.steps if s.status == "done")

    def fraction(self) -> Optional[float]:
        """Verified-step fraction, or None when the total is not a
        real declared plan.  Never time-based, never invented."""
        if not self.steps_total_known or not self.steps:
            return None
        if self.state == "done":
            return 1.0
        return round(self.steps_done() / len(self.steps), 4)

    def to_dict(self, now: Optional[float] = None) -> dict:
        now = time.time() if now is None else now
        start = self.started_at or self.created_at
        end = self.finished_at or now
        current = None
        nxt = None
        if self.current_step is not None and \
                0 <= self.current_step < len(self.steps):
            current = self.steps[self.current_step].to_dict(now)
            for s in self.steps[self.current_step + 1:]:
                if s.status == "pending":
                    nxt = s.to_dict(now)
                    break
        completed = [s.to_dict(now) for s in self.steps
                     if s.status in ("done", "failed", "skipped")]
        return {
            "id": self.id, "goal": self.goal, "lane": self.lane,
            "agent": self.agent, "kind": self.kind,
            "state": self.state, "detail": self.detail,
            "steps": [s.to_dict(now) for s in self.steps],
            "steps_done": self.steps_done(),
            "steps_total": len(self.steps)
            if self.steps_total_known else None,
            "fraction": self.fraction(),
            "current_step": current, "next_step": nxt,
            "completed_steps": completed,
            "elapsed_s": round(max(0.0, end - start), 2),
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "approval_id": self.approval_id,
            "error": self.error, "evidence": self.evidence,
            "cancel_requested": self.cancel_requested,
            "pause_requested": self.pause_requested,
            "queue_position": self.queue_position,
            "cursor": self.cursor,
            "can_cancel": not self.terminal
            and not self.cancel_requested,
            "can_pause": self.state in (
                "running", "verifying", "retrying", "repairing",
                "planning", "queued"),
            "can_resume": self.state == "paused"
            or self.pause_requested,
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
        self._max_events = max(100, max_events)
        self._max_finished = max(1, max_finished)
        self._listeners: List[Callable[[ProgressEvent], None]] = []
        if on_event:
            self._listeners.append(on_event)

    # ---------------------------------------------------------- plumbing
    def add_listener(self, fn) -> None:
        with self._lock:
            self._listeners.append(fn)

    def _emit_locked(self, kind: str, task: TaskView,
                     data: Optional[dict] = None) -> ProgressEvent:
        event = ProgressEvent(seq=next(self._seq), kind=kind,
                              task_id=task.id, at=self._clock(),
                              data=data or {})
        task.last_seq = event.seq
        self._events.append(event)
        if len(self._events) > self._max_events:
            del self._events[:len(self._events) - self._max_events]
        listeners = list(self._listeners)
        # Notify outside the lock would reorder under concurrency;
        # listeners must be fast and non-blocking (queue puts).
        for fn in listeners:
            try:
                fn(event)
            except Exception:
                pass  # a broken UI listener never breaks execution
        return event

    def _task(self, task_id: str) -> Optional[TaskView]:
        return self._tasks.get(task_id)

    def _set_state(self, task: TaskView, state: str) -> bool:
        if task.terminal and state != task.state:
            return False  # terminal is sticky
        task.state = state
        if state in TERMINAL_STATES and task.finished_at is None:
            task.finished_at = self._clock()
        return True

    def _prune_finished_locked(self) -> None:
        finished = [tid for tid in self._order
                    if self._tasks[tid].terminal]
        excess = len(finished) - self._max_finished
        for tid in finished[:max(0, excess)]:
            del self._tasks[tid]
            self._order.remove(tid)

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
        with self._lock:
            tid = task_id or uuid.uuid4().hex[:12]
            if tid in self._tasks:
                return tid
            task = TaskView(
                id=tid, goal=safe_goal(goal),
                lane=lane if lane in LANES else "foreground",
                agent=safe_text(agent, limit=32) or "JARVIS",
                kind=safe_text(kind, limit=24) or "operator",
                state=state if state in TASK_STATES else "queued",
                created_at=self._clock())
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
        with self._lock:
            task = self._task(task_id)
            return task.to_dict(self._clock()) if task else None

    def task_started(self, task_id: str, *, detail: str = "") -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if task.started_at is None:
                task.started_at = self._clock()
            self._set_state(task, "running")
            if detail:
                task.detail = safe_text(detail)
            self._refresh_queue_positions_locked()
            self._emit_locked("task_started", task,
                              {"detail": task.detail})

    def plan_ready(self, task_id: str,
                   steps: Sequence[dict], *,
                   total_known: bool = True) -> None:
        """Declare the real step list.  ``steps`` items:
        {action, target, label?, typed_chars?}.  Labels are built
        here so typed content can never leak through a caller."""
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            views = []
            for i, s in enumerate(steps):
                action = str(s.get("action") or "")
                label = s.get("label") or step_label(
                    action, s.get("target", ""),
                    typed_chars=s.get("typed_chars"))
                views.append(StepView(
                    index=i, label=safe_text(label, limit=90),
                    action=action))
            # Preserve already-finished steps if a re-plan extends
            # the list mid-task (repair tails).
            done = [s for s in task.steps
                    if s.status in ("done", "failed", "skipped")]
            if done and len(views) >= len(done):
                for i, s in enumerate(done):
                    views[i] = s
            task.steps = views
            task.steps_total_known = bool(total_known and views)
            if task.state in ("queued", "planning"):
                self._set_state(task, "running")
                if task.started_at is None:
                    task.started_at = self._clock()
            self._emit_locked("plan_ready", task, {
                "steps": [s.label for s in views],
                "steps_total": len(views) if total_known else None})

    def step_started(self, task_id: str, index: int, *,
                     action: str = "", target: str = "",
                     label: str = "",
                     typed_chars: Optional[int] = None,
                     attempt: int = 1) -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            while len(task.steps) <= index:
                task.steps.append(StepView(
                    index=len(task.steps), label="Working"))
            step = task.steps[index]
            if action:
                step.action = action
            step.label = safe_text(
                label or step_label(action or step.action, target,
                                    typed_chars=typed_chars),
                limit=90)
            step.status = "current"
            step.attempts = max(step.attempts, attempt)
            if step.started_at is None or attempt > 1:
                step.started_at = self._clock()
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
        with self._lock:
            task = self._task(task_id)
            if not task:
                return
            clean = {
                "visible": bool(intent.get("visible")),
                "phase": safe_text(intent.get("phase", ""), limit=24),
                "label": safe_text(intent.get("label", ""), limit=90),
                "reason": safe_text(intent.get("reason", ""),
                                    limit=160),
                "delivery": safe_text(intent.get("delivery", ""),
                                      limit=32),
                "target": intent.get("target"),
                "highlight": intent.get("highlight"),
            }
            task.cursor = clean
            self._emit_locked("cursor_intent", task, clean)

    def step_verifying(self, task_id: str, index: int) -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            self._set_state(task, "verifying")
            task.detail = "Checking it worked"
            self._emit_locked("step_verifying", task,
                              {"index": index})

    def step_done(self, task_id: str, index: int, *,
                  evidence: str = "", delivery: str = "",
                  effect: str = "") -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if 0 <= index < len(task.steps):
                step = task.steps[index]
                step.status = "done"
                step.evidence = evidence_label(evidence)
                step.delivery = safe_text(delivery, limit=32)
                step.effect = safe_text(effect, limit=24)
                step.finished_at = self._clock()
            if task.evidence == "" and evidence:
                task.evidence = evidence_label(evidence)
            self._set_state(task, "running")
            self._emit_locked("step_done", task, {
                "index": index,
                "evidence": evidence_label(evidence),
                "steps_done": task.steps_done(),
                "steps_total": len(task.steps)
                if task.steps_total_known else None})

    def step_failed(self, task_id: str, index: int, *,
                    evidence: str = "", will_retry: bool = False,
                    repairing: bool = False) -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if 0 <= index < len(task.steps):
                step = task.steps[index]
                step.evidence = evidence_label(evidence)
                if not will_retry and not repairing:
                    step.status = "failed"
                    step.finished_at = self._clock()
            state = "repairing" if repairing else \
                "retrying" if will_retry else "running"
            self._set_state(task, state)
            task.detail = ("Fixing that and trying another way"
                           if repairing else
                           "Trying again" if will_retry else
                           evidence_label(evidence))
            self._emit_locked(
                "repair" if repairing else
                "retry" if will_retry else "step_failed",
                task, {"index": index,
                       "evidence": evidence_label(evidence)})

    def waiting_approval(self, task_id: str, *,
                         approval_id: str = "",
                         detail: str = "") -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            task.approval_id = approval_id
            task.detail = safe_text(detail) or \
                "Waiting for your approval"
            self._set_state(task, "waiting_approval")
            self._emit_locked("waiting_approval", task, {
                "approval_id": approval_id, "detail": task.detail})

    def approval_decided(self, task_id: str, *,
                         approved: bool) -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            task.approval_id = ""
            self._set_state(task, "running" if approved else "denied")
            if approved and task.started_at is None:
                task.started_at = self._clock()
            self._emit_locked("approval_decided", task,
                              {"approved": approved})
            if not approved:
                self._prune_finished_locked()

    def blocked(self, task_id: str, *, detail: str) -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            task.detail = safe_text(detail)
            self._set_state(task, "blocked")
            self._emit_locked("blocked", task,
                              {"detail": task.detail})

    def note(self, task_id: str, detail: str, *,
             state: str = "") -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            task.detail = safe_text(detail)
            if state in TASK_STATES:
                self._set_state(task, state)
            self._emit_locked("note", task,
                              {"detail": task.detail,
                               "state": task.state})

    # ---------------------------------------------- cancel/pause/resume
    def request_cancel(self, task_id: str) -> bool:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return False
            task.cancel_requested = True
            task.pause_requested = False
            self._set_state(task, "cancelling")
            task.detail = "Stopping after the current step"
            self._emit_locked("cancel_requested", task, {})
            return True

    def request_pause(self, task_id: str) -> bool:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal or task.cancel_requested:
                return False
            task.pause_requested = True
            self._emit_locked("paused", task,
                              {"detail": "Pause requested"})
            return True

    def request_resume(self, task_id: str) -> bool:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return False
            task.pause_requested = False
            if task.state == "paused":
                self._set_state(task, "running")
            task.detail = "Resuming"
            self._emit_locked("resumed", task, {})
            return True

    def mark_paused(self, task_id: str) -> None:
        """Executor confirmation that it is actually holding."""
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            self._set_state(task, "paused")
            task.detail = "Paused"
            self._emit_locked("paused", task, {"detail": "Paused"})

    def control_flags(self, task_id: str) -> Dict[str, bool]:
        with self._lock:
            task = self._task(task_id)
            if not task:
                return {"cancel": False, "pause": False}
            return {"cancel": task.cancel_requested,
                    "pause": task.pause_requested}

    # ------------------------------------------------------------ finish
    def task_done(self, task_id: str, *, detail: str = "",
                  evidence: str = "", verified: bool = True) -> None:
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            for step in task.steps:
                if step.status == "current":
                    step.status = "done" if verified else "skipped"
                    step.finished_at = self._clock()
            task.current_step = None
            if detail:
                task.detail = safe_text(detail)
            if evidence:
                task.evidence = evidence_label(evidence)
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
        with self._lock:
            task = self._task(task_id)
            if not task or task.terminal:
                return
            if state not in ("error", "denied", "killed"):
                state = "error"
            task.error = safe_text(error)
            task.detail = task.error
            if task.current_step is not None and \
                    task.current_step < len(task.steps):
                step = task.steps[task.current_step]
                if step.status == "current":
                    step.status = "failed"
                    step.finished_at = self._clock()
                    step.evidence = step.evidence or task.error
            self._set_state(task, state)
            kind = {"error": "task_error", "denied": "task_denied",
                    "killed": "task_killed"}[state]
            self._emit_locked(kind, task, {"error": task.error})
            self._refresh_queue_positions_locked()
            self._prune_finished_locked()

    # ------------------------------------------------------------- reads
    def events_since(self, since_seq: int = 0, *,
                     limit: int = 500) -> dict:
        with self._lock:
            events = [e.to_dict() for e in self._events
                      if e.seq > since_seq][:limit]
            oldest = self._events[0].seq if self._events else 0
            return {"schema": SCHEMA, "events": events,
                    "latest_seq": self._events[-1].seq
                    if self._events else 0,
                    # True when the caller fell behind the ring
                    # buffer and must take a fresh snapshot.
                    "gap": bool(since_seq and oldest
                                and since_seq < oldest - 1)}

    def snapshot(self, *, include_finished: int = 8) -> dict:
        with self._lock:
            now = self._clock()
            tasks = [self._tasks[tid] for tid in self._order]
            active = [t for t in tasks if not t.terminal]
            finished = [t for t in tasks if t.terminal]
            # Active first (oldest first: queue order), then most
            # recently finished, capped so the UI stays uncluttered.
            finished.sort(key=lambda t: t.finished_at or 0,
                          reverse=True)
            shown = active + finished[:include_finished]
            return {
                "schema": SCHEMA,
                "tasks": [t.to_dict(now) for t in shown],
                "active": len(active),
                "queued": sum(1 for t in active
                              if t.state == "queued"),
                "waiting_approval": sum(
                    1 for t in active
                    if t.state == "waiting_approval"),
                "latest_seq": self._events[-1].seq
                if self._events else 0,
                "orb_state": self.orb_state_locked(),
            }

    def orb_state_locked(self) -> str:
        states = [self._tasks[tid].state for tid in self._order
                   if not self._tasks[tid].terminal]
        if any(s == "waiting_approval" for s in states):
            return "waiting"
        if any(s in ("running", "verifying", "retrying",
                     "repairing", "planning", "cancelling")
               for s in states):
            lanes = [self._tasks[tid].lane for tid in self._order
                     if not self._tasks[tid].terminal]
            if lanes and all(lane == "background" for lane in lanes):
                return "background_busy"
            return "acting"
        if any(s == "blocked" for s in states):
            return "waiting"
        return "idle"

    # ------------------------------------------------- restart / restore
    def export_state(self) -> dict:
        with self._lock:
            now = self._clock()
            return {"schema": SCHEMA,
                    "tasks": [self._tasks[tid].to_dict(now)
                              for tid in self._order]}

    def restore_state(self, data: dict) -> int:
        """Restore after a restart.  Anything that was mid-flight is
        honestly marked ``interrupted`` -- it did not finish while
        JARVIS was down, and the card must not claim otherwise.
        Queued/waiting tasks survive as-is."""
        restored = 0
        with self._lock:
            for raw in (data or {}).get("tasks", []):
                tid = str(raw.get("id") or "")
                if not tid or tid in self._tasks:
                    continue
                state = str(raw.get("state") or "queued")
                task = TaskView(
                    id=tid, goal=safe_goal(raw.get("goal", "")),
                    lane=raw.get("lane", "foreground"),
                    agent=raw.get("agent", "JARVIS"),
                    kind=raw.get("kind", "operator"),
                    state=state if state in TASK_STATES else "queued",
                    detail=safe_text(raw.get("detail", "")),
                    created_at=float(raw.get("created_at")
                                     or self._clock()),
                    started_at=raw.get("started_at"),
                    finished_at=raw.get("finished_at"),
                    approval_id=raw.get("approval_id", ""))
                for s in raw.get("steps", []):
                    task.steps.append(StepView(
                        index=int(s.get("index", len(task.steps))),
                        label=safe_text(s.get("label", ""), limit=90),
                        action=s.get("action", ""),
                        status=s.get("status", "pending")
                        if s.get("status") in (
                            "pending", "done", "failed", "skipped")
                        else "pending",
                        attempts=int(s.get("attempts", 0)),
                        evidence=evidence_label(s.get("evidence", ""))))
                task.steps_total_known = raw.get("steps_total") \
                    is not None
                if task.state in ACTIVE_STATES and task.state not in (
                        "queued", "waiting_approval", "paused",
                        "blocked"):
                    task.state = "interrupted"
                    task.detail = ("Interrupted by a restart; "
                                   "not completed")
                    task.finished_at = self._clock()
                self._tasks[tid] = task
                self._order.append(tid)
                restored += 1
            self._refresh_queue_positions_locked()
            self._prune_finished_locked()
        return restored


def load_fixtures(path: Optional[Path] = None) -> List[dict]:
    """Shared protocol fixtures (daemon/frontend/tests contract)."""
    fixture = path or Path(__file__).with_name("fixtures.jsonl")
    rows = []
    for line in fixture.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def validate_event_dict(row: dict) -> List[str]:
    """Contract check used by tests and the harness; returns problems."""
    problems = []
    if row.get("schema") != SCHEMA:
        problems.append(f"schema {row.get('schema')!r} != {SCHEMA!r}")
    if row.get("kind") not in EVENT_KINDS:
        problems.append(f"unknown kind {row.get('kind')!r}")
    if not isinstance(row.get("seq"), int) or row["seq"] < 1:
        problems.append("seq must be a positive int")
    if not row.get("task_id"):
        problems.append("task_id required")
    if not isinstance(row.get("data"), dict):
        problems.append("data must be an object")
    return problems

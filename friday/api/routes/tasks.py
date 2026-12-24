"""Task monitoring routes (legacy /api/tasks/current).

Singular path reports the panel's real task ledger state;
compatibility wiring keeps the FridayMemory working-goal view.

Progress is reported only when it is real: panel tasks carry no step
counts of their own, so the numbers come from the progress tracker's
declared plan for the same task id. When no plan total is known the
step/progress fields are ``None`` (unknown) — never a fabricated
``0.0`` that reads as "no progress made". Bool is not a count:
True steps/fraction are unknown, not 1/100%.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends

from friday.api.dependencies import (
    finite_float, redact_text_bounded,
    strict_int)
from friday.api.schemas.tasks import (
    TaskMonitorResponse, TaskStatusSchema)

# "Current" means the one actually executing first.
_STATUS_PRIORITY = ("running", "waiting_approval", "queued")


def _panel_task_status(panel, task) -> TaskStatusSchema:
    total: Optional[int] = None
    completed: Optional[int] = None
    progress: Optional[float] = None
    current_step: Optional[int] = None
    tracker = getattr(panel, "progress", None)
    view = None
    if tracker is not None and getattr(task, "id", None):
        try:
            view = tracker.get(task.id)
        except Exception as exc:
            # Progress stays unknown (None), never fabricated;
            # keep the typed reason on the panel.
            panel.last_progress_error = type(exc).__name__
            view = None
    if isinstance(view, dict):
        raw_total = strict_int(view.get("steps_total"), lo=1)
        if raw_total is not None and raw_total == \
                view.get("steps_total"):
            total = raw_total
            # Over-total counts are corrupt, not clamped into
            # a fabricated 100% / complete-looking progress.
            done_raw = view.get("steps_done")
            if isinstance(done_raw, int) \
                    and not isinstance(done_raw, bool) \
                    and 0 <= done_raw <= total:
                completed = done_raw
            frac_raw = view.get("fraction")
            if isinstance(frac_raw, (int, float)) \
                    and not isinstance(frac_raw, bool):
                progress = finite_float(frac_raw)
                if progress is not None and not (
                        0.0 <= progress <= 1.0):
                    progress = None
                # A fraction disagreeing with the declared
                # counts (1.0 beside 0/4 done) is corrupt:
                # unknown, never complete-looking.
                if progress is not None \
                        and completed is not None and abs(
                            progress - completed / total) > 0.01:
                    progress = None
            current = view.get("current_step")
            if isinstance(current, dict):
                idx = current.get("index")
                if isinstance(idx, int) \
                        and not isinstance(idx, bool) \
                        and 0 <= idx < total:
                    current_step = idx
    return TaskStatusSchema(
        goal=redact_text_bounded(getattr(task, "goal", None),
                                 limit=1000),
        total_steps=total, completed_steps=completed,
        progress=progress, is_complete=False,
        current_step=current_step, steps=[])


def build_router(ctx, auth) -> APIRouter:
    """Build the tasks router."""
    router = APIRouter(prefix="/api", tags=["tasks"])

    @router.get("/tasks/current",
                response_model=TaskMonitorResponse,
                dependencies=[Depends(auth)])
    def current_task() -> TaskMonitorResponse:
        if getattr(ctx, "panel_injected", False) is True \
                and getattr(ctx, "panel", None) is not None:
            tasks = getattr(ctx.panel, "tasks", None)
            values = list(tasks.values()) \
                if isinstance(tasks, dict) else []
            for wanted in _STATUS_PRIORITY:
                for task in values:
                    if getattr(task, "status", "") == wanted:
                        return TaskMonitorResponse(
                            active=True,
                            task=_panel_task_status(
                                ctx.panel, task))
            return TaskMonitorResponse(active=False)
        if not ctx.memory:
            return TaskMonitorResponse(active=False)
        goal = getattr(getattr(ctx.memory, "working", None),
                       "active_goal", None)
        if not goal:
            return TaskMonitorResponse(active=False)
        # No clamping: total 0/-5 and over-total completed
        # are corrupt/unknown, not fabricated 1 / 100%.
        raw_total = getattr(goal, "steps_total", None)
        total = raw_total if isinstance(raw_total, int) \
            and not isinstance(raw_total, bool) \
            and raw_total >= 1 else None
        completed = None
        progress = None
        if total is not None:
            raw_done = getattr(goal, "steps_completed", None)
            if isinstance(raw_done, int) \
                    and not isinstance(raw_done, bool) \
                    and 0 <= raw_done <= total:
                completed = raw_done
                progress = completed / total
        is_complete = getattr(goal, "status", "") == "completed" \
            and completed is not None and total is not None \
            and completed >= total
        task = TaskStatusSchema(
            goal=redact_text_bounded(
                getattr(goal, "text", None), limit=1000),
            total_steps=total,
            completed_steps=completed,
            progress=progress,
            is_complete=is_complete,
            current_step=completed
            if completed is not None and total is not None
            and completed < total else None,
            steps=[])
        # A completed goal is not active; report it once as
        # complete instead of active+complete forever.
        return TaskMonitorResponse(active=not is_complete,
                                   task=task)

    return router

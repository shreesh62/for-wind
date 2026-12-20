"""Task monitoring routes (legacy /api/tasks/current).

Singular path reports the panel's real task ledger state;
compatibility wiring keeps the FridayMemory working-goal view.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from friday.api.schemas.tasks import (
    TaskMonitorResponse, TaskStatusSchema)


def build_router(ctx, auth) -> APIRouter:
    """Build the tasks router."""
    router = APIRouter(prefix="/api", tags=["tasks"])

    @router.get("/tasks/current",
                response_model=TaskMonitorResponse,
                dependencies=[Depends(auth)])
    async def current_task() -> TaskMonitorResponse:
        if getattr(ctx, "panel_injected", False) \
                and getattr(ctx, "panel", None) is not None:
            for task in ctx.panel.tasks.values():
                if getattr(task, "status", "") in (
                        "running", "queued", "waiting_approval"):
                    return TaskMonitorResponse(
                        active=True,
                        task=TaskStatusSchema(
                            goal=task.goal, total_steps=0,
                            completed_steps=0, progress=0.0,
                            is_complete=False, current_step=0,
                            steps=[]))
            return TaskMonitorResponse(active=False)
        if not ctx.memory:
            return TaskMonitorResponse(active=False)
        goal = ctx.memory.working.active_goal
        if not goal:
            return TaskMonitorResponse(active=False)
        task = TaskStatusSchema(
            goal=goal.text,
            total_steps=goal.steps_total,
            completed_steps=goal.steps_completed,
            progress=(goal.steps_completed / goal.steps_total)
            if goal.steps_total else 0.0,
            is_complete=goal.status == "completed",
            current_step=goal.steps_completed,
            steps=[])
        return TaskMonitorResponse(active=True, task=task)

    return router

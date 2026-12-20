"""Health and status routes.

model_stats is honest: when a router is wired but exposes no
usage stats, the response says so instead of silently
returning {} (which looked like "no usage").
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from friday.api.schemas.status import HealthResponse, StatusResponse


def _model_stats(ctx) -> dict:
    mr = ctx.model_router
    if not mr:
        panel = getattr(ctx, "panel", None)
        mr = getattr(panel, "router_adapter", None)
    if not mr:
        return {"available": False,
                "reason": "no model router wired"}
    get_usage = getattr(mr, "get_usage_stats", None)
    if callable(get_usage):
        try:
            return get_usage() or {"available": True, "usage": {}}
        except Exception as exc:
            return {"available": False,
                    "reason": f"usage stats failed: {exc}"}
    service = getattr(mr, "service", None)
    if service is not None and hasattr(service, "providers_view"):
        try:
            return {view["id"]: view.get("quota_today", {})
                    for view in service.providers_view()}
        except Exception as exc:
            return {"available": False,
                    "reason": f"provider view failed: {exc}"}
    return {"available": False,
            "reason": "router exposes no usage statistics"}


def _status(ctx):
    memory_stats, active_goal = {}, None
    if getattr(ctx, "panel_injected", False) \
            and getattr(ctx, "panel", None) is not None:
        from friday.api.singular import SingularMemory
        singular = SingularMemory(ctx.panel)
        memory_stats = singular.get_statistics()
        goal = singular.working.active_goal
        active_goal = goal.text if goal else None
    elif ctx.memory:
        try:
            memory_stats = ctx.memory.get_statistics()
            if ctx.memory.working.active_goal:
                active_goal = ctx.memory.working.active_goal.text
        except Exception as exc:
            memory_stats = {"available": False,
                            "reason": str(exc)}
    return memory_stats, active_goal, _model_stats(ctx)


def build_router(ctx, auth) -> APIRouter:
    """Build the status router."""
    router = APIRouter(prefix="/api", tags=["status"])

    @router.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        """Health check — no auth required."""
        return HealthResponse(
            status="ok", version="0.1.0",
            uptime=time.time() - ctx.start_time)

    @router.get("/status", response_model=StatusResponse,
                dependencies=[Depends(auth)])
    async def get_status() -> StatusResponse:
        memory_stats, active_goal, model_stats = \
            await run_in_threadpool(_status, ctx)
        return StatusResponse(
            online=True,
            mode="active" if active_goal else "idle",
            active_goal=active_goal,
            uptime_seconds=time.time() - ctx.start_time,
            memory_stats=memory_stats,
            model_stats=model_stats)

    return router

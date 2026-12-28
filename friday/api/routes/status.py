"""Health and status routes.

model_stats is honest: when a router is wired but exposes no
usage stats, the response says so instead of silently
returning {} (which looked like "no usage").
"""

from __future__ import annotations

import math
import time

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from friday.api.dependencies import (
    clean_str, json_safe_bounded, redact_text_bounded)
from friday.api.schemas.status import HealthResponse, StatusResponse
from friday.exc_note import exc_note


def _uptime(ctx) -> float:
    start = getattr(ctx, "start_time", 0)
    if isinstance(start, bool) \
            or not isinstance(start, (int, float)):
        return 0.0
    try:
        finite = math.isfinite(start)
    except OverflowError:
        return 0.0
    if not finite or start <= 0:
        return 0.0
    return max(0.0, time.time() - float(start))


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
            usage = get_usage()
        except Exception as exc:
            return {"available": False,
                    "reason": f"usage stats failed: "
                              f"{exc_note(exc)}"}
        if not isinstance(usage, dict):
            return {"available": False,
                    "reason": "usage stats not a mapping"}
        return json_safe_bounded(usage) or {
            "available": True, "usage": {}}
    service = getattr(mr, "service", None)
    if service is not None and hasattr(service, "providers_view"):
        try:
            views = service.providers_view()
            if not isinstance(views, (list, tuple)):
                return {"available": False,
                        "reason": "provider view not a list"}
            usage = {}
            for view in views[:512]:
                if not isinstance(view, dict):
                    continue
                # clean_str, never str(): a huge-int/secret
                # provider id must not crash or echo, and a
                # duplicate id must not overwrite quota.
                pid = clean_str(view.get("id"), limit=100)
                if pid and pid not in usage:
                    usage[pid] = view.get("quota_today", {})
            return json_safe_bounded(usage)
        except Exception as exc:
            return {"available": False,
                    "reason": f"provider view failed: "
                              f"{exc_note(exc)}"}
    return {"available": False,
            "reason": "router exposes no usage statistics"}


def _status(ctx):
    memory_stats = {"available": False,
                    "reason": "no memory wired"}
    active_goal = None
    online = False
    mode = "idle"
    if getattr(ctx, "panel_injected", False) is True \
            and getattr(ctx, "panel", None) is not None:
        from friday.api.singular import SingularMemory
        singular = SingularMemory(ctx.panel)
        try:
            memory_stats = singular.get_statistics()
            goal = singular.working.active_goal
            text = getattr(goal, "text", None) if goal else None
            active_goal = redact_text_bounded(
                text, limit=1000) or None
        except Exception as exc:
            memory_stats = {"available": False,
                            "reason": exc_note(exc)}
        panel = ctx.panel
        degraded = bool(getattr(panel, "degraded_notices", None)
                        or getattr(panel, "daemon_lock_error", "")
                        or getattr(panel, "warmup_start_error",
                                   ""))
        online = not degraded
        # Canonical strict reading (friday.kill_control):
        # corrupt kill/pause state is unknown, never idle.
        from friday.kill_control import kill_state
        _kill = kill_state(panel)
        if _kill is True:
            mode = "killed"
        elif _kill is None \
                or type(getattr(panel, "paused", None)) \
                is not bool:
            mode = "unknown"
            online = False
        elif getattr(panel, "paused", False) is True:
            mode = "paused"
        elif active_goal:
            mode = "active"
    elif ctx.memory:
        try:
            stats = ctx.memory.get_statistics()
            memory_stats = json_safe_bounded(stats) \
                if isinstance(stats, dict) else {
                    "available": False,
                    "reason": "memory stats not a mapping"}
            goal = ctx.memory.working.active_goal
            if goal:
                text = getattr(goal, "text", None)
                active_goal = redact_text_bounded(
                text, limit=1000) or None
            online = True
            mode = "active" if active_goal else "idle"
        except Exception as exc:
            memory_stats = {"available": False,
                            "reason": exc_note(exc)}
    panel = getattr(ctx, "panel", None)
    if panel is not None:
        from friday.kill_control import kill_state
        _kill = kill_state(panel)
        if _kill is True:
            mode, online = "killed", False
        elif _kill is None \
                or type(getattr(panel, "paused", None)) \
                is not bool:
            # Corrupt/missing governance is unknown/offline
            # in the compatibility lane too, never idle/online.
            mode, online = "unknown", False
        elif getattr(panel, "paused", False) is True \
                and mode == "idle":
            mode = "paused"
        elif mode == "idle" and (
                getattr(panel, "degraded_notices", None)
                or getattr(panel, "daemon_lock_error", "")
                or getattr(panel, "warmup_start_error", "")
                or getattr(panel, "_pause_persist_error", "")):
            # Offline beside "idle" contradicted itself.
            mode, online = "degraded", False
    if not isinstance(memory_stats, dict):
        memory_stats = {"available": False,
                        "reason": "memory stats not a mapping"}
    return memory_stats, active_goal, _model_stats(ctx), \
        online, mode


def _health(ctx):
    """(status, degraded): "ok" only when actually healthy.

    Liveness still answers 200 in every state (a probe must
    distinguish "process up but degraded/killed/paused" from
    "process gone"), but the body never claims ok beside a
    tripped kill, corrupt governance, a daemon lock error,
    degraded notices, or failing daemon ticks. Coarse state
    only: reasons stay behind auth in /api/status."""
    panel = getattr(ctx, "panel", None)
    if panel is None:
        if getattr(ctx, "memory", None):
            return "ok", False
        return "degraded", True
    from friday.kill_control import kill_state
    tripped = kill_state(panel)
    if tripped is True:
        return "killed", True
    if tripped is None or type(
            getattr(panel, "paused", None)) is not bool:
        return "unknown", True
    degraded = bool(
        getattr(panel, "degraded_notices", None)
        or getattr(panel, "daemon_lock_error", "")
        or getattr(panel, "warmup_start_error", "")
        or getattr(panel, "_pause_persist_error", ""))
    daemon = getattr(panel, "daemon", None)
    if daemon is not None:
        if getattr(daemon, "_tick_errors", None) \
                or getattr(daemon, "_log_error", "") \
                or (getattr(daemon, "_stop_failed", False)
                    is True
                    and getattr(daemon, "running", False)
                    is True):
            degraded = True
        # daemon.state() == "unknown" without re-reading it
        # (run17): kill unknown already returned above, so
        # the only remaining unknown is daemon/panel pause
        # divergence.  state() re-read the kill marker and
        # pause flags health had just read; on a loaded
        # Windows box that duplicate filesystem work is
        # exactly what a liveness probe must not do.
        try:
            # A daemon double without a paused field makes no
            # pause claim to diverge from; a real daemon
            # always carries one (corrupt None included).
            if hasattr(daemon, "paused"):
                daemon_paused = getattr(daemon, "paused", None)
                if type(daemon_paused) is not bool \
                        or daemon_paused is not getattr(
                            panel, "paused", None):
                    return "unknown", True
        except Exception:  # noqa: BLE001 - health never 500s
            degraded = True
    if degraded:
        return "degraded", True
    if getattr(panel, "paused", False) is True:
        return "paused", False
    return "ok", False


def build_router(ctx, auth) -> APIRouter:
    """Build the status router."""
    router = APIRouter(prefix="/api", tags=["status"])

    @router.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        """Health check — no auth required."""
        status, degraded = _health(ctx)
        return HealthResponse(
            status=status, degraded=degraded,
            version="0.1.0", uptime=_uptime(ctx))

    @router.get("/status", response_model=StatusResponse,
                dependencies=[Depends(auth)])
    async def get_status() -> StatusResponse:
        (memory_stats, active_goal, model_stats, online,
         mode) = await run_in_threadpool(_status, ctx)
        return StatusResponse(
            online=online,
            mode=mode,
            active_goal=active_goal,
            uptime_seconds=_uptime(ctx),
            memory_stats=memory_stats,
            model_stats=model_stats)

    return router

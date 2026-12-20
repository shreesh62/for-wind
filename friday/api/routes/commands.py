"""Command execution routes (legacy /api/command surface).

Singular path: production wiring executes through
PanelState.conversation; bridge-only compatibility wiring uses
the injected bridge. Either way the synchronous work runs in a
threadpool — never inline on the event loop — so kill, pause,
health and orb status stay reachable during long work.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from friday.api.schemas.commands import CommandRequest, CommandResponse
from friday.api.singular import execute_text, legacy_command_refusal

__all__ = ["build_router", "legacy_command_refusal"]


def build_router(ctx, auth) -> APIRouter:
    """Build the commands router bound to app context + auth."""
    router = APIRouter(prefix="/api", tags=["commands"])

    @router.post("/command", response_model=CommandResponse,
                 dependencies=[Depends(auth)])
    async def execute_command(request: CommandRequest) \
            -> CommandResponse:
        start = time.perf_counter()
        try:
            result = await run_in_threadpool(
                execute_text, ctx, request.text,
                wake_word=request.wake_word,
                metadata=request.metadata)
        except Exception as exc:
            return CommandResponse(
                ok=False, text="", error=str(exc),
                duration_ms=(time.perf_counter() - start) * 1000)
        duration = (time.perf_counter() - start) * 1000
        response = CommandResponse(
            ok=bool(result.get("ok")),
            text=result.get("text", ""),
            mode=result.get("mode", "jarvis"),
            complexity=int(result.get("complexity", 0)),
            handled=bool(result.get("handled", True)),
            verified=result.get("verified"),
            duration_ms=duration,
            error=result.get("error"),
        )
        # Compatibility lane only: singular conversation already
        # records the turn in profile memory; recording again
        # would duplicate it. Bridge-only wiring keeps the old
        # record_turn behaviour, off the event loop.
        if not getattr(ctx, "panel_injected", False) \
                and ctx.memory and response.ok:
            try:
                await run_in_threadpool(
                    ctx.memory.record_turn,
                    user_text=request.text,
                    assistant_response=response.text,
                    mode=response.mode,
                    complexity=response.complexity,
                    duration_ms=duration)
            except Exception:
                pass
        await _broadcast(ctx, {"type": "command_completed",
                               "data": response.model_dump()})
        return response

    return router


async def _broadcast(ctx, message: dict) -> None:
    """Broadcast a message to all WebSocket clients."""
    disconnected = []
    for ws in list(ctx.ws_clients):
        try:
            await ws.send_json(message)
        except Exception:
            disconnected.append(ws)
    for ws in disconnected:
        if ws in ctx.ws_clients:
            ctx.ws_clients.remove(ws)

"""Command execution routes (legacy /api/command surface).

Singular path: production wiring executes through
PanelState.conversation; bridge-only compatibility wiring uses
the injected bridge. Either way the synchronous work runs in a
threadpool — never inline on the event loop — so kill, pause,
health and orb status stay reachable during long work.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from friday.api.dependencies import (
    clean_str, redact_text_bounded, result_is_ok,
    strict_bool, strict_int)
from friday.api.schemas.commands import CommandRequest, CommandResponse
from friday.api.singular import execute_text, legacy_command_refusal
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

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
            # Redacted/bounded: raw str(exc) carried secrets.
            return CommandResponse(
                ok=False, text="", error=exc_note(exc),
                status="error",
                duration_ms=(time.perf_counter() - start) * 1000)
        duration = (time.perf_counter() - start) * 1000
        if not isinstance(result, dict):
            result = {}
        # Strict: "false" is not ok, "yes" is not verified,
        # NaN/inf complexity is unknown, not a 500.
        response = CommandResponse(
            ok=result_is_ok(result),
            text=redact_text_bounded(result.get("text"),
                                     limit=20000),
            mode=clean_str(result.get("mode"), limit=64,
                           default="jarvis") or "jarvis",
            complexity=strict_int(result.get("complexity"),
                                  lo=0, hi=3) or 0,
            handled=result.get("handled") is True,
            verified=strict_bool(result.get("verified")),
            duration_ms=duration if math.isfinite(duration)
            and duration >= 0 else 0.0,
            error=redact_text_bounded(result.get("error"),
                                      limit=2000) or None,
            status=clean_str(result.get("status"), limit=64)
            or None,
        )
        if request.speak:
            # Voice is off/last and this lane never speaks:
            # say so instead of silently pretending TTS ran,
            # whatever the command outcome was.
            note = ("speak requested; voice output "
                    "not performed by legacy API lane")
            response.error = f"{response.error}; {note}" \
                if response.error else note
        # Compatibility lane only: singular conversation already
        # records the turn in profile memory; recording again
        # would duplicate it. Bridge-only wiring keeps the old
        # record_turn behaviour, off the event loop.
        if getattr(ctx, "panel_injected", False) is not True \
                and ctx.memory and response.ok:
            try:
                await run_in_threadpool(
                    ctx.memory.record_turn,
                    user_text=request.text,
                    assistant_response=response.text,
                    mode=response.mode,
                    complexity=response.complexity,
                    duration_ms=duration)
            except Exception as exc:
                ctx.last_record_error = type(exc).__name__
        # Fire-and-forget (deep-gaps-d): the command already
        # ran; a hung WebSocket client must not delay its
        # response by the per-client timeout.  The scheduled
        # broadcast still drops hung/dead clients.
        _schedule_broadcast(
            ctx, {"type": "command_completed",
                  "data": response.model_dump()})
        return response

    return router


# Strong refs to in-flight broadcasts: asyncio only weakly
# references tasks, so an unreferenced broadcast could be
# collected mid-send.  Discarded on completion.
_BROADCAST_TASKS: set = set()


def _schedule_broadcast(ctx, message: dict,
                        timeout: float = 1.0):
    """Schedule _broadcast without awaiting it; returns the
    task (or None outside a running loop, where the caller
    has no response to unblock anyway)."""
    try:
        task = asyncio.get_running_loop().create_task(
            _broadcast(ctx, message, timeout=timeout))
    except RuntimeError:
        return None
    _BROADCAST_TASKS.add(task)
    task.add_done_callback(_BROADCAST_TASKS.discard)
    return task


async def _broadcast(ctx, message: dict,
                     timeout: float = 1.0) -> None:
    """Broadcast to all WebSocket clients, bounded per client.

    One hung client previously stalled the command response
    (and every later broadcast) forever: each send times out
    and the client is dropped.
    """
    clients = getattr(ctx, "ws_clients", None)
    if not isinstance(clients, list):
        return  # corrupt client registry: command already ran
    # Snapshot: clients joining/leaving mid-broadcast must
    # not mutate the iteration. Sends run in parallel with a
    # per-client timeout: serial sends let N hung tabs stall
    # a finished command's response for N x timeout.
    snapshot = list(clients[:64])
    # Serialise once (deep-gaps2-d): send_json re-dumped the
    # same message per client (64 dumps of a 20k response).
    # The payload is byte-identical to Starlette's send_json
    # encoding; clients without send_text keep the old path,
    # and an unserialisable message falls back to it too, so
    # per-client failure/drop semantics are unchanged.
    try:
        payload = json.dumps(message, separators=(",", ":"),
                             ensure_ascii=False)
    except (TypeError, ValueError):
        payload = None

    async def _send(ws):
        try:
            send_text = getattr(ws, "send_text", None)
            if payload is not None and callable(send_text):
                await asyncio.wait_for(send_text(payload),
                                       timeout=timeout)
            else:
                await asyncio.wait_for(ws.send_json(message),
                                       timeout=timeout)
            return None
        except Exception as exc:  # noqa: BLE001 - drop dead client
            logger.warning("websocket broadcast send failed: %s",
                           exc_note(exc))
            return ws

    if snapshot:
        disconnected = await asyncio.gather(
            *(_send(ws) for ws in snapshot))
        for ws in disconnected:
            if ws is not None and ws in clients:
                clients.remove(ws)

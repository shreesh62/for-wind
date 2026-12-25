"""WebSocket route — real-time event stream (legacy /api/ws).

Commands execute through the same singular path as
/api/command, in a threadpool, so a long command never blocks
the event loop (kill/pause/health stay reachable). Auth:
X-API-Key header or Sec-WebSocket-Protocol preferred; legacy
?token= still accepted for the existing Tauri client. Failed
auth is rate-limited via the shared bounded limiter.

Frames are received manually: binary frames, oversized
frames, non-standard JSON constants (NaN/Infinity) and
deeply nested JSON get a typed error frame and the socket
stays usable, instead of KeyError/RecursionError tearing the
connection down. Client count is capped; command execution
shares the bounded slots in execute_text.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from friday.api.dependencies import (
    clean_str, redact_text_bounded, result_is_ok,
    strict_int, verify_ws_token)
from friday.api.singular import execute_text
from friday.exc_note import exc_note

MAX_COMMAND_CHARS = 4000
MAX_FRAME_CHARS = 65536
MAX_WS_CLIENTS = 32


def build_router(ctx) -> APIRouter:
    """Build the WebSocket router."""
    router = APIRouter(tags=["websocket"])

    @router.websocket("/api/ws")
    async def websocket_endpoint(websocket: WebSocket):
        if not verify_ws_token(
                websocket, ctx.api_key,
                limiter=getattr(ctx, "auth_limiter", None),
                cors_origins=getattr(ctx, "cors_origins", None)):
            await websocket.close(code=4001, reason="Invalid token")
            return
        if len(ctx.ws_clients) >= MAX_WS_CLIENTS:
            await websocket.close(
                code=1013, reason="too many websocket clients")
            return
        # Reserve the slot before awaiting accept: checking
        # the cap, awaiting, then appending let a burst of
        # concurrent connects all pass the check first.
        ctx.ws_clients.append(websocket)
        try:
            # Echo the non-token subprotocol when the client
            # offered one (["jarvis", "<token>"]).
            protocols = [p.strip() for p in websocket.headers.get(
                "sec-websocket-protocol", "").split(",")
                if p.strip()]
            await websocket.accept(
                subprotocol="jarvis" if "jarvis" in protocols
                else None)
        except Exception:
            if websocket in ctx.ws_clients:
                ctx.ws_clients.remove(websocket)
            raise

        async def send_error(detail):
            await websocket.send_json(
                {"type": "error", "data": {"detail": detail}})

        try:
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                raw = message.get("text")
                if raw is None:
                    await send_error(
                        "message must be a JSON text frame")
                    continue
                if len(raw) > MAX_FRAME_CHARS:
                    await send_error("message too large "
                                     "(64 KB limit)")
                    continue

                def _reject_constant(name):
                    raise ValueError(name)

                def _reject_duplicates(pairs):
                    obj = {}
                    for key, value in pairs:
                        if key in obj:
                            raise ValueError(
                                "duplicate JSON key")
                        obj[key] = value
                    return obj
                try:
                    data = json.loads(
                        raw, parse_constant=_reject_constant,
                        object_pairs_hook=_reject_duplicates)
                except (ValueError, RecursionError):
                    await send_error(
                        "message must be a JSON object")
                    continue
                if not isinstance(data, dict):
                    await send_error(
                        "message must be a JSON object")
                    continue
                msg_type = data.get("type")

                if msg_type == "command":
                    if set(data) - {"type", "text", "wake_word",
                                    "speak"}:
                        await send_error(
                            "unknown command field; refused "
                            "instead of silently ignored")
                        continue
                    speak = data.get("speak", False)
                    if not isinstance(speak, bool):
                        await send_error(
                            "speak must be a boolean")
                        continue
                    if "text" not in data:
                        # Missing field is a malformed frame,
                        # not an empty command the user sent.
                        await send_error(
                            "command text is required")
                        continue
                    text = data.get("text", "")
                    if not isinstance(text, str):
                        await send_error(
                            "command text must be a string")
                        continue
                    wake_word = data.get("wake_word")
                    if wake_word is not None and (
                            not isinstance(wake_word, str)
                            or len(wake_word) > 64):
                        await send_error(
                            "wake_word must be a short string")
                        continue
                    if len(text) > MAX_COMMAND_CHARS:
                        await websocket.send_json({
                            "type": "command_response",
                            "data": {"ok": False,
                                     "text": "command too long "
                                             "(4000 char limit)",
                                     "error": "command too long",
                                     "status": "too_long"}})
                        continue
                    if not text.strip():
                        await websocket.send_json({
                            "type": "command_response",
                            "data": {"ok": False, "text": "",
                                     "error": "empty command",
                                     "status": "empty"}})
                        continue
                    try:
                        result = await run_in_threadpool(
                            execute_text, ctx, text,
                            wake_word=wake_word,
                            session="legacy-ws")
                    except Exception as exc:  # noqa: BLE001
                        # Typed error frame, socket stays up;
                        # raw exception text never leaves.
                        await send_error(
                            f"command failed: {exc_note(exc)}")
                        continue
                    if not isinstance(result, dict):
                        result = {}
                    error = redact_text_bounded(
                        result.get("error"), limit=2000) or None
                    if speak:
                        note = ("speak requested; voice output "
                                "not performed by legacy API lane")
                        error = f"{error}; {note}" if error else note
                    await websocket.send_json({
                        "type": "command_response",
                        "data": {
                            "ok": result_is_ok(result),
                            "text": redact_text_bounded(
                                result.get("text"), limit=20000),
                            "error": error,
                            "mode": clean_str(
                                result.get("mode"), limit=64,
                                default="jarvis") or "jarvis",
                            "complexity": strict_int(
                                result.get("complexity"),
                                lo=0, hi=3) or 0,
                            "handled": result.get("handled")
                            is True,
                            "status": clean_str(
                                result.get("status"), limit=64),
                        },
                    })
                elif msg_type == "ping":
                    if set(data) - {"type"}:
                        await send_error(
                            "unknown ping field; refused "
                            "instead of silently ignored")
                        continue
                    await websocket.send_json({"type": "pong"})
                else:
                    # No echo: the type field is attacker-
                    # controlled and may be secret-shaped.
                    await send_error("unknown message type")

        except WebSocketDisconnect:
            pass
        finally:
            if websocket in ctx.ws_clients:
                ctx.ws_clients.remove(websocket)

    return router

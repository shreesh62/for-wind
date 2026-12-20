"""WebSocket route — real-time event stream (legacy /api/ws).

Commands execute through the same singular path as
/api/command, in a threadpool, so a long command never blocks
the event loop (kill/pause/health stay reachable). Auth:
X-API-Key header or Sec-WebSocket-Protocol preferred; legacy
?token= still accepted for the existing Tauri client. Failed
auth is rate-limited via the shared bounded limiter.
"""

from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from friday.api.dependencies import verify_ws_token
from friday.api.singular import execute_text

MAX_COMMAND_CHARS = 4000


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

        # Echo the non-token subprotocol when the client offered
        # one (browser clients send ["jarvis", "<token>"]).
        protocols = [p.strip() for p in websocket.headers.get(
            "sec-websocket-protocol", "").split(",") if p.strip()]
        await websocket.accept(
            subprotocol="jarvis" if "jarvis" in protocols else None)
        ctx.ws_clients.append(websocket)

        try:
            while True:
                try:
                    data = await websocket.receive_json()
                except ValueError:
                    await websocket.send_json({
                        "type": "error",
                        "data": {"detail": "message must be a "
                                           "JSON object"}})
                    continue
                if not isinstance(data, dict):
                    await websocket.send_json({
                        "type": "error",
                        "data": {"detail": "message must be a "
                                           "JSON object"}})
                    continue
                msg_type = data.get("type")

                if msg_type == "command":
                    text = data.get("text", "")
                    if not isinstance(text, str):
                        await websocket.send_json({
                            "type": "error",
                            "data": {"detail": "command text "
                                               "must be a string"}})
                        continue
                    if len(text) > MAX_COMMAND_CHARS:
                        await websocket.send_json({
                            "type": "command_response",
                            "data": {"ok": False,
                                     "text": "command too long "
                                             "(4000 char limit)",
                                     "error": "command too long"}})
                        continue
                    if not text.strip():
                        await websocket.send_json({
                            "type": "command_response",
                            "data": {"ok": False, "text": "",
                                     "error": "empty command"}})
                        continue
                    result = await run_in_threadpool(
                        execute_text, ctx, text,
                        wake_word=data.get("wake_word"),
                        session="legacy-ws")
                    await websocket.send_json({
                        "type": "command_response",
                        "data": {
                            "ok": bool(result.get("ok")),
                            "text": result.get("text", ""),
                            "error": result.get("error"),
                            "mode": result.get("mode", "jarvis"),
                            "complexity": int(
                                result.get("complexity", 0)),
                            "status": result.get("status", ""),
                        },
                    })
                elif msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
                else:
                    await websocket.send_json({
                        "type": "error",
                        "data": {"detail": f"unknown message type "
                                           f"{msg_type!r}"}})

        except WebSocketDisconnect:
            pass
        finally:
            if websocket in ctx.ws_clients:
                ctx.ws_clients.remove(websocket)

    return router

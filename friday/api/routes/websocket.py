"""WebSocket route — real-time event stream."""

from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from friday.api.dependencies import verify_ws_token
from friday.api.routes.commands import legacy_command_refusal


def build_router(ctx) -> APIRouter:
    """Build the WebSocket router."""
    router = APIRouter(tags=["websocket"])

    @router.websocket("/api/ws")
    async def websocket_endpoint(websocket: WebSocket):
        """Real-time event stream.

        Auth: ?token=<API_KEY> query param.

        Client → Server messages:
            {"type": "command", "text": "...", "wake_word": null}
            {"type": "ping"}

        Server → Client messages:
            {"type": "command_response", "data": {...}}
            {"type": "command_completed", "data": {...}}
            {"type": "notification", "data": {...}}
            {"type": "pong"}
        """
        if not verify_ws_token(websocket, ctx.api_key):
            await websocket.close(code=4001, reason="Invalid token")
            return

        await websocket.accept()
        ctx.ws_clients.append(websocket)

        try:
            while True:
                try:
                    data = await websocket.receive_json()
                except ValueError:
                    # Malformed JSON must not crash the handler
                    # (Stream A probe: JSONDecodeError escaped and
                    # dropped the socket with no close code).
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
                    wake_word = data.get("wake_word")
                    refusal = legacy_command_refusal(ctx, text) \
                        if text else None
                    if refusal:
                        await websocket.send_json({
                            "type": "command_response",
                            "data": {"ok": False, "text": refusal,
                                     "error": refusal},
                        })
                    elif ctx.bridge and text:
                        result = ctx.bridge.process(text, wake_word=wake_word)
                        await websocket.send_json({
                            "type": "command_response",
                            "data": {
                                "ok": True,
                                "text": result.response,
                                "mode": result.mode.value,
                                "complexity": int(result.complexity),
                            },
                        })

                elif msg_type == "ping":
                    await websocket.send_json({"type": "pong"})

        except WebSocketDisconnect:
            pass
        finally:
            if websocket in ctx.ws_clients:
                ctx.ws_clients.remove(websocket)

    return router

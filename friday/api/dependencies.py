"""Shared API dependencies — auth, service accessors.

Uses a simple app-state container so routes can access the
bridge, memory, and model router without globals.
"""

from __future__ import annotations

import hmac
import os
from dataclasses import dataclass, field
from typing import Any, List, Optional

from fastapi import Header, HTTPException, WebSocket


@dataclass
class AppContext:
    """Container for shared services, attached to app.state."""

    bridge: Any = None
    memory: Any = None
    model_router: Any = None
    api_key: str = ""
    start_time: float = 0.0
    ws_clients: List[WebSocket] = field(default_factory=list)
    panel: Any = None  # PanelState (slice 2), set by create_friday_api


def _unauthenticated_local_allowed() -> bool:
    """Explicit opt-in for local-only development without an API key."""
    return (os.getenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "") == "1"
            or os.getenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "")
            == "1")


def make_auth_dependency(api_key: str):
    """Create an auth dependency bound to a specific API key.

    Fail closed: with no key configured, requests are rejected unless the
    operator explicitly opts in to unauthenticated local use via
    JARVIS_ALLOW_UNAUTHENTICATED_LOCAL=1. An unconfigured key is never an
    implicit approval.
    """

    async def verify_api_key(x_api_key: str = Header(None, alias="X-API-Key")):
        if not api_key:
            if _unauthenticated_local_allowed():
                return True
            raise HTTPException(
                status_code=401,
                detail="REMOTE_API_KEY not configured",
            )
        if not x_api_key or not hmac.compare_digest(x_api_key, api_key):
            raise HTTPException(status_code=401, detail="Invalid API key")
        return True

    return verify_api_key


def verify_ws_token(websocket: WebSocket, api_key: str) -> bool:
    """Validate a WebSocket connection token (query param)."""
    if not api_key:
        return _unauthenticated_local_allowed()
    token = websocket.query_params.get("token", "")
    return bool(token) and hmac.compare_digest(token, api_key)

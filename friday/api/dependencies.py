"""Shared API dependencies — auth, service accessors.

Uses a simple app-state container so routes can access the
bridge, memory, and model router without globals.
"""

from __future__ import annotations

import hmac
import os
from dataclasses import dataclass, field
from typing import Any, List, Optional

from fastapi import Header, HTTPException, Request, WebSocket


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


def _key_matches(candidate: str, api_key: str) -> bool:
    # compare_digest rejects non-ASCII str: encode first so a
    # weird header is a clean 401, never a 500.
    return bool(candidate) and hmac.compare_digest(
        str(candidate).encode("utf-8", "replace"),
        str(api_key).encode("utf-8", "replace"))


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

    _failures: dict = {}
    async def verify_api_key(request: Request = None, x_api_key: str = Header(default="")):
        if not api_key:
            if _unauthenticated_local_allowed():
                return True
            raise HTTPException(
                status_code=401,
                detail="REMOTE_API_KEY not configured",
            )
        if not _key_matches(x_api_key, api_key):
            import time as _time
            ip = (request.client.host if request is not None
                  and request.client else "unknown")
            now = _time.time()
            hits = [t for t in _failures.get(ip, [])
                    if now - t < 60] + [now]
            _failures[ip] = hits
            if len(hits) > 20:
                raise HTTPException(
                    status_code=429,
                    detail="too many auth failures; wait a minute")
            raise HTTPException(status_code=401, detail="Invalid API key")
        return True

    return verify_api_key


def verify_ws_token(websocket: WebSocket, api_key: str) -> bool:
    """Validate a WebSocket connection token + origin."""
    origin = websocket.headers.get("origin", "")
    if origin:
        # Exact host match: startswith would accept
        # http://127.0.0.1.evil.example / localhost.evil.example.
        from urllib.parse import urlparse
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https", "tauri") or \
                (parsed.hostname or "") not in (
                    "127.0.0.1", "localhost", "::1",
                    "tauri.localhost"):
            return False
    if not api_key:
        return _unauthenticated_local_allowed()
    token = websocket.query_params.get("token", "")
    return _key_matches(token, api_key)

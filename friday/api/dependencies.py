"""Shared API dependencies — auth, service accessors.

Uses a simple app-state container so routes can access the
bridge, memory, and model router without globals.

Singular architecture: ``ctx.panel`` (PanelState) is the one
composition root. ``ctx.panel_injected`` distinguishes the
production wiring (panel explicitly passed by
``friday.api.server.create_app``) from compatibility wiring
(tests/tools injecting only a bridge/memory), where legacy
routes keep their old duck-typed behaviour in a threadpool.
Production never takes the compatibility path.
"""

from __future__ import annotations

import hmac
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, List
from urllib.parse import urlparse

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
    panel: Any = None  # PanelState, set by create_jarvis_api
    panel_injected: bool = False
    cors_origins: List[str] = field(default_factory=list)
    auth_limiter: Any = None


def _key_matches(candidate: str, api_key: str) -> bool:
    # compare_digest rejects non-ASCII str: encode first so a
    # weird header is a clean 401, never a 500.
    return bool(candidate) and hmac.compare_digest(
        str(candidate).encode("utf-8", "replace"),
        str(api_key).encode("utf-8", "replace"))


def _unauthenticated_local_allowed() -> bool:
    """Explicit opt-in for local-only development without a key."""
    return (os.getenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "") == "1"
            or os.getenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "")
            == "1")


class AuthFailureLimiter:
    """Bounded per-IP auth-failure limiter (HTTP + WebSocket).

    The previous dict only pruned an IP when that same IP failed
    again, so scanning from many source IPs grew it without
    bound. This limiter prunes expired entries on every record,
    caps tracked IPs (oldest evicted), and caps hits per IP.
    """

    def __init__(self, *, window_s: float = 60.0, limit: int = 20,
                 max_ips: int = 1024, clock=time.time):
        self.window_s = window_s
        self.limit = limit
        self.max_ips = max_ips
        self.clock = clock
        self._failures: dict = {}
        self._lock = threading.Lock()

    def record_failure(self, ip: str) -> bool:
        """Record one failure; True when the IP is over the limit."""
        now = self.clock()
        with self._lock:
            expired = [k for k, hits in self._failures.items()
                       if not hits
                       or now - hits[-1] >= self.window_s]
            for k in expired:
                del self._failures[k]
            hits = [t for t in self._failures.get(ip, [])
                    if now - t < self.window_s] + [now]
            self._failures[ip] = hits[-(self.limit + 1):]
            while len(self._failures) > self.max_ips:
                oldest = min(self._failures,
                             key=lambda k: self._failures[k][-1])
                if oldest == ip:
                    break
                del self._failures[oldest]
            return len(hits) > self.limit

    def tracked_ips(self) -> int:
        with self._lock:
            return len(self._failures)


def make_auth_dependency(api_key: str,
                         limiter: AuthFailureLimiter = None):
    """Create an auth dependency bound to a specific API key.

    Fail closed: with no key configured, requests are rejected
    unless the operator explicitly opts in to unauthenticated
    local use via JARVIS_ALLOW_UNAUTHENTICATED_LOCAL=1.
    """
    limiter = limiter or AuthFailureLimiter()

    async def verify_api_key(request: Request = None,
                             x_api_key: str = Header(default="")):
        if not api_key:
            if _unauthenticated_local_allowed():
                return True
            raise HTTPException(
                status_code=401,
                detail="REMOTE_API_KEY not configured")
        if not _key_matches(x_api_key, api_key):
            ip = (request.client.host if request is not None
                  and request.client else "unknown")
            if limiter.record_failure(ip):
                raise HTTPException(
                    status_code=429,
                    detail="too many auth failures; wait a minute")
            raise HTTPException(status_code=401,
                                detail="Invalid API key")
        return True

    verify_api_key.limiter = limiter
    return verify_api_key


_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1", "tauri.localhost")


def _origin_allowed(origin: str, cors_origins=None) -> bool:
    if cors_origins and origin in cors_origins:
        return True
    parsed = urlparse(origin)
    # Exact host match: startswith would accept
    # http://127.0.0.1.evil.example / localhost.evil.example.
    return parsed.scheme in ("http", "https", "tauri") and \
        (parsed.hostname or "") in _LOOPBACK_HOSTS and \
        not parsed.username and not parsed.password


def ws_token_candidate(websocket: WebSocket) -> str:
    """Token from the least-leaky channel the client supports.

    Preference: X-API-Key header (non-browser clients), then
    Sec-WebSocket-Protocol (browser clients; token not in URL),
    then the legacy ?token= query parameter (kept for the
    existing Tauri client; URLs land in logs/history, so new
    clients must not use it).
    """
    header = websocket.headers.get("x-api-key", "")
    if header:
        return header
    protocols = websocket.headers.get("sec-websocket-protocol", "")
    for proto in protocols.split(","):
        proto = proto.strip()
        if proto and proto != "jarvis":
            return proto
    return websocket.query_params.get("token", "")


def verify_ws_token(websocket: WebSocket, api_key: str,
                    limiter: AuthFailureLimiter = None,
                    cors_origins=None) -> bool:
    """Validate a WebSocket connection token + origin.

    Origin, when present, must be loopback/Tauri or an
    explicitly configured CORS origin. Absent Origin
    (non-browser client) is accepted only with a valid token.
    Failed attempts feed the same bounded limiter as HTTP
    auth, so WS token guessing is rate-limited too.
    """
    origin = websocket.headers.get("origin", "")
    if origin and not _origin_allowed(origin, cors_origins):
        return False
    if not api_key:
        return _unauthenticated_local_allowed()
    if _key_matches(ws_token_candidate(websocket), api_key):
        return True
    if limiter is not None:
        ip = (websocket.client.host if websocket.client
              else "unknown")
        limiter.record_failure(ip)
    return False

"""JARVIS API — FastAPI backend assembly.

Singular architecture: PanelState is the composition root;
legacy routers (/api/command, /api/memory, /api/ws, ...) are
compatibility surfaces over the same panel/conversation/
profile-memory, not parallel brains. See friday/api/singular.py.

Auth: X-API-Key header (REST); WebSocket prefers X-API-Key /
Sec-WebSocket-Protocol, legacy ?token= still accepted.
Docs: /docs only when JARVIS_ENABLE_DOCS=1 (root / says so).
"""

from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import urlparse

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from friday.api.dependencies import (
    AppContext, AuthFailureLimiter, make_auth_dependency)
from friday.api.routes import (
    commands as commands_routes,
    status as status_routes,
    memory as memory_routes,
    models as models_routes,
    tasks as tasks_routes,
    perception as perception_routes,
    websocket as websocket_routes,
    panel as panel_routes,
)

MAX_BODY_BYTES = 1_000_000

_DEFAULT_CORS = [
    "http://127.0.0.1:8801",
    "http://localhost:8801",
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "tauri://localhost",
    "http://tauri.localhost",
]
_LOOPBACK = ("127.0.0.1", "localhost", "::1", "tauri.localhost")


def validate_cors_origins(raw: str) -> list:
    """Validate env-supplied CORS origins; drop unsafe entries.

    Rules: exact scheme://host[:port] only (no wildcard, path,
    query, fragment or userinfo); plain http only for loopback/
    Tauri; https anywhere else. Invalid entries are dropped
    with a warning, never silently widened.
    """
    origins = []
    for entry in raw.split(","):
        origin = entry.strip()
        if not origin:
            continue
        parsed = urlparse(origin)
        ok = (
            origin != "*"
            and parsed.scheme in ("http", "https", "tauri")
            and bool(parsed.hostname)
            and not parsed.username and not parsed.password
            and parsed.path in ("", "/")
            and not parsed.query and not parsed.fragment
            and (parsed.scheme != "http"
                 or parsed.hostname in _LOOPBACK)
        )
        if ok:
            origins.append(origin.rstrip("/"))
        else:
            print(f"[⚠] CORS: ignoring invalid/unsafe origin "
                  f"{origin!r} (exact https origin, or http "
                  "loopback only)")
    return origins


def create_jarvis_api(
    bridge=None,
    memory=None,
    model_router=None,
    api_key: Optional[str] = None,
    panel=None,
) -> FastAPI:
    """Create the JARVIS FastAPI application.

    Production passes an explicit PanelState (panel_injected);
    without one a default PanelState is built for the panel
    routes and legacy routers keep compatibility behaviour.
    """
    limiter = AuthFailureLimiter()
    _cors_env = (os.getenv("JARVIS_CORS_ORIGINS", "")
                 or os.getenv("FRIDAY_CORS_ORIGINS", "")).strip()
    cors_origins = validate_cors_origins(_cors_env) \
        if _cors_env else list(_DEFAULT_CORS)
    ctx = AppContext(
        bridge=bridge,
        memory=memory,
        model_router=model_router,
        api_key=api_key if api_key is not None
        else os.getenv("REMOTE_API_KEY", ""),
        start_time=time.time(),
        panel=panel if panel is not None
        else panel_routes.PanelState(),
        panel_injected=panel is not None,
        cors_origins=cors_origins,
        auth_limiter=limiter,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        panel = ctx.panel
        try:
            panel.daemon.start(acquire_lock=True,
                               first_tick_delay=True)
        except Exception as exc:
            # Another daemon owns this profile: panel still
            # serves, scheduler runs in exactly one process.
            panel.daemon_lock_error = str(exc)
        try:
            yield
        finally:
            panel.daemon.stop()

    _docs = os.getenv("JARVIS_ENABLE_DOCS") == "1"
    app = FastAPI(
        title="JARVIS API",
        description="JARVIS personal assistant — backend for "
                    "desktop and mobile clients",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if _docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if _docs else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE",
                       "OPTIONS"],
        allow_headers=["X-API-Key", "Content-Type",
                       "Authorization"],
    )

    app.state.ctx = ctx
    auth = make_auth_dependency(ctx.api_key, limiter=limiter)

    app.include_router(status_routes.build_router(ctx, auth))
    app.include_router(commands_routes.build_router(ctx, auth))
    app.include_router(memory_routes.build_router(ctx, auth))
    app.include_router(models_routes.build_router(ctx, auth))
    app.include_router(tasks_routes.build_router(ctx, auth))
    app.include_router(perception_routes.build_router(ctx, auth))
    app.include_router(websocket_routes.build_router(ctx))
    app.include_router(panel_routes.build_router(ctx, auth))
    app.include_router(panel_routes.build_ui_router())

    @app.middleware("http")
    async def _guard(request, call_next):
        from fastapi.responses import JSONResponse
        # CSRF/origin: state-changing cross-origin requests
        # refused even in unauthenticated-local mode (B-C10).
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin", "")
            if origin and origin not in cors_origins:
                return JSONResponse(
                    {"detail": "cross-origin state change refused"},
                    status_code=403)
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse(
                    {"detail": "cross-site state change refused"},
                    status_code=403)
        length = request.headers.get("content-length")
        if length and length.isdigit() \
                and int(length) > MAX_BODY_BYTES:
            return JSONResponse(
                {"detail": "request body too large (1 MB limit)"},
                status_code=413)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            # Stream the body with a hard cap: a chunked upload
            # without Content-Length must not be buffered whole
            # before the limit is checked.
            chunks, total = [], 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > MAX_BODY_BYTES:
                    return JSONResponse(
                        {"detail": "request body too large "
                                   "(1 MB limit)"},
                        status_code=413)
                chunks.append(chunk)
            body = b"".join(chunks)
            # Malformed JSON must never execute a no-body
            # state-changing endpoint (kill, voice/start, ...).
            ctype = request.headers.get("content-type", "")
            if body.strip() and "json" in ctype.lower():
                import json as _json
                try:
                    _json.loads(body)
                except ValueError:
                    return JSONResponse(
                        {"detail": "request body is not valid "
                                   "JSON"},
                        status_code=422)
            async def _receive():
                return {"type": "http.request", "body": body,
                        "more_body": False}
            request._receive = _receive
            request._body = body
        response = await call_next(request)
        if not request.url.path.startswith(("/docs", "/redoc")):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; frame-ancestors 'none'; "
                "base-uri 'none'")
        response.headers.setdefault("X-Content-Type-Options",
                                    "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    return app


# Migration-safe alias: old imports keep working.
create_friday_api = create_jarvis_api

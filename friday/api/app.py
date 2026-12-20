"""JARVIS API — FastAPI backend for desktop and mobile clients.

API-first architecture (ADR-017). All business logic in the backend.
Frontends are thin clients that consume these contracts.

Structure:
    friday/api/  (historical package name; product is JARVIS)
    ├── app.py            ← this file (assembly)
    ├── dependencies.py   ← AppContext, auth
    ├── schemas/          ← Pydantic contracts
    └── routes/           ← modular routers

Consumed by:
- Future desktop app (localhost)
- Future mobile app (remote, authenticated)

Auth: X-API-Key header (REST), ?token= (WebSocket)
Docs: auto-generated at /docs (OpenAPI)
"""

from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from friday.api.dependencies import AppContext, make_auth_dependency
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


def create_jarvis_api(
    bridge=None,
    memory=None,
    model_router=None,
    api_key: Optional[str] = None,
    panel=None,
) -> FastAPI:
    """Create the JARVIS FastAPI application.

    Args:
        bridge: command execution bridge
        memory: memory access
        model_router: ModelRouter for model info
        api_key: Required API key (defaults to REMOTE_API_KEY env)

    Returns:
        Configured FastAPI app
    """
    ctx = AppContext(
        bridge=bridge,
        memory=memory,
        model_router=model_router,
        api_key=api_key if api_key is not None else os.getenv("REMOTE_API_KEY", ""),
        start_time=time.time(),
        panel=panel if panel is not None else panel_routes.PanelState(),
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        # Background daemon owns scheduler/watchers/heartbeat/
        # maintenance/control loops: supervised crash restart,
        # pause/kill governed, idle-budgeted. First tick after
        # the interval so tests never fire real work.
        panel = ctx.panel
        try:
            panel.daemon.start(acquire_lock=True,
                               first_tick_delay=True)
        except Exception as exc:
            # Another daemon owns this profile: panel still serves,
            # scheduler runs in exactly one process (C-C1).
            panel.daemon_lock_error = str(exc)
        try:
            yield
        finally:
            panel.daemon.stop()

    _docs = os.getenv("JARVIS_ENABLE_DOCS") == "1"
    app = FastAPI(
        title="JARVIS API",
        description="JARVIS personal assistant — backend for desktop and mobile clients",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if _docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if _docs else None,
    )

    # CORS: localhost/Tauri origins by default; widen only via explicit env
    # list (comma-separated) for e.g. a mobile dashboard on the LAN.
    _cors_env = (os.getenv("JARVIS_CORS_ORIGINS", "")
                 or os.getenv("FRIDAY_CORS_ORIGINS", "")).strip()
    _cors_origins = (
        [o.strip() for o in _cors_env.split(",")
         if o.strip() and o.strip() != "*"]
        if _cors_env
        else [
            "http://127.0.0.1:8801",
            "http://localhost:8801",
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "tauri://localhost",
            "http://tauri.localhost",
        ]
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Store context on app state for introspection
    app.state.ctx = ctx

    # Build auth dependency bound to this api_key
    auth = make_auth_dependency(ctx.api_key)

    # Register modular routers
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
        # CSRF/origin: state-changing cross-origin requests refused
        # even in unauthenticated-local mode (B-C10).
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin", "")
            if origin and origin not in _cors_origins:
                return JSONResponse(
                    {"detail": "cross-origin state change refused"},
                    status_code=403)
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse(
                    {"detail": "cross-site state change refused"},
                    status_code=403)
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > 1_000_000:
            return JSONResponse(
                {"detail": "request body too large (1 MB limit)"},
                status_code=413)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            body = await request.body()
            if len(body) > 1_000_000:
                return JSONResponse(
                    {"detail": "request body too large (1 MB limit)"},
                    status_code=413)
            # A malformed JSON body must never execute a no-body
            # state-changing endpoint (kill, voice/start,
            # onboarding/complete, jobs/run-due, ...): FastAPI
            # ignores the body there, so without this guard
            # garbage bytes still performed the action (Stream A
            # endpoint-matrix probe).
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
        response = await call_next(request)
        # CSP on every response (Stream D: root/API had none).
        # The panel page sets its own wider policy first, so
        # setdefault preserves it; API JSON needs no sources.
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

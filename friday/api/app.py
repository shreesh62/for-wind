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
import threading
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
from friday.exc_note import exc_note
from friday.placeholder_keys import real_key_or_empty

MAX_BODY_BYTES = 1_000_000
# The one route whose legitimate body exceeds the cap: profile
# restore carries a base64 backup archive (field cap 45,000,000
# chars in routes/panel.py, ~32 MiB archive). Without this the
# restore route was unreachable for any archive over ~750 KB.
# Exact method+path only, still a hard streamed cap, and the
# JSON-object validation below still applies.
_RESTORE_BODY_BYTES = 45_100_000
_RESTORE_PATH = "/api/panel/profiles/restore"
# Memory-brain snapshot import (residuals-b): a few thousand
# memories plus graph/core blocks legitimately exceed 1 MB
# as JSON.  Same hard streamed cap as restore, exact
# method+path only; import_items validates the snapshot and
# bounds every section.
_MEMORY_IMPORT_PATH = "/api/panel/memory-brain/import"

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
    if not isinstance(raw, str):
        return origins
    for entry in raw.split(","):
        origin = entry.strip()
        if not origin:
            continue
        parsed = urlparse(origin)
        try:
            port = parsed.port  # raises on out-of-range port
        except ValueError:
            port = -1
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower().rstrip(".")
        import ipaddress as _ip
        try:
            _addr = _ip.ip_address(host)
            _mapped = getattr(_addr, "ipv4_mapped", None)
            _loopback = (_mapped or _addr).is_loopback
        except ValueError:
            _loopback = host in _LOOPBACK
        ok = (
            origin != "*"
            and scheme in ("http", "https", "tauri")
            and bool(host)
            and port not in (-1, 0)
            and not parsed.username and not parsed.password
            and parsed.path in ("", "/")
            and not parsed.query and not parsed.fragment
            and (scheme != "http" or _loopback)
            # tauri:// is the local webview scheme, not a
            # public origin: only its loopback hosts count.
            and (scheme != "tauri" or _loopback)
        )
        if ok:
            # Browsers send lowercase scheme/host origins;
            # normalize so an env entry like
            # HTTP://LOCALHOST:5173 actually matches.
            netloc = f"[{host}]" if ":" in host else host
            # Browsers omit the default port in Origin, so an
            # explicit :443/:80 must normalise to no port or it
            # never matches (and :0, dropped above, must never
            # widen to the default-port origin).
            if port and not ((scheme == "https" and port == 443)
                             or (scheme == "http" and port == 80)):
                netloc = f"{netloc}:{port}"
            normalized = f"{scheme}://{netloc}"
            if normalized not in origins:
                origins.append(normalized)
        else:
            # Never print the raw entry: it may carry userinfo
            # credentials (https://user:password@host).
            print("[⚠] CORS: ignoring invalid/unsafe origin "
                  f"{scheme or '?'}://{host or '?'} "
                  "(exact https origin, or http loopback only)")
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
        api_key=real_key_or_empty(
            api_key if api_key is not None
            else os.getenv("REMOTE_API_KEY", "")),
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
        # Second-instance promotion (prod5-a): when another
        # instance owns this profile, this panel serves
        # degraded -- but if that owner dies (kill -9, crash,
        # update restart that never comes back), the degraded
        # instance used to stay degraded forever: scheduler,
        # watchers, control and heartbeat silently dead while
        # the panel looked alive. Retry ownership until it is
        # ours or this process shuts down; the instance lock
        # (flock) still arbitrates, so a live owner is never
        # stolen from and two waiting instances promote
        # exactly one.
        promotion_stop = threading.Event()
        promotion_gate = threading.Lock()
        promotion_thread = None

        def _promote_when_owner_gone():
            while not promotion_stop.wait(2.0):
                with promotion_gate:
                    if promotion_stop.is_set():
                        return
                    try:
                        panel.daemon.start(
                            acquire_lock=True,
                            first_tick_delay=False)
                    except Exception as exc:  # noqa: BLE001
                        panel.daemon_lock_error = exc_note(exc)
                        continue
                    panel.daemon_lock_error = ""
                    if getattr(panel, "second_instance",
                               False):
                        panel.second_instance = False
                        notices = getattr(
                            panel, "degraded_notices", None)
                        if isinstance(notices, list):
                            notices[:] = [
                                n for n in notices
                                if not str(n).startswith(
                                    "second instance:")]
                            # Daemon loops are ours now, but
                            # surface/kernel/voice were skipped
                            # at boot: stay honestly degraded
                            # until a full restart.
                            notices.append(
                                "daemon ownership promoted "
                                "after the first instance "
                                "exited; scheduler/control are "
                                "live here, restart JARVIS to "
                                "restore surface/kernel/voice")
                    print("[✓] Daemon: ownership promoted "
                          "(previous instance exited)")
                    return

        try:
            panel.daemon.start(acquire_lock=True,
                               first_tick_delay=True)
        except Exception as exc:
            # Another daemon owns this profile: panel still
            # serves, scheduler runs in exactly one process --
            # and promotion above takes over if it dies.
            panel.daemon_lock_error = exc_note(exc)
            promotion_thread = threading.Thread(
                target=_promote_when_owner_gone,
                name="jarvis-daemon-promotion", daemon=True)
            promotion_thread.start()
        # Warmup spawns here, not in create_app (run32
        # coldboot): lifespan startup runs after the server
        # socket is bound, so warmup's imports/compiles can
        # no longer starve bind + first health on a slow
        # Windows boot.  Standalone panels already spawned
        # at construction end; start_warmup is idempotent
        # and a no-op when warmup was never wanted.
        try:
            start_warmup = getattr(panel, "start_warmup", None)
            if callable(start_warmup):
                start_warmup()
        except Exception as exc:  # noqa: BLE001 - never block
            # boot, but never hide it either: a warmup that
            # failed to start must be visible on panel state
            # (start_warmup logs failures inside its thread;
            # this covers getattr/call raising before that).
            panel.warmup_start_error = exc_note(exc)
        try:
            yield
        finally:
            # Stop promotion before stopping the daemon, under
            # the same gate the promotion attempt holds: a
            # promotion racing shutdown must not start loops
            # after stop() has run.
            with promotion_gate:
                promotion_stop.set()
            if promotion_thread is not None:
                promotion_thread.join(timeout=5.0)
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

    # Validation errors must not echo submitted input back at
    # all: truncating still reflected short secrets verbatim
    # (a mistyped field carrying a key came back in "input").
    # Keep type/loc/msg only; drop input/ctx entirely.
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse as _JR

    def _safe_errors(errors):
        # Never echo submitted input back, and cap the list
        # itself (a 1 MB body could produce ~50k rows); the
        # truncation is stated, never silent.
        rows = errors if isinstance(errors, list) else []
        safe = []
        for err in rows[:20]:
            if not isinstance(err, dict):
                safe.append({"type": "validation_error",
                             "loc": [],
                             "msg": "invalid request"})
                continue
            def _safe_text(value, limit):
                # Redact before truncating: a secret
                # straddling the limit must not echo its
                # first characters.
                text = str(value or "")[:limit + 4096]
                from friday.secrets_text import contains_secret
                if contains_secret(text):
                    try:
                        from friday.escalation.core import redact
                        text = redact(text)[:limit]
                    except Exception:
                        text = "[redacted]"
                return text[:limit]

            def _safe_loc(part):
                from friday.api.dependencies import (
                    secret_key_name)
                from friday.secrets_text import contains_secret
                if isinstance(part, int) and not isinstance(
                        part, bool) and abs(part) <= 1000000:
                    return part
                if isinstance(part, str) and len(part) <= 64 \
                        and part.replace("_", "").isalnum() \
                        and part == part.lower() \
                        and part and not part[0].isdigit() \
                        and not contains_secret(part) \
                        and not secret_key_name(part):
                    return part
                return "<field>"
            safe.append({
                "type": _safe_text(err.get("type", ""), 100),
                # loc segments can be submitted field names:
                # keep only structural/identifier segments, so
                # a secret-shaped extra field name never echoes.
                "loc": [_safe_loc(part)
                        for part in err.get("loc", [])][:8]
                if isinstance(err.get("loc"), (list, tuple))
                else [],
                "msg": _safe_text(err.get("msg", ""), 300),
            })
        if len(rows) > 20:
            safe.append({
                "type": "truncated", "loc": [],
                "msg": f"{len(rows) - 20} more validation "
                       "errors truncated"})
        return safe

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request, exc):
        return _JR({"detail": _safe_errors(exc.errors())},
                   status_code=422)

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

    _cors_hosts = {(urlparse(o).hostname or "").lower()
                   for o in cors_origins}

    def _security_headers(response, path):
        if path not in ("/docs", "/redoc") and not \
                path.startswith(("/docs/", "/redoc/")):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; frame-ancestors 'none'; "
                "base-uri 'none'")
        response.headers.setdefault("X-Content-Type-Options",
                                    "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy",
                                    "no-referrer")
        return response

    @app.middleware("http")
    async def _guard(request, call_next):
        from fastapi.responses import JSONResponse

        def refuse(detail, status, close=False):
            return _security_headers(
                JSONResponse(
                    {"detail": detail}, status_code=status,
                    headers=({"Connection": "close"}
                             if close else None)),
                request.url.path)

        # Host-header / DNS-rebinding: with no API key the only
        # thing between a rebound attacker domain and the
        # loopback client check is the Host the browser sent.
        # A dotted non-loopback Host that is not a configured
        # CORS host is refused in that mode. (With a key, the
        # key + origin checks are the boundary, and remote
        # hostname access stays possible.) Single-label hosts
        # (localhost, LAN names, test transports) pass.
        host_header = request.headers.get("host", "")
        if any(ch in host_header for ch in " \t@/\\"):
            return refuse("invalid Host header", 403)
        hostname = host_header.strip().lower()
        if hostname.startswith("["):
            hostname = hostname[1:].split("]", 1)[0]
        else:
            hostname = hostname.split(":", 1)[0]
        if not ctx.api_key and "." in hostname \
                and hostname not in _LOOPBACK \
                and hostname not in _cors_hosts:
            import ipaddress
            try:
                is_ip = ipaddress.ip_address(hostname)
            except ValueError:
                is_ip = None
            if is_ip is None or not is_ip.is_loopback:
                return refuse(
                    "unrecognized Host header refused "
                    "(DNS-rebinding guard)", 403)
        # CSRF/origin: a browser Origin outside the configured
        # list is refused for every method, not just state
        # changes: cross-origin reads were already unreadable
        # under CORS, but the request still executed (GET
        # side effects, timing oracles) in unauthenticated-
        # local mode. OPTIONS preflight stays with CORS.
        origin = request.headers.get("origin", "")
        if request.method != "OPTIONS" and origin \
                and origin not in cors_origins:
            return refuse("cross-origin request refused", 403)
        if request.headers.get(
                "sec-fetch-site", "").strip().lower() \
                == "cross-site" \
                and (request.method not in ("GET", "HEAD")
                     or request.headers.get(
                         "sec-fetch-mode", "").strip().lower()
                     in ("cors", "no-cors")):
            return refuse("cross-site request refused", 403)
        length = request.headers.get("content-length")
        _body_limit = (_RESTORE_BODY_BYTES
                       if request.method == "POST"
                       and request.url.path in (
                           _RESTORE_PATH, _MEMORY_IMPORT_PATH)
                       else MAX_BODY_BYTES)
        _too_large = (
            "request body too large (1 MB limit)"
            if _body_limit == MAX_BODY_BYTES else
            "request body too large (restore limit)")
        # Refusing an oversized body without consuming it
        # closes the socket with unread bytes queued: on
        # Windows that resets the connection while the client
        # is still sending, so a just-over-limit payload gets
        # ConnectionResetError instead of the 413 (run44).
        # Drain-and-discard a bounded amount past the limit
        # before refusing, so the client finishes sending and
        # reliably reads the refusal; a body far past the cap
        # (or trickling past the deadline) is refused at once
        # with Connection: close, never drained unbounded.
        _drain_cap = _body_limit + min(_body_limit, 8_000_000)

        async def _drain_body():
            """Discard the rest of the body; True if fully read."""
            import asyncio as _asyncio
            from starlette.requests import ClientDisconnect
            drained = 0

            async def _consume():
                nonlocal drained
                async for chunk in request.stream():
                    drained += len(chunk)
                    if drained > _drain_cap:
                        return False
                return True

            try:
                return await _asyncio.wait_for(
                    _consume(), timeout=10)
            except (TimeoutError, ClientDisconnect):
                return False

        # ASCII digits only, bounded length: int() on a
        # several-thousand-digit (or unicode-digit) header
        # raised ValueError out of the guard as a 500.
        if length and length.isascii() and length.isdigit() \
                and (len(length) > 8
                     or int(length) > _body_limit):
            declared = (int(length) if len(length) <= 8
                        else None)
            drained = declared is not None \
                and declared <= _drain_cap \
                and await _drain_body()
            return refuse(_too_large, 413, close=not drained)
        # Stream every body with a hard cap: a chunked upload
        # without Content-Length (any method, GET included)
        # must not be buffered whole before the limit checks.
        # A GET/HEAD with no Content-Length and no chunked
        # encoding has no body by HTTP semantics.  Consuming
        # the receive channel anyway breaks streaming
        # responses (SSE): the disconnect listener then sees
        # a replayed http.request instead of a disconnect.
        _no_body = request.method in ("GET", "HEAD") and \
            not length and not request.headers.get(
                "transfer-encoding")
        chunks, total = [], 0
        if not _no_body:
            import asyncio as _asyncio
            from starlette.requests import ClientDisconnect
            _oversized = False
            _drain_deadline = None
            _stream = request.stream().__aiter__()
            while True:
                try:
                    if _oversized:
                        _remaining = (_drain_deadline
                                      - time.monotonic())
                        if _remaining <= 0:
                            return refuse(_too_large, 413,
                                          close=True)
                        chunk = await _asyncio.wait_for(
                            _stream.__anext__(),
                            timeout=_remaining)
                    else:
                        chunk = await _stream.__anext__()
                except StopAsyncIteration:
                    break
                except (TimeoutError, ClientDisconnect):
                    if not _oversized:
                        raise
                    return refuse(_too_large, 413, close=True)
                total += len(chunk)
                if total > _body_limit:
                    if not _oversized:
                        # Drop the buffered prefix: the body
                        # is refused whole, only the drain
                        # past the limit remains (run44).
                        _oversized = True
                        chunks = []
                        _drain_deadline = (
                            time.monotonic() + 10)
                    if total > _drain_cap:
                        return refuse(_too_large, 413,
                                      close=True)
                    continue
                chunks.append(chunk)
            if _oversized:
                return refuse(_too_large, 413)
        body = b"".join(chunks)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            # Malformed JSON must never execute a no-body
            # state-changing endpoint (kill, voice/start, ...).
            # NaN/Infinity are not JSON: Python's parser accepts
            # them by default and they poisoned typed fields
            # downstream, so reject the constants explicitly.
            # Every state-changing endpoint here speaks JSON
            # or no body: a non-empty body that is not valid
            # JSON (any content type, any first byte -- BOM,
            # bare string, plain text) must not execute a
            # no-body endpoint. Duplicate keys are refused:
            # last-wins parsing let a smuggled second value
            # replace the one a reviewer/proxy saw.
            if body.strip():
                import json as _json

                def _reject_constant(name):
                    raise ValueError(name)

                def _reject_overflow_float(text):
                    # 1e999 is syntactically JSON but overflows
                    # to inf in Python, poisoning typed fields
                    # exactly like a literal Infinity.
                    value = float(text)
                    if value != value or value in (
                            float("inf"), float("-inf")):
                        raise ValueError("non-finite number")
                    return value

                def _reject_duplicates(pairs):
                    obj = {}
                    for key, value in pairs:
                        if key in obj:
                            raise ValueError(
                                "duplicate JSON key")
                        obj[key] = value
                    return obj
                try:
                    parsed = _json.loads(
                        body, parse_constant=_reject_constant,
                        parse_float=_reject_overflow_float,
                        object_pairs_hook=_reject_duplicates)
                    if not isinstance(parsed, dict):
                        raise ValueError(
                            "request body must be a JSON object")
                except (ValueError, RecursionError):
                    return refuse(
                        "request body is not valid JSON", 422)
        _body_sent = [False]

        async def _receive():
            if not _body_sent[0]:
                _body_sent[0] = True
                return {"type": "http.request", "body": body,
                        "more_body": False}
            # Body already delivered: the only legitimate
            # next message is a disconnect.  Replaying
            # http.request crashed StreamingResponse's
            # disconnect listener (SSE); wait for the real
            # disconnect instead (cancelled when the
            # response finishes).
            import asyncio as _asyncio
            await _asyncio.Event().wait()
            return {"type": "http.disconnect"}
        if not _no_body:
            request._receive = _receive
            request._body = body
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - shape boundary
            # Consistent error shape + headers, no raw exception
            # text (it can carry secrets/paths) to the client.
            print(f"[api] unhandled error: {exc_note(exc)}")
            return refuse("internal error", 500)
        return _security_headers(response, request.url.path)

    return app


# Migration-safe alias: old imports keep working.
create_friday_api = create_jarvis_api

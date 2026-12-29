"""Perception route: legacy /api/worldstate retired (410).

The legacy snapshot came from a parallel perception stack
the singular operator never uses: in production it returned
a sparse, degraded snapshot (no UIA elements, no browser
state, no OCR) that made JARVIS look blind while the panel
surface was seeing fine, and wiring it to the real surface
would expose window titles, focused text and full URLs on
a polling endpoint with zero consumers, at screenshot/OCR
latency, perturbing the operator's active surface.

Retired honestly: authenticated 410 naming the replacement
surfaces.  Per-task perception lives in task evidence;
live state is /api/orb and panel status/doctor.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from urllib.parse import urlsplit, urlunsplit

from friday.api.dependencies import (
    clean_str, finite_float, strict_bool, strict_int)
from friday.api.schemas.worldstate import WorldStateSchema


def _clean_url(value):
    """Strip credentials/query/fragment from a URL before it
    leaves the process (tokens live there). Kept for callers
    that surface browser URLs; worldstate itself stays retired."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parts = urlsplit(value[:2000])
    except ValueError:
        return None
    if parts.scheme not in ("http", "https", "file", "about",
                            "chrome", "tauri"):
        return None
    try:
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return None
    from friday.secrets_text import contains_secret as _cs
    if _cs(host):
        return None
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host + (f":{port}" if port else "")
    path = parts.path[:1000]
    from friday.secrets_text import contains_secret
    if contains_secret(path):
        path = "/[redacted]"
    return urlunsplit((parts.scheme, netloc, path, "", ""))


def _normalize(snapshot) -> WorldStateSchema:
    if not isinstance(snapshot, dict):
        snapshot = {}
    cursor = snapshot.get("cursor")
    if isinstance(cursor, (list, tuple)) and len(cursor) == 2:
        cx = strict_int(cursor[0], lo=-100000, hi=100000)
        cy = strict_int(cursor[1], lo=-100000, hi=100000)
        cursor = [cx, cy] if cx is not None and cy is not None \
            else [0, 0]
    else:
        cursor = [0, 0]
    derived_raw = snapshot.get("derived")
    derived = {}
    if isinstance(derived_raw, dict):
        from itertools import islice
        from friday.secrets_text import contains_secret
        for key, value in islice(derived_raw.items(), 32):
            coerced = strict_bool(value)
            if coerced is not None and isinstance(key, str) \
                    and not contains_secret(key):
                label = key[:100]
                base, suffix = label, 2
                while label in derived:
                    label = f"{base}#{suffix}"
                    suffix += 1
                derived[label] = coerced
    sources_raw = snapshot.get("sources")
    from friday.secrets_text import contains_secret as _cs2
    sources = [s[:100] for s in sources_raw[:32]
               if isinstance(s, str) and not _cs2(s)] \
        if isinstance(sources_raw, list) else []
    def _text(value, limit):
        text = clean_str(value, limit=limit)
        if text:
            from friday.secrets_text import contains_secret
            if contains_secret(text):
                try:
                    from friday.escalation.core import redact
                    text = redact(text)[:limit]
                except Exception:
                    text = "[redacted]"
        return text or None

    return WorldStateSchema(
        timestamp=finite_float(snapshot.get("timestamp"),
                               lo=0.0) or 0.0,
        window=_text(snapshot.get("window"), 500),
        app=_text(snapshot.get("app"), 200),
        cursor=cursor,
        focused=_text(snapshot.get("focused"), 500),
        ui_elements=strict_int(snapshot.get("ui_elements"),
                               lo=0, hi=1000000) or 0,
        ocr_regions=strict_int(snapshot.get("ocr_regions"),
                               lo=0, hi=1000000) or 0,
        browser_url=_clean_url(snapshot.get("browser_url")),
        browser_title=_text(snapshot.get("browser_title"), 500),
        browser_elements=strict_int(
            snapshot.get("browser_elements"), lo=0, hi=1000000) or 0,
        derived=derived,
        state_hash=(clean_str(snapshot.get("state_hash"),
                              limit=256)
                    if not _cs2(clean_str(
                        snapshot.get("state_hash"), limit=256))
                    else ""),
        sources=sources,
        semantic_coverage=finite_float(
            snapshot.get("semantic_coverage"),
            lo=0.0, hi=1.0) or 0.0)


def build_router(ctx, auth) -> APIRouter:
    """Build the perception router (retired worldstate)."""
    router = APIRouter(prefix="/api", tags=["perception"])

    @router.get("/worldstate", dependencies=[Depends(auth)])
    async def get_worldstate():
        raise HTTPException(
            status_code=410,
            detail=(
                "GET /api/worldstate retired: legacy perception "
                "snapshot did not reflect the singular panel "
                "surface. Use GET /api/orb and panel "
                "status/doctor; per-task perception is in "
                "task evidence."))

    return router

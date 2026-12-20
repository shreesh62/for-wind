"""Perception / WorldState route (legacy /api/worldstate).

Honest availability: the singular panel surface does not
expose a WorldState snapshot API, so without a bridge engine
this returns 503 naming that, instead of fabricating a
snapshot. Perception work runs in a threadpool.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from starlette.concurrency import run_in_threadpool

from friday.api.schemas.worldstate import WorldStateSchema


def build_router(ctx, auth) -> APIRouter:
    """Build the perception router."""
    router = APIRouter(prefix="/api", tags=["perception"])

    @router.get("/worldstate", response_model=WorldStateSchema,
                dependencies=[Depends(auth)])
    async def get_worldstate() -> WorldStateSchema:
        engine = getattr(ctx.bridge, "engine", None) \
            if ctx.bridge else None
        if engine is None:
            raise HTTPException(
                status_code=503,
                detail="Perception engine not available in "
                       "singular panel wiring; use panel "
                       "surface/orb status")
        try:
            snapshot = await run_in_threadpool(
                engine.perceive_as_dict)
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Perception failed: {exc}")
        return WorldStateSchema(
            timestamp=snapshot.get("timestamp", 0.0),
            window=snapshot.get("window"),
            app=snapshot.get("app"),
            cursor=list(snapshot.get("cursor", [0, 0])),
            focused=snapshot.get("focused"),
            ui_elements=snapshot.get("ui_elements", 0),
            ocr_regions=snapshot.get("ocr_regions", 0),
            browser_url=snapshot.get("browser_url"),
            browser_title=snapshot.get("browser_title"),
            browser_elements=snapshot.get("browser_elements", 0),
            derived=snapshot.get("derived", {}),
            state_hash=snapshot.get("state_hash", ""),
            sources=snapshot.get("sources", []),
            semantic_coverage=snapshot.get("semantic_coverage", 0.0))

    return router

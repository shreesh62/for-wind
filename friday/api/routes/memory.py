"""Memory access routes (legacy /api/memory/* surface).

Singular path: production wiring reads/writes the panel's
profile-scoped ProfileMemory plus the consent-gated
MemoryBrain — same store conversation uses, covered by
forget-everything, secret-refusing. The old global
cwd-relative FridayMemory is only reachable in bridge/memory
compatibility wiring (tests), never in production.
All synchronous store work runs in a threadpool.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from starlette.concurrency import run_in_threadpool

from friday.api.schemas.memory import (
    MemoryEntrySchema,
    MemoryEpisodeSchema,
    MemorySearchRequest,
    MemorySearchResponse,
    RecentMemoryResponse,
    RememberFactRequest,
)

# Legacy tier names -> singular ProfileMemory kinds.
_TIER_KIND = {"episodic": "event", "semantic": "fact",
              "procedural": "preference"}


def _singular(ctx) -> bool:
    return bool(getattr(ctx, "panel_injected", False)
                and getattr(ctx, "panel", None) is not None
                and getattr(ctx.panel, "memory", None) is not None)


def _search_singular(ctx, request) -> list:
    panel = ctx.panel
    want_kind = _TIER_KIND.get(request.tier) if request.tier \
        else None
    if request.tier and want_kind is None:
        raise HTTPException(
            status_code=422,
            detail=f"unknown tier {request.tier!r}; use episodic, "
                   "semantic, procedural or null")
    results = []
    for hit in panel.memory.search(request.query,
                                   limit=request.top_k):
        kind = hit.get("kind", "fact")
        if want_kind and kind != want_kind:
            continue
        results.append(MemoryEntrySchema(
            content=hit.get("text", ""), tier=kind, timestamp=0.0,
            tags=[hit.get("source", "")] if hit.get("source")
            else [],
            metadata={"id": hit.get("id", ""),
                      "store": "profile"}))
    brain = getattr(panel, "memory_brain", None)
    if brain is not None and len(results) < request.top_k:
        try:
            recalled = brain.recall(request.query,
                                    limit=request.top_k)
            for item in recalled.get("items", []):
                text = item.get("text") or item.get("content") \
                    or ""
                if not text:
                    continue
                results.append(MemoryEntrySchema(
                    content=text,
                    tier=str(item.get("tier", "brain")),
                    timestamp=float(item.get("ts", 0) or 0),
                    tags=[str(item.get("domain", ""))],
                    metadata={"store": "memory_brain",
                              "domain": item.get("domain", "")}))
        except Exception:
            pass  # brain recall is additive; profile hits stand
    return results[:request.top_k]


def _search_compat(ctx, request) -> list:
    results = []
    if request.tier in (None, "episodic"):
        for ep in ctx.memory.episodic.recall(request.query,
                                             top_k=request.top_k):
            results.append(MemoryEntrySchema(
                content=f"User: {ep.user_text}\n"
                        f"Assistant: {ep.assistant_response}",
                tier="episodic", timestamp=ep.timestamp,
                tags=[ep.mode],
                metadata={"action_type": ep.action_type,
                          "success": ep.action_success}))
    if request.tier in (None, "semantic"):
        for fact in ctx.memory.semantic.search(
                request.query, top_k=request.top_k):
            results.append(MemoryEntrySchema(
                content=fact.content, tier="semantic",
                timestamp=fact.timestamp, tags=[fact.category],
                metadata={"confidence": fact.confidence}))
    if request.tier in (None, "procedural"):
        for entry in ctx.memory.procedural._store.retrieve(
                request.query, top_k=request.top_k):
            results.append(MemoryEntrySchema(
                content=entry.content, tier="procedural",
                timestamp=entry.timestamp, tags=entry.tags,
                metadata=entry.metadata))
    return results[:request.top_k]


def build_router(ctx, auth) -> APIRouter:
    """Build the memory router."""
    router = APIRouter(prefix="/api/memory", tags=["memory"])

    @router.post("/search", response_model=MemorySearchResponse,
                 dependencies=[Depends(auth)])
    async def search_memory(request: MemorySearchRequest) \
            -> MemorySearchResponse:
        if _singular(ctx):
            results = await run_in_threadpool(
                _search_singular, ctx, request)
        elif ctx.memory:
            results = await run_in_threadpool(
                _search_compat, ctx, request)
        else:
            raise HTTPException(status_code=503,
                                detail="Memory not initialized")
        return MemorySearchResponse(results=results)

    @router.get("/recent", response_model=RecentMemoryResponse,
                dependencies=[Depends(auth)])
    async def recent_memory(limit: int = 10) \
            -> RecentMemoryResponse:
        limit = max(0, min(int(limit), 100))
        if _singular(ctx):
            def _recent():
                return [
                    MemoryEpisodeSchema(
                        user=item.get("text", ""), assistant="",
                        mode=item.get("kind", "event"),
                        timestamp=float(item.get("ts", 0) or 0),
                        success=None)
                    for item in ctx.panel.memory.list_items(
                        "event", limit=limit)]
            episodes = await run_in_threadpool(_recent)
        elif ctx.memory:
            def _recent_compat():
                return [
                    MemoryEpisodeSchema(
                        user=ep.user_text,
                        assistant=ep.assistant_response,
                        mode=ep.mode, timestamp=ep.timestamp,
                        success=ep.action_success)
                    for ep in ctx.memory.episodic.recent(
                        limit=limit)]
            episodes = await run_in_threadpool(_recent_compat)
        else:
            raise HTTPException(status_code=503,
                                detail="Memory not initialized")
        return RecentMemoryResponse(episodes=episodes)

    @router.post("/remember", dependencies=[Depends(auth)])
    async def remember_fact(request: RememberFactRequest):
        if _singular(ctx):
            from friday.secrets_text import contains_secret
            if contains_secret(request.content):
                raise HTTPException(
                    status_code=422,
                    detail="secret values are never stored in "
                           "memory; use the credential broker")
            try:
                await run_in_threadpool(
                    ctx.panel.memory.add_fact, request.content,
                    source=f"legacy-api:{request.category}")
            except ValueError as exc:
                raise HTTPException(status_code=422,
                                    detail=str(exc))
            return {"ok": True, "stored": request.content,
                    "store": "profile"}
        if not ctx.memory:
            raise HTTPException(status_code=503,
                                detail="Memory not initialized")
        await run_in_threadpool(
            ctx.memory.remember_fact, request.content,
            category=request.category)
        return {"ok": True, "stored": request.content}

    return router

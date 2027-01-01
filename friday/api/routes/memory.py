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

from itertools import islice

from fastapi import APIRouter, Depends, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from friday.api.dependencies import (
    clean_str, explicit_failure_value, explicit_true_value,
    finite_float, json_safe_bounded, strict_bool)
from friday.exc_note import exc_note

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


def _store_refused(ref) -> bool:
    """Explicit refusal shapes; None is a void backend and
    a non-empty string/True is a stored reference."""
    if ref is False:
        return True
    if isinstance(ref, str):
        # "nan"/"inf" spellings are the stringified NaN
        # reference below, not a stored id (run60-b).
        return ref.strip().lower() in (
            "", "false", "error", "failed", "refused") \
            or explicit_failure_value(ref)
    if isinstance(ref, (int, float)) \
            and not isinstance(ref, bool):
        return ref == 0 or ref != ref  # NaN is not a reference
    if isinstance(ref, (list, tuple)):
        return len(ref) == 0
    if isinstance(ref, dict):
        _false = explicit_failure_value
        if any(explicit_true_value(ref.get(key)) for key in (
                "failed", "failure", "refused", "denied",
                "cancelled", "canceled", "killed",
                "incomplete", "pending", "queued",
                "truncated", "partial")):
            return True
        if any(isinstance(ref.get(key), str)
               and ref[key].strip()
               and ref[key].strip().lower() not in (
                   "stored", "done", "ok", "success",
                   "created", "complete", "completed")
               for key in ("state", "outcome", "verdict")):
            return True
        status = ref.get("status")
        # A declared status that is not a stored outcome
        # (unknown/partial/queued/...) never reads as stored.
        return _false(ref.get("ok")) \
            or _false(ref.get("success")) \
            or _false(ref.get("stored")) \
            or _false(ref.get("done")) \
            or _false(ref.get("complete")) \
            or _false(ref.get("completed")) \
            or _false(ref.get("created")) \
            or bool(ref.get("errors")) \
            or (status is not None
                and not isinstance(status, str)) \
            or (isinstance(status, str)
                and bool(status.strip())
                and status.strip().lower() not in (
                    "stored", "done", "ok", "success",
                    "created", "complete", "completed")) \
            or bool(ref.get("error"))
    return False


def _singular(ctx) -> bool:
    # Strict: panel_injected="false" is not production wiring.
    return getattr(ctx, "panel_injected", False) is True \
        and getattr(ctx, "panel", None) is not None \
        and getattr(ctx.panel, "memory", None) is not None


def _redact_text(value, limit):
    # Redact before truncating (shared helper): truncating
    # first echoed the head of a secret straddling the cap.
    from friday.api.dependencies import redact_text_bounded
    return redact_text_bounded(value, limit=limit)


def _entry(content, tier, timestamp, tags, metadata):
    return MemoryEntrySchema(
        # Stored text can carry a secret pasted elsewhere;
        # search results must not echo it back out.
        content=_redact_text(content, 4000),
        tier=clean_str(tier, limit=64, default="fact") or "fact",
        timestamp=finite_float(timestamp, lo=0.0) or 0.0,
        # A string is not a tag list (it iterated into chars);
        # scan at most the first 64 entries of a real list.
        tags=[_redact_text(t, 100)
              for t in (tags[:64] if isinstance(
                  tags, (list, tuple)) else [])
              if isinstance(t, str) and t][:32],
        metadata=json_safe_bounded(metadata)
        if isinstance(metadata, dict) else {})


def _search_singular(ctx, request) -> list:
    panel = ctx.panel
    want_kind = _TIER_KIND.get(request.tier) if request.tier \
        else None
    if request.tier and want_kind is None:
        raise HTTPException(
            status_code=422,
            detail="unknown tier; use episodic, "
                   "semantic, procedural or null")
    results = []
    seen = set()
    # Fetch a bounded wider page when tier-filtering: asking
    # for top_k then filtering starved the requested tier
    # whenever other kinds ranked first (truncation-as-empty).
    hits = panel.memory.search(
        request.query,
        limit=500 if request.tier else request.top_k) or []
    for hit in islice(hits, 500) if not isinstance(
            hits, (str, bytes, dict)) else []:
        if not isinstance(hit, dict):
            continue
        kind = hit.get("kind", "fact")
        if want_kind and kind != want_kind:
            continue
        text = hit.get("text", "")
        if not isinstance(text, str) or text in seen:
            continue
        seen.add(text)
        results.append(_entry(
            text, kind, hit.get("ts", 0),
            [hit.get("source", "")] if hit.get("source") else [],
            {"id": clean_str(hit.get("id"), limit=200),
             "store": "profile"}))
    brain = getattr(panel, "memory_brain", None)
    if brain is not None and len(results) < request.top_k:
        try:
            recalled = brain.recall(
                request.query,
                limit=500 if request.tier else request.top_k)
            items = recalled.get("items", []) \
                if isinstance(recalled, dict) else []
            for item in items[:500] if isinstance(items, list) else []:
                if not isinstance(item, dict):
                    continue
                # Brain items carry no profile kind: they may
                # only fill an unfiltered search, or one whose
                # tier they explicitly match. Previously a
                # tier=semantic search returned brain-tier rows.
                if request.tier and item.get("tier") \
                        not in (request.tier, want_kind):
                    continue
                text = item.get("text") or item.get("content")
                if not isinstance(text, str) or not text \
                        or text in seen:
                    continue
                seen.add(text)
                results.append(_entry(
                    text, item.get("tier", "brain"),
                    item.get("ts", 0),
                    [item.get("domain", "")],
                    {"store": "memory_brain",
                     "domain": clean_str(item.get("domain"),
                                         limit=100)}))
        except Exception as exc:
            panel.last_recall_error = type(exc).__name__
    return results[:request.top_k]


def _bounded_items(value, limit=500):
    """Real iterables only: a string/dict result is corrupt,
    not a list of one-char/empty memory entries."""
    if isinstance(value, (str, bytes, dict)) or value is None:
        return []
    try:
        return list(islice(value, limit))
    except TypeError:
        return []


def _search_compat(ctx, request) -> list:
    if request.tier is not None \
            and request.tier not in _TIER_KIND:
        raise HTTPException(
            status_code=422,
            detail="unknown tier; use episodic, "
                   "semantic, procedural or null")
    results = []
    _seen_content = set()
    # Compat memory without the tier surface (the JSON tier
    # stores are retired; SingularMemory tier views are the
    # surface) is unavailable, not a crash or a fake empty.
    _episodic = getattr(ctx.memory, "episodic", None)
    _semantic = getattr(ctx.memory, "semantic", None)
    _procedural = getattr(ctx.memory, "procedural", None)
    _lanes = {
        "episodic": callable(getattr(_episodic, "recall", None)),
        "semantic": callable(getattr(_semantic, "search", None)),
        "procedural": callable(getattr(
            getattr(_procedural, "_store", None),
            "retrieve", None)),
    }
    _wanted = [request.tier] if request.tier else list(_lanes)
    if not any(_lanes[tier] for tier in _wanted):
        raise HTTPException(
            status_code=503,
            detail="memory tiers not wired on this memory")
    if request.tier in (None, "episodic") and _lanes["episodic"]:
        for ep in _bounded_items(_episodic.recall(
                request.query, top_k=request.top_k)):
            results.append(_entry(
                f"User: {clean_str(getattr(ep, 'user_text', None), limit=2000)}\n"
                f"Assistant: {clean_str(getattr(ep, 'assistant_response', None), limit=2000)}",
                "episodic", getattr(ep, "timestamp", 0),
                [getattr(ep, "mode", "")],
                {"action_type": clean_str(
                    getattr(ep, "action_type", None), limit=100),
                 "success": strict_bool(
                     getattr(ep, "action_success", None))}))
    if request.tier in (None, "semantic") and _lanes["semantic"]:
        for fact in _bounded_items(_semantic.search(
                request.query, top_k=request.top_k)):
            results.append(_entry(
                getattr(fact, "content", ""), "semantic",
                getattr(fact, "timestamp", 0),
                [getattr(fact, "category", "")],
                {"confidence": finite_float(
                    getattr(fact, "confidence", None),
                    lo=0.0, hi=1.0)}))
    if request.tier in (None, "procedural") \
            and _lanes["procedural"]:
        for entry in _bounded_items(
                _procedural._store.retrieve(
                    request.query, top_k=request.top_k)):
            tags = getattr(entry, "tags", [])
            results.append(_entry(
                getattr(entry, "content", ""), "procedural",
                getattr(entry, "timestamp", 0),
                tags if isinstance(tags, list) else [],
                getattr(entry, "metadata", {})))
    deduped = []
    for _entry_obj in results:
        _key = (_entry_obj.tier, _entry_obj.content)
        if _key in _seen_content:
            continue
        _seen_content.add(_key)
        deduped.append(_entry_obj)
    return deduped[:request.top_k]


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
    async def recent_memory(
            limit: int = Query(10, ge=0, le=100)) \
            -> RecentMemoryResponse:
        if _singular(ctx):
            def _recent():
                items = ctx.panel.memory.list_items(
                    "event", limit=limit) or []
                return [
                    MemoryEpisodeSchema(
                        user=_redact_text(item.get("text"), 4000),
                        assistant="",
                        mode=clean_str(item.get("kind"),
                                       limit=64,
                                       default="event")
                        or "event",
                        timestamp=finite_float(
                            item.get("ts"), lo=0.0) or 0.0,
                        success=None)
                    for item in (islice(items, limit)
                                 if not isinstance(
                                     items,
                                     (str, bytes, dict))
                                 else [])
                    if isinstance(item, dict)]
            episodes = await run_in_threadpool(_recent)
        elif ctx.memory:
            def _recent_compat():
                _recent = getattr(
                    getattr(ctx.memory, "episodic", None),
                    "recent", None)
                if not callable(_recent):
                    raise HTTPException(
                        status_code=503,
                        detail="memory tiers not wired on "
                               "this memory")
                episodes = _recent(limit=limit) or []
                return [
                    MemoryEpisodeSchema(
                        user=_redact_text(
                            getattr(ep, "user_text", None), 4000),
                        assistant=_redact_text(
                            getattr(ep, "assistant_response",
                                    None), 4000),
                        mode=clean_str(getattr(ep, "mode", None),
                                       limit=64,
                                       default="jarvis")
                        or "jarvis",
                        timestamp=finite_float(
                            getattr(ep, "timestamp", None),
                            lo=0.0) or 0.0,
                        success=strict_bool(
                            getattr(ep, "action_success", None)))
                    for ep in (islice(episodes, limit)
                               if not isinstance(
                                   episodes,
                                   (str, bytes, dict))
                               else [])]
            episodes = await run_in_threadpool(_recent_compat)
        else:
            raise HTTPException(status_code=503,
                                detail="Memory not initialized")
        return RecentMemoryResponse(episodes=episodes)

    @router.post("/remember", dependencies=[Depends(auth)])
    async def remember_fact(request: RememberFactRequest):
        # Secret refusal on BOTH lanes: the compatibility lane
        # previously stored (and echoed) secret-bearing facts.
        from friday.secrets_text import contains_secret
        if contains_secret(request.content):
            raise HTTPException(
                status_code=422,
                detail="secret values are never stored in "
                       "memory; use the credential broker")
        if _singular(ctx):
            try:
                stored_ref = await run_in_threadpool(
                    ctx.panel.memory.add_fact, request.content,
                    source=f"legacy-api:{request.category}")
            except ValueError as exc:
                raise HTTPException(
                    status_code=422,
                    detail=exc_note(exc))
            if _store_refused(stored_ref):
                raise HTTPException(
                    status_code=503,
                    detail="memory store refused the fact; "
                           "nothing was stored")
            return {"ok": True, "stored": request.content,
                    "store": "profile"}
        if not ctx.memory:
            raise HTTPException(status_code=503,
                                detail="Memory not initialized")
        try:
            stored_ref = await run_in_threadpool(
                ctx.memory.remember_fact, request.content,
                category=request.category)
        except ValueError as exc:
            raise HTTPException(status_code=422,
                                detail=exc_note(exc))
        if _store_refused(stored_ref):
            raise HTTPException(
                status_code=503,
                detail="memory store refused the fact; "
                       "nothing was stored")
        return {"ok": True, "stored": request.content}

    return router

"""Model router info routes.

Honest and garbage-proof: no router / failing router reports
usage {"available": false, "reason": ...} instead of empty
lists that read as "no models, no usage", and duck-typed
router data (non-list providers, NaN quality, missing ids,
string roles) is normalized instead of 500ing.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from friday.api.dependencies import (
    clean_str, finite_float, json_safe_bounded, strict_int)
from friday.api.schemas.models import ModelInfoSchema, ModelsResponse
from friday.exc_note import exc_note

_MAX_MODELS = 256


def _unavailable(reason):
    return ModelsResponse(
        providers=[], models=[],
        usage={"available": False, "reason": reason})


def build_router(ctx, auth) -> APIRouter:
    """Build the models router."""
    router = APIRouter(prefix="/api", tags=["models"])

    @router.get("/models", response_model=ModelsResponse,
                dependencies=[Depends(auth)])
    def get_models() -> ModelsResponse:
        """List available models, providers, and usage stats.

        Production wires the paste-key RouterServiceAdapter here
        (friday.api.server), not the legacy ModelRouter: the
        adapter has get_available_providers/keyed_providers and a
        RouterService with models_view/providers_view, but no
        _providers registry or get_usage_stats. Duck-type both
        shapes; never 500 on the production wiring (Stream A
        fresh-boot probe found exactly that).
        """
        mr = ctx.model_router
        if not mr:
            panel = getattr(ctx, "panel", None)
            mr = getattr(panel, "router_adapter", None)
        if not mr:
            return _unavailable("no model router wired")
        try:
            return _models(mr)
        except Exception as exc:  # noqa: BLE001 - honesty boundary
            return _unavailable(
                f"model router failed: {exc_note(exc)}")

    return router


def _models(mr) -> ModelsResponse:
    truncated = False
    providers = []
    get_providers = getattr(mr, "get_available_providers", None)
    if callable(get_providers):
        raw = get_providers()
        if isinstance(raw, (list, tuple)):
            if len(raw) > 512:
                truncated = True
            for name in raw[:512]:
                name = clean_str(name, limit=128)
                if name and name not in providers:
                    providers.append(name)
            if len(providers) > 128:
                truncated = True
            providers = providers[:128]
    models = []
    legacy_providers = getattr(mr, "_providers", None)
    if not isinstance(legacy_providers, dict):
        legacy_providers = {}
    for provider_name in providers:
        provider = legacy_providers.get(provider_name)
        entries = getattr(provider, "models", None) \
            if provider else None
        if not isinstance(entries, (list, tuple)):
            continue
        if len(entries) > 1024:
            truncated = True
        for entry in entries[:1024]:
            if len(models) >= _MAX_MODELS:
                truncated = True
                break
            capabilities = getattr(entry, "capabilities", [])
            caps = []
            if isinstance(capabilities, (list, tuple)):
                if len(capabilities) > 64:
                    truncated = True
                for cap in capabilities[:64]:
                    value = getattr(cap, "value", cap)
                    value = clean_str(value, limit=100)
                    if value:
                        caps.append(value)
            models.append(ModelInfoSchema(
                provider=clean_str(
                    getattr(entry, "provider", None),
                    limit=128) or provider_name,
                model_id=clean_str(
                    getattr(entry, "model_id", None), limit=256),
                capabilities=caps,
                priority=strict_int(
                    getattr(entry, "priority", None),
                    lo=-1000000, hi=1000000) or 0))
    service = getattr(mr, "service", None)
    if not models and service is not None and \
            hasattr(service, "models_view"):
        entries = service.models_view()
        if isinstance(entries, (list, tuple)):
            if len(entries) > 1024:
                truncated = True
            for entry in entries[:1024]:
                if len(models) >= _MAX_MODELS:
                    truncated = True
                    break
                if not isinstance(entry, dict):
                    continue
                roles = entry.get("roles")
                if isinstance(roles, list) and len(roles) > 64:
                    truncated = True
                caps = [clean_str(r, limit=100)
                        for r in roles[:64]
                        if isinstance(r, str) and r] \
                    if isinstance(roles, list) else []
                if not clean_str(entry.get("provider"),
                                 limit=128) or not clean_str(
                        entry.get("id"), limit=256):
                    # Skipped rows make the catalogue
                    # incomplete; say so via truncated.
                    truncated = True
                    continue  # nameless row is not a model
                quality = finite_float(entry.get("quality"),
                                       lo=0.0, hi=1.0) or 0.0
                models.append(ModelInfoSchema(
                    provider=clean_str(entry.get("provider"),
                                       limit=128),
                    model_id=clean_str(entry.get("id"),
                                       limit=256),
                    capabilities=caps,
                    priority=int(round(quality * 100))))
    usage = {"available": False,
             "reason": "router exposes no usage statistics"}
    get_usage = getattr(mr, "get_usage_stats", None)
    if callable(get_usage):
        raw_usage = get_usage()
        usage = json_safe_bounded(raw_usage) \
            if isinstance(raw_usage, dict) else {
                "available": False,
                "reason": "usage stats not a mapping"}
    elif service is not None and hasattr(service,
                                         "providers_view"):
        views = service.providers_view()
        if isinstance(views, (list, tuple)):
            raw_usage = {}
            for view in views[:512]:
                if not isinstance(view, dict):
                    continue
                pid = clean_str(view.get("id"), limit=100)
                if pid and pid not in raw_usage:
                    raw_usage[pid] = view.get("quota_today", {})
            usage = json_safe_bounded(raw_usage)
    return ModelsResponse(providers=providers, models=models,
                          usage=usage, truncated=truncated)

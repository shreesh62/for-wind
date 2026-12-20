"""Model router info routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from friday.api.schemas.models import ModelInfoSchema, ModelsResponse


def build_router(ctx, auth) -> APIRouter:
    """Build the models router."""
    router = APIRouter(prefix="/api", tags=["models"])

    @router.get("/models", response_model=ModelsResponse, dependencies=[Depends(auth)])
    async def get_models() -> ModelsResponse:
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
            return ModelsResponse()

        providers = []
        get_providers = getattr(mr, "get_available_providers", None)
        if callable(get_providers):
            providers = list(get_providers() or [])
        models = []
        legacy_providers = getattr(mr, "_providers", None) or {}
        for provider_name in providers:
            p = legacy_providers.get(provider_name)
            if p:
                for m in p.models:
                    models.append(ModelInfoSchema(
                        provider=m.provider,
                        model_id=m.model_id,
                        capabilities=[c.value for c in m.capabilities],
                        priority=m.priority,
                    ))
        service = getattr(mr, "service", None)
        if not models and service is not None and \
                hasattr(service, "models_view"):
            for entry in service.models_view():
                models.append(ModelInfoSchema(
                    provider=str(entry.get("provider", "")),
                    model_id=str(entry.get("id", "")),
                    capabilities=[str(r) for r in
                                  entry.get("roles", [])],
                    priority=int(round(
                        float(entry.get("quality", 0) or 0) * 100)),
                ))
        usage = {}
        get_usage = getattr(mr, "get_usage_stats", None)
        if callable(get_usage):
            usage = get_usage() or {}
        elif service is not None and hasattr(service,
                                             "providers_view"):
            usage = {view["id"]: view.get("quota_today", {})
                     for view in service.providers_view()}
        return ModelsResponse(
            providers=providers,
            models=models,
            usage=usage,
        )

    return router

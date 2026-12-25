"""Model layer — provider abstraction and intelligent routing.

Architecture: API-native, no vendor lock-in.
All model calls go through the router. Providers can be added
without modifying agent logic.

Providers:
- NVIDIA NIM (free endpoints: vision, coding, summarization)
- Future: local models, additional APIs

Features:
- Task classification → model selection
- Automatic failover
- Rate limit handling
- Usage analytics
"""

# Lazy re-exports (speed28, PEP 562 as in friday.planner):
# importing a models submodule must not drag in the router.
import importlib as _importlib

_LAZY = {
    "ModelRouter": "friday.models.router",
    "ModelCapability": "friday.models.router",
}

__all__ = ["ModelRouter", "ModelCapability"]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(
            _importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__))

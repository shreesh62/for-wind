"""JARVIS API layer — FastAPI backend for desktop and mobile.

Endpoints include POST /api/panel/command (speak-vs-act),
GET /api/panel/capabilities, profile/toggles/approvals/router,
memory, jobs, and WS /api/ws. Auth: X-API-Key header (REST);
WebSocket prefers X-API-Key / Sec-WebSocket-Protocol, with
legacy ?token= accepted. Docs only when JARVIS_ENABLE_DOCS=1."""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.api import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "create_jarvis_api": "friday.api.app",
    "create_friday_api": "friday.api.app",
}
_SUBMODULES = {"app"}

__all__ = [
    "create_jarvis_api", "create_friday_api",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.api." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)

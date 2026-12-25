"""Conversational command layer (chat + voice transcript)."""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.conversation import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "Parsed": "friday.conversation.parser",
    "parse": "friday.conversation.parser",
    "parse_when": "friday.conversation.parser",
    "ConversationEngine": "friday.conversation.engine",
}
_SUBMODULES = {"engine", "parser"}

__all__ = [
    "Parsed", "parse", "parse_when", "ConversationEngine",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.conversation." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)

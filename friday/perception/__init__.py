"""Perception layer - unified world state from multiple sources.

Sources:
- Screen capture (MSS)
- OCR (Tesseract)
- Vision (CLIP / multimodal models)
- Desktop understanding (Windows UI Automation)
- Browser understanding (DevTools / Playwright)

Output: WorldState object - single source of perception truth."""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.perception import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "WorldState": "friday.perception.world_state",
    "WorldStateBuilder": "friday.perception.world_state",
    "UIElement": "friday.perception.types",
    "OCRRegion": "friday.perception.types",
    "BrowserElement": "friday.perception.types",
    "ScreenRegion": "friday.perception.types",
    "PerceptionSource": "friday.perception.types",
    "PerceptionResolver": "friday.perception.priority",
    "ResolvedElement": "friday.perception.priority",
    "SourcePriority": "friday.perception.priority",
    "VisionPerception": "friday.perception.vision",
    "VisionAnalysis": "friday.perception.vision",
}
_SUBMODULES = {"priority", "types", "vision", "world_state"}

__all__ = [
    "WorldState", "WorldStateBuilder", "UIElement", "OCRRegion",
    "BrowserElement", "ScreenRegion", "PerceptionSource",
    "PerceptionResolver", "ResolvedElement", "SourcePriority",
    "VisionPerception", "VisionAnalysis",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.perception." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)

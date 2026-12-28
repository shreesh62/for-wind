"""Human operator (slice 3): JARVIS uses the laptop like a human.

No service connectors. Gmail is a website opened in real Chrome, Maps
is a website, any app is a window. Perception (DOM/UIA structure, OCR
and vision fallback), observation-bound execution with evidence and
repair, learned routines as muscle memory, nine broad toggles as
governance, kill switch always within reach."""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.human import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "Element": "friday.human.perception",
    "Observation": "friday.human.perception",
    "ObservationDiff": "friday.human.perception",
    "diff": "friday.human.perception",
    "clean_element_state": "friday.human.perception",
    "Surface": "friday.human.surfaces",
    "BrowserSurface": "friday.human.surfaces",
    "DesktopSurface": "friday.human.surfaces",
    "OcrFallback": "friday.human.surfaces",
    "VisionGrounder": "friday.human.surfaces",
    "SurfaceUnavailable": "friday.human.surfaces",
    "UnknownUiHook": "friday.human.unknown_ui",
    "UnknownUiResult": "friday.human.unknown_ui",
    "HumanOperator": "friday.human.executor",
    "KillSwitch": "friday.human.executor",
    "StepResult": "friday.human.executor",
    "SubmitGuard": "friday.human.executor",
    "TaskResult": "friday.human.executor",
    "OperatorContractError": "friday.human.operator_contract",
    "run_operator": "friday.human.operator_contract",
    "supports_preapproved": "friday.human.operator_contract",
    "Routine": "friday.human.routines",
    "RoutineStep": "friday.human.routines",
    "RoutineStore": "friday.human.routines",
    "goal_key": "friday.human.routines",
}
_SUBMODULES = {"executor", "operator_contract", "perception", "routines", "surfaces", "unknown_ui"}

__all__ = [
    "Element", "Observation", "ObservationDiff", "diff",
    "clean_element_state", "Surface",
    "BrowserSurface", "DesktopSurface", "OcrFallback",
    "VisionGrounder",
    "SurfaceUnavailable", "UnknownUiHook", "UnknownUiResult",
    "HumanOperator", "KillSwitch", "StepResult", "SubmitGuard",
    "TaskResult", "OperatorContractError", "run_operator",
    "supports_preapproved", "Routine", "RoutineStep", "RoutineStore",
    "goal_key",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.human." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)

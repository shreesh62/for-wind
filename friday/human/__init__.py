"""Human operator (slice 3): JARVIS uses the laptop like a human.

No service connectors. Gmail is a website opened in real Chrome, Maps
is a website, any app is a window. Perception (DOM/UIA structure, OCR
and vision fallback), observation-bound execution with evidence and
repair, learned routines as muscle memory, nine broad toggles as
governance, kill switch always within reach.
"""

from friday.human.executor import (
    HumanOperator, KillSwitch, StepResult, SubmitGuard,
    TaskResult,
)
from friday.human.operator_contract import (
    OperatorContractError, run_operator, supports_preapproved,
)
from friday.human.perception import (
    Element, Observation, ObservationDiff, diff,
)
from friday.human.routines import (
    Routine, RoutineStep, RoutineStore, goal_key,
)
from friday.human.unknown_ui import UnknownUiHook, UnknownUiResult
from friday.human.surfaces import BrowserSurface, DesktopSurface, OcrFallback, Surface, SurfaceUnavailable

__all__ = [
    "Element", "Observation", "ObservationDiff", "diff",
    "Surface", "BrowserSurface", "DesktopSurface", "OcrFallback",
    "SurfaceUnavailable",
    "UnknownUiHook", "UnknownUiResult",
    "HumanOperator", "KillSwitch", "StepResult", "SubmitGuard",
    "TaskResult", "OperatorContractError", "run_operator",
    "supports_preapproved",
    "Routine", "RoutineStep", "RoutineStore", "goal_key",
]

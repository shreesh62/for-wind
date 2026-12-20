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
from friday.human.perception import (
    Element, Observation, ObservationDiff, diff,
)
from friday.human.routines import (
    Routine, RoutineStep, RoutineStore, goal_key,
)
from friday.human.surfaces import (
    BrowserSurface, DesktopSurface, OcrFallback, Surface,
    SurfaceUnavailable, VisionFallback,
)

__all__ = [
    "Element", "Observation", "ObservationDiff", "diff",
    "Surface", "BrowserSurface", "DesktopSurface", "OcrFallback",
    "VisionFallback", "SurfaceUnavailable",
    "HumanOperator", "KillSwitch", "StepResult", "SubmitGuard",
    "TaskResult",
    "Routine", "RoutineStep", "RoutineStore", "goal_key",
]

"""JARVIS virtual cursor + task progress overlay.

Skydive-alternative frontend, original implementation: a distinct
second cursor that travels to the real target before/while JARVIS
acts, plus progress cards driven only by real executor events.
See docs/overlay-cursor-progress.md and NOTICE.md for mechanism
attribution (DeskDive/Freefall/Opensky/localdive/openSkydive/Jiwa)."""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.overlay import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "PHASE_STYLES": "friday.overlay.animation",
    "click_pulse_frames": "friday.overlay.animation",
    "minimum_jerk": "friday.overlay.animation",
    "plan_path": "friday.overlay.animation",
    "glide_path": "friday.overlay.animation",
    "glide_duration_ms": "friday.overlay.animation",
    "trail_points": "friday.overlay.animation",
    "travel_duration_ms": "friday.overlay.animation",
    "CursorIntent": "friday.overlay.cursor",
    "OverlaySettings": "friday.overlay.cursor",
    "VirtualCursor": "friday.overlay.cursor",
    "GeometryRefusal": "friday.overlay.geometry",
    "Monitor": "friday.overlay.geometry",
    "Rect": "friday.overlay.geometry",
    "TargetGeometry": "friday.overlay.geometry",
    "dom_content_origin": "friday.overlay.geometry",
    "geometry_from_observation": "friday.overlay.geometry",
    "sendinput_absolute": "friday.overlay.geometry",
    "virtual_screen": "friday.overlay.geometry",
    "command_label": "friday.overlay.privacy",
    "evidence_label": "friday.overlay.privacy",
    "safe_goal": "friday.overlay.privacy",
    "safe_target_label": "friday.overlay.privacy",
    "safe_text": "friday.overlay.privacy",
    "step_label": "friday.overlay.privacy",
    "EVENT_KINDS": "friday.overlay.progress",
    "SCHEMA": "friday.overlay.progress",
    "TASK_STATES": "friday.overlay.progress",
    "ProgressEvent": "friday.overlay.progress",
    "ProgressTracker": "friday.overlay.progress",
    "TaskView": "friday.overlay.progress",
    "draw_commands": "friday.overlay.render",
    "render_preview_png": "friday.overlay.render",
    "TrackedTask": "friday.overlay.wiring",
    "dm_dry_run_tracked": "friday.overlay.wiring",
    "instant_answer_tracked": "friday.overlay.wiring",
    "run_terminal_tracked": "friday.overlay.wiring",
    "scheduler_job_tracked": "friday.overlay.wiring",
    "signin_tracked": "friday.overlay.wiring",
    "tracked": "friday.overlay.wiring",
}
_SUBMODULES = {"animation", "cursor", "geometry", "privacy", "progress", "render", "wiring"}

__all__ = [
    "PHASE_STYLES", "click_pulse_frames", "minimum_jerk", "plan_path",
    "glide_path", "glide_duration_ms", "trail_points",
    "travel_duration_ms", "CursorIntent", "OverlaySettings",
    "VirtualCursor", "GeometryRefusal", "Monitor", "Rect",
    "TargetGeometry", "dom_content_origin", "geometry_from_observation",
    "sendinput_absolute", "virtual_screen", "command_label",
    "evidence_label", "safe_goal", "safe_target_label", "safe_text",
    "step_label", "EVENT_KINDS", "SCHEMA", "TASK_STATES", "ProgressEvent",
    "ProgressTracker", "TaskView", "draw_commands", "render_preview_png",
    "TrackedTask", "dm_dry_run_tracked", "instant_answer_tracked",
    "run_terminal_tracked", "scheduler_job_tracked", "signin_tracked",
    "tracked",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.overlay." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)

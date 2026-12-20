"""JARVIS virtual cursor + task progress overlay.

Skydive-alternative frontend, original implementation: a distinct
second cursor that travels to the real target before/while JARVIS
acts, plus progress cards driven only by real executor events.
See docs/overlay-cursor-progress.md and NOTICE.md for mechanism
attribution (DeskDive/Freefall/Opensky/localdive/openSkydive/Jiwa).
"""
from friday.overlay.animation import (
    PHASE_STYLES, click_pulse_frames, glide_duration_ms, glide_path,
    minimum_jerk, plan_path, trail_points, travel_duration_ms)
from friday.overlay.hover import HoverSession, resolve_choice, row_order
from friday.overlay.tracking import (
    ControlIdentity, TrackResult, reidentify, track)
from friday.overlay.cursor import (
    CursorIntent, OverlaySettings, VirtualCursor)
from friday.overlay.geometry import (
    GeometryRefusal, Monitor, Rect, TargetGeometry,
    dom_content_origin, geometry_from_observation,
    sendinput_absolute, virtual_screen)
from friday.overlay.privacy import (
    command_label, evidence_label, safe_goal, safe_target_label,
    safe_text, step_label)
from friday.overlay.progress import (
    EVENT_KINDS, SCHEMA, TASK_STATES, ProgressEvent,
    ProgressTracker, TaskView, load_fixtures, validate_event_dict)
from friday.overlay.render import draw_commands, render_preview_png
from friday.overlay.wiring import (
    TrackedTask, cooperative_pause, dm_dry_run_tracked,
    instant_answer_tracked, run_terminal_tracked,
    scheduler_job_tracked, signin_tracked, system_action_tracked,
    tracked)

__all__ = [
    "PHASE_STYLES", "click_pulse_frames", "minimum_jerk", "plan_path",
    "glide_path", "glide_duration_ms",
    "trail_points", "travel_duration_ms",
    "HoverSession", "resolve_choice", "row_order",
    "ControlIdentity", "TrackResult", "reidentify", "track",
    "CursorIntent", "OverlaySettings", "VirtualCursor",
    "GeometryRefusal", "Monitor", "Rect", "TargetGeometry",
    "dom_content_origin", "geometry_from_observation",
    "sendinput_absolute", "virtual_screen",
    "command_label", "evidence_label", "safe_goal",
    "safe_target_label", "safe_text", "step_label",
    "EVENT_KINDS", "SCHEMA", "TASK_STATES", "ProgressEvent",
    "ProgressTracker", "TaskView", "load_fixtures",
    "validate_event_dict", "draw_commands", "render_preview_png",
    "TrackedTask", "cooperative_pause", "dm_dry_run_tracked",
    "instant_answer_tracked", "run_terminal_tracked",
    "scheduler_job_tracked", "signin_tracked",
    "system_action_tracked", "tracked",
]

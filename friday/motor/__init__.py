"""JARVIS motor-skill layer: held-button pointer work.

Travel (button up) already lived in friday/overlay (virtual
cursor) and friday/human/pointer_layout (real glide). This
package is the missing half: continuous paths with a button
held -- drawing, drag/drop, sliders, timeline scrubbing,
canvas selection, resize, scrollbars -- plus the Paint routine
and generic video-editor plans built on them.

Honesty: drag/draw is foreground (real pointer, real button,
labelled) or virtual preview (presentation only, refuses
input). There is no background drag. See docs/motor-skill.md."""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.motor import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "canvas_to_screen": "friday.motor.coords",
    "fit_rect": "friday.motor.coords",
    "inset_rect": "friday.motor.coords",
    "logical_to_physical": "friday.motor.coords",
    "map_stroke_to_canvas": "friday.motor.coords",
    "normalized1000_to_screen": "friday.motor.coords",
    "physical_to_logical": "friday.motor.coords",
    "require_on_monitor": "friday.motor.coords",
    "screen_to_canvas": "friday.motor.coords",
    "screen_to_normalized1000": "friday.motor.coords",
    "COLORS": "friday.motor.drawing",
    "drawing_plan": "friday.motor.drawing",
    "ellipse_stroke": "friday.motor.drawing",
    "freehand_stroke": "friday.motor.drawing",
    "heart_stroke": "friday.motor.drawing",
    "house_strokes": "friday.motor.drawing",
    "line_stroke": "friday.motor.drawing",
    "polygon_stroke": "friday.motor.drawing",
    "rect_stroke": "friday.motor.drawing",
    "smiley_strokes": "friday.motor.drawing",
    "spline_stroke": "friday.motor.drawing",
    "star_stroke": "friday.motor.drawing",
    "style": "friday.motor.drawing",
    "text_strokes": "friday.motor.drawing",
    "MotorAborted": "friday.motor.executor",
    "MotorExecutor": "friday.motor.executor",
    "MotorResult": "friday.motor.executor",
    "RecordingBackend": "friday.motor.executor",
    "Win32PointerBackend": "friday.motor.executor",
    "PaintCommand": "friday.motor.paint",
    "PaintDiscovery": "friday.motor.paint",
    "PaintElement": "friday.motor.paint",
    "PaintResult": "friday.motor.paint",
    "PaintSurfaceAdapter": "friday.motor.paint",
    "SimulatedPaintSurface": "friday.motor.paint",
    "discover_paint": "friday.motor.paint",
    "match_paint_command": "friday.motor.paint",
    "render_strokes_png": "friday.motor.paint",
    "run_paint": "friday.motor.paint",
    "verify_png": "friday.motor.paint",
    "PROFILES": "friday.motor.paths",
    "PathSample": "friday.motor.paths",
    "PathTelemetry": "friday.motor.paths",
    "arc_points": "friday.motor.paths",
    "catmull_rom": "friday.motor.paths",
    "chaikin_smooth": "friday.motor.paths",
    "cubic_bezier": "friday.motor.paths",
    "dedupe": "friday.motor.paths",
    "fitts_duration_ms": "friday.motor.paths",
    "plan_samples": "friday.motor.paths",
    "polyline_length": "friday.motor.paths",
    "profile_derivative": "friday.motor.paths",
    "profile_value": "friday.motor.paths",
    "quadratic_bezier": "friday.motor.paths",
    "simplify_polyline": "friday.motor.paths",
    "stroke_duration_ms": "friday.motor.paths",
    "telemetry": "friday.motor.paths",
    "travel_samples": "friday.motor.paths",
    "AbortToken": "friday.motor.plan",
    "MotorPlan": "friday.motor.plan",
    "MotorRefusal": "friday.motor.plan",
    "MotorStep": "friday.motor.plan",
    "Stroke": "friday.motor.plan",
    "StrokeStyle": "friday.motor.plan",
    "group_by_style": "friday.motor.plan",
    "stroke_step": "friday.motor.plan",
    "style_switches": "friday.motor.plan",
    "drag_drop_plan": "friday.motor.primitives",
    "resize_plan": "friday.motor.primitives",
    "rotate_plan": "friday.motor.primitives",
    "slider_plan": "friday.motor.primitives",
    "CapCutCommand": "friday.motor.capcut",
    "CapCutDiscovery": "friday.motor.capcut",
    "CapCutResult": "friday.motor.capcut",
    "CapCutSurfaceAdapter": "friday.motor.capcut",
    "SimulatedCapCutSurface": "friday.motor.capcut",
    "TimelineCalibration": "friday.motor.capcut",
    "discover_capcut": "friday.motor.capcut",
    "match_capcut_command": "friday.motor.capcut",
    "playhead_plan": "friday.motor.capcut",
    "resolve_input_paths": "friday.motor.capcut",
    "run_capcut": "friday.motor.capcut",
    "trim_end_plan": "friday.motor.capcut",
    "validate_command": "friday.motor.capcut",
    "volume_plan": "friday.motor.capcut",
    "ExportExpectation": "friday.motor.video_verify",
    "MediaInfo": "friday.motor.video_verify",
    "decode_wav": "friday.motor.video_verify",
    "extract_frame": "friday.motor.video_verify",
    "frame_stats": "friday.motor.video_verify",
    "probe_media": "friday.motor.video_verify",
    "verify_export": "friday.motor.video_verify",
    "wav_window_stats": "friday.motor.video_verify",
}
_SUBMODULES = {"capcut", "coords", "drawing", "executor", "paint", "paths", "plan", "primitives", "video_verify"}

__all__ = [
    "canvas_to_screen", "fit_rect", "inset_rect", "logical_to_physical",
    "map_stroke_to_canvas", "normalized1000_to_screen",
    "physical_to_logical", "require_on_monitor", "screen_to_canvas",
    "screen_to_normalized1000", "COLORS", "drawing_plan", "ellipse_stroke",
    "freehand_stroke", "heart_stroke", "house_strokes", "line_stroke",
    "polygon_stroke", "rect_stroke", "smiley_strokes", "spline_stroke",
    "star_stroke", "style", "text_strokes", "MotorAborted",
    "MotorExecutor", "MotorResult", "RecordingBackend",
    "Win32PointerBackend", "PaintCommand", "PaintDiscovery",
    "PaintElement", "PaintResult", "PaintSurfaceAdapter",
    "SimulatedPaintSurface", "discover_paint", "match_paint_command",
    "render_strokes_png", "run_paint", "verify_png", "PROFILES",
    "PathSample", "PathTelemetry", "arc_points", "catmull_rom",
    "chaikin_smooth", "cubic_bezier", "dedupe", "fitts_duration_ms",
    "plan_samples", "polyline_length", "profile_derivative",
    "profile_value", "quadratic_bezier", "simplify_polyline",
    "stroke_duration_ms", "telemetry", "travel_samples", "AbortToken",
    "MotorPlan", "MotorRefusal", "MotorStep", "Stroke", "StrokeStyle",
    "group_by_style", "stroke_step", "style_switches", "drag_drop_plan",
    "resize_plan", "rotate_plan", "slider_plan", "CapCutCommand",
    "CapCutDiscovery", "CapCutResult", "CapCutSurfaceAdapter",
    "SimulatedCapCutSurface", "TimelineCalibration", "discover_capcut",
    "match_capcut_command", "playhead_plan", "resolve_input_paths",
    "run_capcut", "trim_end_plan", "validate_command", "volume_plan",
    "ExportExpectation", "MediaInfo", "decode_wav", "extract_frame",
    "frame_stats", "probe_media", "verify_export", "wav_window_stats",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.motor." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)

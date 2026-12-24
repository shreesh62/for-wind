"""JARVIS motor-skill layer: held-button pointer work.

Travel (button up) already lived in friday/overlay (virtual
cursor) and friday/human/pointer_layout (real glide). This
package is the missing half: continuous paths with a button
held -- drawing, drag/drop, sliders, timeline scrubbing,
canvas selection, resize, scrollbars -- plus the Paint routine
and generic video-editor plans built on them.

Honesty: drag/draw is foreground (real pointer, real button,
labelled) or virtual preview (presentation only, refuses
input). There is no background drag. See docs/motor-skill.md.
"""
from friday.motor.coords import canvas_to_screen, fit_rect, inset_rect, logical_to_physical, map_stroke_to_canvas, normalized1000_to_screen, physical_to_logical, require_on_monitor, screen_to_canvas, screen_to_normalized1000
from friday.motor.drawing import (
    COLORS, drawing_plan, ellipse_stroke, freehand_stroke,
    heart_stroke, house_strokes, line_stroke, polygon_stroke,
    rect_stroke, smiley_strokes, spline_stroke, star_stroke,
    style, text_strokes)
from friday.motor.executor import MotorAborted, MotorExecutor, MotorResult, RecordingBackend, Win32PointerBackend
from friday.motor.paint import (
    PaintCommand, PaintDiscovery, PaintElement, PaintResult,
    PaintSurfaceAdapter, SimulatedPaintSurface, discover_paint,
    match_paint_command, render_strokes_png, run_paint,
    verify_png)
from friday.motor.paths import PROFILES, PathSample, PathTelemetry, arc_points, catmull_rom, chaikin_smooth, cubic_bezier, dedupe, fitts_duration_ms, plan_samples, polyline_length, profile_derivative, profile_value, quadratic_bezier, simplify_polyline, stroke_duration_ms, telemetry, travel_samples
from friday.motor.plan import (
    AbortToken, MotorPlan, MotorRefusal, MotorStep, Stroke,
    StrokeStyle, group_by_style, stroke_step, style_switches)
from friday.motor.primitives import drag_drop_plan, resize_plan, rotate_plan, slider_plan
from friday.motor.capcut import (
    CapCutCommand, CapCutDiscovery, CapCutResult,
    CapCutSurfaceAdapter, SimulatedCapCutSurface,
    TimelineCalibration, discover_capcut, match_capcut_command,
    playhead_plan, resolve_input_paths, run_capcut,
    trim_end_plan, validate_command,
    volume_plan)
from friday.motor.video_verify import (
    ExportExpectation, MediaInfo, decode_wav, extract_frame,
    frame_stats, probe_media, verify_export, wav_window_stats)

# Explicit re-export surface (was dir()-derived, which
# leaked submodule names and hid the public API from
# linters/coverage). Keep in sync with imports above;
# tests/friday/test_audit_resid_d.py guards it.
__all__ = [
    "canvas_to_screen", "fit_rect", "inset_rect",
    "logical_to_physical", "map_stroke_to_canvas",
    "normalized1000_to_screen", "physical_to_logical",
    "require_on_monitor", "screen_to_canvas",
    "screen_to_normalized1000", "COLORS", "drawing_plan",
    "ellipse_stroke", "freehand_stroke", "heart_stroke",
    "house_strokes", "line_stroke", "polygon_stroke", "rect_stroke",
    "smiley_strokes", "spline_stroke", "star_stroke", "style",
    "text_strokes", "MotorAborted", "MotorExecutor", "MotorResult",
    "RecordingBackend", "Win32PointerBackend",
    "PaintCommand", "PaintDiscovery", "PaintElement", "PaintResult",
    "PaintSurfaceAdapter", "SimulatedPaintSurface", "discover_paint",
    "match_paint_command", "render_strokes_png", "run_paint",
    "verify_png", "PROFILES", "PathSample", "PathTelemetry",
    "arc_points", "catmull_rom", "chaikin_smooth", "cubic_bezier",
    "dedupe", "fitts_duration_ms", "plan_samples", "polyline_length",
    "profile_derivative", "profile_value", "quadratic_bezier",
    "simplify_polyline", "stroke_duration_ms",
    "telemetry", "travel_samples", "AbortToken", "MotorPlan",
    "MotorRefusal", "MotorStep", "Stroke", "StrokeStyle",
    "group_by_style", "stroke_step", "style_switches",
    "drag_drop_plan", "resize_plan",
    "rotate_plan", "slider_plan",
    "CapCutCommand", "CapCutDiscovery",
    "CapCutResult", "CapCutSurfaceAdapter", "SimulatedCapCutSurface",
    "TimelineCalibration", "discover_capcut", "match_capcut_command",
    "playhead_plan", "resolve_input_paths", "run_capcut",
    "trim_end_plan", "validate_command", "volume_plan", 


    "ExportExpectation", "MediaInfo", "decode_wav",
    "extract_frame", "frame_stats", "probe_media", "verify_export",
    "wav_window_stats",
]

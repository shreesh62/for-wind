"""Primitives, video discovery/plans, operator wiring."""
import json

import pytest

from friday.motor.executor import MotorExecutor, RecordingBackend
from friday.motor.paint import PaintElement
from friday.motor.plan import MotorRefusal
from friday.motor.primitives import drag_drop_plan, resize_plan, rotate_plan, slider_plan
from friday.overlay.geometry import Rect


def _execute(plan):
    backend = RecordingBackend()
    result = MotorExecutor(
        backend, sleeper=lambda s: None).execute(plan)
    assert result.ok, result.error
    assert not backend.buttons_held
    return backend


def test_drag_drop_pickup_and_settle():
    plan = drag_drop_plan((100, 100), (500, 300))
    stroke = plan.strokes[0]
    assert stroke.hold_down_ms > 0 and stroke.hold_up_ms > 0
    # Pick-up threshold point inserted near the start.
    assert stroke.points[1][0] < 120
    backend = _execute(plan)
    moves = [(e[1], e[2]) for e in backend.events
             if e[0] == "move"]
    # Drop point reached, then the pointer returns to where the
    # user left it (origin) instead of stranding at the drop.
    assert (500.0, 300.0) in moves
    assert moves[-1] == (0.0, 0.0)


def test_slider_value_mapping_and_noop_refusal():
    track = Rect(100, 200, 400, 20)
    plan = slider_plan(track, 0.2, 0.8)
    stroke = plan.strokes[0]
    assert stroke.points[0][1] == 210
    assert stroke.points[-1][0] > stroke.points[0][0]
    _execute(plan)
    with pytest.raises(MotorRefusal):
        slider_plan(track, 0.5, 0.5)
    vertical = slider_plan(Rect(0, 0, 20, 400), 0.0, 1.0,
                           orientation="vertical")
    # Maximum at the top.
    assert vertical.strokes[0].points[-1][1] < \
        vertical.strokes[0].points[0][1]
    clamped = slider_plan(track, -5, 99, minimum=0, maximum=10)
    assert clamped.strokes[0].points[-1][0] <= 500


def _editor_elements():
    return [
        PaintElement("Timeline", "pane", Rect(0, 700, 1600, 200)),
        PaintElement("Preview", "pane", Rect(400, 60, 800, 450)),
        PaintElement("Playhead", "thumb", Rect(200, 700, 4, 200)),
        PaintElement("Clip intro.mp4", "custom",
                     Rect(100, 740, 300, 60)),
        PaintElement("Clip main.mp4", "custom",
                     Rect(420, 740, 500, 60)),
        PaintElement("Export", "button", Rect(1450, 20, 90, 36)),
        PaintElement("Split", "button", Rect(60, 660, 60, 30)),
    ]


def test_desktop_routine_paint_plan():
    from friday.human.desktop_routines import match_desktop_command
    plan = match_desktop_command(
        "Open Paint and draw a house and a smiley, write "
        "JARVIS, save as house.png")
    assert plan is not None
    assert plan.routine == "paint_draw"
    assert [s.action for s in plan.steps] == ["open",
                                              "paint_draw"]
    spec = json.loads(plan.steps[1].text)
    assert spec["subject"] == "house and smiley"
    assert spec["text"] == "JARVIS"
    # Plain open paint stays the simple open routine.
    plain = match_desktop_command("open paint")
    assert [s.action for s in plain.steps] == ["open"]


def test_operator_paint_draw_evidence_strictness():
    from friday.human.executor import HumanOperator
    from friday.human.perception import Observation
    from friday.human.routines import RoutineStep
    step = RoutineStep("paint_draw", "house", text="{}")
    before = Observation("desktop", "", "", (), "")
    ok, _ = HumanOperator._verify(
        step, before, before,
        "evidence: Paint drew house; saved C:\\x.png; "
        "pixels 1200x900 ink 0.023 colours black,red")
    assert ok
    ok, _ = HumanOperator._verify(
        step, before, before, "evidence: trust me")
    assert not ok
    ok, _ = HumanOperator._verify(
        step, before, before,
        "evidence: saved C:\\x.png; ink 0.0001")
    assert not ok


def test_virtual_cursor_follow_point_draw_phase():
    from friday.overlay.cursor import VirtualCursor
    cursor = VirtualCursor()
    cursor.follow_point(300, 400, phase="draw",
                        label="house roof",
                        delivery="foreground")
    frame = cursor.tick()
    assert frame["visible"] and frame["phase"] == "draw"
    assert frame["x"] == 300 and frame["y"] == 400
    assert frame["delivery"] == "foreground"
    assert frame["glyph"] == "pencil"

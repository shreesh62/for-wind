"""Coords/DPI, plan validation, executor safety."""
import math

import pytest

from friday.motor.coords import canvas_to_screen, fit_rect, inset_rect, logical_to_physical, normalized1000_to_screen, physical_to_logical, require_on_monitor, screen_to_canvas, screen_to_normalized1000
from friday.motor.drawing import drawing_plan
from friday.motor.executor import MotorExecutor, RecordingBackend, Win32PointerBackend
from friday.motor.plan import (
    AbortToken, MotorPlan, MotorRefusal, MotorStep, Stroke,
    group_by_style, stroke_step, style_switches)
from friday.overlay.geometry import GeometryRefusal, Monitor, Rect

MONITORS = [Monitor(Rect(-1920, 0, 1920, 1080), scale=1.5,
                    name="left"),
            Monitor(Rect(0, 0, 2560, 1440), scale=1.0,
                    primary=True, name="main")]


def test_canvas_mapping_and_inverse():
    canvas = Rect(200, 180, 1200, 900)
    assert canvas_to_screen((0, 0), canvas) == (200, 180)
    assert canvas_to_screen((1, 1), canvas) == (1399, 1079)
    assert canvas_to_screen((2, -1), canvas) == (1399, 180)
    with pytest.raises(GeometryRefusal):
        canvas_to_screen((2, 0), canvas, clamp=False)
    back = screen_to_canvas((799.5, 629.5), canvas)
    assert back == pytest.approx((0.5, 0.5))


def test_dpi_logical_physical_negative_origin():
    mon = MONITORS[0]
    physical = logical_to_physical((640, 360), mon)
    assert physical == (-960.0, 540.0)
    assert physical_to_logical(physical, mon) == (640.0, 360.0)
    for scale in (1.0, 1.25, 1.5, 2.0):
        m = Monitor(Rect(0, 0, 1920, 1080), scale=scale)
        p = logical_to_physical((100, 50), m)
        assert p == (100 * scale, 50 * scale)


def test_fit_and_inset_rect():
    fitted = fit_rect(1, 1, Rect(0, 0, 1600, 900))
    assert fitted.w == fitted.h == 900
    assert fitted.x == 350
    assert inset_rect(Rect(0, 0, 100, 100), 10) == \
        Rect(10, 10, 80, 80)
    with pytest.raises(GeometryRefusal):
        inset_rect(Rect(0, 0, 10, 10), 10)


def test_plan_validation_honesty():
    stroke = Stroke(points=[(0, 0), (10, 10)], label="x")
    with pytest.raises(MotorRefusal):
        MotorPlan(name="bg", steps=[stroke_step(stroke)],
                  delivery="background")
    with pytest.raises(MotorRefusal):
        MotorPlan(name="virt", steps=[stroke_step(stroke)],
                  delivery="virtual")
    with pytest.raises(MotorRefusal):
        Stroke(points=[], label="empty")
    with pytest.raises(MotorRefusal):
        Stroke(points=[(0, 0)], button="pinky")
    with pytest.raises(MotorRefusal):
        MotorStep("teleport")
    plan = drawing_plan("house and smiley", text="JARVIS")
    assert plan.space == "canvas_norm"
    assert len(plan.strokes) >= 30
    assert style_switches(plan.strokes) <= 10
    grouped = group_by_style(plan.strokes)
    assert style_switches(grouped) <= style_switches(plan.strokes)


def _run(plan, backend=None, **kw):
    backend = backend or RecordingBackend()
    executor = MotorExecutor(
        backend, canvas_rect=Rect(0, 0, 1200, 900),
        sleeper=lambda s: None, **kw)
    return executor.execute(plan), backend


def test_executor_stroke_button_balance_and_spacing():
    result, backend = _run(drawing_plan("smiley"))
    assert result.ok, result.error
    assert not backend.buttons_held
    downs = [e for e in backend.events if e[0] == "down"]
    ups = [e for e in backend.events if e[0] == "up"]
    assert len(downs) == len(ups) == result.strokes_done
    # Held samples: no gap larger than brush spacing allows.
    held, gaps = False, []
    prev = None
    for event in backend.events:
        if event[0] == "down":
            held, prev = True, event[2]
        elif event[0] == "up":
            held = False
        elif event[0] == "move" and held:
            point = (event[1], event[2])
            if prev is not None:
                gaps.append(math.hypot(point[0] - prev[0],
                                       point[1] - prev[1]))
            prev = point
    assert gaps and max(gaps) <= 4.5
    assert result.first_action_ms is not None
    assert result.first_action_ms < 50


def test_executor_abort_releases_button():
    token = AbortToken()
    seen = {"n": 0}

    def on_event(event):
        if event.get("kind") == "stroke_point":
            seen["n"] += 1
            if seen["n"] == 10:
                token.abort("user cancel")
    result, backend = _run(drawing_plan("house"), abort=token,
                           on_event=on_event)
    assert result.aborted and not result.ok
    assert not backend.buttons_held
    assert "button released" in result.evidence


def test_executor_backend_failure_releases_button():
    class Exploding(RecordingBackend):
        def move(self, x, y):
            if self.buttons_held:
                raise RuntimeError("device vanished")
            super().move(x, y)
    backend = Exploding()
    result, _ = _run(drawing_plan("house"), backend=backend)
    assert not result.ok
    assert "device vanished" in result.error
    assert not backend.buttons_held
    assert any(e[0] == "up" for e in backend.events)


def test_executor_correction_hook_remaps_canvas():
    calls = {"n": 0}

    def reobserve(checkpoint):
        calls["n"] += 1
        if calls["n"] == 3:
            return Rect(600, 50, 1200, 900)  # window moved
        return None
    result, backend = _run(drawing_plan("house"),
                           reobserve=reobserve)
    assert result.ok, result.error
    assert result.corrections
    moves = [(e[1], e[2]) for e in backend.events
             if e[0] == "move"]
    assert max(x for x, y in moves) > 1200  # remapped +100


def test_executor_reobserve_refusal_stops_plan():
    def reobserve(checkpoint):
        raise MotorRefusal("canvas gone")
    result, backend = _run(drawing_plan("house"),
                           reobserve=reobserve)
    assert not result.ok and "canvas gone" in result.error
    assert not backend.buttons_held
    assert result.strokes_done == 0


def test_win32_backend_refuses_off_windows():
    import sys
    if sys.platform == "win32":
        pytest.skip("Windows: real backend constructs")
    with pytest.raises(MotorRefusal):
        Win32PointerBackend()


def test_executor_monitor_guard_refuses_bezel():
    plan = MotorPlan(
        name="drag", delivery="foreground", space="screen",
        steps=[stroke_step(Stroke(
            points=[(100, 100), (100, 5000)], label="off"))])
    backend = RecordingBackend()
    result = MotorExecutor(
        backend, monitors=MONITORS,
        sleeper=lambda s: None).execute(plan)
    assert not result.ok
    assert "not on any known monitor" in result.error
    assert not backend.buttons_held

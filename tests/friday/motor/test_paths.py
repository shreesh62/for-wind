"""Motor paths: profiles, curves, sampling, telemetry."""
import math

import pytest

from friday.motor.paths import arc_points, catmull_rom, chaikin_smooth, cubic_bezier, fitts_duration_ms, plan_samples, polyline_length, profile_derivative, profile_value, quadratic_bezier, simplify_polyline, stroke_duration_ms, telemetry, travel_samples


@pytest.mark.parametrize("profile", ["minimum_jerk", "linear",
                                     "ease_in_out", "ease_out",
                                     "ease_in"])
def test_profiles_endpoints_monotonic(profile):
    vals = [profile_value(profile, i / 50) for i in range(51)]
    assert vals[0] == 0.0 and vals[-1] == 1.0
    assert all(b >= a for a, b in zip(vals, vals[1:]))
    assert profile_value(profile, -1) == 0.0
    assert profile_value(profile, 2) == 1.0


def test_minimum_jerk_zero_end_velocity_peak():
    assert profile_derivative("minimum_jerk", 0) == 0
    assert profile_derivative("minimum_jerk", 1) == 0
    assert profile_derivative("minimum_jerk", 0.5) == \
        pytest.approx(1.875)
    with pytest.raises(ValueError):
        profile_value("tremor", 0.5)


def test_fitts_and_stroke_durations_clamped():
    assert fitts_duration_ms(1) == 0
    assert 90 <= fitts_duration_ms(100) <= 900
    assert fitts_duration_ms(3000) == 900
    assert fitts_duration_ms(2000) > fitts_duration_ms(200)
    assert stroke_duration_ms(900) == pytest.approx(1000)
    assert stroke_duration_ms(10 ** 9) == 4000


def test_simplify_and_chaikin():
    noisy = [(i, (i % 2) * 0.4) for i in range(41)]
    simple = simplify_polyline(noisy, tolerance_px=1.0)
    assert len(simple) == 2
    corner = [(0, 0), (10, 0), (10, 10)]
    smooth = chaikin_smooth(corner, iterations=2)
    assert smooth[0] == (0, 0) and smooth[-1] == (10, 10)
    assert len(smooth) > len(corner)
    assert max(p[0] for p in smooth) <= 10


def test_bezier_endpoints_and_midpoint():
    assert quadratic_bezier((0, 0), (5, 10), (10, 0), 0) == (0, 0)
    assert quadratic_bezier((0, 0), (5, 10), (10, 0), 1) == (10, 0)
    assert quadratic_bezier((0, 0), (5, 10), (10, 0), 0.5) == \
        (5.0, 5.0)
    assert cubic_bezier((0, 0), (0, 10), (10, 10), (10, 0), 0.5) \
        == (5.0, 7.5)


def test_catmull_rom_through_waypoints():
    pts = catmull_rom([(0, 0), (10, 10), (20, 0), (30, 10)],
                      samples_per_segment=10)
    assert pts[0] == (0.0, 0.0)
    assert pts[-1] == (30.0, 10.0)
    assert (10.0, 10.0) in pts and (20.0, 0.0) in pts
    closed = catmull_rom([(0, 0), (10, 0), (10, 10), (0, 10)],
                         closed=True)
    assert closed[0] == closed[-1] == (0.0, 0.0)


def test_arc_points_norm_spacing_not_collapsed():
    # Regression: spacing floor must respect canvas_norm units.
    pts = arc_points((0.79, 0.42), 0.16, 0.184, spacing_px=0.01)
    assert len(pts) > 60
    assert pts[0] == pytest.approx((0.95, 0.42))
    assert pts[-1] == pytest.approx(pts[0])


def test_plan_samples_exact_endpoints_spacing_telemetry():
    samples = plan_samples([(0, 0), (300, 400)],
                           profile="linear", speed_px_s=500,
                           max_step_px=5)
    assert samples[0].point == (0.0, 0.0)
    assert samples[0].t_ms == 0.0
    assert samples[-1].point == (300.0, 400.0)
    t = telemetry(samples, "linear")
    assert t.length_px == pytest.approx(500)
    assert t.max_step_px <= 5.01
    assert t.peak_speed_px_s == pytest.approx(500)
    assert t.duration_ms == pytest.approx(1000)


def test_plan_samples_minimum_jerk_speed_profile():
    samples = plan_samples([(0, 0), (1000, 0)],
                           duration_ms=1000,
                           profile="minimum_jerk", fps=100)
    speeds = [s.speed_px_s for s in samples]
    assert speeds[0] == 0 and speeds[-1] == 0
    assert max(speeds) == pytest.approx(1875, rel=0.02)
    # Deterministic: identical rerun.
    again = plan_samples([(0, 0), (1000, 0)], duration_ms=1000,
                         profile="minimum_jerk", fps=100)
    assert samples == again


def test_plan_samples_rejects_bad_input():
    with pytest.raises(ValueError):
        plan_samples([])
    with pytest.raises(ValueError):
        plan_samples([(0, 0), (float("nan"), 1)])
    with pytest.raises(ValueError):
        plan_samples([(0, 0), (1, 1)], profile="wobble")


def test_travel_samples_arc_bounds_fast_cap():
    samples = travel_samples((0, 500), (1000, 500), fast=True,
                             bounds=(0, 0, 1200, 900))
    assert samples[0].point == (0.0, 500.0)
    assert samples[-1].point == (1000.0, 500.0)
    assert samples[-1].t_ms <= 198
    assert all(0 <= s.x <= 1199 and 0 <= s.y <= 899
               for s in samples)
    # Arc bows upward, never overshoots the target x.
    assert min(s.y for s in samples) < 500
    assert max(s.x for s in samples) == 1000.0
    assert travel_samples((5, 5), (6, 6))[0].point == (6, 6)

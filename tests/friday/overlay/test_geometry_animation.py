"""Geometry transforms + cursor animation: exhaustive matrices."""
import math
import time

import pytest

from friday.overlay.animation import (
    click_pulse_frames, minimum_jerk, plan_path, trail_points,
    travel_duration_ms)
from friday.overlay.geometry import (
    GeometryRefusal, Monitor, Rect, TargetGeometry,
    clamp_rect_to_monitors, dom_content_origin,
    geometry_from_observation, monitor_at, sendinput_absolute,
    virtual_screen)
from friday.human.perception import Element, Observation

MONITORS = [Monitor(Rect(-1920, 0, 1920, 1080), scale=1.0),
            Monitor(Rect(0, 0, 2560, 1440), scale=1.5, primary=True),
            Monitor(Rect(2560, -200, 1920, 1200), scale=2.0)]


# ---------------------------------------------------------------- geometry
@pytest.mark.parametrize("scale", [0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 3.0])
@pytest.mark.parametrize("origin", [(0, 0), (-1900, 50), (2600, -150),
                                    (100, 140)])
def test_dom_transform_matrix(scale, origin):
    geo = TargetGeometry(
        space="dom_viewport_css", bounds=Rect(100, 200, 80, 40),
        viewport_css=(1280, 800), content_origin_screen=origin,
        device_pixel_ratio=scale)
    rect = geo.to_screen()
    assert rect.x == pytest.approx(origin[0] + 100 * scale)
    assert rect.y == pytest.approx(origin[1] + 200 * scale)
    assert rect.w == pytest.approx(80 * scale)
    assert rect.center[0] == pytest.approx(
        origin[0] + 140 * scale)


@pytest.mark.parametrize("bounds", [(10, 900, 50, 20), (-60, 10, 50, 20),
                                    (1300, 10, 50, 20), (10, -50, 50, 20)])
def test_dom_outside_viewport_refused(bounds):
    geo = TargetGeometry(
        space="dom_viewport_css", bounds=Rect(*bounds),
        viewport_css=(1280, 800), content_origin_screen=(0, 0))
    with pytest.raises(GeometryRefusal, match="viewport"):
        geo.to_screen()


def test_dom_hidden_tab_and_unknown_origin_refused():
    base = dict(space="dom_viewport_css", bounds=Rect(10, 10, 50, 20),
                viewport_css=(1280, 800))
    with pytest.raises(GeometryRefusal, match="background"):
        TargetGeometry(**base, content_origin_screen=(0, 0),
                       page_visible=False).to_screen()
    with pytest.raises(GeometryRefusal, match="unknown"):
        TargetGeometry(**base).to_screen()


def test_uia_screen_passthrough_negative_coords():
    geo = TargetGeometry(space="uia_screen",
                         bounds=Rect(-1800, 300, 120, 40))
    rect = geo.to_screen(MONITORS)
    assert rect.center == (-1740, 320)
    assert monitor_at(rect.center, MONITORS).scale == 1.0


def test_target_off_all_monitors_refused():
    geo = TargetGeometry(space="uia_screen",
                         bounds=Rect(9000, 9000, 50, 20))
    with pytest.raises(GeometryRefusal, match="monitor"):
        geo.to_screen(MONITORS)


@pytest.mark.parametrize("capture,capture_size,bounds,expected", [
    (Rect(0, 0, 1920, 1080), (1920, 1080), Rect(960, 540, 100, 50),
     (960, 540)),
    # Downscaled screenshot of a 4K monitor: 2x mapping.
    (Rect(0, 0, 3840, 2160), (1920, 1080), Rect(960, 540, 100, 50),
     (1920, 1080)),
    # Window capture on second monitor.
    (Rect(-1600, 200, 800, 600), (800, 600), Rect(400, 300, 10, 10),
     (-1200, 500)),
])
def test_screenshot_transform(capture, capture_size, bounds, expected):
    geo = TargetGeometry(space="screenshot_px", bounds=bounds,
                         capture_rect_screen=capture,
                         capture_size_px=capture_size)
    rect = geo.to_screen()
    assert (rect.x, rect.y) == expected


def test_screenshot_without_capture_refused():
    geo = TargetGeometry(space="screenshot_px", bounds=Rect(1, 2, 3, 4))
    with pytest.raises(GeometryRefusal):
        geo.to_screen()


@pytest.mark.parametrize("norm", [(0.0, 0.0), (0.5, 0.5), (1.0, 1.0),
                                  (0.25, 0.75)])
def test_normalized_transform(norm):
    geo = TargetGeometry(
        space="normalized", bounds=Rect(norm[0], norm[1], 0.1, 0.1),
        capture_rect_screen=Rect(100, 200, 1000, 500))
    rect = geo.to_screen()
    assert rect.x == pytest.approx(100 + norm[0] * 1000)
    assert rect.y == pytest.approx(200 + norm[1] * 500)


def test_window_client_transform_and_minimized():
    geo = TargetGeometry(space="window_client",
                         bounds=Rect(50, 60, 100, 30),
                         window_rect_screen=Rect(500, 400, 900, 700))
    assert geo.to_screen().x == 550
    geo.window_minimized = True
    with pytest.raises(GeometryRefusal, match="minimised"):
        geo.validate_fresh()


def test_stale_layout_window_scroll_refusals():
    now = time.time()
    geo = TargetGeometry(space="dom_viewport_css",
                         bounds=Rect(10, 10, 50, 20),
                         viewport_css=(1280, 800),
                         content_origin_screen=(0, 0),
                         scroll_css=(0, 100), layout_hash="abc",
                         window_rect_screen=Rect(0, 0, 1300, 900),
                         taken_at=now)
    geo.validate_fresh(now=now + 1)  # fresh: no raise
    with pytest.raises(GeometryRefusal, match="old"):
        geo.validate_fresh(now=now + 30)
    with pytest.raises(GeometryRefusal, match="layout"):
        geo.validate_fresh(now=now, current_layout_hash="xyz")
    with pytest.raises(GeometryRefusal, match="moved"):
        geo.validate_fresh(
            now=now,
            current_window_rect=Rect(200, 0, 1300, 900))
    with pytest.raises(GeometryRefusal, match="scrolled"):
        geo.validate_fresh(now=now, current_scroll_css=(0, 400))
    # Small jitter is tolerated (window chrome, sub-pixel scroll).
    geo.validate_fresh(now=now,
                       current_window_rect=Rect(2, 1, 1300, 900),
                       current_scroll_css=(0, 101))


def test_resize_refused():
    geo = TargetGeometry(space="uia_screen", bounds=Rect(10, 10, 5, 5),
                         window_rect_screen=Rect(0, 0, 800, 600))
    with pytest.raises(GeometryRefusal, match="resized|moved"):
        geo.validate_fresh(
            current_window_rect=Rect(0, 0, 1200, 600))


def test_dom_content_origin_math():
    # Maximised-ish window, 150% scaling.
    origin = dom_content_origin(0, 0, 1707, 1024, 1707, 935, 1.5)
    assert origin[0] == 0
    assert origin[1] == pytest.approx((1024 - 935) * 1.5)
    # Windowed with borders.
    origin = dom_content_origin(100, 50, 1316, 900, 1300, 800, 1.0)
    assert origin == (108, 142)


def test_sendinput_absolute_virtual_desktop():
    vs = virtual_screen(MONITORS)
    assert vs.x == -1920 and vs.right == 4480
    assert sendinput_absolute((vs.x, vs.y), MONITORS) == (0, 0)
    ax, ay = sendinput_absolute((vs.right - 1, vs.bottom - 1),
                                MONITORS)
    assert (ax, ay) == (65535, 65535)
    mid = sendinput_absolute((0, 720), MONITORS)
    assert mid == (19664, 36786)


def test_clamp_highlight_to_monitor():
    rect = Rect(2500, 100, 200, 60)  # straddles bezel at x=2560
    clamped = clamp_rect_to_monitors(rect, MONITORS)
    assert clamped == Rect(2560, 100, 140, 60)
    assert clamped.right == 2700


def test_geometry_from_observation_spaces():
    dom = Observation(
        surface="browser", source="dom",
        elements=(Element(ref="e0", role="button", name="OK",
                          bounds=(10, 20, 80, 30)),),
        geometry={"viewport_css": [1280, 800],
                  "device_pixel_ratio": 2.0,
                  "content_origin_screen": [100, 100],
                  "page_visible": True})
    geo = geometry_from_observation(dom.elements[0].bounds, dom)
    assert geo.space == "dom_viewport_css"
    assert geo.to_screen().x == 120
    uia = Observation(surface="desktop", source="uia",
                      elements=(Element(ref="d0", bounds=(5, 6, 7, 8)),))
    assert geometry_from_observation(
        uia.elements[0].bounds, uia).space == "uia_screen"
    ocr = Observation(surface="desktop", source="ocr",
                      elements=(Element(ref="o0", bounds=(5, 6, 7, 8)),))
    geo = geometry_from_observation(ocr.elements[0].bounds, ocr)
    with pytest.raises(GeometryRefusal):
        geo.to_screen()  # no capture rect: honest refusal
    assert geometry_from_observation(None, dom) is None
    assert geometry_from_observation((1, 2), dom) is None


# ---------------------------------------------------------------- animation
def test_minimum_jerk_endpoints_and_monotonic():
    assert minimum_jerk(0) == 0 and minimum_jerk(1) == 1
    values = [minimum_jerk(t / 100) for t in range(101)]
    assert all(b >= a for a, b in zip(values, values[1:]))
    assert minimum_jerk(0.5) == pytest.approx(0.5)
    # Zero endpoint velocity: first/last steps tiny vs middle.
    assert values[1] - values[0] < (values[51] - values[50]) / 5


@pytest.mark.parametrize("distance", [0, 5, 50, 200, 800, 2000, 5000])
def test_travel_duration_bounds(distance):
    ms = travel_duration_ms(distance)
    assert ms == pytest.approx({
        0: 0.0, 5: 160.0, 50: 273.86715464122676,
        200: 448.0003952565435, 800: 678.5845339994655,
        2000: 843.9548749062498, 5000: 900.0}[distance])
    assert travel_duration_ms(distance, fast=True) == (
        0.0 if distance == 0 else 160.0 if distance == 5 else 240.0)
    assert travel_duration_ms(distance, reduced_motion=True) == 60


@pytest.mark.parametrize("start,end", [
    ((0, 0), (500, 300)), ((1900, 1000), (100, 100)),
    ((-1800, 500), (3000, -100)), ((100, 100), (104, 102)),
    ((0, 0), (0, 900)), ((0, 0), (900, 0)),
])
def test_plan_path_exact_arrival_and_shape(start, end):
    frames = plan_path(start, end, fps=60)
    assert (frames[0].x, frames[0].y) == start
    assert (frames[-1].x, frames[-1].y) == end
    times = [f.t_ms for f in frames]
    assert times == sorted(times)
    progress = [f.progress for f in frames]
    assert progress == sorted(progress)
    assert frames[-1].progress == 1.0
    # Deterministic.
    assert plan_path(start, end, fps=60) == frames


def test_plan_path_arc_bows_up_and_returns():
    frames = plan_path((0, 500), (1000, 500), fps=60)
    mid = frames[len(frames) // 2]
    assert mid.y == pytest.approx(410.0600436466784)  # lifted arc
    assert len(frames) == 44
    assert frames[-1].y == 500
    straight = plan_path((0, 500), (1000, 500), fps=60, arc=False)
    assert all(f.y == 500 for f in straight)


def test_plan_path_velocity_profile_human():
    frames = plan_path((0, 0), (1000, 0), fps=60, arc=False)
    speeds = [math.hypot(b.x - a.x, b.y - a.y)
              for a, b in zip(frames, frames[1:])]
    peak = speeds.index(max(speeds))
    assert len(speeds) == 43
    assert peak == 21
    assert speeds[0] == pytest.approx(0.12142839986408126)
    assert max(speeds) == pytest.approx(43.58893182754139)
    assert speeds[-1] == pytest.approx(speeds[0])


def test_reduced_motion_no_travel():
    frames = plan_path((0, 0), (1500, 900), reduced_motion=True)
    assert all((f.x, f.y) == (1500, 900) for f in frames)
    assert [f.t_ms for f in frames] == [0.0, 15.0, 30.0, 45.0, 60.0]
    pulse = click_pulse_frames((0, 0), reduced_motion=True)
    assert len({p["radius"] for p in pulse}) == 1


def test_click_pulse_and_trail():
    pulse = click_pulse_frames((100, 100))
    radii = [p["radius"] for p in pulse]
    assert radii == sorted(radii)
    assert pulse[-1]["opacity"] == pytest.approx(0, abs=0.01)
    frames = plan_path((0, 0), (800, 400), fps=60)
    trail = trail_points(frames)
    assert len(trail) == 13
    opacities = [t["opacity"] for t in trail]
    assert opacities == sorted(opacities)


def test_plan_path_never_overshoots():
    # Jiwa humanPath overshoot/tremor rejected: a straight path
    # stays on the segment and never passes the target.
    frames = plan_path((0, 500), (1000, 500), fps=60, arc=False)
    assert max(f.x for f in frames) == 1000
    assert all(f.y == 500 for f in frames)
    assert (frames[-1].x, frames[-1].y) == (1000, 500)


def test_plan_path_bounds_clamp_arc_and_overshoot():
    # Arc bow must not leave the known display; exact
    # start/arrival still win.
    frames = plan_path((100, 30), (1500, 30), fps=60,
                       bounds=(0, 0, 1600, 900))
    assert all(0 <= f.x <= 1599 and 0 <= f.y <= 899
               for f in frames)
    assert (frames[0].x, frames[0].y) == (100, 30)
    assert (frames[-1].x, frames[-1].y) == (1500, 30)
    # Negative-origin multi-monitor virtual screen.
    frames = plan_path((-1800, 100), (100, 100), fps=60,
                       bounds=(-1920, 0, 3840, 1080))
    assert all(-1920 <= f.x <= 1919 and 0 <= f.y <= 1079
               for f in frames)
    assert (frames[-1].x, frames[-1].y) == (100, 100)

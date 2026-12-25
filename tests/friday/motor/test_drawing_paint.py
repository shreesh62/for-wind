"""Drawing subjects, Paint parser/discovery/routine, pixels."""
import pytest

from friday.motor.drawing import (
    drawing_plan, freehand_stroke, spline_stroke, text_strokes)
from friday.motor.paint import (
    PaintCommand, PaintElement, SimulatedPaintSurface,
    discover_paint, match_paint_command, render_strokes_png,
    run_paint, unique_path, verify_png)
from friday.motor.plan import MotorRefusal
from friday.overlay.geometry import Rect


@pytest.mark.parametrize("text,subject", [
    ("Open Paint and draw a house and a smiley",
     "house and smiley"),
    ("open paint and draw a house", "house"),
    ("Draw a smiley face in Paint", "smiley"),
    ("open ms paint and draw a star", "star"),
])
def test_paint_command_subjects(text, subject):
    cmd = match_paint_command(text)
    assert cmd is not None and cmd.subject == subject


def test_paint_command_text_save_tool_size():
    cmd = match_paint_command(
        "Open Paint and draw a house and a smiley, write "
        "JARVIS, save as house.png")
    assert cmd.text == "JARVIS"
    assert cmd.save_path == "house.png"
    cmd = match_paint_command(
        'open paint, draw a heart with the brush, size 8, '
        'write "HI THERE"')
    assert cmd.tool == "brush" and cmd.size_px == 8
    assert cmd.text == "HI THERE"


@pytest.mark.parametrize("text", [
    "don't open paint and draw a house",
    "open paint",
    "draw the curtains",
    "what is a house",
    "",
])
def test_paint_command_refuses_non_commands(text):
    assert match_paint_command(text) is None


def test_drawing_subjects_geometry_in_canvas():
    expected_counts = {"house": 29, "smiley": 15,
                       "house and smiley": 35, "star": 10,
                       "heart": 10, "circle": 10,
                       "rectangle": 10, "triangle": 10}
    for subject, count in expected_counts.items():
        plan = drawing_plan(subject, text="OK 123")
        assert len(plan.strokes) == count, subject
        assert all(s.points for s in plan.strokes)
        for stroke in plan.strokes:
            for x, y in stroke.points:
                assert -0.02 <= x <= 1.02, (subject, stroke.label)
                assert -0.02 <= y <= 1.02, (subject, stroke.label)
    with pytest.raises(MotorRefusal):
        drawing_plan("spaceship")


def test_house_and_smiley_stroke_labels():
    labels = [s.label for s in
              drawing_plan("house and smiley").strokes]
    assert labels == [
        "house walls", "door knob", "smiley face",
        "smiley left eye", "smiley right eye", "house roof",
        "smiley smile", "house chimney", "house door",
        "house window", "window cross vertical",
        "window cross horizontal", "sun", "sun ray 1",
        "sun ray 2", "sun ray 3", "sun ray 4", "sun ray 5",
        "sun ray 6", "sun ray 7", "sun ray 8", "ground",
        "path left", "path right", "smiley left cheek",
        "smiley right cheek"]


def test_text_strokes_fit_and_scale():
    strokes = text_strokes("JARVIS")
    assert len(strokes) == 10
    assert all(0 <= x <= 1 and 0 <= y <= 1
               for s in strokes for x, y in s.points)
    long = text_strokes("A" * 40)
    assert len(long) == 80
    assert all(0 <= x <= 1.0 for s in long for x, y in s.points)
    with pytest.raises(MotorRefusal):
        text_strokes("   ")


def test_freehand_and_spline_strokes():
    pts = [(i / 20, 0.5 + 0.1 * ((i % 2) * 2 - 1))
           for i in range(21)]
    stroke = freehand_stroke(pts)
    assert len(stroke.points) == 84
    curve = spline_stroke([(0.1, 0.8), (0.4, 0.2), (0.7, 0.8),
                           (0.9, 0.3)])
    assert curve.points[0] == (0.1, 0.8)
    assert len(curve.points) == 43


def test_discover_paint_canvas_tools_colors():
    surface = SimulatedPaintSurface()
    disc = discover_paint(surface.elements(),
                          surface.window_rect())
    assert disc.canvas == Rect(200, 180, 1200, 900)
    assert "pencil" in disc.tools and "text" in disc.tools
    assert "red" in disc.colors and "black" in disc.colors


def test_discover_paint_no_canvas_refuses():
    disc = discover_paint(
        [PaintElement("Pencil", "button", Rect(0, 0, 40, 40))],
        Rect(0, 0, 800, 600))
    assert disc.canvas is None
    result = run_paint(PaintCommand(subject="house"),
                       _EmptySurface(), sleeper=lambda s: None)
    assert not result.ok
    assert "canvas not found" in result.error


class _EmptySurface(SimulatedPaintSurface):
    def elements(self):
        return [PaintElement("Pencil", "button",
                             Rect(0, 0, 40, 40))]


def test_simulated_paint_end_to_end(tmp_path):
    target = tmp_path / "house-smiley.png"
    cmd = match_paint_command(
        "Open Paint and draw a house and a smiley, write "
        f"JARVIS, save as {target}")
    surface = SimulatedPaintSurface()
    result = run_paint(cmd, surface, sleeper=lambda s: None)
    assert result.ok is True, result.error
    assert result.simulated is True
    assert result.text_route == "paint-text-tool"
    assert result.selections == [
        "tool=pencil", "color=black", "size=4px", "color=red",
        "color=brown", "color=blue", "color=orange",
        "color=green", "color=gray", "color=pink", "tool=text",
        "color=blue"]
    assert target.is_file()
    pixels = verify_png(target, expect_colors=["red", "blue",
                                               "black"])
    assert pixels["ok"] is True, pixels
    assert pixels["ink_fraction"] > 0.01
    assert pixels["ink_bbox"][2] > 900  # smiley on the right
    assert "evidence:" in result.evidence()
    assert "simulated" in result.evidence()
    assert not surface.backend.buttons_held


def test_simulated_paint_never_overwrites(tmp_path):
    target = tmp_path / "drawing.png"
    target.write_bytes(b"old")
    assert unique_path(target) != target
    cmd = PaintCommand(subject="star", save_path=str(target))
    result = run_paint(cmd, SimulatedPaintSurface(),
                       sleeper=lambda s: None)
    assert result.ok, result.error
    assert result.saved_path != str(target)
    assert target.read_bytes() == b"old"


def test_verify_png_blank_fails(tmp_path):
    path = render_strokes_png([], tmp_path / "blank.png")
    pixels = verify_png(path)
    assert not pixels["ok"]
    assert pixels["ink_fraction"] == 0
    assert not verify_png(tmp_path / "missing.png")["ok"]


def test_render_strokes_png_colours(tmp_path):
    plan = drawing_plan("house")
    path = render_strokes_png(plan.strokes, tmp_path / "h.png")
    pixels = verify_png(path, expect_colors=["red", "green"])
    assert pixels["ok"], pixels

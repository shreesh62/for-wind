"""Vision grounding production wiring holdouts (2026-12-29).

Before this lane, DesktopSurface._vision_fallback was never
set by production wiring: attach_vision_provider only fed the
closed loop, so executor click-miss grounding always raised
'no vision grounder configured'.  These drive simulated
screens end to end: attach provider -> ground -> executor
resolve -> click lands on the simulated button centre.
"""
import json
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from friday.errors import SurfaceUnavailable
from friday.human.perception import Element, Observation
from friday.human.surfaces import DesktopSurface, VisionGrounder


def _screen(tmp_path, buttons, size=(800, 600), name="sim.png"):
    """buttons: [(label, (x, y, w, h))] drawn on a fake window."""
    img = Image.new("RGB", size, (238, 238, 242))
    draw = ImageDraw.Draw(img)
    for label, (x, y, w, h) in buttons:
        draw.rectangle([x, y, x + w, y + h], fill=(30, 100, 200))
        draw.text((x + 8, y + h // 2 - 5), label,
                  fill=(255, 255, 255))
    path = tmp_path / name
    img.save(path)
    return str(path)


def _ocr(rows=()):
    elements = tuple(
        Element(f"o{i}", "text", label, bounds=bounds)
        for i, (label, bounds) in enumerate(rows))
    return SimpleNamespace(read=lambda p: Observation(
        surface="desktop", elements=elements))


def _surface(shot, provider, ocr=None, clicks=None, **kw):
    surface = DesktopSurface(
        desktop_factory=lambda: None, window_lister=lambda: [],
        ocr_fallback=ocr if ocr is not None else _ocr(),
        screenshot_fn=lambda: shot,
        pointer_clicker=(lambda x, y: clicks.append((x, y))
                         if clicks is not None else None),
        **kw)
    if provider is not None:
        surface.attach_vision_provider(provider)
    return surface


def _model(label, rect, size=(800, 600), confidence=0.92):
    x, y, w, h = rect
    payload = {"found": True, "label": label,
               "x": round(x / size[0] * 1000),
               "y": round(y / size[1] * 1000),
               "w": round(w / size[0] * 1000),
               "h": round(h / size[1] * 1000),
               "confidence": confidence}
    calls = []

    def provider(prompt, path):
        calls.append((prompt, path))
        return json.dumps(payload)

    provider.calls = calls
    return provider


# ---------------------------------------------------------- wiring
def test_attach_provider_builds_grounder_and_grounds(tmp_path):
    rect = (600, 500, 120, 45)
    shot = _screen(tmp_path, [("Export", rect)])
    surface = _surface(shot, _model("Export", rect))
    assert isinstance(surface._vision_fallback, VisionGrounder)
    element = surface.ground_vision("Export")
    assert element.label == "Export"
    assert element.attrs["source"] == "vision"
    for got, want in zip(element.bounds, rect):
        assert abs(got - want) <= 2
    assert "Export" in surface.last_grounding_evidence


def test_grounding_final_output_click_centre(tmp_path):
    """Executor resolve (UIA+OCR miss) -> grounded element ->
    surface click lands on the simulated button centre."""
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep

    rect = (64, 420, 150, 48)
    shot = _screen(tmp_path, [("Archive now", rect),
                              ("Delete", (560, 420, 120, 48))])
    clicks = []
    surface = _surface(shot, _model("Archive now", rect),
                       clicks=clicks, vision_enabled=False)
    op = HumanOperator.__new__(HumanOperator)
    op.surface = surface
    op.last_vision_ground_error = ""
    obs = Observation("desktop", "App", "", (), "")
    element = op._resolve(
        RoutineStep("click", target="Archive now"), obs,
        ("button",), fuzzy=False)
    assert element is not None and element.label == "Archive now"
    surface.click(element)
    assert len(clicks) == 1
    cx, cy = clicks[0]
    assert rect[0] < cx < rect[0] + rect[2]
    assert rect[1] < cy < rect[1] + rect[3]


def test_no_provider_still_honest_absence(tmp_path):
    shot = _screen(tmp_path, [("Export", (10, 10, 90, 40))])
    surface = _surface(shot, None)
    with pytest.raises(SurfaceUnavailable,
                       match="no vision grounder"):
        surface.ground_vision("Export")


def test_injected_grounder_never_replaced(tmp_path):
    shot = _screen(tmp_path, [("Export", (10, 10, 90, 40))])
    injected = SimpleNamespace(
        ground=lambda p, d: Element("x", "button", d,
                                    bounds=(1, 2, 30, 20)))
    surface = DesktopSurface(
        desktop_factory=lambda: None, window_lister=lambda: [],
        ocr_fallback=_ocr(), screenshot_fn=lambda: shot,
        vision_fallback=injected)
    surface.attach_vision_provider(_model("Export", (10, 10, 90, 40)))
    assert surface._vision_fallback is injected
    assert surface.ground_vision("Export").bounds == (1, 2, 30, 20)


def test_detach_provider_clears_grounder(tmp_path):
    shot = _screen(tmp_path, [("Export", (10, 10, 90, 40))])
    surface = _surface(shot, _model("Export", (10, 10, 90, 40)))
    surface.attach_vision_provider(None)
    assert surface._vision_fallback is None
    with pytest.raises(SurfaceUnavailable):
        surface.ground_vision("Export")


def test_grounding_toggle_off_refuses_before_model(tmp_path):
    rect = (600, 500, 120, 45)
    shot = _screen(tmp_path, [("Export", rect)])
    provider = _model("Export", rect)
    surface = _surface(shot, provider)
    applied = surface.apply_settings(
        {"perception.vision_grounding": False})
    assert applied["vision_grounding"] is False
    assert applied["vision_grounder_attached"] is True
    with pytest.raises(SurfaceUnavailable, match="disabled"):
        surface.ground_vision("Export")
    assert provider.calls == []
    surface.apply_settings({"perception.vision_grounding": True})
    assert surface.ground_vision("Export").label == "Export"


def test_zero_vision_budget_refuses(tmp_path):
    rect = (600, 500, 120, 45)
    shot = _screen(tmp_path, [("Export", rect)])
    provider = _model("Export", rect)
    surface = _surface(shot, provider, vision_max_calls=0)
    with pytest.raises(SurfaceUnavailable, match="budget"):
        surface.ground_vision("Export")
    assert provider.calls == []


# ---------------------------------------------------------- privacy
def test_secret_rows_blacked_before_model_sees_frame(tmp_path):
    rect = (600, 500, 120, 45)
    shot = _screen(tmp_path, [("Export", rect)])
    seen = {}

    def provider(prompt, path):
        with Image.open(path) as img:
            seen["secret_px"] = img.convert("RGB").getpixel((150, 60))
            seen["path"] = path
        return json.dumps({"found": True, "label": "Export",
                           "x": 750, "y": 833, "w": 150, "h": 75,
                           "confidence": 0.9})

    ocr = _ocr([("Password", (40, 40, 90, 24)),
                ("hunter2secret", (140, 40, 130, 24)),
                ("Export", rect)])
    surface = _surface(shot, provider, ocr=ocr)
    assert surface.ground_vision("Export").label == "Export"
    # The secret value area reached the model blacked out, and
    # the owner's injected frame was not mutated to redact it.
    assert seen["secret_px"] == (0, 0, 0)
    assert seen["path"] != shot
    with Image.open(shot) as img:
        assert img.convert("RGB").getpixel((150, 60)) != (0, 0, 0)


def test_no_ocr_scan_withholds_frame(tmp_path):
    rect = (600, 500, 120, 45)
    shot = _screen(tmp_path, [("Export", rect)])
    provider = _model("Export", rect)
    surface = DesktopSurface(
        desktop_factory=lambda: None, window_lister=lambda: [],
        ocr_fallback=None, screenshot_fn=lambda: shot)
    surface.attach_vision_provider(provider)
    with pytest.raises(SurfaceUnavailable, match="withheld"):
        surface.ground_vision("Export")
    assert provider.calls == []


def test_sensitive_target_withheld(tmp_path):
    shot = _screen(tmp_path, [("Password", (10, 10, 120, 40))])
    provider = _model("Password", (10, 10, 120, 40))
    surface = _surface(shot, provider)
    with pytest.raises(SurfaceUnavailable, match="withheld"):
        surface.ground_vision("Password")
    assert provider.calls == []


def test_blank_frame_refused(tmp_path):
    shot = _screen(tmp_path, [], name="blank.png")
    provider = _model("Export", (10, 10, 90, 40))
    surface = _surface(shot, provider)
    with pytest.raises(SurfaceUnavailable, match="blank"):
        surface.ground_vision("Export")
    assert provider.calls == []


# ------------------------------------------------- answer validation
@pytest.mark.parametrize("payload,match", [
    ({"found": False}, "did not locate"),
    ({"found": True, "label": "Delete all", "x": 750, "y": 833,
      "w": 150, "h": 75, "confidence": 0.95}, "scope-widened"),
    ({"found": True, "label": "Export", "x": 600, "y": 500,
      "w": 120, "h": 45, "confidence": 0.95}, None),  # in-frame
    ({"found": True, "label": "Export", "x": 1600, "y": 900,
      "w": 240, "h": 90, "confidence": 0.95}, "outside"),
    ({"found": True, "label": "Export", "x": 0, "y": 0,
      "w": 1000, "h": 1000, "confidence": 0.95}, "whole window"),
    ({"found": True, "label": "Export", "x": 750, "y": 833,
      "w": 150, "h": 75, "confidence": 0.2}, "confidence"),
    ({"found": True, "label": "Export", "x": 750, "y": 833,
      "w": 150, "h": 75}, "confidence"),
    ({"found": True, "label": "Export", "x": True, "y": 833,
      "w": 150, "h": 75, "confidence": 0.95}, "non-numeric"),
    ({"found": "true", "label": "Export", "x": 750, "y": 833,
      "w": 150, "h": 75, "confidence": 0.95}, "did not locate"),
])
def test_model_answer_validation(tmp_path, payload, match):
    shot = _screen(tmp_path, [("Export", (600, 500, 120, 45)),
                              ("Delete", (10, 500, 100, 45))])
    target = "Delete" if payload.get("label") == "Delete all" \
        else "Export"
    surface = _surface(
        shot, lambda prompt, path: json.dumps(payload))
    if match is None:
        assert surface.ground_vision(target).label == "Export"
    else:
        with pytest.raises(SurfaceUnavailable, match=match):
            surface.ground_vision(target)


@pytest.mark.parametrize("raw", [
    "The Export button is at the bottom right.",
    "",
    '{"found": true, "label": "Export", "x": 750} trailing',
    '[{"found": true}]',
])
def test_model_prose_refused(tmp_path, raw):
    shot = _screen(tmp_path, [("Export", (600, 500, 120, 45))])
    surface = _surface(shot, lambda prompt, path: raw)
    with pytest.raises(SurfaceUnavailable):
        surface.ground_vision("Export")


def test_scope_widened_label_refused(tmp_path):
    shot = _screen(tmp_path, [("Delete all", (600, 500, 140, 45))])
    payload = {"found": True, "label": "Delete all", "x": 750,
               "y": 833, "w": 175, "h": 75, "confidence": 0.97}
    surface = _surface(
        shot, lambda prompt, path: json.dumps(payload))
    with pytest.raises(SurfaceUnavailable):
        surface.ground_vision("Delete")


# ---------------------------------------------------------- stale
def test_window_moved_during_grounding_refused(tmp_path):
    rect = (600, 500, 120, 45)
    shot = _screen(tmp_path, [("Export", rect)])
    surface = _surface(shot, _model("Export", rect))
    rects = iter([(100, 100, 800, 600), (300, 100, 800, 600)])
    surface._window_rect_tuple = lambda window=None: next(rects)
    with pytest.raises(SurfaceUnavailable, match="stale"):
        surface.ground_vision("Export")


def test_region_offset_maps_to_screen(tmp_path):
    """Window at (1920, 40) on a second monitor: normalised
    coords map into that window, not the primary origin."""
    rect = (600, 500, 120, 45)
    shot = _screen(tmp_path, [("Export", rect)])
    surface = _surface(shot, _model("Export", rect))
    surface._window_rect_tuple = lambda window=None: (
        1920, 40, 800, 600)
    element = surface.ground_vision("Export")
    assert abs(element.bounds[0] - 2520) <= 2
    assert abs(element.bounds[1] - 540) <= 2

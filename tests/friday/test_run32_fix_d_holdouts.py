"""Run32 lane D holdouts: VLM grounding miss.

Simulated Windows conditions, no real provider calls:
125%/150% screenshot scaling, multi-monitor negative origins,
PNG paths with spaces/backslashes, VLM near-miss/empty/malformed
coordinates, stale frames/viewports.  Final-output semantics:
a miss is re-observed/refused, never blind-clicked, and the
coordinate transform is exact.
"""
from __future__ import annotations

import asyncio
import os
import time
import types

import pytest
from PIL import Image

from friday.capabilities.web_agent import WebAgent, WebAgentResult
from friday.human.surfaces import DesktopSurface
from friday.human.vision_loop import (
    FrameCapture, VisionClosedLoop, _sensitive_ocr_regions)
from friday.perception.screen import ScreenCapture, Screenshot
from friday.perception.vision import VisionPerception


def _surface_with_ocr(elements):
    surf = DesktopSurface.__new__(DesktopSurface)
    surf._ocr_fallback = types.SimpleNamespace(
        read=lambda path: types.SimpleNamespace(
            elements=[types.SimpleNamespace(label=label,
                                            bounds=bounds)
                      for label, bounds in elements]))
    return surf


@pytest.mark.parametrize("scale,img,secret,send,want", [
    # 150%: image 600x300 for a 400x200 logical region.
    (1.5, (600, 300), (450, 240, 120, 30), (300, 120, 60, 30),
     [(300.0, 160.0, 80.0, 20.0), (200.0, 80.0, 40.0, 20.0)]),
    # 125%: image 500x250 for the same logical region.
    (1.25, (500, 250), (375, 200, 100, 25), (250, 100, 50, 25),
     [(300.0, 160.0, 80.0, 20.0), (200.0, 80.0, 40.0, 20.0)]),
])
def test_ocr_bounds_converted_from_image_to_region_coords(
        tmp_path, scale, img, secret, send, want):
    # Path with spaces and a backslash segment: on Windows
    # the backslash is a separator (nested "my frames\dpi",
    # run33 WinError 3 when only the leaf was created), on
    # POSIX it is one literal name. Either way the frame
    # must be opened as the file it names.
    folder = tmp_path / "my frames\\dpi"
    folder.mkdir(parents=True)
    path = folder / "crop shot.png"
    Image.new("RGB", img, (245, 245, 245)).save(path)
    surf = _surface_with_ocr([
        ("Password hunter2", secret), ("Send", send)])
    # Negative-origin (left monitor) region: origin must not
    # leak into region-relative crop coords.
    rows = surf._ocr_for_vision(str(path), (-800, 100, 400, 200))
    assert [bounds for _label, bounds in rows] == want
    # The secret row is now locatable inside the crop, so
    # vision is masked-and-run instead of withheld (the miss).
    boxes, _band, unlocatable = _sensitive_ocr_regions(
        rows, target_label="Send", crop_w=400, crop_h=200)
    assert boxes and unlocatable is False


def test_ocr_bounds_unprovable_become_unlocatable(tmp_path):
    surf = _surface_with_ocr([
        ("Password hunter2", (10, 10, 50, 20)),
        ("Send", (9000, 10, 50, 20))])  # outside the image
    missing = tmp_path / "no such frame.png"
    rows = surf._ocr_for_vision(str(missing), (0, 0, 400, 200))
    assert rows == [("Password hunter2", None), ("Send", None)]
    path = tmp_path / "frame.png"
    Image.new("RGB", (400, 200), (245, 245, 245)).save(path)
    rows = surf._ocr_for_vision(str(path), (0, 0, 400, 200))
    assert rows[0][1] == (10.0, 10.0, 50.0, 20.0)
    assert rows[1][1] is None


def test_stale_region_frame_refused_matching_negative_accepted(
        tmp_path):
    path = tmp_path / "frame shot.png"
    Image.new("RGB", (400, 200), (240, 240, 240)).save(path)
    stale = VisionClosedLoop(capture=lambda region: FrameCapture(
        path=str(path), region=(-1920, 0, 400, 200),
        _owned=False))
    assert stale._grab((-800, 100, 400, 200)) is None
    assert "stale" in stale.last_capture_error
    fresh = VisionClosedLoop(capture=lambda region: FrameCapture(
        path=str(path), region=region, _owned=False))
    frame = fresh._grab((-800, 100, 400, 200))
    assert frame is not None
    assert frame.region == (-800, 100, 400, 200)
    frame.cleanup()
    assert path.exists()  # caller-owned original untouched


@pytest.mark.parametrize("text", [
    "", "NOT_FOUND", "NOT_FOUND x=0.5 y=0.5",
    "I cannot see it clearly, maybe x=0.5 y=0.5 ?",
    "x=820 y=940",          # 0..1000 grounding scale: ambiguous
    "x=82 y=94",            # percent scale: ambiguous
    "x=0 y=0", "x=1 y=1", "x=0.5 y=1",
    "x=0.5 y=0.5 x=0.9 y=0.1",
    "x=-0.5 y=0.5", "x=0.5% y=0.5", "x=5e-1 y=0.5",
    '{"x": 0.5, "y": 0.5}',
])
def test_malformed_or_near_miss_coords_never_parse(text):
    assert VisionPerception()._parse_coords(text) is None


@pytest.mark.parametrize("text,want", [
    ("x=0.82 y=0.94", (0.82, 0.94)),
    (" x=0.5, y=0.25 ", (0.5, 0.25)),
    ("x=0.001 y=0.999", (0.001, 0.999)),
])
def test_exact_schema_coords_parse(text, want):
    assert VisionPerception()._parse_coords(text) == want


def _vision_with_reply(reply):
    calls = []

    async def complete(prompt, **kwargs):
        calls.append(prompt)
        return types.SimpleNamespace(text=reply)

    router = types.SimpleNamespace(
        get_models_for_capability=lambda cap: [object()],
        complete=complete)
    return VisionPerception(model_router=router), calls


def _shot(timestamp):
    return Screenshot(
        image=Image.new("RGB", (1600, 1000), (245, 245, 245)),
        width=1600, height=1000, pixel_hash="a" * 64,
        timestamp=timestamp)


def test_locate_stale_screenshot_refused_without_provider_call():
    vision, calls = _vision_with_reply("x=0.5 y=0.5")
    stale = _shot(time.time() - 600)
    assert asyncio.run(
        vision.locate_element(stale, "Send button")) is None
    assert calls == []
    assert "stale" in vision.last_error


def test_locate_simulated_near_miss_reply_is_not_a_point():
    vision, calls = _vision_with_reply(
        "Probably near x=0.5 y=0.5, hard to tell")
    assert asyncio.run(vision.locate_element(
        _shot(time.time()), "Send button")) is None
    assert len(calls) == 1


def test_locate_fresh_exact_reply_grounds():
    vision, _calls = _vision_with_reply("x=0.25 y=0.75")
    assert asyncio.run(vision.locate_element(
        _shot(time.time()), "Send button")) == (0.25, 0.75)


class _Browser:
    available = True
    last_error = None

    def __init__(self, shot_size, viewports):
        self.shot_size = shot_size
        self.viewports = list(viewports)
        self.clicks = []

    def screenshot_image(self):
        return types.SimpleNamespace(
            image=object(), width=self.shot_size[0],
            height=self.shot_size[1])

    def viewport_size(self):
        vp = self.viewports.pop(0) if len(
            self.viewports) > 1 else self.viewports[0]
        return {"width": vp[0], "height": vp[1],
                "ok": True, "estimated": False}

    def click_xy(self, x, y):
        self.clicks.append((x, y))
        return {"ok": True}


def _agent(browser, coords=(0.5, 0.25)):
    async def locate(shot, desc):
        return coords
    return WebAgent(browser, object(), vision=types.SimpleNamespace(
        available=True, locate_element=locate))


def test_viewport_change_during_locate_is_not_clicked():
    browser = _Browser((1600, 1000),
                       [(1280, 800), (800, 600)])
    status = _agent(browser)._click_via_vision(
        "button", WebAgentResult(goal="g"))
    assert status.startswith("not clicked")
    assert "stale" in status
    assert browser.clicks == []


def test_anisotropic_frame_is_not_clicked():
    # 1920x1080 frame against a 1280x800 viewport is not a
    # uniform DPI scaling: a different window/region.
    browser = _Browser((1920, 1080), [(1280, 800)])
    status = _agent(browser)._click_via_vision(
        "button", WebAgentResult(goal="g"))
    assert status.startswith("not clicked")
    assert browser.clicks == []


def test_uniform_125_percent_frame_clicks_exactly():
    browser = _Browser((1600, 1000), [(1280, 800)])
    status = _agent(browser)._click_via_vision(
        "button", WebAgentResult(goal="g"))
    assert status == "clicked at (640,200)"
    assert browser.clicks == [(640, 200)]


def test_pil_capture_negative_region_uses_all_screens(
        monkeypatch):
    from PIL import ImageGrab
    seen = {}

    def grab(bbox=None, all_screens=False):
        seen["bbox"] = bbox
        seen["all_screens"] = all_screens
        return Image.new("RGB", (400, 200), (240, 240, 240))

    monkeypatch.setattr(ImageGrab, "grab", grab)
    capture = ScreenCapture.__new__(ScreenCapture)
    capture._sct = None
    capture.last_error = ""
    shot = capture._grab_pil((-800, 100, 400, 200), 0.0)
    assert shot is not None
    assert seen == {"bbox": (-800, 100, -400, 300),
                    "all_screens": True}


def test_pil_capture_clipped_frame_refused(monkeypatch):
    from PIL import ImageGrab
    # Primary-monitor clip: smaller than the requested region.
    monkeypatch.setattr(
        ImageGrab, "grab",
        lambda bbox=None, all_screens=False: Image.new(
            "RGB", (200, 200), (240, 240, 240)))
    capture = ScreenCapture.__new__(ScreenCapture)
    capture._sct = None
    capture.last_error = ""
    assert capture._grab_pil((-800, 100, 400, 200), 0.0) is None
    assert "does not match" in capture.last_error

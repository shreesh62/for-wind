"""Overlay23 merge holdouts: audit residuals A-D merged into
overlay22 (overlay19/20/21/22 smoke/vision/awareness) with the
duplicate desktop-awareness commit excluded.

General forms guarded here:
- local_only (private crop) wins over neighbours_safe, and the
  withheld / vision_withheld_privacy flags never disagree.
- The editor visual-proof caller declares neighbour
  responsibility explicitly when (and only when) no local OCR
  reader exists; with OCR it stays local-only.
- desktop.awareness_enabled applies live to the surface.
- Exactly one cleanup-ledger implementation exists.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image, ImageDraw

from friday.human.vision_loop import (
    Candidate, Expectation, VisionClosedLoop)

WIN = (0, 0, 1000, 700)
ROW = (300, 300, 400, 48)


def frame_bytes(region):
    img = Image.new("RGB", (region[2], region[3]),
                    (250, 250, 250))
    draw = ImageDraw.Draw(img)
    for x in range(0, region[2], 16):
        draw.rectangle([x, region[3] - 30, x + 7,
                        region[3] - 1], fill=(30, 30, 30))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class Vision:
    def __init__(self):
        self.calls = []

    def __call__(self, prompt, path):
        self.calls.append(path)
        return json.dumps({
            "match": True, "observed_label": "Sign in",
            "observed_kind": "button", "modal_present": False,
            "occluded": False, "confidence": 0.92,
            "note": "synthetic"})


def loop_with(vision, ocr=None):
    return VisionClosedLoop(
        capture=lambda region: frame_bytes(tuple(region)),
        ocr=ocr, vision=vision)


def expect(**kw):
    base = dict(action="click", label="Sign in", kind="button",
                consequential=True, window_rect=WIN,
                target_bounds=ROW)
    base.update(kw)
    return Expectation(**base)


def cand():
    return Candidate(label="Sign in", kind="button", bounds=ROW,
                     highlighted=False)


def test_local_only_wins_over_neighbours_safe():
    vision = Vision()
    vl = loop_with(vision, ocr=lambda p, r: [
        ("Sign in", (24, 66, 200, 24))])
    d = vl.verify_before(
        expect(local_only=True, neighbours_safe=True), [cand()],
        foreground=True, truncated=True)
    assert vision.calls == []
    assert d.withheld and d.vision_withheld_privacy
    assert vl.stats["withheld"] == 1


def test_neighbour_withhold_sets_both_flags():
    vision = Vision()
    vl = loop_with(vision, ocr=lambda p, r: [
        ("Password hunter2value", None)])
    d = vl.verify_before(expect(), [cand()], foreground=True,
                         truncated=True)
    assert vision.calls == []
    assert d.withheld is True
    assert d.vision_withheld_privacy is True
    assert d.ok is False


def test_blank_sets_blank_and_reason_codes():
    vision = Vision()
    vl = VisionClosedLoop(
        capture=lambda region: _blank(region), ocr=None,
        vision=vision)
    d = vl.verify_before(expect(), [cand()], foreground=True,
                         truncated=True)
    assert d.blank and d.reason_codes
    assert vl.stats["blank"] == 1


def _blank(region):
    img = Image.new("RGB", (region[2], region[3]), (0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_editor_caller_declares_neighbours_only_without_ocr():
    root = Path(__file__).resolve().parents[2]
    src = (root / "friday/human/surfaces.py").read_text(
        encoding="utf-8")
    assert "neighbours_safe=not loop.ocr_available" in src
    assert "local_only=bool(loop.ocr_available)" in src


def test_awareness_toggle_applies_live_to_surface():
    from friday.human.surfaces import DesktopSurface
    surface = DesktopSurface(
        desktop_factory=lambda: None, launcher=lambda *a: None,
        window_lister=lambda: [])
    out = surface.apply_settings(
        {"desktop.awareness_enabled": False})
    assert out["desktop_awareness_enabled"] is False
    assert surface._desktop_awareness_enabled is False
    assert surface.desktop_awareness_pass() == {}
    out = surface.apply_settings(
        {"desktop.awareness_enabled": True})
    assert out["desktop_awareness_enabled"] is True
    assert surface._desktop_awareness_enabled is True


def test_single_cleanup_ledger_implementation():
    repo = Path(__file__).resolve().parents[2]
    root = repo / "friday"
    hits = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "class CleanupLedger" in text:
            hits.append(path.relative_to(repo).as_posix())
    assert hits == ["friday/human/desktop_awareness.py"], hits
    assert not (repo / "tests/friday"
                / "test_desktop_awareness_holdouts.py"
                ).exists()

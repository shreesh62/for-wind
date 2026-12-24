"""Overlay29 motor-harness holdouts.

Generalised from the overlay28 PC installer run: resid_d
failed only test_motor_harness_evidence (20 passed), a test
that had passed on the same PC in overlay27 and that
overlay28 did not touch -- an environmental flake with a
bare AssertionError that named no check. The Windows-only
surfaces in that path are: save paths containing spaces
(profile folders, "for wind") silently parsing to the
default Pictures folder, a per-pixel Python verify loop
dominating the routine's wall time on a busy machine, a
just-saved PNG transiently locked by Paint/antivirus, and
cp1252 console printing of check details. Each is fixed
generally in production code; these holdouts drive the
real harness/parser/verifier under those conditions with
unseen paths and images, and name failed checks.
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

from friday.motor import paint
from friday.motor.harness import main, run
from friday.motor.paint import (
    match_paint_command, render_strokes_png, verify_png)
from friday.motor.drawing import drawing_plan


def _failed(evidence):
    return [row for row in evidence["checks"] if not row["ok"]]


def test_harness_saves_where_asked_under_spaced_path(tmp_path):
    out = tmp_path / "for wind" / "motor evidence ✓"
    evidence = run(out)
    assert evidence["failed"] == 0, (
        f"failed checks: {_failed(evidence)}")
    saved = Path(evidence["paint_result"]["saved_path"])
    assert saved.resolve().parent == out.resolve()
    assert saved.is_file() and saved.stat().st_size > 0
    # The timing bound is on routine CPU time, isolated
    # from machine load; wall time is reported, not gated.
    timing = [row for row in evidence["checks"]
              if row["name"] == "paint routine cpu time"]
    assert len(timing) == 1 and timing[0]["ok"], timing
    assert "cpu" in timing[0]["detail"]
    assert "wall" in timing[0]["detail"]


def test_save_path_parsing_spaced_and_quoted():
    cases = [
        (r'Open Paint and draw a house, save as '
         r'"C:\Users\First Last\Pictures\my house.png"',
         r"C:\Users\First Last\Pictures\my house.png"),
        (r"Open Paint and draw a star, save as "
         r"'C:\Users\First Last\star.png'",
         r"C:\Users\First Last\star.png"),
        # Unquoted, path-like, running to end of command.
        (r"Open Paint and draw a heart, save as "
         r"C:\Users\First Last\heart.png",
         r"C:\Users\First Last\heart.png"),
        (r"Open Paint and draw a house and a smiley, write "
         r'JARVIS, save as "D:\for wind\house-smiley.png"',
         r"D:\for wind\house-smiley.png"),
        # Plain unquoted path still parses, subject/text kept.
        ("Open Paint and draw a circle, write HI, save as "
         "/tmp/plain/circle.png",
         "/tmp/plain/circle.png"),
    ]
    for text, expected in cases:
        cmd = match_paint_command(text)
        assert cmd is not None, text
        assert cmd.save_path == expected, (text, cmd)
    cmd = match_paint_command(cases[3][0])
    assert cmd.subject == "house and smiley"
    assert cmd.text == "JARVIS"


def test_verify_png_exact_ink_bbox_and_families(tmp_path):
    from PIL import Image
    path = tmp_path / "known.png"
    img = Image.new("RGB", (100, 80), (255, 255, 255))
    for x in range(10, 30):
        for y in range(5, 15):
            img.putpixel((x, y), (237, 28, 36))   # red block
    img.putpixel((90, 70), (0, 0, 0))             # black dot
    img.putpixel((50, 40), (246, 246, 246))       # near-white
    img.save(path, "PNG")
    pixels = verify_png(path, expect_colors=["red", "black"])
    assert pixels["ok"], pixels
    assert pixels["ink_pixels"] == 20 * 10 + 1
    assert pixels["ink_bbox"] == [10, 5, 90, 70]
    assert pixels["ink_fraction"] == round(201 / 8000, 5)
    assert "red" in pixels["color_families"]
    missing = verify_png(path, expect_colors=["green"])
    assert not missing["ok"]
    assert missing["missing_colors"] == ["green"]


def test_verify_png_many_colours_fallback_agrees(
        tmp_path, monkeypatch):
    plan = drawing_plan("house and smiley", text="JARVIS")
    path = render_strokes_png(plan.strokes,
                              tmp_path / "scene.png")
    fast = verify_png(path, expect_colors=["red", "blue"])
    assert fast["ok"], fast
    # Force the sampled-iteration fallback used when an image
    # has more distinct colours than the histogram cap.
    monkeypatch.setattr(paint, "_VERIFY_MAX_COLORS", 2)
    sampled = verify_png(path, expect_colors=["red", "blue"])
    assert sampled["ok"], sampled
    assert sampled["ink_pixels"] == fast["ink_pixels"]
    assert sampled["ink_bbox"] == fast["ink_bbox"]
    assert sampled["color_families"] == fast["color_families"]


def test_verify_png_retries_transient_lock(
        tmp_path, monkeypatch):
    plan = drawing_plan("star")
    path = render_strokes_png(plan.strokes, tmp_path / "s.png")
    from PIL import Image
    real_open = Image.open
    attempts = {"n": 0}

    def flaky_open(*args, **kwargs):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise PermissionError(
                "WinError 32: file in use by another process")
        return real_open(*args, **kwargs)

    monkeypatch.setattr(Image, "open", flaky_open)
    monkeypatch.setattr(paint.time, "sleep", lambda s: None)
    pixels = verify_png(path)
    assert pixels["ok"], pixels
    assert attempts["n"] == 3


def test_harness_main_survives_cp1252_console(
        tmp_path, monkeypatch):
    # A check detail / output path outside cp1252 must not
    # turn the harness report into a UnicodeEncodeError.
    out = tmp_path / "evidence ✓"
    buffer = io.BytesIO()
    console = io.TextIOWrapper(buffer, encoding="cp1252",
                               errors="strict")
    monkeypatch.setattr(sys, "stdout", console)
    rc = main(["--out", str(out)])
    console.flush()
    assert rc == 0
    assert b"0 failed" in buffer.getvalue()

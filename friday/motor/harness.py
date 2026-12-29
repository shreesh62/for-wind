"""Motor-layer evidence harness (VM, simulated Paint).

    python -m friday.motor.harness --out <dir>

Runs the Paint routine end-to-end on the simulated surface
(parse -> discover -> select tool/colour/size -> multi-stroke
house+smiley -> text tool -> save PNG -> verify pixels),
telemetries every stroke, exercises abort mid-stroke and DPI
mapping, and writes evidence.json + the drawing PNG. The PNG
is a Pillow raster of the exact strokes sent, labelled
simulated -- not a Windows Paint capture. PC proof is T22 in
docs/motor-skill.md.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from friday.motor.coords import (
    logical_to_physical, physical_to_logical)
from friday.motor.drawing import drawing_plan
from friday.motor.executor import MotorExecutor, RecordingBackend
from friday.motor.paint import (
    SimulatedPaintSurface, match_paint_command, run_paint)
from friday.motor.plan import AbortToken
from friday.overlay.geometry import Monitor, Rect


def run(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    checks = []

    def check(name, ok, detail=""):
        checks.append({"name": name, "ok": ok is True,
                       "detail": str(detail)})
        return ok

    # Quote the save path: output folders contain spaces on
    # real machines, and an unquoted path must never silently
    # fall back to the default Pictures folder.
    cmd = match_paint_command(
        "Open Paint and draw a house and a smiley, write "
        f'JARVIS, save as "{out_dir / "house-smiley.png"}"')
    check("parse paint command", cmd is not None
          and cmd.subject == "house and smiley"
          and cmd.text == "JARVIS", cmd)
    plan = drawing_plan(cmd.subject, text=cmd.text)
    telem = plan.telemetry(scale_px=1200)
    check("drawing plan strokes", len(plan.strokes) >= 20,
          f"{len(plan.strokes)} strokes")
    check("telemetry finite", telem["total_length_px"] > 1000,
          telem["total_length_px"])

    surface = SimulatedPaintSurface()
    started = time.monotonic()
    cpu_started = time.process_time()
    result = run_paint(cmd, surface,
                       sleeper=lambda s: None,
                       clock=time.monotonic)
    elapsed = time.monotonic() - started
    cpu_elapsed = time.process_time() - cpu_started
    check("simulated paint routine", result.ok, result.error)
    saved = Path(result.saved_path) if result.saved_path \
        else None
    check("saved where asked",
          saved is not None and saved.is_file()
          and saved.resolve().parent == out_dir.resolve(),
          result.saved_path)
    check("pixel verification", result.pixels.get("ok"),
          result.pixels)
    check("tool/colour/size selected",
          any(s.startswith("tool=") for s in result.selections)
          and any(s.startswith("color=")
                  for s in result.selections),
          result.selections)
    check("button released", not surface.backend.buttons_held,
          surface.backend.buttons_held)
    # Whole-routine compute time (plan, discover, draw,
    # raster, pixel-verify), not first-action latency. The
    # bound is on CPU time, not wall time: this harness runs
    # inside installer suites on a busy machine (panel, OCR,
    # antivirus, earlier tests), and wall time there measures
    # the machine's load, not the routine -- overlay28's
    # resid_d run failed this test while it passed alone.
    # CPU time still trips if the routine itself does
    # unbounded work, and wall time stays in the detail.
    check("paint routine cpu time",
          cpu_elapsed < 5.0,
          f"{cpu_elapsed:.2f}s cpu, {elapsed:.2f}s wall "
          f"incl. raster")

    # Abort mid-stroke: button must come up, strokes stop.
    backend = RecordingBackend()
    token = AbortToken()
    seen = {"points": 0}

    def on_event(event):
        if event.get("kind") == "stroke_point":
            seen["points"] += 1
            if seen["points"] >= 25:
                token.abort("harness abort")
    abort_result = MotorExecutor(
        backend, canvas_rect=Rect(0, 0, 1200, 900),
        abort=token, on_event=on_event,
        sleeper=lambda s: None).execute(
            drawing_plan("house"))
    check("abort mid-stroke releases button",
          abort_result.aborted and not backend.buttons_held,
          abort_result.to_dict())

    # DPI round-trip on a 150% secondary monitor, negative origin.
    mon = Monitor(Rect(-1920, 0, 1920, 1080), scale=1.5,
                  name="left")
    logical = (640.0, 360.0)
    physical = logical_to_physical(logical, mon)
    back = physical_to_logical(physical, mon)
    check("DPI logical<->physical round-trip",
          abs(back[0] - logical[0]) < 1e-9
          and abs(back[1] - logical[1]) < 1e-9,
          f"{logical} -> {physical} -> {back}")

    evidence = {
        "simulated": True,
        "command": cmd.to_dict(),
        "plan": plan.summary(),
        "telemetry": telem,
        "paint_result": {
            "ok": result.ok, "saved_path": result.saved_path,
            "pixels": result.pixels,
            "selections": result.selections,
            "strokes_done": result.strokes_done,
            "text_route": result.text_route,
            "discovery": result.discovery,
            "evidence": result.evidence()},
        "abort": abort_result.to_dict(),
        "checks": checks,
        "passed": sum(1 for c in checks if c["ok"]),
        "failed": sum(1 for c in checks if not c["ok"]),
    }
    (out_dir / "evidence.json").write_text(
        json.dumps(evidence, indent=1), encoding="utf-8")
    return evidence


def _safe_print(text: str) -> None:
    """Print without dying on a legacy-encoded console (the
    overlay harness's pattern): on Windows cp1252, a check
    detail or output path carrying characters outside cp1252
    would raise UnicodeEncodeError and turn a reported
    failure into a harness crash."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) \
            or "utf-8"
        print(str(text).encode(encoding, "replace")
              .decode(encoding, "replace"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="friday.motor.harness")
    parser.add_argument("--out", default="motor-evidence")
    args = parser.parse_args(argv)
    evidence = run(Path(args.out))
    _safe_print(f"motor harness: {evidence['passed']} passed, "
                f"{evidence['failed']} failed; "
                f"evidence in {args.out}/evidence.json")
    for c in evidence["checks"]:
        _safe_print(("PASS " if c["ok"] else "FAIL ")
                    + c["name"]
                    + (f" -- {c['detail']}"
                       if c["detail"] else ""))
    return 0 if evidence["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

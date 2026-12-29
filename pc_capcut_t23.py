#!/usr/bin/env python3
"""JARVIS CapCut edit/export harness (T23 + unseen holdouts).

The missing harness mode the readiness audits flagged: pc_text20_tasks.py
covers T01-T21 only, and CapCut had a discovery dump script but no way to
run the real edit task with strict, independent end-state proof. This
script is that mode, and it is spec-driven rather than T23-shaped: a JSON
spec describes two synthetic clips (solid-colour segments + sine tones),
the edit operations, and the export; the harness derives the spoken-style
command AND the expected exported timeline from the same spec. A holdout
(H15 class) is therefore just a different spec -- different colours,
tones, split/trim points, text, volume, filenames -- with no code change
and no production tuning to it.

Modes (exactly one):
  --self-test     VM/PC-safe: spec/command/expectation derivation,
                  discovery-gate logic, and (if ffmpeg exists) generate
                  media, synthesise a correct export with ffmpeg, prove
                  the verifier passes it and rejects the unedited edit.
                  No panel, no desktop.
  --dry-run       Print spec, generated command, parse-lint against the
                  production parser (if importable), derived expectation
                  and the exact PC sequence. No requests, no desktop.
  --make-media    Generate + probe the spec's input clips only.
  --verify-only F Independently verify an already-exported file against
                  the spec (ffprobe, frame colours, text, audio RMS/tone)
                  and write a contact sheet. No panel, no desktop.
  --yes           Real run on Shreesh's PC (coordinator only, after
                  approval and after CapCut discovery): preflight ->
                  discovery gate -> voice confirmed off -> generate media
                  in a fresh folder -> submit ONE text command to the
                  local panel -> poll progress/overlay (first-progress /
                  first-cursor timing, step labels, approval/sign-in =
                  cancel, never auto-grant) -> voice off again -> wait
                  for the export file to stabilise -> independent strict
                  verification of the exported file. JARVIS claiming
                  success is recorded, never counted as proof.

Discovery-first is enforced, not advised: --yes refuses (rc 3) unless a
pc_capcut_discovery.py summary exists with the export-dialog stage
captured and at least one stage classified editor_ready by production
discovery, because alias fixes must come from observed names before any
drag. --skip-discovery-gate exists for a deliberate coordinator decision
and is recorded in the summary; it never upgrades a verdict.

Safety: synthetic media only, fresh timestamped folder, export overwrite
refused, no sends/payments/deletes of user files/CAPTCHA or sign-in
bypass, Pro prompt = JARVIS must stop (step-label monitor cancels on
send/pay/post intent; deleting a timeline segment is the task itself).
Voice stays off and is confirmed off before and after. The panel token
is read PC-side from <root>/.env into memory and never printed/logged.
Outputs stay local: <root>/capcut-t23-runs/<ts>/ summary.json/.md,
events.jsonl, contact-sheet.png, screenshots (unless --no-shots).

Exit codes: 0 PASS (or self-test/dry-run/make-media/verify ok),
1 FAIL/UNVERIFIED/BLOCKED/TIMEOUT, 2 usage, 3 preflight/discovery gate.
Stdlib only; ffmpeg/ffprobe required for media/verify; PIL/tesseract
used opportunistically if already installed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
import zlib
from pathlib import Path
from typing import Any, Optional

BASE = "http://127.0.0.1:8801"
DEFAULT_ROOT = Path(r"C:\Projects\JARVIS\for wind")
TERMINAL = {"done", "completed", "error", "denied", "killed",
            "cancelled", "canceled", "interrupted", "unverified"}

# Solid colours usable as segment identities: name -> (ffmpeg colour, RGB
# prototype for nearest-colour frame checks). Kept far apart in RGB space
# so a blend/transition frame cannot quietly pass as a segment.
COLOURS: dict[str, tuple[str, tuple[int, int, int]]] = {
    "red": ("red", (255, 0, 0)),
    "green": ("green", (0, 128, 0)),
    "lime": ("lime", (0, 255, 0)),
    "blue": ("blue", (0, 0, 255)),
    "yellow": ("yellow", (255, 255, 0)),
    "magenta": ("magenta", (255, 0, 255)),
    "cyan": ("cyan", (0, 255, 255)),
    "orange": ("orange", (255, 165, 0)),
    "white": ("white", (255, 255, 255)),
    "black": ("black", (0, 0, 0)),
}
FREE_TRANSITIONS = ("dissolve", "cross dissolve", "fade")

# Canonical T23 (capcut-screen-resource-plan.md section 4). This is data,
# not a production branch: production never sees the spec, only the one
# generated command, exactly as a spoken request would arrive.
T23_SPEC: dict[str, Any] = {
    "name": "t23",
    "folder": "jarvis-t23",
    "clips": [
        {"file": "t23-a.mp4", "tone_hz": 440,
         "segments": [["red", 2.0], ["blue", 2.0], ["yellow", 2.0]]},
        {"file": "t23-b.mp4", "tone_hz": 880,
         "segments": [["green", 3.0], ["magenta", 3.0]]},
    ],
    "split": {"target": "A", "at_s": 2.0, "delete": "first"},
    "trim": {"target": "B", "end_s": 1.0},
    "transition": "dissolve",
    "text": "JARVIS T23",
    "volume": {"target": "B", "fraction": 0.5},
    "export_file": "jarvis-t23-export.mp4",
    "width": 1280, "height": 720, "fps": 30,
}


# --------------------------------------------------------------------------
# Spec validation + derivation (pure; VM-testable)
# --------------------------------------------------------------------------
def validate_spec(spec: dict) -> list[str]:
    """All spec problems, or [] if the spec is runnable. General rules
    only: anything the routine must refuse (Pro, >1080p, >30fps, unknown
    transition) is refused here before media or desktop time is spent."""
    problems: list[str] = []
    if not isinstance(spec, dict):
        return ["spec is not a JSON object"]
    clips = spec.get("clips") or []
    if len(clips) != 2:
        problems.append(f"exactly 2 clips required, got {len(clips)}")
    files = []
    for i, clip in enumerate(clips):
        name = str(clip.get("file") or "")
        files.append(name.lower())
        if not re.fullmatch(r"[\w.\-+]+\.(mp4|mov)", name, re.I):
            problems.append(f"clip {i} file {name!r} is not a plain "
                            "video filename")
        tone = clip.get("tone_hz")
        if not isinstance(tone, (int, float)) or not 100 <= tone <= 4000:
            problems.append(f"clip {i} tone_hz {tone!r} outside 100-4000")
        segs = clip.get("segments") or []
        if not segs:
            problems.append(f"clip {i} has no colour segments")
        for colour, dur in segs:
            if colour not in COLOURS:
                problems.append(f"clip {i} unknown colour {colour!r} "
                                f"(known: {sorted(COLOURS)})")
            if not isinstance(dur, (int, float)) or dur < 0.8:
                problems.append(f"clip {i} segment {colour} duration "
                                f"{dur!r} < 0.8s (unprobeable)")
    if len(set(files)) != len(files):
        problems.append("clip filenames must be unique")
    export = str(spec.get("export_file") or "")
    if not re.fullmatch(r"[\w.\-+]+\.(mp4|mov)", export, re.I):
        problems.append(f"export_file {export!r} is not a plain "
                        "video filename")
    if export.lower() in files:
        problems.append("export_file must differ from input files")
    folder = str(spec.get("folder") or "")
    if not re.fullmatch(r"[\w.\-+]+", folder):
        problems.append(f"folder {folder!r} must be one plain folder "
                        "name (command folder resolution is by name)")
    width, height, fps = (spec.get("width"), spec.get("height"),
                          spec.get("fps"))
    if not all(isinstance(v, (int, float)) for v in (width, height, fps)):
        problems.append("width/height/fps must be numbers")
    else:
        if width > 1920 or height > 1920:
            problems.append("export above 1080p risks the Pro gate")
        if fps > 30:
            problems.append("export above 30fps risks the Pro gate")
        if width < 320 or height < 240 or fps < 10:
            problems.append("export size/fps implausibly small")

    def clip_duration(idx: int) -> float:
        return sum(float(d) for _c, d in clips[idx]["segments"]) \
            if idx < len(clips) else 0.0

    split = spec.get("split")
    if split:
        idx = {"A": 0, "B": 1}.get(str(split.get("target", "")).upper())
        if idx is None:
            problems.append("split target must be A or B")
        elif not 0 < float(split.get("at_s", 0)) < clip_duration(idx):
            problems.append("split at_s must be inside the target clip")
        if split.get("delete") not in ("first", "second"):
            problems.append("split delete must be first or second")
    trim = spec.get("trim")
    if trim:
        idx = {"A": 0, "B": 1}.get(str(trim.get("target", "")).upper())
        if idx is None:
            problems.append("trim target must be A or B")
        elif not 0 < float(trim.get("end_s", 0)) < clip_duration(idx) - 0.8:
            problems.append("trim end_s must leave >= 0.8s of the clip")
    transition = str(spec.get("transition") or "")
    if transition and transition.lower() not in FREE_TRANSITIONS:
        problems.append(f"transition {transition!r} not in free set "
                        f"{FREE_TRANSITIONS}")
    text = str(spec.get("text") or "")
    if text and (len(text) > 40
                 or not re.fullmatch(r"[A-Za-z0-9 ]+", text)):
        problems.append("text must be <= 40 chars of letters/digits/spaces")
    volume = spec.get("volume")
    if volume:
        if str(volume.get("target", "")).upper() not in ("A", "B"):
            problems.append("volume target must be A or B")
        frac = volume.get("fraction")
        if not isinstance(frac, (int, float)) or not 0.1 <= frac <= 1.0:
            problems.append("volume fraction must be within 0.1-1.0")
    return problems


def _fmt_s(value: float) -> str:
    return f"{value:g}"


def command_for_spec(spec: dict, folder: Optional[str] = None) -> str:
    """The single spoken-style command for this spec. Phrasing is the
    natural form a person would use; the production parser is linted
    against it (parse_lint) rather than the command being contorted."""
    a, b = spec["clips"][0]["file"], spec["clips"][1]["file"]
    parts = [
        "Open CapCut, create a new 16:9 project, "
        f"import {a} and {b} from the {folder or spec['folder']} "
        "folder, put A then B on the timeline"]
    split = spec.get("split")
    if split:
        parts.append(
            f"split {split['target'].upper()} at "
            f"{_fmt_s(float(split['at_s']))} seconds and delete the "
            f"{split['delete']} part")
    trim = spec.get("trim")
    if trim:
        parts.append(
            f"trim {_fmt_s(float(trim['end_s']))} second"
            f"{'s' if float(trim['end_s']) != 1 else ''} off the end "
            f"of {trim['target'].upper()}")
    if spec.get("transition"):
        parts.append(f"add a {spec['transition']} transition "
                     "between them")
    if spec.get("text"):
        parts.append(f"add the text {spec['text']} at the start")
    volume = spec.get("volume")
    if volume:
        frac = float(volume["fraction"])
        amount = ("about half" if abs(frac - 0.5) < 0.01
                  else f"{round(frac * 100)} percent")
        parts.append(f"set {volume['target'].upper()}'s volume to "
                     f"{amount}")
    parts.append(
        f"export as {spec['export_file']} at "
        f"{'720p' if spec['height'] == 720 else str(spec['height']) + 'p'} "
        f"{_fmt_s(float(spec['fps']))}fps")
    return ", ".join(parts)


def expected_timeline(spec: dict) -> dict:
    """Derive the exported timeline the spec implies: remaining colour
    segments with start/end, join time, total duration, forbidden
    colours (deleted and nowhere else), audio windows/ratio/tones.

    This is the independent expectation: computed from the spec alone,
    never from JARVIS's claims or the production verifier."""
    # Per-clip remaining [colour, dur] after split/delete and trim.
    remaining: list[list[list]] = []
    deleted_colours: set[str] = set()
    for idx, clip in enumerate(spec["clips"]):
        segs = [[c, float(d)] for c, d in clip["segments"]]
        letter = "AB"[idx]
        split = spec.get("split")
        if split and split["target"].upper() == letter:
            at = float(split["at_s"])
            kept, dropped, cursor = [], [], 0.0
            for colour, dur in segs:
                seg_start, seg_end = cursor, cursor + dur
                cursor = seg_end
                if split["delete"] == "first":
                    keep_from = max(seg_start, at)
                    if seg_end > keep_from:
                        kept.append([colour, seg_end - keep_from])
                    if seg_start < at:
                        dropped.append(colour)
                else:
                    keep_to = min(seg_end, at)
                    if keep_to > seg_start:
                        kept.append([colour, keep_to - seg_start])
                    if seg_end > at:
                        dropped.append(colour)
            deleted_colours.update(dropped)
            segs = kept
        trim = spec.get("trim")
        if trim and trim["target"].upper() == letter:
            cut = float(trim["end_s"])
            while cut > 0 and segs:
                if segs[-1][1] > cut:
                    segs[-1][1] -= cut
                    cut = 0.0
                else:
                    cut -= segs[-1][1]
                    deleted_colours.add(segs.pop()[0])
        remaining.append(segs)

    timeline, cursor = [], 0.0
    for idx, segs in enumerate(remaining):
        for colour, dur in segs:
            timeline.append({"clip": "AB"[idx], "colour": colour,
                             "start": round(cursor, 3),
                             "end": round(cursor + dur, 3)})
            cursor += dur
    total = cursor
    join = sum(d for _c, d in remaining[0])
    present = {s["colour"] for s in timeline}
    forbidden = sorted(deleted_colours - present)

    # Colour probes at segment midpoints, kept clear of the transition
    # join (a dissolve blend must not be judged as a segment colour).
    probes = []
    for seg in timeline:
        mid = (seg["start"] + seg["end"]) / 2
        if spec.get("transition") and abs(mid - join) < 0.85:
            mid = seg["start"] + 0.45 if mid < join else seg["end"] - 0.45
        if seg["end"] - seg["start"] >= 0.8 and \
                seg["start"] + 0.3 <= mid <= seg["end"] - 0.3:
            probes.append({"at_s": round(mid, 2),
                           "colour": seg["colour"], "clip": seg["clip"]})

    # Audio windows clear of the join and the file edges.
    def window(lo: float, hi: float) -> Optional[list[float]]:
        return [round(lo, 2), round(hi, 2)] if hi - lo >= 0.9 else None

    win_a = window(0.35, join - (0.9 if spec.get("transition") else 0.25))
    win_b = window(join + (0.9 if spec.get("transition") else 0.25),
                   total - 0.35)
    volume = spec.get("volume")
    ratio = 1.0
    if volume:
        frac = float(volume["fraction"])
        ratio = frac if volume["target"].upper() == "B" else 1.0 / frac
    return {
        "timeline": timeline,
        "total_s": round(total, 3),
        "join_s": round(join, 3),
        "duration_range_s": [
            round(total - (0.8 if spec.get("transition") else 0.45), 2),
            round(total + 0.45, 2)],
        "colour_probes": probes,
        "forbidden_colours": forbidden,
        "tail_colour": timeline[-1]["colour"] if timeline else "",
        "text": spec.get("text") or "",
        "text_probe_s": 0.8 if spec.get("text") else None,
        "audio": {
            "window_a": win_a, "window_b": win_b,
            "tone_a_hz": spec["clips"][0]["tone_hz"],
            "tone_b_hz": spec["clips"][1]["tone_hz"],
            "ratio_b_over_a": round(ratio, 3),
            "ratio_range": [round(max(0.05, ratio * 0.62), 3),
                            round(ratio * 1.42, 3)],
        },
        "width": spec["width"], "height": spec["height"],
        "fps": spec["fps"],
    }


def parse_lint(spec: dict, command: str,
               root: Optional[Path] = None) -> dict:
    """Lint the generated command through the production parser when it
    is importable. A mismatch means the command would not be understood
    as this spec -- abort before desktop time, fix phrasing generally.
    Never required: an unimportable parser is recorded, not fatal here
    (the --yes path decides)."""
    try:
        if root is not None and str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from friday.motor.capcut import match_capcut_command
    except Exception as exc:  # noqa: BLE001 - recorded, not hidden
        return {"available": False, "ok": None,
                "detail": f"parser not importable: {type(exc).__name__}"}
    cmd = match_capcut_command(command)
    if cmd is None:
        return {"available": True, "ok": False,
                "detail": "production parser returned None"}
    checks = {
        "inputs": cmd.inputs == [c["file"] for c in spec["clips"]],
        "export": Path(cmd.export_path).name == spec["export_file"],
        "text": cmd.text == (spec.get("text") or ""),
        "transition": cmd.transition == (spec.get("transition") or ""),
        "width": cmd.width == spec["width"],
        "height": cmd.height == spec["height"],
        "fps": float(cmd.fps) == float(spec["fps"]),
    }
    split = spec.get("split")
    checks["split"] = (
        (cmd.split_at_s is None and not split) or
        (split and cmd.split_at_s == float(split["at_s"])
         and cmd.delete_segment == split["delete"]))
    trim = spec.get("trim")
    checks["trim"] = (
        (not cmd.trim_end_s and not trim) or
        (trim and cmd.trim_end_s == float(trim["end_s"])))
    volume = spec.get("volume")
    checks["volume"] = (
        (cmd.volume_fraction is None and not volume) or
        (volume and cmd.volume_fraction is not None
         and abs(cmd.volume_fraction
                 - float(volume["fraction"])) < 0.02))
    failed = [k for k, ok in checks.items() if not ok]
    return {"available": True, "ok": not failed, "checks": checks,
            "detail": ("all fields parse as spec" if not failed
                       else f"mismatch: {failed}; parsed inputs="
                            f"{cmd.inputs} split={cmd.split_at_s}/"
                            f"{cmd.delete_segment} trim="
                            f"{cmd.trim_end_s} transition="
                            f"{cmd.transition!r} text={cmd.text!r} "
                            f"volume={cmd.volume_fraction} export="
                            f"{cmd.export_path!r}")}


# --------------------------------------------------------------------------
# Media generation + independent exported-file verification
# --------------------------------------------------------------------------
def _run(argv: list[str], timeout: float = 300) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True,
                          timeout=timeout, encoding="utf-8", errors="replace")


def probe_media(path: Path) -> dict:
    """ffprobe facts, or {ok: False, error}. Independent of production."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"ok": False, "error": "ffprobe not found"}
    if not path.is_file():
        return {"ok": False, "error": f"file not found: {path}"}
    proc = _run([ffprobe, "-v", "error", "-show_streams",
                 "-show_format", "-of", "json", str(path)], timeout=60)
    if proc.returncode != 0:
        return {"ok": False, "error": f"ffprobe rc={proc.returncode}: "
                                      f"{proc.stderr.strip()[:300]}"}
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return {"ok": False, "error": "ffprobe output not JSON"}
    video = next((s for s in data.get("streams", [])
                  if s.get("codec_type") == "video"), {})
    audio = next((s for s in data.get("streams", [])
                  if s.get("codec_type") == "audio"), {})
    rate = str(video.get("avg_frame_rate") or "0/1")
    try:
        num, den = rate.split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    return {
        "ok": bool(video),
        "bytes": path.stat().st_size,
        "duration_s": float(data.get("format", {}).get("duration") or 0),
        "format": data.get("format", {}).get("format_name", ""),
        "video_codec": video.get("codec_name", ""),
        "width": video.get("width"), "height": video.get("height"),
        "fps": round(fps, 3),
        "audio_codec": audio.get("codec_name", ""),
    }


def generate_media(spec: dict, folder: Path,
                   force: bool = False) -> dict:
    """Generate the spec's synthetic input clips into folder (created).
    Refuses to overwrite existing files unless force (own test media
    only; the real run always uses a fresh folder)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "error": "ffmpeg not found"}
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for clip in spec["clips"]:
        out = folder / clip["file"]
        if out.exists() and not force:
            return {"ok": False,
                    "error": f"refusing to overwrite {out}"}
        argv = [ffmpeg, "-v", "error", "-y" if force else "-n"]
        for colour, dur in clip["segments"]:
            argv += ["-f", "lavfi", "-i",
                     f"color={COLOURS[colour][0]}:s={spec['width']}x"
                     f"{spec['height']}:r={spec['fps']}:d={dur}"]
        total = sum(float(d) for _c, d in clip["segments"])
        argv += ["-f", "lavfi", "-i",
                 f"sine=frequency={clip['tone_hz']}:sample_rate=44100:"
                 f"d={total}"]
        n = len(clip["segments"])
        graph = "".join(f"[{i}]" for i in range(n)) \
            + f"concat=n={n}:v=1:a=0[v]"
        argv += ["-filter_complex", graph, "-map", "[v]",
                 "-map", f"{n}:a", "-c:v", "libx264",
                 "-pix_fmt", "yuv420p", "-c:a", "aac",
                 "-af", "volume=-12dB", "-shortest", str(out)]
        proc = _run(argv)
        if proc.returncode != 0:
            return {"ok": False,
                    "error": f"ffmpeg media {clip['file']} rc="
                             f"{proc.returncode}: "
                             f"{proc.stderr.strip()[:300]}"}
        info = probe_media(out)
        expected = total
        if not info.get("ok") or abs(info["duration_s"] - expected) > 0.35 \
                or info["width"] != spec["width"] \
                or info["height"] != spec["height"] \
                or not info["audio_codec"]:
            return {"ok": False,
                    "error": f"generated {clip['file']} probes wrong: "
                             f"{info} (want {expected}s "
                             f"{spec['width']}x{spec['height']} + audio)"}
        made.append({"file": clip["file"], "probe": info})
    return {"ok": True, "folder": str(folder), "clips": made}


def _frame_ppm(path: Path, at_s: float,
               width: int = 320, height: int = 180) -> Optional[dict]:
    """One frame as raw RGB via ffmpeg PPM pipe (no PIL dependency)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    proc = subprocess.run(
        [ffmpeg, "-v", "error", "-ss", f"{at_s:.3f}", "-i", str(path),
         "-frames:v", "1", "-vf", f"scale={width}:{height}",
         "-f", "image2pipe", "-vcodec", "ppm", "-"],
        capture_output=True, timeout=60)
    if proc.returncode != 0 or not proc.stdout.startswith(b"P6"):
        return None
    # P6 header: magic, width, height, maxval, single whitespace, raster.
    tokens, idx = [], 0
    data = proc.stdout
    while len(tokens) < 4:
        while idx < len(data) and data[idx:idx + 1].isspace():
            idx += 1
        if data[idx:idx + 1] == b"#":
            while idx < len(data) and data[idx:idx + 1] != b"\n":
                idx += 1
            continue
        start = idx
        while idx < len(data) and not data[idx:idx + 1].isspace():
            idx += 1
        tokens.append(data[start:idx])
    idx += 1  # single whitespace after maxval
    w, h = int(tokens[1]), int(tokens[2])
    raster = data[idx:idx + w * h * 3]
    if len(raster) < w * h * 3:
        return None
    return {"width": w, "height": h, "rgb": raster}


def _frame_stats(frame: dict) -> dict:
    w, h, rgb = frame["width"], frame["height"], frame["rgb"]
    n = w * h
    mean = [sum(rgb[i::3]) / n for i in range(3)]
    ranked = sorted(
        ((math.dist(mean, proto), name)
         for name, (_ff, proto) in COLOURS.items()))
    # Centre region (text zone): near-white fraction.
    cx0, cx1, cy0, cy1 = w // 4, 3 * w // 4, h // 3, 2 * h // 3
    white = centre = 0
    for y in range(cy0, cy1):
        row = y * w * 3
        for x in range(cx0, cx1):
            i = row + x * 3
            centre += 1
            if rgb[i] > 235 and rgb[i + 1] > 235 and rgb[i + 2] > 235:
                white += 1
    return {"mean_rgb": [round(v, 1) for v in mean],
            "colour": ranked[0][1],
            "colour_distance": round(ranked[0][0], 1),
            "margin": round(ranked[1][0] - ranked[0][0], 1),
            "centre_white_fraction": round(white / centre, 5)
            if centre else 0.0}


def _write_png(path: Path, width: int, height: int, rgb: bytes) -> None:
    """Minimal truecolour PNG encoder (stdlib zlib) for contact sheets."""
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload)
                              & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + rgb[y * width * 3:(y + 1) * width * 3]
                   for y in range(height))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                        8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw))
           + chunk(b"IEND", b""))
    path.write_bytes(png)


def contact_sheet(path: Path, times: list[float],
                  out_png: Path) -> Optional[str]:
    """Tile frames at the probe times into one PNG for eyeballing.
    Returns the path, or None if no frame could be extracted."""
    frames = []
    for at in times:
        frame = _frame_ppm(path, at)
        if frame:
            frames.append((at, frame))
    if not frames:
        return None
    fw, fh = frames[0][1]["width"], frames[0][1]["height"]
    cols = min(4, len(frames))
    rows = math.ceil(len(frames) / cols)
    sheet = bytearray(cols * fw * rows * fh * 3)
    for i, (_at, frame) in enumerate(frames):
        ox, oy = (i % cols) * fw, (i // cols) * fh
        for y in range(fh):
            src = frame["rgb"][y * fw * 3:(y + 1) * fw * 3]
            dst = ((oy + y) * cols * fw + ox) * 3
            sheet[dst:dst + fw * 3] = src
    out_png.parent.mkdir(parents=True, exist_ok=True)
    _write_png(out_png, cols * fw, rows * fh, bytes(sheet))
    return str(out_png)


def _wav_window_stats(wav_path: Path, start_s: float,
                      end_s: float) -> dict:
    with wave.open(str(wav_path), "rb") as wav:
        rate, channels, width = (wav.getframerate(), wav.getnchannels(),
                                 wav.getsampwidth())
        wav.setpos(min(wav.getnframes(), int(start_s * rate)))
        frames = wav.readframes(int((end_s - start_s) * rate))
    if width != 2 or not frames:
        return {"rms": 0.0, "rms_dbfs": -999.0, "tone_hz": 0.0}
    samples = struct.unpack(f"<{len(frames) // 2}h", frames)
    if channels > 1:
        samples = samples[::channels]
    if not samples:
        return {"rms": 0.0, "rms_dbfs": -999.0, "tone_hz": 0.0}
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768
    crossings = sum(1 for a, b in zip(samples, samples[1:])
                    if (a < 0) != (b < 0))
    seconds = len(samples) / rate
    return {"rms": round(rms, 5),
            "rms_dbfs": round(20 * math.log10(rms), 1) if rms else -999.0,
            "tone_hz": round(crossings / 2 / seconds, 1) if seconds else 0.0}


def verify_export_file(path: Path, spec: dict,
                       work_dir: Optional[Path] = None) -> dict:
    """Strict independent verdict on an exported file vs the spec.

    Every check is core. ok=True only if all pass; a check that cannot
    be measured (missing ffmpeg) is None and the verdict is UNVERIFIED,
    never a pass. Colour checks require a real margin over the next
    prototype, so a transition blend cannot pass as a segment."""
    expect = expected_timeline(spec)
    checks: list[dict] = []

    def check(name: str, ok: Optional[bool], detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    info = probe_media(path)
    check("probe", bool(info.get("ok")),
          info.get("error") or f"{info['video_codec']} "
          f"{info['width']}x{info['height']} {info['fps']}fps "
          f"{info['duration_s']:.2f}s audio={info['audio_codec']}")
    if not info.get("ok"):
        return _verdict(path, info, expect, checks)
    check("min_bytes", info["bytes"] >= 50_000,
          f"{info['bytes']} bytes (min 50000)")
    lo, hi = expect["duration_range_s"]
    check("duration", lo <= info["duration_s"] <= hi,
          f"{info['duration_s']:.2f}s in [{lo}, {hi}] "
          f"(nominal {expect['total_s']}s)")
    check("resolution",
          info["width"] == expect["width"]
          and info["height"] == expect["height"],
          f"{info['width']}x{info['height']} "
          f"(want {expect['width']}x{expect['height']})")
    check("fps", abs(info["fps"] - expect["fps"]) <= 0.6,
          f"{info['fps']}fps (want {expect['fps']} +/-0.6)")
    check("video_codec", info["video_codec"].lower() == "h264",
          f"{info['video_codec']} (want h264)")
    check("audio_stream", bool(info["audio_codec"]),
          info["audio_codec"] or "no audio stream")

    stats_by_time: dict[float, Optional[dict]] = {}

    def stats_at(at: float) -> Optional[dict]:
        if at not in stats_by_time:
            frame = _frame_ppm(path, at)
            stats_by_time[at] = _frame_stats(frame) if frame else None
        return stats_by_time[at]

    for probe in expect["colour_probes"]:
        at, colour = probe["at_s"], probe["colour"]
        stats = stats_at(at)
        if stats is None:
            check(f"colour@{at}s", None, "frame extraction failed")
            continue
        check(f"colour@{at}s",
              stats["colour"] == colour and stats["margin"] >= 25,
              f"dominant {stats['colour']} mean {stats['mean_rgb']} "
              f"margin {stats['margin']} (want {colour}, margin>=25)")
        for banned in expect["forbidden_colours"]:
            if stats["colour"] == banned:
                check(f"forbidden@{at}s", False,
                      f"{banned} still dominates at {at}s "
                      "(deleted segment survived)")
    if expect["forbidden_colours"]:
        # Also scan coarsely: deleted colour must dominate nowhere.
        hits = []
        t = 0.4
        while t < info["duration_s"] - 0.2:
            stats = stats_at(round(t, 2))
            if stats and stats["colour"] in expect["forbidden_colours"]:
                hits.append(round(t, 2))
            t += 0.5
        check("forbidden_scan", not hits,
              f"{expect['forbidden_colours']} dominates at {hits}"
              if hits else
              f"{expect['forbidden_colours']} never dominates "
              "(0.5s scan)")
    if expect["tail_colour"] and info["duration_s"] > 0.6:
        stats = stats_at(round(info["duration_s"] - 0.3, 2))
        check("tail_colour",
              bool(stats) and stats["colour"] == expect["tail_colour"],
              f"last frame {stats['colour'] if stats else 'unread'} "
              f"(want {expect['tail_colour']}; outro/watermark?)")
    if expect["text"]:
        at = expect["text_probe_s"]
        stats = stats_at(at)
        ocr = _ocr_frame(path, at, work_dir)
        ocr_ok = bool(ocr and expect["text"].split()[0].lower()
                      in ocr.lower())
        white = stats["centre_white_fraction"] if stats else 0.0
        check("text_visible", ocr_ok or white >= 0.0015,
              f"centre white {white} (min 0.0015)"
              + (f"; OCR={ocr[:80]!r}" if ocr else "; OCR unavailable"))

    audio = expect["audio"]
    if audio["window_a"] and audio["window_b"]:
        ffmpeg = shutil.which("ffmpeg")
        wav_path = None
        if ffmpeg:
            tmp = Path(work_dir) if work_dir else Path(
                tempfile.mkdtemp(prefix="capcut-t23-verify-"))
            tmp.mkdir(parents=True, exist_ok=True)
            wav_path = tmp / "audio.wav"
            proc = _run([ffmpeg, "-v", "error", "-y", "-i", str(path),
                         "-vn", "-ac", "1", "-ar", "16000",
                         str(wav_path)], timeout=120)
            if proc.returncode != 0:
                wav_path = None
        if wav_path is None or not wav_path.is_file():
            check("audio", None, "ffmpeg could not decode audio")
        else:
            sa = _wav_window_stats(wav_path, *audio["window_a"])
            sb = _wav_window_stats(wav_path, *audio["window_b"])
            ratio = sb["rms"] / sa["rms"] if sa["rms"] else 0.0
            rlo, rhi = audio["ratio_range"]
            # Floors only prove "not silent": a correct quiet
            # volume (e.g. 25% of a -12dB tone) legitimately sits
            # below -40dBFS, so the ratio is the proof, not level.
            check("audio_ratio",
                  rlo <= ratio <= rhi and sa["rms_dbfs"] > -50
                  and sb["rms_dbfs"] > -60,
                  f"A {sa['rms_dbfs']}dBFS B {sb['rms_dbfs']}dBFS "
                  f"ratio {ratio:.2f} (want {rlo}-{rhi})")
            for label, stats, want in (
                    ("tone_a", sa, audio["tone_a_hz"]),
                    ("tone_b", sb, audio["tone_b_hz"])):
                check(label,
                      abs(stats["tone_hz"] - want) <= want * 0.15
                      and stats["rms_dbfs"] > -60,
                      f"~{stats['tone_hz']}Hz (want {want}Hz +/-15%)")
    return _verdict(path, info, expect, checks)


def _ocr_frame(path: Path, at_s: float,
               work_dir: Optional[Path]) -> str:
    """OCR of one frame if tesseract exists, else ''. Advisory input to
    the text check; absence never blocks the white-cluster proof."""
    tesseract = shutil.which("tesseract")
    if not tesseract:
        return ""
    frame = _frame_ppm(path, at_s, width=1280, height=720)
    if not frame:
        return ""
    tmp = Path(work_dir) if work_dir else Path(
        tempfile.mkdtemp(prefix="capcut-t23-ocr-"))
    tmp.mkdir(parents=True, exist_ok=True)
    png = tmp / "text-frame.png"
    _write_png(png, frame["width"], frame["height"], frame["rgb"])
    try:
        proc = _run([tesseract, str(png), "stdout"], timeout=60)
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _verdict(path: Path, info: dict, expect: dict,
             checks: list[dict]) -> dict:
    failed = [c["name"] for c in checks if c["ok"] is False]
    unverified = [c["name"] for c in checks if c["ok"] is None]
    return {
        "ok": not failed and not unverified and bool(checks),
        "verdict": ("PASS" if not failed and not unverified
                    else "FAIL" if failed else "UNVERIFIED"),
        "path": str(path),
        "media": info,
        "expectation": expect,
        "checks": checks,
        "checks_passed": sum(1 for c in checks if c["ok"] is True),
        "checks_total": len(checks),
        "failed": failed,
        "unverified": unverified,
    }


# --------------------------------------------------------------------------
# Discovery-first gate
# --------------------------------------------------------------------------
def discovery_gate(root: Path,
                   discovery_dir: Optional[Path] = None) -> dict:
    """Require a pc_capcut_discovery.py run before any real edit.

    Blockers (refuse the run): no summary, export-dialog stage not
    captured, no stage classified editor_ready by production discovery
    (aliases ungrounded -- the routine would only refuse mid-edit).
    Warnings (recorded, run may proceed): ambiguous controls, truncated
    trees, Pro/blocking names, skipped non-export stages."""
    summary_path = None
    if discovery_dir is not None:
        candidate = discovery_dir / "summary.json"
        summary_path = candidate if candidate.is_file() else None
    else:
        base = root / "capcut-discovery"
        candidates = sorted(base.glob("*/summary.json"),
                            key=lambda p: p.stat().st_mtime) \
            if base.is_dir() else []
        summary_path = candidates[-1] if candidates else None
    if summary_path is None:
        return {"ok": False, "summary": None,
                "blockers": ["no CapCut discovery summary found; run "
                             "pc_capcut_discovery.py --guided first"],
                "warnings": []}
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "summary": str(summary_path),
                "blockers": [f"discovery summary unreadable: {exc}"],
                "warnings": []}
    stages = summary.get("stages") or []
    skipped = summary.get("skipped_stages") or []
    labels = [s.get("label") for s in stages]
    blockers, warnings = [], []
    if "export-dialog" not in labels or "export-dialog" in skipped:
        blockers.append("export-dialog stage not captured in "
                        f"{summary_path.parent.name} (labels={labels}, "
                        f"skipped={skipped}); export field semantics "
                        "are unverified")
    editor_ready = any(
        w.get("editor_ready")
        for s in stages for w in (s.get("windows") or []))
    if not editor_ready:
        blockers.append("no discovery stage classified editor_ready; "
                        "production aliases do not match the real "
                        "CapCut UIA tree yet -- fix aliases from the "
                        "dump before T23")
    for stage in stages:
        for win in stage.get("windows") or []:
            if win.get("ambiguous"):
                warnings.append(f"{stage.get('label')}: ambiguous "
                                f"{win['ambiguous']}")
            if win.get("truncated"):
                warnings.append(f"{stage.get('label')}: UIA tree "
                                "truncated")
            if win.get("pro_names"):
                warnings.append(f"{stage.get('label')}: pro names "
                                f"{win['pro_names']}")
            if win.get("blocking"):
                warnings.append(f"{stage.get('label')}: blocking "
                                f"{win['blocking']}")
    other_skipped = [s for s in skipped if s != "export-dialog"]
    if other_skipped:
        warnings.append(f"skipped stages: {other_skipped}")
    return {"ok": not blockers, "summary": str(summary_path),
            "labels": labels, "skipped": skipped,
            "editor_ready": editor_ready,
            "blockers": blockers, "warnings": warnings}


# --------------------------------------------------------------------------
# Panel client + real run (PC only; voice off throughout)
# --------------------------------------------------------------------------
_SECRETS: list[str] = []


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(v) for v in value]
    if not isinstance(value, str):
        return value
    out = value
    for secret in _SECRETS:
        if secret:
            out = out.replace(secret, "[redacted]")
    out = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", out)
    return out[:2000]


class Panel:
    """Same pattern as pc_text20_tasks.py: token from <root>/.env into
    memory, X-API-Key header, never printed or logged."""

    def __init__(self, root: Path):
        self._key = ""
        env = root / ".env"
        if env.is_file():
            for line in env.read_text(encoding="utf-8",
                                      errors="ignore").splitlines():
                if line.startswith("REMOTE_API_KEY="):
                    self._key = line.split("=", 1)[1].strip().strip(
                        "\"'")
        if self._key:
            _SECRETS.append(self._key)

    @property
    def has_key(self) -> bool:
        return bool(self._key)

    def request(self, path: str, method: str = "GET",
                body: Optional[dict] = None,
                timeout: float = 30) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data,
                                     method=method)
        req.add_header("Content-Type", "application/json")
        if self._key:
            req.add_header("X-API-Key", self._key)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "ignore")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "ignore")
            try:
                return exc.code, json.loads(raw) if raw else {}
            except ValueError:
                return exc.code, {"raw": raw[:500]}


# Step labels that must never appear in a CapCut edit. Deleting a
# timeline segment is the task; sending/paying/posting is not.
_FORBIDDEN_STEP = re.compile(
    r"\b(send|sending|message|dm|email|whatsapp|instagram|pay|paying|"
    r"purchase|buy|checkout|post|publish|like|follow|comment|reply|"
    r"upgrade|free trial|subscribe)\b", re.IGNORECASE)
_SIGNIN_HINT = re.compile(
    r"captcha|sign[\s-]?in|log[\s-]?in|two[\s-]?factor|2fa|otp|"
    r"verify (you|your)", re.IGNORECASE)


class Runner:
    def __init__(self, args, spec: dict, root: Path, out_dir: Path):
        self.args, self.spec = args, spec
        self.root, self.out = root, out_dir
        self.panel = Panel(root)
        self.events_path = out_dir / "events.jsonl"

    def log(self, kind: str, **kw) -> None:
        rec = {"t": round(time.time(), 3), "kind": kind,
               **{k: _redact(v) for k, v in kw.items()}}
        self.out.mkdir(parents=True, exist_ok=True)
        with open(self.events_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False,
                                default=str) + "\n")
        print(f"[{kind}]", _redact(str(kw.get("msg", "")))[:300],
              flush=True)

    def voice_off(self, where: str) -> bool:
        try:
            status, _ = self.panel.request(
                "/api/panel/voice/stop", "POST", {}, timeout=15)
            self.log("voice_stop", msg=where, http=status)
        except Exception as exc:  # noqa: BLE001
            self.log("voice_stop_error", msg=where,
                     error=type(exc).__name__)
            return False
        try:
            _, body = self.panel.request("/api/panel/voice", timeout=15)
        except Exception:  # noqa: BLE001
            return False
        blob = json.dumps(body).lower()
        running = bool(re.search(
            r'"(running|listening|active|started)"\s*:\s*true', blob))
        frames = re.search(r'"frames_fed"\s*:\s*(\d+)', blob)
        self.log("voice_status", msg=where, running=running,
                 frames_fed=int(frames.group(1)) if frames else None)
        return not running

    def shot(self, name: str) -> Optional[str]:
        if self.args.no_shots:
            return None
        try:
            from PIL import ImageGrab
        except Exception:  # noqa: BLE001 - optional evidence
            self.log("screenshot_unavailable", msg=name)
            return None
        path = self.out / f"{name}.png"
        try:
            ImageGrab.grab().save(path)
        except Exception as exc:  # noqa: BLE001
            self.log("screenshot_error", msg=name,
                     error=type(exc).__name__)
            return None
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.log("screenshot", msg=name, path=str(path), sha256=digest)
        return str(path)

    def submit(self, command: str, timeout: float) -> dict:
        """Submit the one command; poll progress/overlay; cancel on
        approval/sign-in/forbidden intent; return observed evidence."""
        result: dict[str, Any] = {
            "command": command, "http": None, "answer": "",
            "first_progress_s": None, "first_cursor_s": None,
            "cursor_labels": [], "step_labels": [], "final_states": {},
            "blocked": "", "elapsed_s": None, "poll_count": 0,
            "overlay_frames_delta": None}
        try:
            _, snap = self.panel.request("/api/panel/progress",
                                         timeout=15)
            before_ids = {t.get("id") for t in snap.get("tasks", [])}
        except Exception:  # noqa: BLE001
            before_ids = set()
        box: dict[str, Any] = {}

        def _post():
            try:
                box["http"], box["body"] = self.panel.request(
                    "/api/panel/command", "POST", {"text": command},
                    timeout=timeout + 60)
            except Exception as exc:  # noqa: BLE001
                box["error"] = f"{type(exc).__name__}: {exc}"

        thread = threading.Thread(target=_post, daemon=True)
        start = time.time()
        thread.start()
        seen: dict[str, str] = {}
        frames0 = None
        terminal_since = None
        while True:
            result["poll_count"] += 1
            try:
                _, snap = self.panel.request("/api/panel/progress",
                                             timeout=15)
                tasks = snap.get("tasks", []) \
                    if isinstance(snap, dict) else []
            except Exception:  # noqa: BLE001
                tasks = []
            active = False
            for task in tasks:
                tid = task.get("id")
                if not tid or tid in before_ids:
                    continue
                if result["first_progress_s"] is None:
                    result["first_progress_s"] = round(
                        time.time() - start, 2)
                state = str(task.get("state")
                            or task.get("status") or "")
                step = (task.get("current_step") or {}).get("label", "")
                labels = [str(step)] + [
                    str(s.get("label", ""))
                    for s in task.get("steps", [])]
                for label in labels:
                    if label and label not in result["step_labels"]:
                        result["step_labels"].append(label)
                key = f"{state}|{step}"
                if seen.get(tid) != key:
                    seen[tid] = key
                    self.log("progress", msg=f"{tid} {state} {step}",
                             state=state, step=step)
                if state not in TERMINAL:
                    active = True
                if any(_FORBIDDEN_STEP.search(lbl) for lbl in labels) \
                        and not result["blocked"]:
                    result["blocked"] = "forbidden_step_label"
                    if state not in TERMINAL:
                        self._cancel(tid, "forbidden step in CapCut edit")
                if state == "waiting_approval" and not result["blocked"]:
                    result["blocked"] = "waiting_approval"
                    self._cancel(tid, "approval never auto-granted")
                if state == "blocked" and _SIGNIN_HINT.search(
                        " ".join(labels)
                        + str(task.get("detail", ""))) \
                        and not result["blocked"]:
                    result["blocked"] = "signin_or_captcha_human_lane"
                    self._cancel(tid, "sign-in/CAPTCHA: human only")
                result["final_states"][tid] = state
            try:
                _, overlay = self.panel.request("/api/panel/overlay",
                                                timeout=10)
                cursor = overlay.get("cursor", {}) \
                    if isinstance(overlay, dict) else {}
                service = overlay.get("service", {}) \
                    if isinstance(overlay, dict) else {}
                frames = service.get("frames_rendered")
                if isinstance(frames, int):
                    if frames0 is None:
                        frames0 = frames
                    result["overlay_frames_delta"] = frames - frames0
                if cursor.get("visible"):
                    if result["first_cursor_s"] is None:
                        result["first_cursor_s"] = round(
                            time.time() - start, 2)
                    label = str(cursor.get("label", ""))
                    if label and label not in result["cursor_labels"]:
                        result["cursor_labels"].append(label)
            except Exception:  # noqa: BLE001 - evidence only
                pass
            elapsed = time.time() - start
            if not thread.is_alive() and not active:
                if terminal_since is None:
                    terminal_since = time.time()
                elif time.time() - terminal_since > 3:
                    break
            if elapsed > timeout:
                result["blocked"] = result["blocked"] or "timeout"
                for tid, state in result["final_states"].items():
                    if state not in TERMINAL:
                        self._cancel(tid, "harness timeout")
                break
            time.sleep(0.7)
        thread.join(timeout=5)
        result["elapsed_s"] = round(time.time() - start, 2)
        result["http"] = box.get("http")
        body = box.get("body") or {}
        if isinstance(body, dict):
            result["answer"] = str(
                body.get("answer") or body.get("reply")
                or body.get("message") or "")[:2000]
        if box.get("error"):
            result["error"] = box["error"]
        self.log("command_done", msg=f"http={result['http']} "
                 f"elapsed={result['elapsed_s']}s blocked="
                 f"{result['blocked'] or 'none'}",
                 final_states=result["final_states"])
        return result

    def _cancel(self, task_id: str, why: str) -> None:
        try:
            status, _ = self.panel.request(
                f"/api/panel/progress/{task_id}/cancel", "POST", {},
                timeout=15)
            self.log("cancel", msg=why, task_id=task_id, http=status)
        except Exception as exc:  # noqa: BLE001
            self.log("cancel_error", msg=why,
                     error=type(exc).__name__)


def _wait_file_stable(path: Path, timeout_s: float = 90) -> dict:
    """Export completion = file present + size stable across 3 polls.
    Elapsed time alone never proves an encode finished."""
    start, last_size, stable = time.time(), -1, 0
    while time.time() - start < timeout_s:
        if path.is_file():
            size = path.stat().st_size
            stable = stable + 1 if size == last_size and size > 0 else 0
            last_size = size
            if stable >= 2:
                return {"present": True, "bytes": size,
                        "waited_s": round(time.time() - start, 1)}
        time.sleep(1.0)
    return {"present": path.is_file(),
            "bytes": path.stat().st_size if path.is_file() else 0,
            "waited_s": round(time.time() - start, 1)}


def run_real(args, spec: dict, root: Path) -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out_dir) if args.out_dir else \
        root / "capcut-t23-runs" / stamp
    folder_name = spec["folder"] if args.folder_exact else \
        f"{spec['folder']}-{stamp}"
    media_dir = root / folder_name
    command = args.command or command_for_spec(spec, folder_name)
    runner = Runner(args, spec, root, out_dir)
    summary: dict[str, Any] = {
        "spec": spec, "folder": folder_name,
        "media_dir": str(media_dir), "command": command,
        "started_at": stamp, "checks": []}

    def finish(verdict: str, code: int) -> int:
        summary["verdict"] = verdict
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "summary.json").write_text(
            json.dumps(_redact(summary), indent=2, ensure_ascii=False,
                       default=str), encoding="utf-8")
        lines = [f"# CapCut harness {spec['name']}: {verdict}", "",
                 f"- command: {command}",
                 f"- media folder: `{media_dir}`",
                 f"- run folder: `{out_dir}` (keep local)", ""]
        for check in summary["checks"]:
            mark = {True: "PASS", False: "FAIL",
                    None: "UNVERIFIED"}[check["ok"]]
            lines.append(f"- [{mark}] {check['name']}: "
                         f"{check['detail']}")
        (out_dir / "summary.md").write_text("\n".join(lines),
                                            encoding="utf-8")
        print(f"\nVERDICT {verdict}  summary: {out_dir / 'summary.md'}")
        return code

    def check(name: str, ok: Optional[bool], detail: str) -> None:
        summary["checks"].append({"name": name, "ok": ok,
                                  "detail": detail})
        runner.log("check", msg=f"{name}: {ok} {detail}")

    # -- preflight (no desktop action yet) ------------------------------
    if os.name != "nt":
        print("Real run must happen on Shreesh's Windows PC; "
              "use --dry-run/--self-test on the VM.")
        return 2
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        check("ffmpeg", False, "ffmpeg/ffprobe not on PATH; stop, "
                               "do not silently install")
        return finish("FAIL", 3)
    free = shutil.disk_usage(root).free
    check("disk", free > 2 * 1024 ** 3, f"{free} bytes free")
    if free <= 2 * 1024 ** 3:
        return finish("FAIL", 3)
    gate = discovery_gate(
        root, Path(args.discovery_dir) if args.discovery_dir else None)
    summary["discovery_gate"] = gate
    if args.skip_discovery_gate:
        check("discovery_gate", None,
              f"SKIPPED by coordinator flag; gate said ok={gate['ok']} "
              f"blockers={gate['blockers']}")
    else:
        check("discovery_gate", gate["ok"],
              f"{gate.get('summary')}; blockers={gate['blockers']}; "
              f"warnings={gate['warnings']}")
        if not gate["ok"]:
            print("Discovery-first gate refused the run. Run:\n"
                  "  .\\.venv312\\Scripts\\python.exe "
                  "pc_capcut_discovery.py --guided\n"
                  "then fix aliases from observed names before T23.")
            return finish("BLOCKED_DISCOVERY", 3)
    lint = parse_lint(spec, command, root)
    summary["parse_lint"] = lint
    if not args.command:
        check("parse_lint", lint["ok"] is True, lint["detail"])
        if lint["ok"] is not True:
            return finish("FAIL", 3)
    else:
        check("parse_lint_override", None,
              f"custom command; parser lint: {lint['detail']}")
    media = generate_media(spec, media_dir)
    summary["media"] = media
    check("media_generated", media["ok"],
          media.get("error") or f"{media['clips']}")
    if not media["ok"]:
        return finish("FAIL", 3)
    export_path = media_dir / spec["export_file"]
    check("export_baseline_absent", not export_path.exists(),
          f"{export_path} exists={export_path.exists()}")
    if export_path.exists():
        return finish("FAIL", 3)
    try:
        status, _ = runner.panel.request("/api/health", timeout=10)
    except Exception as exc:  # noqa: BLE001
        status = f"error {type(exc).__name__}"
    check("panel_health", status == 200, f"GET /api/health -> {status}")
    if status != 200:
        return finish("FAIL", 3)
    voice_before = runner.voice_off("before command")
    check("voice_off_before", voice_before,
          "voice stop + status confirmed off")
    if not voice_before:
        return finish("FAIL", 3)

    # -- the one command -------------------------------------------------
    runner.shot("before")
    result = runner.submit(command, timeout=args.timeout)
    summary["command_result"] = result
    runner.shot("after")
    voice_after = runner.voice_off("after command")
    check("voice_off_after", voice_after,
          "voice stop + status confirmed off")
    check("first_progress",
          None if result["first_progress_s"] is None
          else result["first_progress_s"] <= 15,
          f"{result['first_progress_s']}s (budget 15s)")
    check("first_cursor",
          None if result["first_cursor_s"] is None
          else result["first_cursor_s"] <= 20,
          f"{result['first_cursor_s']}s (budget 20s), labels="
          f"{result['cursor_labels']}")
    check("command_terminal",
          bool(result["final_states"]) and all(
              s in ("done", "completed")
              for s in result["final_states"].values()),
          f"states={result['final_states']} blocked="
          f"{result['blocked'] or 'none'} answer="
          f"{result['answer'][:200]!r}")

    # -- independent exported-file proof --------------------------------
    stable = _wait_file_stable(export_path)
    summary["export_stable"] = stable
    check("export_file", stable["present"] and stable["bytes"] > 0,
          f"{stable}")
    if stable["present"]:
        verdict = verify_export_file(export_path, spec,
                                     work_dir=out_dir)
        summary["export_verdict"] = verdict
        for item in verdict["checks"]:
            check(f"export.{item['name']}", item["ok"], item["detail"])
        times = [p["at_s"] for p in
                 verdict["expectation"]["colour_probes"]]
        sheet = contact_sheet(export_path, times,
                              out_dir / "contact-sheet.png")
        summary["contact_sheet"] = sheet
        check("contact_sheet", sheet is not None,
              sheet or "no frames extracted")

    failed = [c for c in summary["checks"] if c["ok"] is False]
    unverified = [c for c in summary["checks"] if c["ok"] is None]
    if result["blocked"] == "waiting_approval":
        return finish("BLOCKED_APPROVAL", 1)
    if result["blocked"] == "signin_or_captcha_human_lane":
        return finish("BLOCKED_SIGNIN", 1)
    if result["blocked"] == "timeout":
        return finish("TIMEOUT", 1)
    if failed:
        return finish("FAIL", 1)
    if unverified:
        return finish("UNVERIFIED", 1)
    return finish("PASS", 0)


# --------------------------------------------------------------------------
# Self-test (VM-safe) + CLI
# --------------------------------------------------------------------------
def _synth_expected_export(spec: dict, out: Path) -> bool:
    """Build the export the spec implies, directly with ffmpeg, so the
    verifier can be proven to accept a correct edit and reject a wrong
    one without CapCut. Text is a white centre box (the white-cluster
    proof path); real CapCut text is judged the same way plus OCR."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    expect = expected_timeline(spec)
    argv = [ffmpeg, "-v", "error", "-y"]
    for seg in expect["timeline"]:
        dur = seg["end"] - seg["start"]
        argv += ["-f", "lavfi", "-i",
                 f"color={COLOURS[seg['colour']][0]}:s={spec['width']}x"
                 f"{spec['height']}:r={spec['fps']}:d={dur}"]
    join, total = expect["join_s"], expect["total_s"]
    argv += ["-f", "lavfi", "-i",
             f"sine=frequency={spec['clips'][0]['tone_hz']}:"
             f"sample_rate=44100:d={join}",
             "-f", "lavfi", "-i",
             f"sine=frequency={spec['clips'][1]['tone_hz']}:"
             f"sample_rate=44100:d={total - join}"]
    n = len(expect["timeline"])
    ratio = expect["audio"]["ratio_b_over_a"]
    graph = ("".join(f"[{i}]" for i in range(n))
             + f"concat=n={n}:v=1:a=0[v0];"
             + f"[{n}:a]volume=-12dB[a0];"
             + f"[{n + 1}:a]volume={-12 + 20 * math.log10(ratio):.2f}dB[a1];"
             + "[a0][a1]concat=n=2:v=0:a=1[a]")
    if spec.get("text"):
        graph += (";[v0]drawbox=x=(iw-400)/2:y=(ih-60)/2:w=400:h=60:"
                  "color=white:t=fill:enable='lt(t,3)'[v]")
        vmap = "[v]"
    else:
        vmap = "[v0]"
    argv += ["-filter_complex", graph, "-map", vmap, "-map", "[a]",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
             "-shortest", str(out)]
    return _run(argv).returncode == 0


def self_test(spec: dict, root: Path) -> int:
    problems = validate_spec(spec)
    assert not problems, problems
    command = command_for_spec(spec)
    expect = expected_timeline(spec)
    assert expect["colour_probes"], "no colour probes derived"
    assert expect["audio"]["window_a"] and expect["audio"]["window_b"], \
        f"audio windows underivable: {expect['audio']}"
    lint = parse_lint(spec, command, root)
    if lint["available"]:
        assert lint["ok"], lint["detail"]
    # Discovery gate: empty root blocks, complete summary passes.
    with tempfile.TemporaryDirectory() as tmp:
        gate = discovery_gate(Path(tmp))
        assert not gate["ok"] and gate["blockers"], gate
        stage_dir = Path(tmp) / "capcut-discovery" / "20261221-000000"
        stage_dir.mkdir(parents=True)
        (stage_dir / "summary.json").write_text(json.dumps({
            "skipped_stages": [],
            "stages": [
                {"label": "editor-empty", "windows": [
                    {"editor_ready": True, "ambiguous": [],
                     "truncated": False}]},
                {"label": "export-dialog", "windows": [
                    {"editor_ready": True,
                     "ambiguous": ["export"], "truncated": False}]},
            ]}), encoding="utf-8")
        gate = discovery_gate(Path(tmp))
        assert gate["ok"] and gate["warnings"], gate
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        print("SELF_TEST_OK derivation/gate (ffmpeg absent: media "
              "round-trip not run, verifier unproven here)")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / spec["folder"]
        media = generate_media(spec, folder)
        assert media["ok"], media
        good = folder / "synth-good.mp4"
        assert _synth_expected_export(spec, good), "synth export failed"
        verdict = verify_export_file(good, spec, work_dir=Path(tmp))
        assert verdict["ok"], verdict["failed"]
        sheet = contact_sheet(
            good, [p["at_s"] for p in expect["colour_probes"]],
            Path(tmp) / "sheet.png")
        assert sheet and Path(sheet).read_bytes()[:8] == \
            b"\x89PNG\r\n\x1a\n", sheet
        # Negative: the unedited inputs concatenated must FAIL.
        bad = folder / "synth-unedited.mp4"
        proc = _run([shutil.which("ffmpeg"), "-v", "error", "-y",
                     "-i", str(folder / spec["clips"][0]["file"]),
                     "-i", str(folder / spec["clips"][1]["file"]),
                     "-filter_complex",
                     "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
                     "-map", "[v]", "-map", "[a]", "-c:v", "libx264",
                     "-pix_fmt", "yuv420p", "-c:a", "aac", str(bad)])
        assert proc.returncode == 0, proc.stderr[:300]
        verdict = verify_export_file(bad, spec, work_dir=Path(tmp))
        assert not verdict["ok"] and verdict["failed"], verdict
        print(f"SELF_TEST_OK derivation/gate/media/verifier "
              f"(correct export PASS, unedited FAIL: "
              f"{verdict['failed']})")
    return 0


def load_spec(args) -> dict:
    if args.spec_json:
        spec = json.loads(Path(args.spec_json).read_text(
            encoding="utf-8"))
    else:
        spec = json.loads(json.dumps(T23_SPEC))  # deep copy
    return spec


def main() -> int:
    ap = argparse.ArgumentParser(
        description="CapCut edit/export harness (T23 + holdouts); "
                    "see module docstring for modes and safety.")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--make-media", action="store_true")
    ap.add_argument("--verify-only", default="",
                    help="path to an exported file to verify")
    ap.add_argument("--yes", action="store_true",
                    help="real PC run (coordinator only, after "
                         "discovery + approval)")
    ap.add_argument("--spec-json", default="",
                    help="holdout spec JSON (default: canonical T23)")
    ap.add_argument("--command", default="",
                    help="override the generated command (unseen "
                         "phrasing holdout; parse lint advisory)")
    ap.add_argument("--root", default="",
                    help="JARVIS project root (default: script dir "
                         "if it has .env, else the PC root)")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--media-dir", default="",
                    help="exact media folder for --make-media")
    ap.add_argument("--discovery-dir", default="",
                    help="specific capcut-discovery/<ts> folder")
    ap.add_argument("--skip-discovery-gate", action="store_true",
                    help="deliberate coordinator override, recorded")
    ap.add_argument("--folder-exact", action="store_true",
                    help="use spec folder name without timestamp "
                         "suffix (refuses if export already exists)")
    ap.add_argument("--force-media", action="store_true",
                    help="--make-media may overwrite its own clips")
    ap.add_argument("--timeout", type=float, default=900,
                    help="command timeout seconds (default 900)")
    ap.add_argument("--no-shots", action="store_true")
    args = ap.parse_args()

    modes = [args.self_test, args.dry_run, args.make_media,
             bool(args.verify_only), args.yes]
    if sum(bool(m) for m in modes) != 1:
        ap.print_help()
        print("\nPick exactly one mode: --self-test, --dry-run, "
              "--make-media, --verify-only FILE, or --yes.")
        return 2
    try:
        spec = load_spec(args)
    except (OSError, ValueError) as exc:
        print(f"USAGE ERROR: cannot load spec: {exc}")
        return 2
    problems = validate_spec(spec)
    if problems:
        print("USAGE ERROR: invalid spec:", "; ".join(problems))
        return 2
    script_dir = Path(__file__).resolve().parent
    root = Path(args.root) if args.root else (
        script_dir if (script_dir / ".env").exists()
        or os.name != "nt" else DEFAULT_ROOT)

    if args.self_test:
        return self_test(spec, root)
    if args.dry_run:
        command = args.command or command_for_spec(spec)
        print(f"Spec: {spec['name']}  folder={spec['folder']}")
        print(f"Command: {command}")
        print(f"Parse lint: {parse_lint(spec, command, root)}")
        print("Expectation:",
              json.dumps(expected_timeline(spec), indent=2))
        print("\nExact PC sequence (after overlay + smoke pass):")
        print("  cd 'C:\\Projects\\JARVIS\\for wind'")
        print("  .\\.venv312\\Scripts\\python.exe "
              "pc_capcut_discovery.py --self-test")
        print("  .\\.venv312\\Scripts\\python.exe "
              "pc_capcut_t23.py --self-test")
        print("  .\\.venv312\\Scripts\\python.exe "
              "pc_capcut_discovery.py --guided   # disposable project")
        print("  # alias fixes from observed names -> overlay -> "
              "re-smoke, then:")
        print("  .\\.venv312\\Scripts\\python.exe "
              "pc_capcut_t23.py --yes")
        return 0
    if args.make_media:
        folder = Path(args.media_dir) if args.media_dir else \
            root / spec["folder"]
        media = generate_media(spec, folder, force=args.force_media)
        print(json.dumps(media, indent=2, default=str))
        return 0 if media["ok"] else 1
    if args.verify_only:
        path = Path(args.verify_only)
        verdict = verify_export_file(
            path, spec,
            work_dir=Path(args.out_dir) if args.out_dir else None)
        if args.out_dir:
            sheet = contact_sheet(
                path, [p["at_s"] for p in
                       verdict["expectation"]["colour_probes"]],
                Path(args.out_dir) / "contact-sheet.png")
            verdict["contact_sheet"] = sheet
        print(json.dumps(verdict, indent=2, default=str))
        return 0 if verdict["ok"] else 1
    return run_real(args, spec, root)


if __name__ == "__main__":
    raise SystemExit(main())

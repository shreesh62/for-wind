"""VM tests for the unseen-holdout runner: spec validation and
pure check logic only. Synthetic nonsense apps/words throughout:
real holdout commands are supplied at runtime on the PC and must
never be committed, here or anywhere."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "pc_holdout_tasks", ROOT / "pc_holdout_tasks.py")
hold = importlib.util.module_from_spec(_spec)
sys.modules["pc_holdout_tasks"] = hold
_spec.loader.exec_module(hold)


def task(**over):
    base = {"id": "H01", "title": "synthetic",
            "commands": ["Zorblax window kholo please"],
            "checks": [{"type": "window_delta",
                        "exe": "zorblax.exe"}]}
    base.update(over)
    return base


def win(title, exe, hwnd, foreground=False):
    return {"title": title, "exe": exe, "hwnd": hwnd, "pid": 7,
            "foreground": foreground, "rect": [0, 0, 800, 600],
            "minimized": False}


def test_valid_spec_passes():
    assert hold.validate_spec({"tasks": [task()]}) == []


def test_rejects_send_pay_delete_and_t21():
    for cmd in ("Send hello to Zorblax",
                "Pay the Zorblax bill",
                "Delete the zorblax file",
                "message hi to shreesh on insta",
                "Open shreesh.1201 profile"):
        problems = hold.validate_spec(
            {"tasks": [task(commands=[cmd])]})
        assert problems, cmd


def test_negated_forbidden_mentions_allowed():
    cmd = "Zorblax mat kholo, do not send anything, bas volume batao"
    assert hold.validate_spec({"tasks": [task(commands=[cmd])]}) == []


def test_rejects_advisory_only_and_unknown_checks():
    advisory = task(checks=[{"type": "answer_contains",
                             "text": "x", "required": False}])
    assert any("core" in p for p in
               hold.validate_spec({"tasks": [advisory]}))
    unknown = task(checks=[{"type": "vibes"}])
    assert any("unknown check" in p for p in
               hold.validate_spec({"tasks": [unknown]}))
    missing = task(checks=[{"type": "file_exact", "path": "x"}])
    assert any("exact" in p for p in
               hold.validate_spec({"tasks": [missing]}))


def test_rejects_bad_and_duplicate_ids():
    assert hold.validate_spec({"tasks": [task(id="T01")]})
    assert hold.validate_spec({"tasks": [task(), task()]})


def test_no_window_delta_negation_logic():
    before = [win("Other", "other.exe", 1, foreground=True)]
    after = before + [win("Other2", "other.exe", 2)]
    assert hold.no_window_delta_check(
        "n", before, after, exe="zorblax.exe").ok is True
    opened = before + [win("Zorblax", "zorblax.exe", 3,
                            foreground=True)]
    assert hold.no_window_delta_check(
        "n", before, opened, exe="zorblax.exe").ok is False
    stale_fg = [win("Zorblax", "zorblax.exe", 3, foreground=True)]
    assert hold.no_window_delta_check(
        "n", stale_fg, stale_fg, exe="zorblax.exe").ok is None
    event = [{"kind": "foreground",
              "window": win("Zorblax", "zorblax.exe", 3)}]
    assert hold.no_window_delta_check(
        "n", before, before, events=event,
        exe="zorblax.exe").ok is False


def test_file_exact_stale_is_unverified():
    state = {"exists": True, "size": 3, "sha256": "abc",
             "text": "xyz"}
    assert hold.file_exact_check(
        "f", state, state, "xyz").ok is None
    assert hold.file_exact_check(
        "f", {"exists": False}, state, "xyz").ok is True
    assert hold.file_exact_check(
        "f", {"exists": False}, state, "nope").ok is False
    assert hold.file_exact_check(
        "f", {"exists": False}, {"exists": False}, "xyz").ok is False


def test_parse_ffprobe():
    body = {"format": {"duration": "12.5"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264",
                 "width": 1280, "height": 720,
                 "avg_frame_rate": "30000/1001"},
                {"codec_type": "audio", "codec_name": "aac"}]}
    facts = hold.parse_ffprobe(body)
    assert facts["duration_s"] == 12.5
    assert facts["width"] == 1280 and facts["height"] == 720
    assert abs(facts["fps"] - 29.97) < 0.01
    assert facts["video_codec"] == "h264"
    assert facts["audio_codec"] == "aac"
    assert hold.parse_ffprobe({})["duration_s"] is None


def test_dry_run_cli_validates_without_requests(tmp_path):
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"tasks": [task()]}),
                    encoding="utf-8")
    out = subprocess.run(
        [sys.executable, str(ROOT / "pc_holdout_tasks.py"),
         "--spec", str(spec), "--dry-run"],
        capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "H01" in out.stdout and "window_delta" in out.stdout
    # Commands are hashed in dry-run output, never echoed.
    assert "Zorblax window kholo" not in out.stdout
    bad = subprocess.run(
        [sys.executable, str(ROOT / "pc_holdout_tasks.py"),
         "--spec", str(spec), "--dry-run", "--only", "H99"],
        capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    assert bad.returncode == 2
    no_spec = subprocess.run(
        [sys.executable, str(ROOT / "pc_holdout_tasks.py"),
         "--dry-run"], capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    assert no_spec.returncode == 2

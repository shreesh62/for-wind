"""CapCut T23/holdout harness: spec derivation, discovery gate, and
independent exported-file verification. VM/simulated only -- a green
run here proves the harness discriminates correct from wrong exports,
never that real CapCut on the PC works."""
import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import pc_capcut_t23 as harness  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None
    or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed")

# An unseen holdout-class spec: different colours, tones, split/trim
# points, transition, text, volume and filenames. No production code
# knows these values; the harness derives command + expectation.
HOLDOUT_SPEC = {
    "name": "holdout-h15-example",
    "folder": "jarvis-h15",
    "clips": [
        {"file": "h15-first.mp4", "tone_hz": 330,
         "segments": [["cyan", 3.0], ["orange", 3.0]]},
        {"file": "h15-second.mp4", "tone_hz": 660,
         "segments": [["lime", 4.0], ["blue", 2.0]]},
    ],
    "split": {"target": "A", "at_s": 3.0, "delete": "first"},
    "trim": {"target": "B", "end_s": 2.0},
    "transition": "fade",
    "text": "HELLO WORLD 7",
    "volume": {"target": "B", "fraction": 0.25},
    "export_file": "h15-export.mp4",
    "width": 1280, "height": 720, "fps": 30,
}


def test_t23_spec_valid_and_command_parses_as_spec():
    spec = copy.deepcopy(harness.T23_SPEC)
    assert harness.validate_spec(spec) == []
    command = harness.command_for_spec(spec)
    lint = harness.parse_lint(spec, command, ROOT)
    assert lint["available"] is True, lint
    assert lint["ok"] is True, lint


def test_holdout_spec_command_and_expectation_derive_generally():
    spec = copy.deepcopy(HOLDOUT_SPEC)
    assert harness.validate_spec(spec) == []
    lint = harness.parse_lint(
        spec, harness.command_for_spec(spec), ROOT)
    assert lint["available"] is True, lint
    assert lint["ok"] is True, lint
    expect = harness.expected_timeline(spec)
    assert [s["colour"] for s in expect["timeline"]] == [
        "orange", "lime"]
    assert expect["total_s"] == 7.0  # 3 kept + (6 - 2 trimmed)
    assert expect["forbidden_colours"] == ["blue", "cyan"]
    assert expect["audio"]["ratio_b_over_a"] == 0.25
    assert expect["tail_colour"] == "lime"


def test_spec_validation_refuses_pro_and_nonsense():
    spec = copy.deepcopy(harness.T23_SPEC)
    spec["fps"] = 60
    spec["transition"] = "zoom"
    spec["clips"][0]["segments"][0][0] = "chartreuse"
    spec["export_file"] = "t23-a.mp4"
    problems = harness.validate_spec(spec)
    assert any("30fps" in p for p in problems)
    assert any("free set" in p for p in problems)
    assert any("unknown colour" in p for p in problems)
    assert any("differ from input" in p for p in problems)


def test_discovery_gate_blocks_without_export_stage(tmp_path):
    gate = harness.discovery_gate(tmp_path)
    assert gate["ok"] is False
    assert gate["blockers"] == [
        "no CapCut discovery summary found; run "
        "pc_capcut_discovery.py --guided first"]
    stage_dir = tmp_path / "capcut-discovery" / "20261221-120000"
    stage_dir.mkdir(parents=True)
    (stage_dir / "summary.json").write_text(json.dumps({
        "skipped_stages": ["export-dialog"],
        "stages": [{"label": "home", "windows": [
            {"home_ready": True, "editor_ready": False}]}]}),
        encoding="utf-8")
    gate = harness.discovery_gate(tmp_path)
    assert gate["ok"] is False
    assert any("export-dialog" in b for b in gate["blockers"])
    assert any("editor_ready" in b for b in gate["blockers"])


def test_discovery_gate_passes_with_warnings_recorded(tmp_path):
    stage_dir = tmp_path / "capcut-discovery" / "20261221-120000"
    stage_dir.mkdir(parents=True)
    (stage_dir / "summary.json").write_text(json.dumps({
        "skipped_stages": ["bin-timeline"],
        "stages": [
            {"label": "editor-empty", "windows": [
                {"editor_ready": True, "ambiguous": [],
                 "truncated": False}]},
            {"label": "export-dialog", "windows": [
                {"editor_ready": True, "ambiguous": ["export"],
                 "truncated": True}]},
        ]}), encoding="utf-8")
    gate = harness.discovery_gate(tmp_path)
    assert gate["ok"] is True
    assert gate["blockers"] == []
    assert any("ambiguous" in w for w in gate["warnings"])
    assert any("truncated" in w for w in gate["warnings"])


@needs_ffmpeg
@pytest.mark.parametrize("spec_factory", [
    lambda: copy.deepcopy(harness.T23_SPEC),
    lambda: copy.deepcopy(HOLDOUT_SPEC),
], ids=["t23", "holdout"])
def test_verifier_passes_correct_and_rejects_unedited(
        spec_factory, tmp_path):
    spec = spec_factory()
    folder = tmp_path / spec["folder"]
    media = harness.generate_media(spec, folder)
    assert media["ok"], media
    # Media generation refuses overwrite by default.
    assert not harness.generate_media(spec, folder)["ok"]

    good = folder / "synth-good.mp4"
    assert harness._synth_expected_export(spec, good)
    verdict = harness.verify_export_file(good, spec, work_dir=tmp_path)
    assert verdict["ok"], verdict["failed"]
    sheet = harness.contact_sheet(
        good,
        [p["at_s"] for p in verdict["expectation"]["colour_probes"]],
        tmp_path / "sheet.png")
    assert sheet and Path(sheet).read_bytes()[:8] == \
        b"\x89PNG\r\n\x1a\n"

    bad = folder / "synth-unedited.mp4"
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-i", str(folder / spec["clips"][0]["file"]),
         "-i", str(folder / spec["clips"][1]["file"]),
         "-filter_complex",
         "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-c:a", "aac", str(bad)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stderr[:300]
    verdict = harness.verify_export_file(bad, spec, work_dir=tmp_path)
    assert not verdict["ok"]
    assert "duration" in verdict["failed"]
    assert "audio_ratio" in verdict["failed"]


@needs_ffmpeg
def test_verify_missing_file_is_fail_not_pass(tmp_path):
    verdict = harness.verify_export_file(
        tmp_path / "nope.mp4", copy.deepcopy(harness.T23_SPEC))
    assert verdict["verdict"] == "FAIL" and not verdict["ok"]


def test_cli_dry_run_and_mode_refusal():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "pc_capcut_t23.py"), "--dry-run"],
        capture_output=True, text=True, cwd=ROOT, encoding="utf-8", errors="replace")
    assert proc.returncode == 0
    assert "Selected" not in proc.stdout  # not the text20 harness
    assert "pc_capcut_discovery.py --guided" in proc.stdout
    assert "pc_capcut_t23.py --yes" in proc.stdout
    proc = subprocess.run(
        [sys.executable, str(ROOT / "pc_capcut_t23.py")],
        capture_output=True, text=True, cwd=ROOT, encoding="utf-8", errors="replace")
    assert proc.returncode == 2

"""Holdouts: screenshot temp lifecycle + evidence retention.

Temp captures of the user's screen must be unguessable,
0600, and deleted once consumed (OCR/grounding/vision
copy); evidence must be bounded by age+count without ever
touching user files, symlinks, or unowned directories.
"""
from __future__ import annotations

import os
import stat
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from friday.human.surfaces import (
    BrowserSurface, DesktopSurface, SurfaceUnavailable,
    _private_capture_path)
from friday.human.perception import Element, Observation
from friday.human.vision_loop import FrameCapture, VisionClosedLoop
from friday.verification.screenshot_evidence import (
    capture_screenshot, retention_enabled, sweep_evidence,
    sweep_stale_temp_captures)

NOW = 1_800_000_000.0


@pytest.fixture
def tempdir(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def _age(path, seconds_ago, now=NOW):
    stamp = now - seconds_ago
    os.utime(path, (stamp, stamp))


# ------------------------------------------------------- temp lifecycle
def test_private_capture_path_unguessable_0600(tempdir):
    a, b = _private_capture_path("jarvis-desktop-"), \
        _private_capture_path("jarvis-desktop-")
    assert a != b
    assert Path(a).parent == tempdir
    assert Path(a).name.startswith("jarvis-desktop-")
    assert Path(a).suffix == ".png"
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(a).st_mode) == 0o600


class _Page:
    def __init__(self, mode):
        self.mode = mode

    def screenshot(self, path=None):
        if self.mode == "raise":
            Path(path).write_bytes(b"partial")
            raise RuntimeError("boom")
        if self.mode == "empty":
            return None
        Path(path).write_bytes(b"\x89PNG" + b"0" * 50)
        return None


def test_browser_screenshot_success_private(tempdir):
    out = BrowserSurface(page=_Page("ok")).screenshot()
    assert Path(out).parent == tempdir
    assert Path(out).name.startswith("jarvis-browser-")
    assert Path(out).stat().st_size == 54
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(out).st_mode) == 0o600


@pytest.mark.parametrize("mode", ["raise", "empty"])
def test_browser_screenshot_failure_leaves_nothing(tempdir, mode):
    with pytest.raises(Exception, match="boom|empty|screenshot"):
        BrowserSurface(page=_Page(mode)).screenshot()
    assert list(tempdir.glob("jarvis-browser-*.png")) == []


def _desktop(**attrs):
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._screenshot_fn = None
    surface._vision_capture_fn = None
    surface._ocr_fallback = None
    surface._ocr_cache = None
    surface.last_fallback_error = ""
    for key, value in attrs.items():
        setattr(surface, key, value)
    return surface


def test_ocr_merge_deletes_own_capture(tempdir):
    shot = tempdir / "jarvis-desktop-abc.png"
    shot.write_bytes(b"x" * 10)
    ocr = SimpleNamespace(read=lambda p: Observation(
        surface="desktop", elements=(
            Element("o1", "text", "Export", bounds=(0, 0, 10, 10)),)))
    surface = _desktop(_ocr_fallback=ocr)
    surface.screenshot = lambda: str(shot)
    obs = Observation(surface="desktop", title="App", elements=())
    merged = surface._maybe_ocr_merge(obs)
    assert [e.label for e in merged.elements] == ["Export"]
    assert not shot.exists()


def test_ocr_merge_keeps_injected_capture(tempdir):
    shot = tempdir / "jarvis-desktop-user.png"
    shot.write_bytes(b"x" * 10)
    ocr = SimpleNamespace(read=lambda p: Observation(
        surface="desktop", elements=(
            Element("o1", "text", "Export", bounds=(0, 0, 10, 10)),)))
    surface = _desktop(_ocr_fallback=ocr,
                       _screenshot_fn=lambda: str(shot))
    surface._maybe_ocr_merge(
        Observation(surface="desktop", title="App", elements=()))
    assert shot.exists()   # injected file is its owner's


def test_ground_vision_deletes_own_capture_even_on_error(tempdir):
    shot = tempdir / "jarvis-desktop-abc.png"
    shot.write_bytes(b"x" * 10)

    def ground(path, desc):
        raise RuntimeError("nope")

    surface = _desktop(
        _vision_fallback=SimpleNamespace(ground=ground))
    surface.screenshot = lambda: str(shot)
    with pytest.raises(RuntimeError):
        surface.ground_vision("Export")
    assert not shot.exists()


def test_crop_capture_failure_leaves_nothing(tempdir, monkeypatch):
    import friday.windows.real_backends as backends

    def boom(region=(), out_path=None):
        Path(out_path).write_bytes(b"partial")
        raise SurfaceUnavailable("bitblt failed")

    monkeypatch.setattr(backends, "bitblt_capture", boom)
    with pytest.raises(SurfaceUnavailable):
        _desktop()._capture_region_crop((0, 0, 100, 100))
    assert list(tempdir.glob("jarvis-vision-*.png")) == []


def test_crop_capture_owned_private(tempdir, monkeypatch):
    import friday.windows.real_backends as backends

    def fake(region=(), out_path=None):
        Path(out_path).write_bytes(b"\x89PNG" + b"0" * 50)
        return SimpleNamespace(width=100, height=100,
                               source="fake")

    monkeypatch.setattr(backends, "bitblt_capture", fake)
    frame = _desktop()._capture_region_crop((0, 0, 100, 100))
    assert frame._owned is True
    assert Path(frame.path).stat().st_size == 54
    if os.name == "posix":
        assert stat.S_IMODE(
            os.stat(frame.path).st_mode) == 0o600
    frame.cleanup()
    assert not Path(frame.path or "gone").exists()


def _real_png(path):
    from PIL import Image
    Image.new("RGB", (100, 100), (240, 240, 240)).save(path)


def test_vision_grab_deletes_owned_original(tempdir, tmp_path):
    original = tmp_path / "crop.png"
    _real_png(original)
    loop = VisionClosedLoop(capture=lambda region: FrameCapture(
        path=str(original), region=region, _owned=True))
    frame = loop._grab((0, 0, 100, 100))
    assert frame is not None and Path(frame.path).is_file()
    assert frame._owned is True
    assert not original.exists()      # the leak: copy kept both
    frame.cleanup()
    assert list(tempdir.glob("jarvis-vision-*.png")) == []


def test_vision_grab_keeps_caller_owned_original(tmp_path):
    original = tmp_path / "mine.png"
    _real_png(original)
    loop = VisionClosedLoop(capture=lambda region: FrameCapture(
        path=str(original), region=region, _owned=False))
    frame = loop._grab((0, 0, 100, 100))
    assert frame is not None
    assert original.exists()
    frame.cleanup()
    assert original.exists()


# ------------------------------------------------------------ retention
def _evidence_file(directory, name, age_s=0):
    path = directory / name
    path.write_bytes(b"\x89PNG" + b"0" * 20)
    _age(path, age_s)
    return path


def _claimed(tmp_path):
    (tmp_path / ".jarvis-evidence").write_text("jarvis evidence\n", encoding="utf-8")
    return tmp_path


def test_sweep_age_and_count_caps(tmp_path):
    d = _claimed(tmp_path)
    old = _evidence_file(
        d, "1700000000000_0123456789abcdef_old.png", 40 * 86400)
    keep = [_evidence_file(
        d, f"170000000000{i}_0123456789abcdef_k{i}.png", i * 60)
        for i in range(4)]
    report = sweep_evidence(d, max_age_days=30, max_files=2,
                            now=NOW)
    assert report == {
        "dir": str(d), "owned": True, "dry_run": False,
        "scanned": 6, "matched": 5, "deleted": 3,
        "would_delete": 3, "kept": 2, "remaining": 0,
        "errors": 0, "skipped_reason": ""}
    assert not old.exists()
    assert keep[0].exists() and keep[1].exists()
    assert not keep[2].exists() and not keep[3].exists()


def test_sweep_dry_run_deletes_nothing(tmp_path):
    d = _claimed(tmp_path)
    old = _evidence_file(
        d, "1700000000000_0123456789abcdef_old.png", 40 * 86400)
    report = sweep_evidence(d, dry_run=True, now=NOW)
    assert report["would_delete"] == 1
    assert report["deleted"] == 0 and old.exists()


def test_sweep_never_touches_user_files_or_symlinks(tmp_path):
    d = _claimed(tmp_path)
    user = _evidence_file(d, "holiday.png", 400 * 86400)
    notes = d / "notes.txt"
    notes.write_text("mine", encoding="utf-8")
    _age(notes, 400 * 86400)
    sub = d / "1700000000000_0123456789abcdef_dir.png"
    sub.mkdir()
    target = _evidence_file(
        d, "1700000000000_0123456789abcdef_real.png", 40 * 86400)
    link = d / "1700000000001_0123456789abcdef_link.png"
    try:
        link.symlink_to(target)
    except OSError:
        link = None
    report = sweep_evidence(d, now=NOW)
    assert user.exists() and notes.exists() and sub.is_dir()
    assert not target.exists()
    if link is not None:
        assert link.is_symlink()   # link itself never unlinked
    assert report["deleted"] == 1


def test_sweep_refuses_unowned_directory(tmp_path):
    old = _evidence_file(
        tmp_path, "1700000000000_0123456789abcdef_old.png",
        40 * 86400)
    report = sweep_evidence(tmp_path, now=NOW,
                            environ={})
    # tmp_path is neither claimed nor the designated dir
    # (environ={} still resolves designated from real env,
    # which is not tmp_path in the test environment).
    if os.environ.get("FRIDAY_EVIDENCE_DIR") == str(tmp_path):
        pytest.skip("designated dir is tmp_path here")
    assert report["owned"] is False
    assert report["skipped_reason"] == "not_jarvis_owned"
    assert old.exists()


def test_sweep_protects_just_written(tmp_path):
    d = _claimed(tmp_path)
    fresh = _evidence_file(
        d, "1700000000000_0123456789abcdef_new.png", 40 * 86400)
    report = sweep_evidence(d, now=NOW, protect=fresh)
    assert fresh.exists() and report["deleted"] == 0


def test_temp_sweep_name_and_age_scoped(tmp_path):
    stale = _evidence_file(tmp_path, "jarvis-desktop-abc123.png",
                           48 * 3600)
    fresh = _evidence_file(tmp_path, "jarvis-vision-def456.png",
                           60)
    user = _evidence_file(tmp_path, "jarvis-notes.png", 48 * 3600)
    other = _evidence_file(tmp_path, "screenshot.png", 48 * 3600)
    report = sweep_stale_temp_captures(tmp_path, now=NOW)
    assert report == {
        "dir": str(tmp_path), "owned": True, "dry_run": False,
        "scanned": 4, "matched": 2, "deleted": 1,
        "would_delete": 1, "kept": 1, "remaining": 0,
        "errors": 0, "skipped_reason": ""}
    assert not stale.exists()
    assert fresh.exists() and user.exists() and other.exists()


def test_retention_toggle_and_bad_config():
    assert retention_enabled({}) is True
    assert retention_enabled(
        {"JARVIS_EVIDENCE_RETENTION": "0"}) is False
    assert retention_enabled(
        {"JARVIS_EVIDENCE_RETENTION": "off"}) is False


def test_capture_wires_retention_and_claims_dir(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_TEMP_CAPTURE_DIR", str(tmp_path))
    old = _evidence_file(
        tmp_path, "1700000000000_0123456789abcdef_old.png",
        40 * 86400)
    # mtime relative to real now for the wired sweep
    _age(old, 40 * 86400, now=time.time())

    class _Shot:
        def save(self, path):
            Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 96)

    result = capture_screenshot(
        label="holdout",
        screen_capture=SimpleNamespace(grab=lambda: _Shot()))
    assert result.is_real is True
    assert Path(result.path).parent == tmp_path
    assert Path(result.path).stat().st_size == 104
    assert (tmp_path / ".jarvis-evidence").is_file()
    assert not old.exists()          # retention ran on capture


def test_capture_retention_disabled_keeps_old(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_TEMP_CAPTURE_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_EVIDENCE_RETENTION", "0")
    old = _evidence_file(
        tmp_path, "1700000000000_0123456789abcdef_old.png", 0)
    _age(old, 40 * 86400, now=time.time())

    class _Shot:
        def save(self, path):
            Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 96)

    result = capture_screenshot(
        label="holdout",
        screen_capture=SimpleNamespace(grab=lambda: _Shot()))
    assert result.is_real is True and old.exists()


def test_capture_empty_or_raising_save_leaves_no_file(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_TEMP_CAPTURE_DIR", str(tmp_path))

    class _Empty:
        def save(self, path):
            pass

    class _Boom:
        def save(self, path):
            Path(path).write_bytes(b"partial")
            raise RuntimeError("disk")

    for shot in (_Empty(), _Boom()):
        result = capture_screenshot(
            label="x",
            screen_capture=SimpleNamespace(grab=lambda: shot))
        assert result.captured is False
        assert result.is_real is False
    assert list(tmp_path.glob("*.png")) == []

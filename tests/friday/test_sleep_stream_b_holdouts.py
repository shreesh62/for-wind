"""Stream B sleep holdouts: unseen songs/apps/layouts/dialogs/
drawings/video shapes.  Names here appear nowhere in the
implementation; every case is a general invariant."""
from __future__ import annotations

import math
import types

import pytest

import pc_text20_tasks as harness
from friday.human.desktop_awareness import (
    CleanupLedger, classify_tab, inventory_snapshot,
    occlusion_ratio)
from friday.human.dialogs import (
    DialogSnapshot, classify_dialog, missing_path_in,
    safe_dismiss_button)
from friday.human.surfaces import DesktopSurface
from friday.human.vision_loop import (
    Candidate, Expectation, FrameCapture, VisionClosedLoop,
    _rect, crop_region, kind_of, ocr_row_is_sensitive)
from friday.motor.capcut import CapCutCommand, validate_command
from friday.motor.drawing import star_stroke, text_strokes
from friday.motor.executor import MotorExecutor, RecordingBackend
from friday.motor.paths import arc_points, chaikin_smooth, dedupe, plan_samples, profile_value, simplify_polyline
from friday.motor.plan import (
    MotorPlan, MotorRefusal, MotorStep, Stroke)
from friday.motor.primitives import slider_plan
from friday.overlay.cursor import OverlaySettings, VirtualCursor
from friday.overlay.geometry import Rect
from friday.overlay.progress import ProgressTracker


def media(**kw):
    base = dict(title="Velvet Cartographer", artist="Iona Fields",
                album="Maps for Rain", subtitle="",
                album_artist="", duration_s=214.0,
                position_s=30.0, playing=True,
                source_app="Spotify.exe", playback_type="music",
                genres=())
    base.update(kw)
    return types.SimpleNamespace(**base)


# ---------------------------------------------------------------- media
@pytest.mark.parametrize("title,artist", [
    ("तुम ही हो", "अरिजीत सिंह"),
    ("夜に駆ける", "YOASOBI"),
    ("봄날", "방탄소년단"),
    ("Café del Mar", "Beyoncé"),
])
def test_exact_track_unicode_titles(title, artist):
    assert DesktopSurface._track_matches(
        media(title=title, artist=artist, album=""),
        f"{title} by {artist}")


def test_media_malformed_fields_never_crash_or_prove():
    assert DesktopSurface._media_ad_reason(
        media(title="Slogan", duration_s="abc")) == ""
    assert "podcast" in DesktopSurface._media_non_track_reason(
        media(genres="podcast"))
    assert DesktopSurface._media_non_track_reason(
        media(playback_type=True)) == ""
    before = media(position_s=0.0)
    successor = media(title="Cinder Parade", artist="Low Hours")
    assert not DesktopSurface._transport_identity_ok(
        before, successor, "play", elapsed_s=math.inf)
    assert not DesktopSurface._transport_identity_ok(
        before, media(title="Other", playing=False), "pause")


def test_genuine_anchor_cross_app_and_future_rejected():
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._clock = lambda: 1000.0
    surface._last_genuine_media = media(source_app="vlc.exe")
    surface._last_genuine_at = 999.0
    assert surface._genuine_anchor_for(
        media(title="Ad", source_app="Spotify.exe")) is None
    surface._last_genuine_media = media(source_app="Spotify.exe")
    surface._last_genuine_at = 2000.0
    assert surface._genuine_anchor_for(
        media(title="Ad")) is None


def test_harness_exact_playing_and_resume_transition():
    state = {"title": "Love Me Do", "artist": "The Examples",
             "playing": True, "position_s": 3.0,
             "duration_s": 140.0, "album": "Singles",
             "source": "Spotify.exe"}
    assert harness.media_playing_delta_check(
        "x", None, state, "love", "the examples").ok is False
    version = dict(state, title="Love (Sped Up)")
    assert harness.media_playing_delta_check(
        "x", None, version, "love", "the examples").ok is False
    before = {"title": "Velvet Cartographer",
              "artist": "Iona Fields", "playing": False,
              "position_s": 30.0, "duration_s": 214.0,
              "album": "Maps", "source": "Spotify.exe"}
    successor = dict(before, title="Cinder Parade",
                     artist="Low Hours", playing=True,
                     position_s=1.0, duration_s=187.0)
    successor2 = dict(successor, position_s=2.0)
    # Mid-track successor advancing is a skip, not a resume.
    assert harness.media_resume_check(
        "r", before, [(0.0, successor),
                      (1.0, successor2)]).ok is not True
    assert harness._media_words("तुम ही हो") == ["तुम", "ही", "हो"]
    assert harness.media_crop_mismatch(
        "Love Story 0:10 3:00",
        {"title": "Love Me Do", "artist": "Examples",
         "position_s": 10.0, "duration_s": 180.0,
         "source": "Spotify.exe"})


# --------------------------------------------------------------- dialogs
@pytest.mark.parametrize("goal,button", [
    ("check for updates but do not install", "later"),
    ("never update this app", "later"),
])
def test_dialog_negated_update_defers(goal, button):
    decision = classify_dialog(DialogSnapshot(
        title="Update available",
        texts=["A new version is ready"],
        buttons=["Update now", "Later"]), goal=goal)
    assert decision.button == button


def test_dialog_negated_discard_saves_and_destructive_dismiss():
    decision = classify_dialog(DialogSnapshot(
        title="Save changes?",
        texts=["Do you want to save changes?"],
        buttons=["Save", "Don't Save", "Cancel"]),
        goal="do not discard, save it")
    assert decision.button == "save"
    assert safe_dismiss_button(
        ["Get Premium", "Close account"]) == ""
    assert safe_dismiss_button(
        ["Dismiss and delete data"]) == ""
    assert safe_dismiss_button(
        ["tertiaryCtaDismiss", "Buy now"]) == \
        "tertiary cta dismiss"
    assert missing_path_in(
        r"Cannot find \\server\share\My Notes.txt today") == \
        r"\\server\share\My Notes.txt"


def test_permission_button_shapes_are_human():
    decision = classify_dialog(DialogSnapshot(
        title="Camera", texts=["This app wants the camera"],
        buttons=["Allow access", "Deny"]), goal="play music")
    assert decision.kind == "permission"
    assert decision.action == "human"


# --------------------------------------------------------- desktop ledger
def test_ledger_malformed_and_exact_window_proof():
    ledger = CleanupLedger()
    ledger.entries = [{"kind": "launch", "state": "open",
                       "hwnd": "abc", "pid": None,
                       "process": "calc.exe"}]
    assert not ledger.window_owned(1, 1, "calc.exe")
    ledger.record_launch("calc", "calc.exe", hwnd=5, pid=6)
    assert ledger.window_owned(5, 6, "calc.exe")
    assert not ledger.window_owned(5, 6, "")
    # Reused hwnd+pid by another process inherits nothing.
    ledger.record_launch("browser", "chrome.exe", hwnd=5, pid=6)
    assert not ledger.window_owned(5, 6, "calc.exe")
    assert ledger.window_owned(5, 6, "chrome.exe")


def test_marker_tab_live_in_one_candidate_dir_preserved():
    ledger = CleanupLedger()
    ledger.record_file(r"C:\a\x.txt")
    ledger.record_file(r"D:\b\y.txt")
    verdict = classify_tab(
        "jarvis-new.txt", ledger,
        file_exists=lambda p: p == "c:/a/jarvis-new.txt")
    assert verdict["action"] == "preserve"


def test_inventory_and_occlusion_malformed():
    info = types.SimpleNamespace(
        app_process="calc.exe", title="Calc", hwnd="bad",
        pid=float("nan"), foreground=True, minimized=False,
        rect="1234")
    snap = inventory_snapshot(iter([info] * 3))
    assert snap.count == 3 and not snap.truncated
    assert snap.windows[0]["rect"] == ()
    assert occlusion_ratio((0, 0, 10, 10),
                           (0, 0, float("nan"), 10)) == 0.0


# ---------------------------------------------------------------- vision
def test_vision_rect_kind_and_secret_shapes():
    assert _rect((0, 0, float("nan"), 10)) is None
    assert _rect("1234") is None
    assert _rect((0, 0, 0.5, 10)) is None
    assert crop_region((0, 0, 800, 600), (10, 10, 20, 20),
                       pad=float("nan")) is not None
    assert kind_of("Song (Episode)") == "episode"
    assert kind_of("Episode: The Talk") == "episode"
    assert ocr_row_is_sensitive("483-920")
    assert ocr_row_is_sensitive("mail me at a@example.com please")


def test_vision_after_and_ocr_substring_not_identity():
    loop = VisionClosedLoop(enabled=True)
    decision = loop.verify_after(
        Expectation(action="play", label="Love", kind="track"),
        structured_ok=True, observed_label="Love Me Do (cover)",
        observed_kind="track")
    assert not decision.ok
    assert loop._judge_ocr(
        Expectation(action="play", label="Play", kind="track"),
        "before", ["Playlist: Love"], []) is None
    assert loop._judge_ocr(
        Expectation(action="play", label="Love", kind="track"),
        "before", ["Love Me Do", "Playlist"], []) is None


def test_vision_verdict_contradictions_and_cache(tmp_path):
    from PIL import Image
    path = tmp_path / "crop.png"
    img = Image.new("RGB", (320, 180), (245, 245, 245))
    from PIL import ImageDraw
    ImageDraw.Draw(img).rectangle(
        [20, 20, 300, 120], outline=(0, 0, 0), width=4)
    img.save(path)
    calls = []

    def capture(region):
        return FrameCapture(path=str(path), region=region,
                            digest="stale-claim",
                            width=1, height=1)

    def vision(prompt, frame_path):
        calls.append(frame_path)
        return {"match": True, "observed_label": "Other Song",
                "observed_kind": "track",
                "modal_present": "false", "occluded": "false",
                "confidence": 95}

    loop = VisionClosedLoop(capture=capture, vision=vision)
    expect = Expectation(
        action="play", label="Copper Lane", kind="track",
        window_rect=(0, 0, 800, 600),
        target_bounds=(100, 100, 200, 40),
        neighbours_safe=True)
    decision = loop.verify_before(
        expect, [Candidate("Copper Lane", kind="track")],
        truncated=True)
    assert decision.verdict == "replan"
    assert "different" in decision.reason
    # Caller frame was copied, not mutated/deleted.
    assert path.exists()


# ---------------------------------------------------------- cursor/progress
def test_cursor_settings_and_stale_task():
    settings = OverlaySettings.from_dict(
        {"fps": float("nan"), "idle_hide_s": "abc",
         "enabled": "false"})
    assert settings.fps == 60 and not settings.enabled
    cursor = VirtualCursor(clock=lambda: 0.0)
    cursor.intent("a", "click", Rect(0, 0, 10, 10), label="A")
    cursor.tick(now=10.0)
    assert cursor.tick(now=10.0)["trail"] == []
    cursor.follow_point(float("nan"), 0)
    assert cursor.tick(now=11.0)["x"] == 5.0
    cursor.intent("b", "success", None, label="B done")
    assert cursor.tick(now=11.0)["label"] == "A"
    cursor.intent("a", "type", None, label="")
    assert cursor.tick(now=11.0)["visible"] is False


def test_progress_bounds_restore_and_approval():
    tracker = ProgressTracker(clock=lambda: 100.0)
    tracker.create_task("x", task_id="t")
    tracker.plan_ready("t", [{"action": "a"}, {"action": "b"}])
    tracker.step_started("t", -1)
    assert tracker.get("t")["current_step"] is None
    tracker.approval_decided("t", approved=False)
    assert tracker.get("t")["state"] != "denied"
    tracker.note("t", "done?", state="done")
    assert tracker.get("t")["state"] != "done"
    restored = ProgressTracker(clock=lambda: 200.0)
    assert restored.restore_state({"tasks": [
        {"id": "z", "state": "paused", "created_at": "bad",
         "steps": "nope", "lane": "bogus"},
        "junk",
        {"id": "q", "state": "queued"},
    ]}) == 2
    assert restored.get("z")["state"] == "interrupted"
    assert restored.get("q")["state"] == "queued"


# ------------------------------------------------------------------ motor


def test_motor_plan_executor_mutation_and_release():
    with pytest.raises(MotorRefusal):
        Stroke(points=[(0, 0), (1, 1)], profile="warp")
    plan = MotorPlan(name="x", steps=[
        MotorStep("move", point=(10, 10))])
    plan.steps[0].kind = "teleport"
    backend = RecordingBackend()
    with pytest.raises(MotorRefusal):
        MotorExecutor(backend).execute(plan)
    assert backend.events == []

    class FailingUp(RecordingBackend):
        def button_up(self, button="left"):
            raise RuntimeError("stuck")

    plan = MotorPlan(name="click", steps=[
        MotorStep("click", point=(10, 10))])
    result = MotorExecutor(
        FailingUp(), reduced_motion=True).execute(plan)
    assert not result.ok
    assert "release FAILED" in result.error


def test_executor_noop_sleeper_does_not_busy_spin():
    import time
    plan = MotorPlan(name="wait-only",
                     steps=[MotorStep(kind="wait", wait_ms=5000)])
    backend = RecordingBackend()
    started = time.monotonic()
    result = MotorExecutor(
        backend, sleeper=lambda s: None).execute(plan)
    assert result.ok
    assert time.monotonic() - started < 1.0

"""CapCut routine: parser, discovery, calibration, simulated
end-to-end edit, exported-file verification, wiring."""
import json
import shutil
import subprocess

import pytest

from friday.motor.capcut import (
    CapCutCommand, SimulatedCapCutSurface, TimelineCalibration,
    discover_capcut, match_capcut_command, playhead_plan,
    resolve_input_paths, run_capcut, trim_end_plan,
    validate_command, volume_plan)
from friday.motor.paint import PaintElement
from friday.motor.plan import MotorRefusal
from friday.motor.video_verify import (
    ExportExpectation, ffmpeg_env, ffmpeg_filter_path,
    find_drawtext_font, probe_media, verify_export)
from friday.overlay.geometry import Rect

T23 = ("Open CapCut, create a new 16:9 project, import "
       "t23-a.mp4 and t23-b.mp4 from the jarvis-t23 folder, "
       "put A then B on the timeline, split A at 2 seconds "
       "and delete the first part, trim 1 second off the end "
       "of B, add a dissolve transition between them, add "
       "the text JARVIS T23 at the start, set B's volume to "
       "about half, and export as jarvis-t23-export.mp4 at "
       "720p 30fps")
HINGLISH = ("CapCut kholo, t23-a.mp4 aur t23-b.mp4 jarvis-t23 "
            "folder se import karo, A ko 2 second par split "
            "karke pehla part delete karo, B ke end se 1 "
            "second trim karo, dissolve transition lagao, "
            "text JARVIS T23 lagao, B ka volume aadha kar do, "
            "aur export karo jarvis-t23-export.mp4 720p 30fps")

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None
    or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed")


def _make_clip(path, segments, tone_hz):
    """segments: [(colour, seconds)]; sine tone, 720p30."""
    argv = ["ffmpeg", "-v", "error", "-y"]
    for colour, seconds in segments:
        argv += ["-f", "lavfi", "-i",
                 f"color={colour}:s=1280x720:r=30:d={seconds}"]
    total = sum(s for _c, s in segments)
    argv += ["-f", "lavfi", "-i",
             f"sine=frequency={tone_hz}:sample_rate=44100:"
             f"d={total}"]
    n = len(segments)
    graph = "".join(f"[{i}]" for i in range(n)) \
        + f"concat=n={n}:v=1:a=0[v]"
    argv += ["-filter_complex", graph, "-map", "[v]",
             "-map", f"{n}:a", "-c:v", "libx264",
             "-pix_fmt", "yuv420p", "-c:a", "aac",
             "-af", "volume=-12dB", "-shortest", str(path)]
    subprocess.run(argv, check=True, capture_output=True)


@pytest.fixture(scope="module")
def t23_dir(tmp_path_factory):
    folder = tmp_path_factory.mktemp("jarvis-t23")
    if shutil.which("ffmpeg"):
        _make_clip(folder / "t23-a.mp4",
                   [("red", 2), ("blue", 2), ("yellow", 2)], 440)
        _make_clip(folder / "t23-b.mp4",
                   [("green", 3), ("magenta", 3)], 880)
    return folder


def _t23_command(folder):
    cmd = match_capcut_command(T23)
    cmd.folder = str(folder)
    cmd.expect = ExportExpectation(
        duration_min_s=8.4, duration_max_s=9.3, width=1280,
        height=720, fps=30, video_codec="h264",
        require_audio=True, min_bytes=50_000,
        colour_probes=[(0.5, "blue"), (1.5, "blue"),
                       (3.0, "yellow"), (6.0, "green")],
        forbidden_colours=["red"], text_probe_s=1.0,
        expect_text="JARVIS",
        audio_ratio=((1, 3), (6, 8), 0.3, 0.7),
        tone_windows=[((1, 3), 380, 500), ((6, 8), 800, 960)],
        tail_colour="magenta").to_dict()
    return cmd


# -------------------------------------------------------------- parser
def test_parser_english_t23():
    cmd = match_capcut_command(T23)
    assert cmd.inputs == ["t23-a.mp4", "t23-b.mp4"]
    assert cmd.folder == "jarvis-t23"
    assert cmd.split_at_s == 2.0 and cmd.split_target == "A"
    assert cmd.delete_segment == "first"
    assert cmd.trim_end_s == 1.0 and cmd.trim_target == "B"
    assert cmd.transition == "dissolve"
    assert cmd.text == "JARVIS T23"
    assert cmd.volume_fraction == 0.5
    assert cmd.volume_target == "B"
    assert cmd.export_path == "jarvis-t23-export.mp4"
    assert (cmd.width, cmd.height, cmd.fps) == (1280, 720, 30)
    validate_command(cmd)


def test_parser_hinglish():
    cmd = match_capcut_command(HINGLISH)
    assert cmd.inputs == ["t23-a.mp4", "t23-b.mp4"]
    assert cmd.folder == "jarvis-t23"
    assert cmd.split_at_s == 2.0 and cmd.split_target == "A"
    assert cmd.delete_segment == "first"
    assert cmd.trim_end_s == 1.0 and cmd.trim_target == "B"
    assert cmd.transition == "dissolve"
    assert cmd.text == "JARVIS T23"
    assert cmd.volume_fraction == 0.5
    assert cmd.export_path == "jarvis-t23-export.mp4"
    validate_command(cmd)


def test_parser_volume_percent_and_quoted_text():
    cmd = match_capcut_command(
        'CapCut me clip.mp4 import karo, text "Hello World" '
        "lagao, volume 25 percent kar do, export karo out.mp4")
    assert cmd.text == "Hello World"
    assert cmd.volume_fraction == 0.25


def test_parser_plain_open_and_negation_are_not_edits():
    assert match_capcut_command("open capcut") is None
    assert match_capcut_command(
        "don't open capcut and export a.mp4") is None
    assert match_capcut_command("export a.mp4 please") is None


def test_validate_refuses_pro_unknown_and_ambiguous():
    for text in (
            "CapCut me a.mp4 import karo, pro template lagao, "
            "export karo out.mp4",
            "CapCut import a.mp4 export out.mp4 at 4k",
            "CapCut import a.mp4 export out.mp4 at 720p 60fps",
            "CapCut import a.mp4, add a glitch transition, "
            "export out.mp4",
            "CapCut import a.mp4 and a.mp4, export out.mp4",
            "CapCut export out.mp4"):
        cmd = match_capcut_command(text)
        assert cmd is not None, text
        with pytest.raises(MotorRefusal):
            validate_command(cmd)


# ----------------------------------------------------------- discovery
def _editor_elements():
    return [
        PaintElement("Media", "tab", Rect(20, 60, 90, 36)),
        PaintElement("Transitions", "tab", Rect(120, 60, 90, 36)),
        PaintElement("Text", "tab", Rect(220, 60, 90, 36)),
        PaintElement("Player", "pane", Rect(520, 110, 640, 360)),
        PaintElement("Export", "button", Rect(1500, 16, 120, 40)),
        PaintElement("Timeline", "pane", Rect(80, 700, 1500, 220)),
        PaintElement("t23-a.mp4", "listitem", Rect(20, 120, 200, 80)),
        PaintElement("Clip t23-a.mp4", "custom",
                     Rect(140, 760, 480, 60)),
        PaintElement("Dissolve", "listitem", Rect(20, 340, 160, 80)),
        PaintElement("Volume 100%", "slider",
                     Rect(1240, 300, 240, 24)),
    ]


def test_discovery_editor_and_controls():
    disc = discover_capcut(_editor_elements(),
                           process="capcut.exe", title="CapCut")
    assert disc.is_capcut and disc.editor_ready
    assert disc.bin_item("t23-a.mp4") is not None
    assert len(disc.sorted_clips()) == 1
    assert disc.transition_tiles["dissolve"].bounds is not None
    assert disc.volume_value == 1.0
    assert not disc.ambiguous


def test_discovery_ambiguous_and_pro_and_blocking():
    elements = _editor_elements() + [
        PaintElement("Export", "button", Rect(900, 560, 160, 44)),
        PaintElement("Dissolve Pro", "listitem",
                     Rect(200, 340, 160, 80)),
        PaintElement("Upgrade to Pro", "dialog",
                     Rect(500, 300, 400, 200)),
    ]
    disc = discover_capcut(elements, process="capcut.exe")
    assert "export" in disc.ambiguous
    assert "export" not in disc.controls  # never guessed
    assert disc.pro_names and disc.blocking_names


def test_discovery_home():
    disc = discover_capcut(
        [PaintElement("Create project", "button",
                      Rect(80, 120, 220, 56))],
        process="capcut.exe")
    assert disc.home_ready and not disc.editor_ready


# ---------------------------------------------------------- calibration
def test_calibration_px_per_sec():
    clip = PaintElement("Clip a.mp4", "custom",
                        Rect(140, 760, 480, 60))
    calib = TimelineCalibration.from_clip(clip, 6.0)
    assert calib.px_per_sec == 80.0
    assert calib.x_for_time(2.0) == 300.0
    assert calib.time_for_x(300.0) == 2.0
    assert calib.delta_px(1.0) == 80.0
    with pytest.raises(MotorRefusal):
        TimelineCalibration.from_clip(clip, 0)
    with pytest.raises(MotorRefusal):
        TimelineCalibration.from_clip(
            PaintElement("Clip x", "custom", Rect(0, 0, 4, 60)),
            6.0)


def test_playhead_and_trim_and_volume_plans():
    disc = discover_capcut(_editor_elements(),
                           process="capcut.exe")
    calib = TimelineCalibration.from_clip(
        disc.sorted_clips()[0], 6.0)
    plan = playhead_plan(disc, calib, 2.0)
    assert plan.steps[0].point[0] == 300.0
    with pytest.raises(MotorRefusal):  # outside timeline
        playhead_plan(disc, calib, 60.0)
    trim = trim_end_plan(disc.sorted_clips()[0], calib, 1.0)
    stroke = trim.strokes[0]
    assert stroke.points[-1][0] == pytest.approx(
        stroke.points[0][0] - 80.0)
    with pytest.raises(MotorRefusal):  # would erase clip
        trim_end_plan(disc.sorted_clips()[0], calib, 6.0)
    volume = volume_plan(disc, 0.5)
    assert volume.strokes  # slider drag from read-back 100%
    with pytest.raises(MotorRefusal):  # no-op
        volume_plan(disc, 1.0)
    bare = discover_capcut([], process="capcut.exe")
    with pytest.raises(MotorRefusal):  # slider not observed
        volume_plan(bare, 0.5)


# --------------------------------------------------------- video verify
@needs_ffmpeg
def test_probe_and_verify_source_clip(t23_dir):
    info = probe_media(t23_dir / "t23-a.mp4")
    assert info.ok and info.width == 1280 and info.height == 720
    assert info.duration_s == pytest.approx(6.0, abs=0.2)
    assert info.has_audio and info.video_codec == "h264"
    verdict = verify_export(
        t23_dir / "t23-a.mp4",
        ExportExpectation(
            duration_min_s=5.8, duration_max_s=6.2, width=1280,
            height=720, fps=30, require_audio=True,
            colour_probes=[(1.0, "red"), (3.0, "blue"),
                           (5.0, "yellow")],
            tone_windows=[((1, 3), 380, 500)]))
    assert verdict["ok"], verdict["checks"]


@needs_ffmpeg
def test_verify_fails_wrong_expectations(t23_dir):
    verdict = verify_export(
        t23_dir / "t23-a.mp4",
        ExportExpectation(
            duration_min_s=20, width=640, height=360,
            colour_probes=[(1.0, "blue")],
            audio_ratio=((0, 2), (3, 5), 0.1, 0.2)))
    assert not verdict["ok"]
    assert {"duration", "resolution", "colour@1.0s",
            "audio_ratio"} <= set(verdict["failed"])


def test_verify_missing_file_and_missing_ffprobe(tmp_path):
    verdict = verify_export(tmp_path / "nope.mp4")
    assert not verdict["ok"] and "probe" in verdict["failed"]
    info = probe_media(__file__, which=lambda _n: None)
    assert not info.ok and "ffprobe not installed" in info.error


def test_expectation_dict_roundtrip():
    expect = ExportExpectation(
        colour_probes=[(0.5, "blue")],
        audio_ratio=((1, 3), (6, 8), 0.3, 0.7),
        tone_windows=[((1, 3), 380, 500)])
    again = ExportExpectation.from_dict(expect.to_dict())
    assert again.colour_probes == [(0.5, "blue")]
    assert again.audio_ratio == ((1.0, 3.0), (6.0, 8.0), 0.3, 0.7)
    assert again.tone_windows == [((1.0, 3.0), 380.0, 500.0)]


# --------------------------------------------------- simulated end-to-end
@needs_ffmpeg
def test_simulated_t23_end_to_end(t23_dir):
    cmd = _t23_command(t23_dir)
    surface = SimulatedCapCutSurface()
    result = run_capcut(cmd, surface, sleeper=lambda s: None)
    assert result.ok, result.error
    assert result.steps_done == [
        "preflight", "new_project", "import", "timeline",
        "split", "delete_segment", "trim", "transition",
        "text", "volume", "export", "verify_export"]
    assert result.calibration["px_per_sec"] == 80.0
    assert result.verdict["checks_passed"] == \
        result.verdict["checks_total"]
    assert "simulated surface" in result.evidence()
    # Simulated state really edited: A tail + trimmed B.
    assert [round(s.duration_s, 2)
            for s in surface.segments] == [4.0, 5.0]
    assert surface.segments[1].volume == pytest.approx(0.5)
    assert surface.transition == "dissolve"
    assert surface.text == "JARVIS T23"
    assert not surface.backend.buttons_held


@needs_ffmpeg
def test_simulated_simple_import_export(t23_dir, tmp_path):
    cmd = CapCutCommand(
        inputs=[str(t23_dir / "t23-a.mp4")],
        export_path=str(tmp_path / "simple.mp4"))
    result = run_capcut(cmd, SimulatedCapCutSurface(),
                        sleeper=lambda s: None)
    assert result.ok, result.error
    assert probe_media(tmp_path / "simple.mp4").duration_s \
        == pytest.approx(6.0, abs=0.3)


@needs_ffmpeg
def test_refusal_blocking_popup_and_closable_popup(t23_dir,
                                                   tmp_path):
    cmd = _t23_command(t23_dir)
    cmd.export_path = str(tmp_path / "popup.mp4")
    surface = SimulatedCapCutSurface(
        home_popup="Sign in to CapCut")
    result = run_capcut(cmd, surface, sleeper=lambda s: None)
    assert not result.ok and "blocking dialog" in result.error
    assert "create project" not in surface.clicks

    cmd2 = _t23_command(t23_dir)
    cmd2.export_path = str(tmp_path / "popup2.mp4")
    surface2 = SimulatedCapCutSurface(
        home_popup="Sign in to CapCut", popup_closable=True)
    result2 = run_capcut(cmd2, surface2, sleeper=lambda s: None)
    assert result2.ok, result2.error
    assert any("dismissed popup" in r for r in result2.repairs)


@needs_ffmpeg
def test_refusal_pro_transition_existing_project_no_timeline(
        t23_dir, tmp_path):
    for surface, needle in (
            (SimulatedCapCutSurface(pro_transition=True),
             "Pro-badged"),
            (SimulatedCapCutSurface(existing_clips=True),
             "existing edit"),
            (SimulatedCapCutSurface(no_timeline=True),
             "editor zones")):
        cmd = _t23_command(t23_dir)
        cmd.export_path = str(
            tmp_path / f"out-{needle.split()[0]}.mp4")
        result = run_capcut(cmd, surface,
                            sleeper=lambda s: None)
        assert not result.ok and needle in result.error, \
            result.error


@needs_ffmpeg
def test_refusal_overwrite_and_missing_input(t23_dir):
    cmd = _t23_command(t23_dir)
    cmd.export_path = str(t23_dir / "t23-a.mp4")  # exists
    result = run_capcut(cmd, SimulatedCapCutSurface(),
                        sleeper=lambda s: None)
    assert not result.ok and "overwrite" in result.error

    cmd2 = CapCutCommand(inputs=["missing.mp4"],
                         folder=str(t23_dir),
                         export_path=str(t23_dir / "x.mp4"))
    result2 = run_capcut(cmd2, SimulatedCapCutSurface(),
                         sleeper=lambda s: None)
    assert not result2.ok and "not found" in result2.error


# --------------------------------------------------------------- wiring
def test_desktop_routine_capcut_plan():
    from friday.human.desktop_routines import match_desktop_command
    plan = match_desktop_command(T23)
    assert plan is not None and plan.routine == "video_edit"
    assert [s.action for s in plan.steps] == ["open", "video_edit"]
    assert plan.steps[0].target == "capcut"
    spec = json.loads(plan.steps[1].text)
    assert spec["inputs"] == ["t23-a.mp4", "t23-b.mp4"]
    assert spec["transition"] == "dissolve"
    plain = match_desktop_command("open capcut")
    assert [s.action for s in plain.steps] == ["open"]


def test_operator_video_edit_evidence_strictness():
    from friday.human.executor import HumanOperator
    from friday.human.perception import Observation
    from friday.human.routines import RoutineStep
    spec = json.dumps({"width": 1280, "height": 720})
    step = RoutineStep("video_edit", "a.mp4 + b.mp4", text=spec)
    before = Observation("desktop", "", "", (), "")
    good = ("evidence: CapCut video edit exported "
            "C:\\x\\out.mp4; duration 8.50s; 1280x720 30fps; "
            "bytes 108036; checks 15/15 passed; real CapCut; "
            "steps preflight,export,verify_export")
    ok, _ = HumanOperator._verify(step, before, before, good)
    assert ok
    spaced = good.replace("C:\\x\\out.mp4",
                          "C:\\My Videos\\out file.mp4")
    ok, _ = HumanOperator._verify(step, before, before, spaced)
    assert ok
    for bad in ("evidence: trust me, exported",
                good.replace("15/15", "14/15"),
                good.replace("1280x720", "640x360"),
                good.replace("bytes 108036", "bytes 12"),
                "CapCut video edit failed: refusal"):
        ok, _ = HumanOperator._verify(step, before, before, bad)
        assert not ok, bad


def test_video_edit_is_foreground_non_idempotent():
    from friday.human import executor as op
    from friday.human.lanes import LaneRouter
    assert "video_edit" in op.ACTIONS
    assert "video_edit" in op._EVIDENCE_ACTIONS
    assert "video_edit" in op._NON_IDEMPOTENT
    decision = LaneRouter().route("video_edit", presence="idle")
    assert decision.lane == "foreground"


def test_desktop_surface_chord_allowlist():
    from friday.human.surfaces import DesktopSurface
    for chord in (("ctrl", "b"), ("ctrl", "i"), ("ctrl", "e"),
                  ("ctrl", "shift", "d")):
        assert chord in DesktopSurface._CHORDS
    assert ("ctrl", "alt", "delete") not in DesktopSurface._CHORDS


def test_resolve_named_folder_under_videos(tmp_path, monkeypatch):
    folder = tmp_path / "Videos" / "jarvis-t23"
    folder.mkdir(parents=True)
    (folder / "a.mp4").write_bytes(b"x")
    (folder / "b.mp4").write_bytes(b"x")
    # Path.home() reads HOME on POSIX but USERPROFILE on
    # Windows (HOME is ignored there), so set both; clear the
    # OneDrive roots so a real redirected Videos copy on the
    # test machine cannot make this ambiguous.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for var in ("OneDrive", "OneDriveConsumer",
                "OneDriveCommercial"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path)
    cmd = CapCutCommand(inputs=["a.mp4", "b.mp4"],
                        folder="jarvis-t23")
    inputs, base = resolve_input_paths(cmd)
    assert base == folder
    assert [p.name for p in inputs] == ["a.mp4", "b.mp4"]
    # A second copy elsewhere is ambiguous, never guessed.
    other = tmp_path / "Desktop" / "jarvis-t23"
    other.mkdir(parents=True)
    (other / "a.mp4").write_bytes(b"x")
    (other / "b.mp4").write_bytes(b"x")
    with pytest.raises(MotorRefusal):
        resolve_input_paths(cmd)


def test_resolve_named_folder_userprofile_and_onedrive(
        tmp_path, monkeypatch):
    # Windows shape: no HOME, profile in USERPROFILE, Videos
    # redirected under OneDrive.
    profile = tmp_path / "profile"
    profile.mkdir()
    folder = tmp_path / "OneDrive" / "Videos" / "clips"
    folder.mkdir(parents=True)
    (folder / "a.mp4").write_bytes(b"x")
    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("OneDrive", str(tmp_path / "OneDrive"))
    monkeypatch.delenv("OneDriveConsumer", raising=False)
    monkeypatch.delenv("OneDriveCommercial", raising=False)
    monkeypatch.chdir(tmp_path)
    cmd = CapCutCommand(inputs=["a.mp4"], folder="clips")
    inputs, base = resolve_input_paths(cmd)
    assert base == folder
    assert inputs == [folder / "a.mp4"]


# ------------------------------------------------- ffmpeg font portability
def test_find_drawtext_font_windows_layout(tmp_path):
    fonts = tmp_path / "Windows" / "Fonts"
    fonts.mkdir(parents=True)
    (fonts / "arial.ttf").write_bytes(b"x")
    (fonts / "arialbd.ttf").write_bytes(b"x")
    env = {"WINDIR": str(tmp_path / "Windows")}
    assert find_drawtext_font(env) == fonts / "arialbd.ttf"
    override = tmp_path / "custom.otf"
    override.write_bytes(b"x")
    env["JARVIS_FONT_FILE"] = str(override)
    assert find_drawtext_font(env) == override
    # A stale override falls through to discovery, not failure.
    env["JARVIS_FONT_FILE"] = str(tmp_path / "gone.ttf")
    assert find_drawtext_font(env) == fonts / "arialbd.ttf"


def test_ffmpeg_filter_path_escapes_windows_drive():
    assert ffmpeg_filter_path(
        r"C:\Windows\Fonts\arialbd.ttf") == \
        r"'C\:/Windows/Fonts/arialbd.ttf'"
    assert ffmpeg_filter_path("/tmp/My Fonts/Arial.ttf") == \
        "'/tmp/My Fonts/Arial.ttf'"


def test_ffmpeg_env_repairs_missing_fontconfig(tmp_path,
                                                monkeypatch):
    # The Windows failure: FONTCONFIG_FILE unset/missing and no
    # default config.  A generated config must be supplied.
    monkeypatch.setenv("FONTCONFIG_FILE",
                       str(tmp_path / "no-such-fonts.conf"))
    env = ffmpeg_env()
    from pathlib import Path
    assert Path(env["FONTCONFIG_FILE"]).is_file()
    assert "<fontconfig>" in Path(
        env["FONTCONFIG_FILE"]).read_text(encoding="utf-8")
    # A real configured file is respected untouched.
    real = tmp_path / "fonts.conf"
    real.write_text("<fontconfig/>", encoding="utf-8")
    monkeypatch.setenv("FONTCONFIG_FILE", str(real))
    assert ffmpeg_env()["FONTCONFIG_FILE"] == str(real)


@needs_ffmpeg
def test_simulated_text_export_without_fontconfig(
        t23_dir, tmp_path, monkeypatch):
    # Reproduce the PC condition in the VM: fontconfig pointed
    # at nothing.  Explicit fontfile + generated config must
    # still render the text overlay (derived text check).
    monkeypatch.setenv("FONTCONFIG_FILE",
                       str(tmp_path / "missing-fonts.conf"))
    cmd = CapCutCommand(
        inputs=[str(t23_dir / "t23-a.mp4")], text="JARVIS T23",
        export_path=str(tmp_path / "text-export.mp4"))
    result = run_capcut(cmd, SimulatedCapCutSurface(),
                        sleeper=lambda s: None)
    assert result.ok, result.error
    names = {c["name"] for c in result.verdict["checks"]
             if c["ok"]}
    assert "text_visible" in names


# ------------------------------------------------- audit holdouts
def test_parser_holdout_synonyms_not_silently_dropped():
    cmd = match_capcut_command(
        "In CapCut edit clip1.mp4 and clip2.mp4, cut the "
        "first clip at 0:02, remove the beginning, shorten "
        "the second by 1s, crossfade between them, title "
        "'Hello World', lower second clip audio to 50%, "
        "export final.mp4 720p")
    assert cmd.inputs == ["clip1.mp4", "clip2.mp4"]
    assert (cmd.split_at_s, cmd.split_target) == (2.0, "first")
    assert cmd.delete_segment == "first"
    assert (cmd.trim_end_s, cmd.trim_target) == (1.0, "second")
    assert cmd.transition == "dissolve"
    assert cmd.text == "Hello World"
    assert (cmd.volume_fraction, cmd.volume_target) == \
        (0.5, "second")
    validate_command(cmd)
    quoted = match_capcut_command(
        "CapCut: import 'my holiday clip.mp4' and export "
        "edited.mp4 at 1080p 30fps")
    assert quoted.inputs == ["my holiday clip.mp4"]


def test_discovery_dump_full_elements_and_volume_value():
    elements = [
        PaintElement("Export", "button", Rect(0, 0, 80, 30)),
        PaintElement("Export", "button", Rect(0, 40, 80, 30)),
        PaintElement("", "custom", Rect(0, 80, 0, 0)),
        PaintElement("Volume", "slider", Rect(0, 120, 200, 20),
                     value="50%"),
        PaintElement("Media", "tab", Rect(0, 160, 60, 20),
                     enabled=False),
    ]
    disc = discover_capcut(elements, process="capcut.exe",
                           title="CapCut", truncated=True)
    dump = disc.dump()
    assert dump["element_count"] == 5
    assert dump["unnamed_count"] == 1
    assert dump["disabled_count"] == 1
    assert dump["zero_bounds_count"] == 1
    assert dump["duplicate_names"] == {"Export": 2}
    assert dump["truncated"] is True
    assert disc.volume_value == pytest.approx(0.5)
    vol = [e for e in dump["elements"]
           if e["name"] == "Volume"][0]
    assert vol["bounds"] == [0, 120, 200, 20]
    assert vol["value"] == "50%"


def test_invalid_capcut_spec_does_not_open_app():
    from friday.human.desktop_routines import \
        match_desktop_command
    plan = match_desktop_command(
        "CapCut edit a.mp4 with a pro template, export o.mp4")
    assert plan is not None and plan.routine == "video_edit"
    assert [s.action for s in plan.steps] == ["video_edit"]


@needs_ffmpeg
def test_simulated_derived_expect_checks_text_and_volume(
        t23_dir):
    # No harness expect dict: the routine must still prove
    # text visibility and the volume ratio from the file.
    cmd = match_capcut_command(T23)
    cmd.folder = str(t23_dir)
    cmd.export_path = "jarvis-t23-derived.mp4"
    assert cmd.expect == {}
    result = run_capcut(cmd, SimulatedCapCutSurface(),
                        sleeper=lambda s: None)
    assert result.ok, result.error
    names = {c["name"] for c in result.verdict["checks"]}
    assert "text_visible" in names
    assert "audio_ratio" in names

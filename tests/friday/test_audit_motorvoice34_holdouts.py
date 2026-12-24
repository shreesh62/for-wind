"""Audit motor/voice/overlay34 holdouts: residual strict-bool,
fabricated success, kill/opt-in, bounds, redaction.

VM-only fakes. No PC/network/mic/speaker; voice never enabled
for real capture (profile flag only drives fake pipelines).
"""
from types import SimpleNamespace

import pytest

from friday.motor.coords import map_stroke_to_canvas
from friday.motor.drawing import star_stroke
from friday.motor.executor import MotorExecutor, RecordingBackend
from friday.motor.paint import PaintElement, discover_paint
from friday.motor.paths import dedupe, polyline_length, telemetry
from friday.motor.plan import (
    MotorPlan, MotorRefusal, MotorStep, Stroke, StrokeStyle)
from friday.motor.primitives import drag_drop_plan
from friday.motor.settle import element_signature
from friday.motor.video_verify import (
    ExportExpectation, probe_media, verify_export)
from friday.overlay.cursor import CursorIntent, VirtualCursor
from friday.overlay.geometry import (
    GeometryRefusal, Monitor, Rect, TargetGeometry,
    geometry_from_observation, virtual_screen)
from friday.overlay.privacy import safe_text
from friday.overlay.progress import ProgressTracker
from friday.overlay.render import draw_commands
from friday.overlay.wiring import run_terminal_tracked
from friday.profile import Profile
from friday.voice.interfaces import (
    KokoroTTS, normalize_pcm, redact_bounded, verbalize_for_speech)
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import VoicePipeline
from friday.voice.smart_turn import SmartTurnDetector
from friday.voice.streaming import InterruptibleSpeaker

HUGE = 10 ** 400
SECRET = "sk-live-1234567890abcdef"


def prof(on=True):
    p = Profile(language="en")
    if on:
        p.set_enabled("voice_listening", True)
    return p


class Tts:
    def synthesize(self, text):
        return b"\x01\x00" * 100


# ------------------------------------------------------------ voice
@pytest.mark.parametrize("ret", [False, 0, "false", "0"])
def test_speak_explicit_play_failure_not_heard(ret):
    pipe = VoicePipeline(prof(), tts=Tts(), play=lambda a: ret)
    assert pipe.speak("Hello there friend.") is False


def test_speak_without_play_wired_is_not_spoken():
    pipe = VoicePipeline(prof(), tts=Tts())
    assert pipe.speak("Hello there friend.") is False
    assert pipe.speak_stream(["Hello there friend. "]) is False


def test_loop_play_and_enqueue_require_optin():
    pipe = VoicePipeline(prof(on=False), tts=Tts())
    played = []
    loop = VoiceLoop(pipe, play_factory=lambda a: played.append(a))
    assert loop.play(b"\x01\x00" * 10) is False
    assert loop._enqueue_audio(b"\x01\x00" * 10) is False
    assert played == [] and not loop.speaker.speaking


def test_loop_chunked_play_kill_midstream_and_falsey_factory():
    pipe = VoicePipeline(prof(), tts=Tts())
    kill = SimpleNamespace(tripped=False)
    played = []
    loop = VoiceLoop(pipe, kill=kill,
                     play_factory=lambda a: played.append(a))
    kill.tripped = True  # tripped after enqueue, before chunk plays
    with pytest.raises(Exception):
        loop._play_chunked(b"\x01\x00" * 10, None)
    assert played == []
    kill.tripped = False
    loop2 = VoiceLoop(VoicePipeline(prof(), tts=Tts()),
                      play_factory=lambda a: "false")
    assert loop2.play(b"\x01\x00" * 10) is False
    with pytest.raises(Exception):
        loop2._play_chunked(b"\x01\x00" * 10, None)


def test_loop_start_corrupt_components_not_ready():
    pipe = VoicePipeline(prof(), tts=Tts())
    pipe.status = lambda: {"components": {
        "wake": "false", "vad": "false", "stt": "false",
        "tts": "false"}}
    loop = VoiceLoop(pipe)
    out = loop.start()
    assert out.get("running") is not True
    assert out["status"] == "models_missing"


@pytest.mark.parametrize("ret", [0, "false"])
def test_speaker_falsey_play_not_heard(ret):
    sp = InterruptibleSpeaker(lambda t: b"\x01\x00" * 10,
                              lambda a, s: ret)
    assert sp.say("hello world")
    assert sp.wait_idle(3)
    assert sp.heard_text == ""
    sp.shutdown()


def test_speaker_say_stream_string_not_iterated_as_chars():
    sp = InterruptibleSpeaker(lambda t: b"\x01\x00",
                              lambda a, s: None)
    assert sp.say_stream("hello world. bye now.") == 0
    assert sp.say_stream(b"hello.") == 0
    sp.shutdown()


def test_voice_huge_int_and_redact_limit_do_not_crash():
    assert SmartTurnDetector("x", threshold=HUGE).threshold == 0.5
    assert redact_bounded("hello world", limit=float("nan"))
    assert len(redact_bounded("x" * 5000, limit=HUGE)) <= 10000
    assert KokoroTTS(volume=float("nan")).volume == 0.0
    assert normalize_pcm([0.5, -0.5], volume=float("nan")) == \
        b"\x00\x00\x00\x00"


def test_verbalize_grouped_card_and_phone_not_spoken():
    out = verbalize_for_speech(
        "card 4111 1111 1111 1111 or 4111.1111.1111.1111 "
        "call 98765 43210")
    assert "4111" not in out and "98765" not in out
    assert "43210" not in out


# ------------------------------------------------------------ motor
class FalseyBackend(RecordingBackend):
    def button_up(self, button="left"):
        super().button_up(button)
        return "false"


def test_executor_release_falsey_is_failure():
    plan = MotorPlan("x", [MotorStep(
        "stroke", stroke=Stroke(points=[(0, 0), (10, 10)]))])
    result = MotorExecutor(
        FalseyBackend(), sleeper=lambda s: None).execute(plan)
    assert result.ok is False


def test_executor_click_falsey_and_key_falsey_fail():
    class B(RecordingBackend):
        def click(self, button="left"):
            return 0

        def key(self, key):
            return "false"
    click = MotorPlan("x", [MotorStep("click", point=(5, 5))])
    assert MotorExecutor(B(), sleeper=lambda s: None).execute(
        click).ok is False
    key = MotorPlan("x", [MotorStep("key", text="enter")])
    assert MotorExecutor(B(), sleeper=lambda s: None).execute(
        key).ok is False


def test_pointer_return_requires_readback():
    class B(RecordingBackend):
        def __init__(self):
            super().__init__(start=(100, 100))
            self._pos = (100, 100)

        def move(self, x, y):
            # Silently does not move (seize/restore unproven).
            self.events.append(("move", x, y))

        def get_position(self):
            return self._pos
    backend = B()
    plan = MotorPlan("x", [MotorStep("move", point=(200, 200))])
    ex = MotorExecutor(backend, sleeper=lambda s: None)
    ex.execute(plan)
    # Origin was (100,100) and pointer never left it in this fake;
    # use a moved-then-stuck variant for the real assertion:
    backend._pos = (200, 200)
    ex2 = MotorExecutor(backend, sleeper=lambda s: None)
    ex2._last_commanded = (200, 200)
    ex2._return_pointer((100, 100))
    assert ex2.pointer_returned is False


def test_motor_huge_int_refusals_not_overflow():
    with pytest.raises((MotorRefusal, ValueError)):
        Stroke(points=[(HUGE, 0), (1, 1)])
    with pytest.raises((MotorRefusal, ValueError)):
        StrokeStyle(size_px=HUGE)
    with pytest.raises((MotorRefusal, ValueError)):
        MotorStep("click", point=(HUGE, 0))
    with pytest.raises((MotorRefusal, ValueError)):
        star_stroke((True, 0.5), 0.2, 0.1)
    with pytest.raises((MotorRefusal, ValueError)):
        dedupe("ab")
    with pytest.raises((MotorRefusal, ValueError)):
        polyline_length(iter([(i, i) for i in range(30000)]))


def test_settle_signature_string_and_unknown_enabled():
    assert element_signature("abc") is None
    el = SimpleNamespace(name="x", role="button", bounds=None,
                         value="")
    sig = element_signature([el])
    assert sig[0][3] is False  # missing enabled is unknown


def test_discovery_duplicate_beyond_cap_not_unique():
    els = [PaintElement("Pencil", "button", Rect(0, 0, 40, 40)),
           PaintElement("Canvas", "pane", Rect(0, 100, 800, 600))]
    els += [PaintElement(f"filler {i}", "text",
                         Rect(0, 0, 10, 10)) for i in range(5000)]
    els.append(PaintElement("Pencil", "button", Rect(50, 0, 40, 40)))
    disc = discover_paint(els, Rect(0, 0, 1000, 800))
    assert "pencil" not in disc.tools


def test_probe_bool_duration_and_no_dimensions_not_ok(tmp_path):
    f = tmp_path / "x.mp4"
    f.write_bytes(b"x" * 100)
    out = ('{"format":{"duration":true},"streams":'
           '[{"codec_type":"video","codec_name":"h264",'
           '"width":0,"height":0,"avg_frame_rate":"30/1"}]}')
    info = probe_media(f, runner=lambda argv: (0, out, ""),
                       which=lambda n: "/bin/ffprobe")
    assert info.ok is False


def test_verify_text_ocr_cannot_pass_without_frame(tmp_path):
    f = tmp_path / "x.mp4"
    f.write_bytes(b"x" * 20000)
    out = ('{"format":{"duration":"5"},"streams":'
           '[{"codec_type":"video","codec_name":"h264",'
           '"width":640,"height":360,"avg_frame_rate":"30/1"}]}')

    def runner(argv):
        return (0, out, "") if argv[0] == "ffprobe" else (1, "", "no")
    exp = ExportExpectation(
        text_probe_s=float("nan"), expect_text="hello",
        ocr_text="hello world", require_audio="false")
    verdict = verify_export(f, exp, runner=runner,
                            which=lambda n: "/bin/" + n)
    assert verdict["ok"] is False


def test_expectation_from_dict_strict_and_bounded():
    exp = ExportExpectation.from_dict({
        "colour_probes": "ab", "text_min_white_fraction": -1,
        "require_audio": "false"})
    assert exp.colour_probes == []
    assert 0 <= exp.text_min_white_fraction <= 1
    assert exp.require_audio is False


# ------------------------------------------------------------ overlay


def test_geometry_unknown_freshness_fails_closed():
    geo = TargetGeometry(
        space="screen", bounds=Rect(0, 0, 10, 10),
        taken_at=1000.0, layout_hash="", window_rect_screen=None)
    with pytest.raises(GeometryRefusal):
        geo.validate_fresh(now=1000.0, current_layout_hash="abc")
    with pytest.raises(GeometryRefusal):
        geo.validate_fresh(now=1000.0,
                           current_window_rect=Rect(0, 0, 100, 100))
    geo2 = TargetGeometry(
        space="dom_viewport_css", bounds=Rect(0, 0, 10, 10),
        taken_at=1000.0, scroll_css=(float("nan"), float("nan")))
    with pytest.raises(GeometryRefusal):
        geo2.validate_fresh(now=1000.0, current_scroll_css=(0, 0))
    assert Rect(float("nan"), 0, 10, 10).intersects(
        Rect(0, 0, 10, 10)) is False
    with pytest.raises(GeometryRefusal):
        virtual_screen([Monitor(Rect(0, 0, 1e308, 10))])


def test_geometry_from_obs_unknown_visible_minimized():
    obs = SimpleNamespace(
        geometry={"viewport_css": [800, 600],
                  "device_pixel_ratio": 1.0,
                  "content_origin_screen": [0, 0]},
        source="dom", surface="browser", snap_id="s",
        taken_at=1000.0)
    geo = geometry_from_observation((10, 10, 50, 20), obs)
    assert geo.page_visible is False
    # Missing minimized is the pinned producer contract; a
    # present-but-corrupt value must fail closed.
    assert geo.window_minimized is False
    obs.geometry["window_minimized"] = "false"
    assert geometry_from_observation(
        (10, 10, 50, 20), obs).window_minimized is True
    obs2 = SimpleNamespace(geometry="junk", source="dom",
                           surface="browser", snap_id="s",
                           taken_at="bad")
    geo2 = geometry_from_observation((10, 10, 50, 20), obs2)
    assert geo2 is not None and geo2.page_visible is False


def test_cursor_mutated_enabled_and_bool_rect():
    cur = VirtualCursor(monitors=[Monitor(Rect(0, 0, 800, 600))])
    cur.settings.enabled = "false"
    cur.follow_point(100, 100)
    assert cur.tick()["visible"] is False
    cur.settings.enabled = True
    intent = cur.intent("t", "click", Rect(True, True, True, True))
    assert intent.visible is False
    summary = CursorIntent("t", "click", label=SECRET,
                           visible="false").summary()
    assert summary["visible"] is False
    assert SECRET not in str(summary)


def test_progress_invalid_step_events_and_action_redaction():
    tr = ProgressTracker()
    tid = tr.create_task("goal")
    tr.plan_ready(tid, [{"action": "click", "label": "one"}])
    before = len(tr.events_since(0)["events"])
    tr.step_done(tid, 99, evidence="done")
    tr.step_failed(tid, "x", evidence="no")
    assert len(tr.events_since(0)["events"]) == before
    assert tr.get(tid)["steps"][0]["status"] != "done"
    tr.step_started(tid, 0, action=SECRET * 20)
    assert SECRET not in str(tr.snapshot())
    tr.waiting_approval(tid, approval_id=SECRET * 20)
    assert SECRET not in str(tr.snapshot())
    assert tr.snapshot(include_finished=float("nan"))["tasks"]


def test_progress_restore_corrupt_times():
    tr = ProgressTracker()
    restored = tr.restore_state({"tasks": [{
        "id": "a", "goal": "g", "state": "done",
        "created_at": HUGE, "finished_at": True,
        "steps": [{"index": 0, "status": "done"}],
        "steps_total": 1}]})
    assert restored == 1
    task = tr.get("a")
    assert task["finished_at"] != 1.0


def test_wiring_terminal_argv_string_and_approved_strict():
    seen = {}

    class Runner:
        def run(self, argv, approved=False):
            seen["argv"] = argv
            seen["approved"] = approved
            return SimpleNamespace(ok=True)
    tr = ProgressTracker()
    with pytest.raises((ValueError, TypeError)):
        run_terminal_tracked(tr, None, Runner(), "ls -la",
                             approved="false")
    run_terminal_tracked(tr, None, Runner(), ["ls"],
                         approved="false")
    assert seen["approved"] is False


def test_render_corrupt_frame_badge_glyph():
    assert draw_commands("junk") == []
    cmds = draw_commands({
        "visible": True, "x": 10, "y": 10, "glyph": SECRET,
        "angle_deg": SECRET,
        "badges": [{"x": 5, "y": 5, "number": SECRET}],
        "trail": iter([{"x": 1, "y": 1}] * 5),
        "label": "hi"})
    assert SECRET not in str(cmds)


def test_safe_text_grouped_card():
    out = safe_text("card 4111 1111 1111 1111 end")
    assert "4111" not in out

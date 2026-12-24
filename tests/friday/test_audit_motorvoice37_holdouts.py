"""Audit motor/voice/overlay37 holdouts.

VM-only fakes/static checks. No PC, network, browser, microphone,
speaker, or Windows calls; voice opt-in is only a fake profile flag.
"""
import io
import json
from types import SimpleNamespace

import pytest

from friday.motor.capcut import discover_capcut
from friday.motor.executor import MotorExecutor, RecordingBackend, Win32PointerBackend
from friday.motor.paint import PaintElement, discover_paint, verify_png
from friday.motor.plan import (
    AbortToken, MotorPlan, MotorRefusal, MotorStep, Stroke)
from friday.motor.settle import element_signature, settle_poll
from friday.motor.video_verify import (
    ExportExpectation, extract_frame, probe_media,
    wav_window_stats)
from friday.overlay.animation import CursorFrame, trail_points
from friday.overlay.cursor import CursorIntent, OverlaySettings, VirtualCursor
from friday.overlay.geometry import (
    GeometryRefusal, Monitor, Rect, TargetGeometry,
    geometry_from_observation)
from friday.overlay.privacy import safe_target_label, safe_text
from friday.overlay.progress import ProgressTracker
from friday.overlay.render import draw_commands, progress_card_commands
from friday.overlay.win32_overlay import Win32OverlayService, _LayeredWindow
from friday.overlay.wiring import dm_dry_run_tracked, signin_tracked
from friday.profile import Profile
from friday.voice.interfaces import (
    KokoroTTS, redact_bounded, verbalize_for_speech)
from friday.voice.pipeline import VoicePipeline
from friday.voice.streaming import InterruptibleSpeaker, SentenceStreamer

HUGE = 10 ** 400
SECRET = "sk-live-37secretvalue987654321"


def prof():
    p = Profile(language="en")
    p.set_enabled("voice_listening", True)
    return p


class Tts:
    def synthesize(self, text):
        return b"\x01\x00" * 20


class SecretText:
    def __str__(self):
        return SECRET


# ---------------------------------------------------------------- voice
@pytest.mark.parametrize("ret", [
    {"ok": False}, {"status": "failed"}, {"ok": True, "status": "error"},
])
def test_speak_dict_failure_not_heard(ret):
    pipe = VoicePipeline(prof(), tts=Tts(), play=lambda a: ret)
    assert pipe.speak("Hello there friend.") is False


def test_speak_truncation_is_reported_not_clean():
    played = []
    pipe = VoicePipeline(prof(), tts=Tts(),
                         play=lambda a: played.append(a))
    text = " ".join(f"Sentence {i}." for i in range(9))
    # Pinned legacy return stays truthy; truncation must be explicit.
    assert pipe.speak(text) is True
    assert pipe.last_speak_truncated is True
    assert pipe.status()["speak_truncated"] is True
    assert len(played) == 6


def test_speak_stream_truncation_is_reported_not_clean():
    pipe = VoicePipeline(prof(), tts=Tts(), play=lambda a: None)
    chunks = [f"Sentence {i}. " for i in range(9)]
    assert pipe.speak_stream(chunks) is True
    assert pipe.last_speak_truncated is True


@pytest.mark.parametrize("checker", [
    lambda: True,
    lambda: "false",
    SimpleNamespace(tripped=True),
    SimpleNamespace(is_set=lambda: True),
])
def test_pipeline_kill_checker_blocks_before_play(checker):
    played = []
    pipe = VoicePipeline(prof(), tts=Tts(),
                         play=lambda a: played.append(a),
                         kill_checker=checker)
    assert pipe.speak("Hello there friend.") is False
    assert played == []


def test_speaker_stream_bad_chunk_is_counted_not_raised():
    sp = InterruptibleSpeaker(lambda t: b"\x01\x00",
                              lambda a, s: None)
    try:
        assert sp.say_stream(["Hello friend. ", 123]) == 1
        assert sp.last_stream_truncated is True
    finally:
        sp.shutdown()


def test_sentence_streamer_truncation_flag():
    streamer = SentenceStreamer()
    streamer.feed("x" * 9000)
    assert streamer.truncated is True
    streamer = SentenceStreamer()
    out = streamer.feed(" ".join(f"S{i}." for i in range(120)) + " ")
    assert len(out) <= 100
    assert streamer.truncated is True


def test_redact_bounded_non_string_secret_not_echoed():
    class BadStr:
        def __str__(self):
            raise RuntimeError(SECRET)

    assert SECRET not in redact_bounded(BadStr())
    assert "correcthorsebatterystaple" not in redact_bounded(
        SimpleNamespace(value="correcthorsebatterystaple"))


@pytest.mark.parametrize("text", [
    "card 4111,1111,1111,1111 end",
    "card 4111/1111/1111/1111 end",
    "card 4111:1111:1111:1111 end",
    "card 4111_1111_1111_1111 end",
    "code 1 2 3 4 5 6 end",
])
def test_verbalize_grouped_digits_not_spoken(text):
    out = verbalize_for_speech(text)
    assert "4111" not in out
    assert "1 2 3 4 5 6" not in out


def test_verbalize_settings_secret():
    view = KokoroTTS(voice=SECRET).settings_view()
    assert SECRET not in json.dumps(view)


# -------------------------------------------------------------- overlay
def _dom(**kw):
    base = dict(space="dom_viewport_css", bounds=Rect(10, 10, 50, 20),
                content_origin_screen=(100, 100),
                device_pixel_ratio=1.0, page_visible=True)
    base.update(kw)
    return TargetGeometry(**base)


def test_dom_missing_or_corrupt_viewport_refuses():
    with pytest.raises(GeometryRefusal):
        _dom().to_screen()
    with pytest.raises(GeometryRefusal):
        _dom(viewport_css=123).to_screen()
    with pytest.raises(GeometryRefusal):
        _dom(viewport_css=(800,)).to_screen()


def test_geometry_safe_helpers_huge_and_generator():
    obs = SimpleNamespace(
        source="dom", surface="browser", snap_id="s", taken_at=HUGE,
        geometry={"content_origin_screen": (0, 0),
                  "viewport_css": (800, 600),
                  "device_pixel_ratio": HUGE,
                  "page_visible": True})
    geo = geometry_from_observation((0, 0, 10, 10), obs)
    assert geo.taken_at == 0.0
    with pytest.raises(GeometryRefusal):
        geo.to_screen()

    consumed = []

    def gen():
        consumed.append(True)
        yield 800
        yield 600

    obs.geometry["viewport_css"] = gen()
    obs.geometry["device_pixel_ratio"] = 1.0
    geo = geometry_from_observation((0, 0, 10, 10), obs)
    assert consumed == []
    with pytest.raises(GeometryRefusal):
        geo.to_screen()


def test_geometry_dicts_sanitize_corrupt_values():
    assert Rect(float("nan"), HUGE, 10, 10).to_dict() == {
        "x": 0.0, "y": 0.0, "w": 10.0, "h": 10.0}
    mon = Monitor(Rect(0, 0, 100, 100), scale=SECRET,
                  primary="false", name=SECRET)
    dumped = json.dumps(mon.to_dict())
    assert SECRET not in dumped
    assert mon.to_dict()["primary"] is False


@pytest.mark.parametrize("text", [
    "card 4111,1111,1111,1111",
    "card 4111/1111/1111/1111",
    "card 4111:1111:1111:1111",
    "card 4111_1111_1111_1111",
    "code 1 2 3 4 5 6",
])
def test_privacy_grouped_digits_and_non_string_secret(text):
    assert "4111" not in safe_text(text)
    assert "1 2 3 4 5 6" not in safe_text(text)
    assert SECRET not in safe_text(SecretText())
    assert SECRET not in safe_target_label(SecretText())


def test_animation_recent_trail_and_corrupt_frame_dict():
    frames = [CursorFrame(0, float(i * 10), 0) for i in range(5010)]
    trail = trail_points(frames, max_points=3, min_spacing_px=1)
    assert trail[-1]["x"] >= 50070
    dumped = CursorFrame(HUGE, float("nan"), 2).to_dict()
    assert dumped["t_ms"] == 0.0 and dumped["x"] == 0.0


def test_cursor_summary_and_mutated_settings_strict():
    intent = CursorIntent("t", SECRET, label="hello",
                          target_rect=Rect(float("nan"), 0, 10, 10))
    summary = intent.summary()
    assert summary["phase"] == "idle"
    assert SECRET not in json.dumps(summary)

    settings = OverlaySettings()
    settings.show_labels = "false"
    settings.show_highlight = "false"
    cursor = VirtualCursor(settings)
    cursor.intent("t", "click", Rect(0, 0, 20, 20), label="Compose")
    assert cursor.label == ""
    assert cursor.highlight is None
    cursor.phase = SECRET
    cursor._visible = "false"
    status = cursor.status()
    assert status["phase"] == "idle"
    assert status["visible"] is False
    assert SECRET not in json.dumps(status, default=str)


def test_progress_huge_attempt_and_geometry_do_not_crash():
    tracker = ProgressTracker()
    tid = tracker.create_task("goal")
    tracker.step_started(tid, 0, attempt=HUGE)
    tracker.cursor_intent(tid, {
        "visible": True, "phase": "click",
        "target": {"x": HUGE, "y": 0, "w": 10, "h": 10}})
    assert tracker.get(tid)["cursor"]["target"] is None


def test_render_grouped_digits_state_and_color_sanitized():
    commands = draw_commands({
        "visible": True, "x": 10, "y": 10, "color": SECRET,
        "label": "card 4111,1111,1111,1111", "glyph": "arrow"})
    assert SECRET not in json.dumps(commands)
    assert "4111" not in json.dumps(commands)
    card = progress_card_commands({"goal": "goal", "state": SECRET})
    assert SECRET not in json.dumps(card)


def test_wiring_dm_truncation_and_signin_without_tracker():
    steps = [SimpleNamespace(action="click", target="row", text="")
             for _ in range(201)]
    plan = SimpleNamespace(recipient="person", app="messages",
                           steps=steps)
    tracker = ProgressTracker()
    out = dm_dry_run_tracked(tracker, None, plan)
    assert out["truncated"] is True
    assert out["steps"] == 200
    task = next(iter(tracker._tasks.values()))
    assert task.state == "unverified"
    result = signin_tracked(None, None, "service",
                            lambda: {"status": "signed_in"})
    assert result == {"status": "signed_in"}


class FakeDll:
    def __init__(self):
        self.calls = []
        self.visible = {}
        self._next = 1000

    def __getattr__(self, attr):
        def call(*args):
            self.calls.append((attr, args))
            if attr in ("CreateWindowExW", "CreateCompatibleDC",
                        "CreateDIBSection", "SelectObject", "GetDC",
                        "GetModuleHandleW"):
                self._next += 1
                return self._next
            if attr == "ShowWindow":
                self.visible[args[0]] = args[1] != 0
                return 1
            if attr == "IsWindowVisible":
                return 1 if self.visible.get(args[0]) else 0
            if attr == "SetWindowDisplayAffinity":
                return "false"
            return 1
        return call


def test_win32_show_hide_readback_and_strict_affinity():
    user32 = FakeDll()
    window = _LayeredWindow(user32, FakeDll(), FakeDll(), "cls")
    assert window.show() is False
    assert window.create(None) is True
    assert window.affinity_applied is False
    assert window.show() is True
    assert window.visible is True
    user32.visible[window.hwnd] = True
    # External state disagrees with a stale believed-hidden flag:
    # hide must still act and read back.
    window.visible = False
    assert window.hide() is True
    assert user32.visible[window.hwnd] is False


def test_win32_render_truncation_and_pump_cap():
    user32 = FakeDll()
    window = _LayeredWindow(user32, FakeDll(), FakeDll(), "cls")
    assert window.create(None)
    commands = [{"op": "circle", "x": 10, "y": 10, "radius": 5}
                for _ in range(513)]
    assert window.render(commands) is False

    service = Win32OverlayService.__new__(Win32OverlayService)
    service.last_pump_error = ""
    calls = {"n": 0}

    class PumpDll:
        def PeekMessageW(self, *args):
            calls["n"] += 1
            return 1 if calls["n"] <= 200 else 0

        def TranslateMessage(self, *args):
            return 1

        def DispatchMessageW(self, *args):
            return 1

    assert service._pump_messages(PumpDll(), max_messages=HUGE) <= 64


# ---------------------------------------------------------------- motor
def test_executor_dict_failures_and_refused_press_no_release():
    class Backend(RecordingBackend):
        def move(self, x, y):
            return {"ok": False}

    plan = MotorPlan(name="p", steps=[MotorStep(
        kind="move", point=(10, 10), label="move")])
    result = MotorExecutor(Backend(), return_pointer=False).execute(plan)
    assert result.ok is False

    events = []

    class PressBackend(RecordingBackend):
        def button_down(self, button="left"):
            events.append("down")
            return {"status": "failed"}

        def button_up(self, button="left"):
            events.append("up")
            return None

    stroke = Stroke(points=[(0, 0), (10, 10)], label="line")
    plan = MotorPlan(name="p", steps=[MotorStep(
        kind="stroke", stroke=stroke, label="line")])
    result = MotorExecutor(PressBackend(),
                           return_pointer=False).execute(plan)
    assert result.ok is False
    assert events == ["down"]


def test_executor_reobserve_corrupt_rect_refuses():
    stroke = Stroke(points=[(0, 0), (10, 10)], label="line")
    plan = MotorPlan(name="p", steps=[MotorStep(
        kind="stroke", stroke=stroke, label="line")])
    result = MotorExecutor(
        RecordingBackend(), return_pointer=False,
        reobserve=lambda checkpoint: False).execute(plan)
    assert result.ok is False


def test_win32_backend_strict_results():
    class User32:
        def SetCursorPos(self, x, y):
            return "false"

        def GetCursorPos(self, pt):
            return "false"

        def SendInput(self, *args):
            return True

    backend = Win32PointerBackend(user32=User32())
    with pytest.raises(MotorRefusal):
        backend.move(1, 1)
    with pytest.raises(MotorRefusal):
        backend.get_position()
    with pytest.raises(MotorRefusal):
        backend.button_down("left")


def test_settle_unknown_baseline_and_signature_identity():
    calls = {"n": 0}

    def discover():
        calls["n"] += 1
        return calls["n"]

    outcome = settle_poll(
        discover, timeout_s=0.03, wait=lambda s: None,
        clock=lambda: calls["n"] * 0.01,
        baseline_signature=None, signature=lambda v: ("same",))
    assert outcome.met is False

    a = SimpleNamespace(name="x", role="button", bounds=None,
                        enabled=True, value="a" * 600 + "1")
    b = SimpleNamespace(name="x", role="button", bounds=None,
                        enabled=True, value="a" * 600 + "2")
    assert element_signature([a]) != element_signature([b])
    c = SimpleNamespace(name=SecretText(), role="button", bounds=None,
                        enabled=True, value="")
    assert SECRET not in repr(element_signature([c]))
    d = SimpleNamespace(name="x", role="button", bounds=(0, 0, 1, 1),
                        enabled=True, value="")
    assert element_signature([d]) is None


def test_abort_token_corrupt_event_and_reason():
    event = SimpleNamespace(is_set=lambda: "false",
                            set=lambda: None)
    token = AbortToken(event)
    assert token.aborted is False
    token.abort(SECRET)
    assert SECRET not in token.reason


def _filler(n=5000):
    return [PaintElement(f"filler {i}", "text", Rect(0, 0, 10, 10))
            for i in range(n)]


def test_paint_duplicate_size_and_fallback_canvas_past_cap():
    elements = [PaintElement("4 px", "button", Rect(0, 0, 20, 20))]
    elements += _filler(4999)
    elements.append(PaintElement("4 px", "button", Rect(0, 0, 20, 20)))
    disc = discover_paint(elements, Rect(0, 0, 1000, 800))
    assert disc.sizes == []

    elements = [PaintElement("pane", "pane", Rect(0, 200, 800, 500))]
    elements += _filler(4999)
    elements.append(PaintElement("other", "pane",
                                 Rect(0, 200, 790, 500)))
    assert discover_paint(elements, Rect(0, 0, 1000, 800)).canvas is None


def test_capcut_duplicates_past_cap_and_dump_redaction():
    base = [
        PaintElement("clip one", "listitem", Rect(0, 0, 100, 40)),
        PaintElement("a.mp4", "listitem", Rect(0, 50, 100, 40)),
        PaintElement("fade", "button", Rect(0, 100, 100, 40)),
        PaintElement("Volume 50%", "slider", Rect(0, 150, 100, 20),
                     value=SECRET),
    ]
    elements = base + _filler(4996) + [
        PaintElement("clip one", "listitem", Rect(0, 0, 100, 40)),
        PaintElement("a.mp4", "listitem", Rect(0, 50, 100, 40)),
        PaintElement("fade", "button", Rect(0, 100, 100, 40)),
        PaintElement("Volume 60%", "slider", Rect(0, 150, 100, 20)),
    ]
    disc = discover_capcut(elements, process="capcut.exe",
                           title=SECRET)
    assert disc.clips == []
    assert disc.bin_items == []
    assert "fade" not in disc.transition_tiles
    assert disc.volume_slider is None
    assert SECRET not in json.dumps(disc.dump(), default=str)
    assert SECRET not in json.dumps(disc.summary(), default=str)


def test_video_verify_huge_and_secret_fields(tmp_path):
    media = tmp_path / "x.mp4"
    media.write_bytes(b"x" * 20000)
    assert extract_frame(media, HUGE, tmp_path / "f.png",
                         which=lambda name: "/bin/ffmpeg") is None
    wav = tmp_path / "x.wav"
    import wave
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * 8000)
    assert wav_window_stats(wav, HUGE, HUGE + 1)["samples"] == 0

    def runner(argv):
        return 0, json.dumps({
            "format": {"duration": "2"},
            "streams": [{"codec_type": "video",
                         "codec_name": SECRET,
                         "width": 100, "height": 100,
                         "avg_frame_rate": "30/1"}]}), ""

    info = probe_media(media, runner=runner,
                       which=lambda name: "/bin/ffprobe")
    assert SECRET not in json.dumps(info.to_dict())
    exp = ExportExpectation.from_dict({
        "ocr_text": SECRET, "expect_text": SECRET,
        "video_codec": SECRET, "tail_colour": SECRET})
    assert SECRET not in json.dumps(exp.to_dict())


def test_paint_verify_corrupt_expectations(tmp_path):
    from PIL import Image
    path = tmp_path / "x.png"
    Image.new("RGB", (20, 20), (0, 0, 0)).save(path)
    assert verify_png(path, min_ink_fraction=HUGE)["ok"] is False
    out = verify_png(path, expect_colors="red")
    assert out["ok"] is False
    assert out["missing_colors"] == ["red"]

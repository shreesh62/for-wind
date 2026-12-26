"""Audit-fixes40 motor/voice/overlay holdouts.

VM-only fakes/static checks. No PC, network, browser, microphone,
speaker, or Windows calls; voice opt-in is only a fake profile flag.
Each test pins a residual defect probe-confirmed on base 593d2a3:
kill not gating the mic path, explicit-failure forms read as
heard/done, dropped-check/truncation-as-clean, contradictory
success fields,
restore identity collisions, PII in card text, unbounded copies
past caps, and raw result serialization.
"""
import time
from types import SimpleNamespace

import pytest

from friday.motor.executor import MotorResult
from friday.motor import paint as _paint
from friday.motor.paint import PaintElement, unique_path
from friday.motor.paths import PathSample, telemetry
from friday.motor.video_verify import ExportExpectation
from friday.overlay.geometry import Rect
from friday.overlay.progress import ProgressTracker
from friday.overlay.render import _display_text
from friday.overlay.win32_overlay import commands_bbox
from friday.overlay.wiring import dm_dry_run_tracked, run_terminal_tracked, scheduler_job_tracked, signin_tracked
from friday.profile import Profile
from friday.voice.interfaces import KokoroTTS
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import OrbState, VoicePipeline

LOUD = b"\xff\x7f" * 512
QUIET = b"\x00\x00" * 512


def prof():
    p = Profile(language="en")
    p.set_enabled("voice_listening", True)
    return p


class Wake:
    def detect(self, frame):
        return True

    def score(self, frame):
        return 0.99


class Vad:
    def probability(self, frame):
        return 0.9 if frame[:1] == b"\xff" else 0.0

    def reset(self):
        pass


class Stt:
    def __init__(self, on_call=None):
        self.calls = 0
        self.on_call = on_call

    def transcribe(self, audio, language="en"):
        self.calls += 1
        if self.on_call:
            self.on_call()
        return "open gmail"


class Tts:
    def synthesize(self, text):
        return b"\x01\x00" * 20


def _utterance(pipe):
    """Wake + speech + hangover silence through feed_frame."""
    out = [pipe.feed_frame(LOUD) for _ in range(15)]
    out += [pipe.feed_frame(QUIET) for _ in range(30)]
    return [o for o in out if o]


# ---------------------------------------------------------------- voice
@pytest.mark.parametrize("checker", [
    lambda: True,          # tripped
    lambda: "false",       # corrupt: only real False is clear
    SimpleNamespace(tripped=True),
])
def test_kill_checker_gates_mic_path_not_only_speech(checker):
    cmds, stt = [], Stt()
    pipe = VoicePipeline(
        prof(), wake=Wake(), vad=Vad(), stt=stt,
        on_command=lambda t: cmds.append(t) or "ok",
        kill_checker=checker)
    assert _utterance(pipe) == []
    assert pipe.state == OrbState.IDLE  # never woke/listened
    assert cmds == [] and stt.calls == 0


def test_kill_tripping_mid_utterance_drops_buffer():
    state = {"killed": False}
    cmds, stt = [], Stt()
    pipe = VoicePipeline(
        prof(), wake=Wake(), vad=Vad(), stt=stt,
        on_command=lambda t: cmds.append(t) or "ok",
        kill_checker=lambda: state["killed"])
    for _ in range(10):
        pipe.feed_frame(LOUD)
    assert pipe.state == OrbState.LISTENING
    state["killed"] = True
    assert _utterance(pipe) == []
    assert pipe.state == OrbState.IDLE
    assert cmds == [] and stt.calls == 0


def test_kill_tripping_during_stt_blocks_command_dispatch():
    state = {"killed": False}
    cmds = []
    stt = Stt(on_call=lambda: state.update(killed=True))
    pipe = VoicePipeline(
        prof(), wake=Wake(), vad=Vad(), stt=stt,
        on_command=lambda t: cmds.append(t) or "ok",
        kill_checker=lambda: state["killed"])
    assert _utterance(pipe) == []
    assert cmds == []


EXPLICIT_FAILURES = [
    {"ok": "false"}, {"ok": 0}, {"success": False},
    {"verified": False}, {"heard": False},
    {"status": "cancelled"}, {"status": "timeout"},
    {"status": "killed"}, "failed", "error", "refused",
    {"status": "done", "success": False},
]


@pytest.mark.parametrize("ret", EXPLICIT_FAILURES)
def test_speak_explicit_failure_forms_not_heard(ret):
    pipe = VoicePipeline(prof(), tts=Tts(), play=lambda a: ret)
    assert pipe.speak("Hello there friend.") is False


@pytest.mark.parametrize("ret", EXPLICIT_FAILURES)
def test_loop_play_explicit_failure_forms_not_played(ret):
    loop = VoiceLoop(VoicePipeline(prof()),
                     play_factory=lambda a: ret)
    assert loop.play(b"\x01\x00" * 100) is False
    with pytest.raises(ValueError):
        loop._play_chunked(b"\x01\x00" * 100, None)


def test_barge_in_dict_refusal_not_fabricated_hard_stop():
    pipe = VoicePipeline(prof(), wake=Wake(), vad=Vad(), stt=Stt(),
                         tts=Tts(), play=lambda a: None)
    pipe.on_interrupt = lambda: {"ok": False}
    pipe._speaking = True
    for _ in range(10):
        pipe.feed_frame(LOUD)
    # Interrupt refused: TTS may still play, so no pending listen
    # on a fabricated hard stop.
    assert pipe._speaking is True
    assert pipe._pending_listen is False


@pytest.mark.parametrize("speed", [float("nan"), float("inf"),
                                   10 ** 9, "fast", True])
def test_kokoro_mutated_speed_clamped_before_engine(speed):
    seen = {}

    class Engine:
        def create(self, text, voice=None, speed=None, lang=None):
            seen["speed"] = speed
            return [0.5] * 1600, 16000

    tts = KokoroTTS(engine=Engine())
    tts.speed = speed
    assert len(tts.synthesize("hello there")) == 3200
    assert seen["speed"] == (2.0 if speed == 10 ** 9 else 0.95)


# -------------------------------------------------------------- overlay
def _states(tracker):
    return [t["state"] for t in
            tracker.snapshot(include_finished=5)["tasks"]]


@pytest.mark.parametrize("result", [
    {"status": "done", "ok": False, "error": "boom"},
    {"status": "ok", "success": False},
    {"status": "done", "error": "boom"},
])
def test_scheduler_success_status_cannot_override_failure(result):
    tracker = ProgressTracker()
    scheduler_job_tracked(
        tracker, None, SimpleNamespace(goal="job"),
        lambda job: result)
    assert _states(tracker) == ["error"]


@pytest.mark.parametrize("result", [
    {"status": "signed_in", "ok": False, "error": "boom"},
    SimpleNamespace(status="signed_in", ok=False, error="boom"),
    {"status": "done", "verified": False},
])
def test_signin_success_status_cannot_override_failure(result):
    tracker = ProgressTracker()
    signin_tracked(tracker, None, "gmail", lambda: result)
    assert _states(tracker) == ["error"]


def test_terminal_approval_classification_never_done():
    tracker = ProgressTracker()
    result = SimpleNamespace(
        ok=True,
        classification=SimpleNamespace(level="approval"),
        detail="")
    run_terminal_tracked(
        tracker, None,
        SimpleNamespace(run=lambda argv, approved=False: result),
        ["ls"])
    assert _states(tracker) == ["waiting_approval"]


def test_dm_dry_run_non_text_step_does_not_crash():
    tracker = ProgressTracker()
    plan = SimpleNamespace(
        recipient="someone", app="messages",
        steps=[SimpleNamespace(action="type", target="box",
                               text=12345)])
    out = dm_dry_run_tracked(tracker, None, plan)
    assert out["dry_run"] is True and out["sent"] is False


def test_restore_duplicate_step_index_not_counted_twice():
    tracker = ProgressTracker()
    tracker.restore_state({"tasks": [{
        "id": "t1", "state": "done", "steps_total": 2,
        "steps": [
            {"index": 0, "label": "one", "status": "done"},
            {"index": 0, "label": "dup", "status": "done"}]}]})
    task = tracker.snapshot(include_finished=5)["tasks"][0]
    assert len(task["steps"]) == 1
    assert task["steps_total"] is None  # total no longer proven


def test_restore_truncated_steps_total_not_fabricated():
    tracker = ProgressTracker()
    steps = [{"index": i, "label": f"s{i}", "status": "done"}
             for i in range(1001)]
    tracker.restore_state({"tasks": [{
        "id": "t1", "state": "done", "steps": steps,
        "steps_total": 1000}]})
    task = tracker.snapshot(include_finished=5)["tasks"][0]
    assert len(task["steps"]) == 1000
    assert task["steps_total"] is None


def test_restore_overlong_or_nonstring_id_skipped_not_collided():
    tracker = ProgressTracker()
    restored = tracker.restore_state({"tasks": [
        {"id": "a" * 128 + "X", "state": "done", "steps": []},
        {"id": "a" * 128 + "Y", "state": "done", "steps": []},
        {"id": 12345, "state": "done", "steps": []}]})
    assert restored == 0
    assert tracker.snapshot(include_finished=5)["tasks"] == []


def test_card_text_masks_email_url_and_path():
    assert _display_text(
        "mail shreesh@example.com please") == "mail [email] please"
    assert _display_text(
        "see https://example.com/private?x=1") == "see [link]"
    assert _display_text(
        r"open C:\Users\shreesh\notes.txt") == "open [path]"
    assert _display_text("Opening Calculator") == \
        "Opening Calculator"


def test_commands_bbox_corrupt_commands_refused_not_crash():
    good = {"op": "glyph", "x": 10, "y": 10}
    bbox = commands_bbox([good])
    assert (bbox.x, bbox.y, bbox.w, bbox.h) == \
        (-48.0, -48.0, 116.0, 116.0)
    assert commands_bbox([good, "junk"]) is None
    assert commands_bbox([good], pad=10 ** 400) is None
    assert commands_bbox([{"op": "glyph", "y": 10}]) is None
    assert commands_bbox([{"op": "circle", "x": 1, "y": 2,
                           "radius": "big"}]) is None
    assert commands_bbox([{"op": "circle", "x": 1, "y": 2,
                           "radius": -5}]) is None
    assert commands_bbox([{"op": "text", "x": 1, "y": 2,
                           "text": "hi", "size": "big"}]) is None
    assert commands_bbox([{"op": "text", "x": 1, "y": 2,
                           "text": "hi",
                           "max_width": -10}]) is None


# ---------------------------------------------------------------- motor
def test_motor_result_to_dict_strict_bounded_redacted():
    result = MotorResult(
        ok="false", plan="draw password=hunter2secretvalue",
        delivery="foreground", steps_done=10 ** 30,
        elapsed_ms=float("inf"),
        corrections=["x" * 5000] * 50,
        evidence="token=abc123secretvalue", error="e" * 5000,
        aborted="false")
    data = result.to_dict()
    assert data["ok"] is False and data["aborted"] is False
    assert "hunter2secretvalue" not in str(data)
    assert "abc123secretvalue" not in str(data)
    assert data["delivery"] == "foreground"
    assert len(data["corrections"]) == 20
    assert [len(c) for c in data["corrections"]] == [300] * 20
    assert len(data["error"]) == 500
    assert data["steps_done"] == 10_000_000
    assert data["plan"] == "draw password=[redacted]"
    assert data["evidence"] == "token=[redacted]"
    assert data["elapsed_ms"] == 0.0


def test_unique_path_exhaustion_never_returns_existing(
        tmp_path, monkeypatch):
    base = tmp_path / "draw.png"
    base.write_bytes(b"x")
    # Pin the stamp: covering a wall-clock window needed ~33k
    # files, and creating them on Windows outran the window, so
    # a genuinely unused later-stamp path was returned (win5).
    stamp = "20261226-120000"
    monkeypatch.setattr(
        _paint.time, "strftime", lambda *a, **k: stamp)
    (tmp_path / f"draw-{stamp}.png").write_bytes(b"x")
    for n in range(2, 1001):
        (tmp_path / f"draw-{stamp}-{n}.png").write_bytes(b"x")
    with pytest.raises(FileExistsError, match="no unused save path"):
        unique_path(base)


def test_export_expectation_excess_checks_not_silently_dropped():
    exp = ExportExpectation(
        colour_probes=[(float(i), "red") for i in range(101)])
    probes = exp.to_dict()["colour_probes"]
    # Excess is marked with the impossible-probe sentinel at
    # the tail, never silently dropped: 100 kept + sentinel.
    assert len(probes) == 101
    assert probes[0] == [0.0, "red"]
    assert probes[99] == [99.0, "red"]
    assert probes[100] == [-1.0, "red"]
    exp = ExportExpectation(
        tone_windows=[((0.0, 1.0), 100.0, 200.0)] * 101)
    assert exp.to_dict()["colour_probes"] == [[-1.0, "red"]]
    assert len(exp.to_dict()["tone_windows"]) == 100
    exp = ExportExpectation(forbidden_colours=["bogus"])
    assert exp.to_dict()["colour_probes"] == [[-1.0, "red"]]
    assert exp.to_dict()["forbidden_colours"] == []
    restored = ExportExpectation.from_dict(
        {"colour_probes": [[0.0, "red"]] * 101})
    assert len(restored.colour_probes) == 101
    assert restored.colour_probes[-1] == (-1.0, "red")
    assert restored.colour_probes[0] == (0.0, "red")
    restored = ExportExpectation.from_dict(
        {"forbidden_colours": ["bogus"]})
    assert restored.colour_probes == [(-1.0, "red")]


def test_telemetry_truncated_or_invalid_is_unknown_not_partial():
    samples = [PathSample(float(i), float(i), 0.0, 1.0)
               for i in range(20002)]
    over = telemetry(samples)
    assert (over.samples, over.length_px, over.duration_ms) == \
        (0, 0, 0)
    mixed = [PathSample(0, 0, 0, 1),
             PathSample(10, float("nan"), 0, 1),
             PathSample(20, 2, 0, 1)]
    mixed_out = telemetry(mixed)
    assert (mixed_out.samples, mixed_out.length_px) == (0, 0)
    good = telemetry([PathSample(0, 0, 0, 1),
                      PathSample(10, 3, 4, 5)], "linear")
    assert good.samples == 2 and good.length_px == 5.0
    assert good.duration_ms == 10.0


class CountingList(list):
    """Records slice spans so unbounded overflow copies show up."""

    def __init__(self, items):
        super().__init__(items)
        self.spans = []

    def __getitem__(self, key):
        if isinstance(key, slice):
            start = key.start or 0
            stop = len(self) if key.stop is None else key.stop
            self.spans.append(stop - start)
        return super().__getitem__(key)


def _filler(count, name="filler"):
    return [PaintElement(name=f"{name}{i}", role="button",
                         bounds=Rect(0, 0, 10, 10), enabled=True)
            for i in range(count)]



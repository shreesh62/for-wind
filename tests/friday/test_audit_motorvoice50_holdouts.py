"""Audit-fixes50 motorvoice holdouts: residual hunt, VM fakes only.

Voice stays off: fake profile flag / fake components only, no mic,
speaker, network, Windows or PC contact.
"""
import struct

import pytest

from friday.motor.coords import map_stroke_to_canvas
from friday.motor.executor import (
    MotorExecutor, MotorResult, RecordingBackend)
from friday.motor.executor import _explicit_failure as motor_failure
from friday.motor.plan import MotorPlan, MotorStep, Stroke
from friday.motor.settle import element_signature, settle_poll
from friday.overlay.animation import CursorFrame
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.privacy import safe_text, step_label
from friday.overlay.progress import ProgressTracker
from friday.overlay.render import _display_text
from friday.overlay.wiring import _contradictory_failure
from friday.profile import Profile
from friday.voice.interfaces import LiveKitWakeDetector, SileroVAD, VoiceDependencyError, clean_transcript, redact_bounded, verbalize_for_speech
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import VoicePipeline
from friday.voice.pipeline import _explicit_failure as pipe_failure
from friday.voice.smart_turn import SmartTurnDetector
from friday.voice.streaming import BargeInGate, InterruptibleSpeaker
from friday.voice.streaming import _explicit_failure as stream_failure

ALL_FAILURE = (motor_failure, pipe_failure, stream_failure,
               _contradictory_failure)

FAILURE_FORMS = [
    {"OK": False}, {"Ok": False}, {b"ok": False}, {" ok ": False},
    {"is_ok": False}, {"isOk": False}, {"succeeded": False},
    {"passed": False}, {"sent": False}, {"landed": False},
    {"confirmed": False}, {"ok": True, "incomplete": True},
    {"ok": True, "unknown": True}, {"ok": True, "pending": True},
    {"ok": True, "unverified": True}, {"ok": True, "rejected": True},
    {"ok": True, "errored": True}, {"ok": True, "state": "failed"},
    {"ok": True, "verdict": "failed"}, {"ok": True, "phase": "error"},
    {"ok": True, "status": 500}, {"ok": True, "status": -1},
    {"ok": True, "rc": 1}, {"ok": True, "exit_code": 2},
    {"ok": True, "returncode": 1}, {"ok": True, "error_code": 5},
    {"ok": True, "detail": {"ok": False}},
    {"ok": True, "payload": {"ok": False}},
    {"ok": True, "data": [False]}, {"ok": True, "data": (False,)},
    {False}, {"failed"}, frozenset([False]),
    "error occurred", "failed to play", "playback failed",
    "could not play", "unable", "unavailable", "abort", "cancel",
    "queued", "running", "in progress", "partially completed",
    "not started", "dropped", "(failed)", "[failed]", '"failed"',
    "failed,", "fail\u200bed", "ｆａｉｌｅｄ",
    {"ok": -1}, {"ok": 2}, {"ok": True, "failed_count": 1},
    {"ok": True, "errorMessage": "boom"}, {"ok": True, "err": "boom"},
    {"ok": True, "message": "failed"},
    {"ok": True, "reason": "timeout"},
    {"done": True, "steps_failed": 1},
    {"ok": True, "OK": False},
]


@pytest.mark.parametrize("value", FAILURE_FORMS)
def test_explicit_failure_residual_forms_all_copies(value):
    for fn in ALL_FAILURE:
        assert fn(value) is True, (fn, value)


def test_explicit_failure_benign_forms_stay_clean():
    for value in (True, None, {"ok": True, "status": 200},
                  {"ok": 1, "sent": True, "state": "done"},
                  {"ok": True, "message": "done", "rc": 0},
                  {"ok": True, "failed_count": 0},
                  {"ok": True, "data": [True]},
                  {"status": "completed", "detail": {"ok": True}},
                  "done", "no error", "error free"):
        for fn in ALL_FAILURE:
            assert fn(value) is False, (fn, value)


def _profile():
    profile = Profile(language="en")
    profile.set_enabled("voice_listening", True)
    return profile


def _pipe(on_command, on_command_stream=None, stt=None):
    class Stt:
        def transcribe(self, audio, language="en"):
            return "open gmail"

    class Tts:
        def synthesize(self, text):
            return b"\x01\x00" * 20

    pipe = VoicePipeline(
        _profile(), stt=stt or Stt(), tts=Tts(),
        play=lambda audio: True, on_command=on_command,
        on_command_stream=on_command_stream)
    pipe._buffer = [b"\xff\x7f" * 512] * 10
    return pipe


def test_stream_generator_raise_midway_no_sync_duplicate():
    sync_calls = []

    def gen():
        yield "Working on it. "
        raise RuntimeError("producer acted then failed")

    pipe = _pipe(lambda t: sync_calls.append(t) or "ok",
                 lambda t: gen())
    assert pipe._finish_utterance() == "open gmail"
    assert sync_calls == []


def test_stream_generator_raise_first_next_no_sync_duplicate():
    sync_calls = []

    def gen():
        raise RuntimeError("producer acted then failed")
        yield "never"

    pipe = _pipe(lambda t: sync_calls.append(t) or "ok",
                 lambda t: gen())
    assert pipe._finish_utterance() == "open gmail"
    assert sync_calls == []


def test_voice_off_during_stt_blocks_dispatch():
    profile = _profile()

    class Stt:
        def transcribe(self, audio, language="en"):
            profile.set_enabled("voice_listening", False)
            return "open gmail"

    sync_calls = []
    pipe = _pipe(lambda t: sync_calls.append(t) or "ok", stt=Stt())
    pipe.profile = profile
    assert pipe._finish_utterance() is None
    assert sync_calls == []


def test_voice_off_in_stream_producer_blocks_sync_fallback():
    sync_calls = []
    pipe = _pipe(lambda t: sync_calls.append(t) or "ok")

    def stream(text):
        pipe.profile.set_enabled("voice_listening", False)
        return None

    pipe.on_command_stream = stream
    assert pipe._finish_utterance() == "open gmail"
    assert sync_calls == []


def test_corrupt_paused_unknown_blocks_voice_start_and_frames():
    class Kill:
        tripped = False
        paused = "unknown"

    pipe = _pipe(lambda t: "ok")
    pipe.kill_checker = Kill()
    assert pipe._kill_blocked() is True
    loop = VoiceLoop(pipe, kill=Kill())
    assert loop._kill_tripped() is True
    assert loop.start()["running"] is False
    assert loop.feed_frames([b"\x00" * 1024]) == []


def test_wake_corrupt_verdict_and_mutated_threshold_not_wake():
    frame = struct.pack("<512h", *([1000] * 512))
    for extra in ({"OK": False}, {"state": "failed"},
                  {"status": 500}, {"ok": "maybe"},
                  {"incomplete": True}, {"errorMessage": "boom"}):
        result = {"hey_jarvis": 0.99, **extra}

        class Model:
            def predict(self, audio, _result=result):
                return _result

        assert LiveKitWakeDetector(model=Model()).score(frame) == 0.0

    class Quiet:
        def predict(self, audio):
            return {"hey_jarvis": 0.0, "other": 0.99}

    det = LiveKitWakeDetector(model=Quiet())
    det.threshold = 0.0
    assert det.detect(frame) is False
    det.model_name = "other"
    det.threshold = 0.5
    # model_name mutation alone is the caller's config; a corrupt
    # (non-text) name must never read another model's score.
    det.model_name = None
    assert det.score(frame) == 0.0


def test_vad_and_smart_turn_mutated_threshold_not_fabricated():
    vad = SileroVAD(session=lambda audio, sr: 0.0)
    vad.threshold = 0.0
    assert vad.is_speech(b"\x00" * 1024) is False

    class Session:
        def get_inputs(self):
            return [type("I", (), {"name": "x"})()]

        def run(self, _none, _inputs):
            return [[-10.0, 10.0]]

    turn = SmartTurnDetector("x.onnx", session=Session())
    with pytest.raises(ValueError):
        turn.probability(b"\x01\x00" * 512)
    assert turn(b"\x01\x00" * 512) is True  # documented fallback


def test_clean_transcript_hallucination_obfuscation():
    silence = b"\x00" * 32000
    assert clean_transcript("thank\u200byou", silence) == ""
    assert clean_transcript("Ｔｈａｎｋ ｙｏｕ", silence) == ""


SECRET_CASES = [
    "**password**: hunter2secret", "pass**word**: hunter2secret",
    "pass-phrase is correcthorsebattery", "mpin 4839",
    "date of birth is 12 January 2009", "code is 483920",
]
LEAKS = ["hunter2secret", "correcthorsebattery", "4839", "2009",
         "483920"]


def test_secret_labels_masked_safe_spoken_display():
    for text in SECRET_CASES:
        for rendered in (safe_text(text), redact_bounded(text),
                         verbalize_for_speech(text),
                         _display_text(text)):
            for leak in LEAKS:
                assert leak not in rendered, (text, rendered)


def test_spoken_never_raw_url_path_id():
    cases = [
        "see example.com/secret/path now", "open ftp://host/file",
        "open file:///home/shreesh/secret.txt",
        "mail mailto:a@b.com", "path C:/Users/Shreesh/secret.txt",
        "home ${HOME}/secret", "lower $home/secret",
        "id 550e8400-e29b-41d4-a716-446655440000",
        "hash " + "a1" * 32, "ip 192.168.1.1 here",
        "mac aa:bb:cc:dd:ee:ff",
    ]
    for text in cases:
        spoken = verbalize_for_speech(text)
        for leak in ("example.com", "ftp", "file:", "mailto",
                     "C:", "HOME", "550e8400", "a1a1", "192.168",
                     "aa,bb"):
            assert leak not in spoken, (text, spoken)
    assert "example.com/secret" not in safe_text(cases[0])
    assert "550e8400" not in safe_text(cases[7])
    assert "192.168" not in safe_text(cases[9])


def test_secret_field_typing_labels_widened():
    for field in ("mpin", "pass-phrase", "sessionId", "signingKey",
                  "verificationCode", "otpCode", "pinCode",
                  "pass\u200bword", "recovery code", "backup code",
                  "mnemonic", "card number", "account number",
                  "security answer", "authenticator"):
        assert "characters" not in step_label(
            "type", field, typed_chars=6), field


def test_progress_replan_dropping_steps_not_fabricated_done():
    tracker = ProgressTracker(clock=lambda: 100.0)
    tid = tracker.create_task("g", task_id="t1")
    tracker.plan_ready(tid, [{"action": "click", "target": "A"},
                             {"action": "click", "target": "B"},
                             {"action": "click", "target": "C"}])
    tracker.step_started(tid, 0, action="click", target="A")
    tracker.step_done(tid, 0)
    tracker.plan_ready(tid, [{"action": "click", "target": "A"}])
    card = tracker.get(tid)
    assert card["steps_total"] is None
    assert card["fraction"] is None


def test_progress_step_beyond_known_total_not_extend_total():
    tracker = ProgressTracker(clock=lambda: 100.0)
    tid = tracker.create_task("g", task_id="t1")
    tracker.plan_ready(tid, [{"action": "click", "target": "A"}])
    tracker.step_started(tid, 5, action="click", target="F")
    card = tracker.get(tid)
    assert card["steps_total"] is None or card["steps_total"] == 1
    assert len(card["steps"]) == 1


def test_progress_restore_gaps_and_contradictions_not_done():
    tracker = ProgressTracker(clock=lambda: 100.0)
    tracker.restore_state({"tasks": [
        {"id": "a", "goal": "g", "state": "done",
         "steps_total": 2,
         "steps": [{"index": 0, "label": "A", "status": "done"},
                   {"index": 2, "label": "C", "status": "done"}]},
        {"id": "b", "goal": "g", "state": "done",
         "steps_total": 2,
         "steps": [{"index": 0, "label": "A", "status": "done"},
                   {"index": 1, "label": "B", "status": "failed"}]},
        {"id": "c", "goal": "g", "state": "waiting_approval",
         "cancel_requested": True, "steps": []},
    ]})
    assert tracker.get("a")["steps_total"] is None
    assert tracker.get("b")["state"] != "done"
    assert tracker.get("c")["cancel_requested"] is True


def test_progress_task_done_while_waiting_not_done():
    tracker = ProgressTracker(clock=lambda: 100.0)
    tid = tracker.create_task("g", task_id="t1")
    tracker.waiting_approval(tid, approval_id="a1")
    tracker.task_done(tid)
    assert tracker.get(tid)["state"] != "done"


def test_settle_corrupt_signature_and_baseline_plus_conclusive():
    now = {"t": 0.0}

    def wait(seconds):
        now["t"] += seconds

    outcome = settle_poll(
        lambda: [1], timeout_s=0.25, wait=wait,
        clock=lambda: now["t"], signature=lambda v: False)
    assert outcome.met is False

    now["t"] = 0.0
    outcome = settle_poll(
        lambda: [1], timeout_s=0.25, wait=wait,
        clock=lambda: now["t"], conclusive=lambda v: True,
        baseline_signature=(1,), signature=lambda v: (1,))
    assert outcome.met is False


def test_element_signature_negative_bounds_unknown():
    class Bounds:
        x = y = 0
        w = h = -5

    class El:
        name = "Send"
        role = "button"
        bounds = Bounds()
        enabled = True
        value = ""

    assert element_signature([El()]) is None


def test_executor_step_snapshot_emit_mutation_not_dispatched():
    backend = RecordingBackend()
    step = MotorStep("type", text="hello")
    plan = MotorPlan(name="p", steps=[step])

    def on_event(event):
        if event.get("kind") == "step":
            step.text = "mutated secret"

    executor = MotorExecutor(
        backend, on_event=on_event, clock=lambda: 0.0,
        sleeper=lambda s: None, return_pointer=False)
    result = executor.execute(plan)
    # Snapshot/revalidate: a step mutated by the emit hook is
    # refused whole; neither the original nor the mutated
    # text is dispatched on a changed plan.
    assert result.ok is False
    assert not any(e[0] == "type" for e in backend.events)


def test_executor_backend_delivery_mutation_stops():
    backend = RecordingBackend()
    steps = [MotorStep("move", point=(10, 10)),
             MotorStep("click", point=(10, 10))]
    plan = MotorPlan(name="p", steps=steps)

    def on_event(event):
        if event.get("kind") == "step":
            backend.delivery = "virtual"

    executor = MotorExecutor(
        backend, on_event=on_event, clock=lambda: 0.0,
        sleeper=lambda s: None, return_pointer=False)
    result = executor.execute(plan)
    assert result.ok is False
    assert not any(e[0] == "down" for e in backend.events)


def test_motor_result_contradictory_not_ok_serialised():
    result = MotorResult(ok=True, plan="p", delivery="foreground",
                         steps_done=5, steps_total=2,
                         error="failed", aborted=True)
    view = result.to_dict()
    assert view["ok"] is False
    assert view["steps_done"] <= view["steps_total"]


def test_plan_telemetry_label_redacted():
    plan = MotorPlan(name="p", steps=[MotorStep(
        "stroke", stroke=Stroke(
            points=[(0, 0), (10, 10)],
            label="pass-phrase is correcthorsebattery"))])
    assert "correcthorse" not in str(plan.telemetry())
    assert "correcthorse" not in str(plan.steps[0].stroke.to_dict())


def test_cursor_frame_to_dict_clamped():
    view = CursorFrame(t_ms=-5, x=0, y=0, progress=2.0,
                       scale=-1.0, opacity=3.0).to_dict()
    assert view["t_ms"] >= 0
    assert 0 <= view["progress"] <= 1
    assert view["scale"] >= 0
    assert 0 <= view["opacity"] <= 1


def test_barge_gate_mutated_thresholds():
    gate = BargeInGate(frames_needed=4, energy_floor=0.02)
    gate.frames_needed = 0
    gate.energy_floor = 0.0
    loud = struct.pack("<512h", *([20000] * 512))
    assert gate.feed(loud, True) is False
    assert gate.feed(loud, True) is False
    assert gate.feed(loud, True) is False


def test_speaker_heard_text_redacted_and_clock_raise():
    speaker = InterruptibleSpeaker(
        synthesize=lambda text: b"\x01\x00" * 10,
        play=lambda audio, stop: True)
    assert speaker.say("pass-phrase is correcthorsebattery")
    assert speaker.wait_idle(timeout=2.0)
    assert "correcthorse" not in speaker.heard_text
    speaker._clock = lambda: (_ for _ in ()).throw(RuntimeError("x"))
    assert speaker.interrupt() == []
    assert speaker.maybe_resume() is False
    speaker.shutdown()

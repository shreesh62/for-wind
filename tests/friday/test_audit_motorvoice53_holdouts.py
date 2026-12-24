"""audit-fixes53 motorvoice53 holdouts: final residual sweep.

VM-only fakes/static: no PC, network, mic, speaker or Windows.
Voice stays off; these probe verdict/secret/kill/progress/
snapshot honesty only.
"""
import math

import pytest

from friday.motor.executor import (
    MotorExecutor, MotorResult, RecordingBackend,
    _explicit_failure as motor_failure)
from friday.motor.plan import (
    MotorPlan, MotorRefusal, MotorStep, Stroke, group_by_style)
from friday.motor.primitives import drag_drop_plan, rotate_plan
from friday.motor.settle import element_signature
from friday.overlay.animation import CursorFrame, trail_points
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.privacy import safe_text, step_label
from friday.overlay.progress import ProgressTracker
from friday.overlay.wiring import _explicit_failure as wiring_failure
from friday.voice.interfaces import (
    LiveKitWakeDetector, SileroVAD, verbalize_for_speech)
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import (
    OrbState, VoicePipeline, _explicit_failure as pipe_failure)
from friday.voice.smart_turn import SmartTurnDetector
from friday.voice.streaming import (
    InterruptibleSpeaker, _explicit_failure as stream_failure)

ALL_FAILURE = [wiring_failure, stream_failure, pipe_failure,
               motor_failure]


@pytest.mark.parametrize("check", ALL_FAILURE)
@pytest.mark.parametrize("value", [
    {"ok": True, "status_code": 500},
    {"ok": True, "http_status": 404},
    {"ok": True, "errno": 2},
    {"ok": True, "traceback": "boom"},
    {"ok": True, "failures": 2},
    {"ok": True, "failed_steps": 1},
    {"ok": True, "error_occurred": True},
    {"ok": True, "has_failed": True},
    {"ok": True, "was_sent": False},
    {"ok": True, "is_done": False},
    {"ok": True, "details": {"ok": False}},
    {"ok": True, "sub_result": {"ok": False}},
    {"ok": True, "message": "never sent"},
    "never_sent", "no_delivery", "undelivered", "uncompleted",
    "notdone", "timedout", "without_success",
    "delivery_not_confirmed", "send_not_completed",
])
def test_contradictory_verdict_shapes_fail(check, value):
    assert check(value) is True


@pytest.mark.parametrize("check", ALL_FAILURE)
@pytest.mark.parametrize("value", [
    {"ok": True, "status_code": 200},
    {"ok": True, "errno": 0, "failures": 0},
    "no_error", "not_failed", "never_failed",
])
def test_clear_verdict_shapes_stay_clear(check, value):
    assert check(value) is False


@pytest.mark.parametrize("text,leak", [
    ("pass word is hunter2x", "hunter2x"),
    ("secretkey abcdef123456", "abcdef123456"),
    ("seedphrase alpha beta gamma", "beta"),
    ("seed phrase alpha beta gamma. Done now", "beta"),
    ("card 4111-1111-1111-1111", "1111"),
])
def test_secret_shapes_never_shown_or_spoken(text, leak):
    assert leak not in safe_text(text)
    assert leak not in verbalize_for_speech(text)


def test_secret_field_labels_hide_typed_count():
    assert step_label("type", "pass word field",
                      typed_chars=8) == "Typing in a secure field"
    assert step_label("type", "verificationcode",
                      typed_chars=6) == "Typing in a secure field"


def test_settle_signature_refuses_unbounded_identity():
    class El:
        name = "x"
        role = "button"
        enabled = True
        value = ""
        bounds = None
        control_id = "A" * 100000
        window_id = "w"
        selected = False
    assert element_signature([El()]) is None


def test_progress_pause_request_blocks_done():
    tracker = ProgressTracker(clock=lambda: 100.0)
    tid = tracker.create_task("goal", task_id="x1")
    tracker.task_started(tid)
    tracker.plan_ready(tid, [{"label": "A"}])
    assert tracker.request_pause(tid) is True
    tracker.task_done(tid)
    assert tracker.get(tid)["state"] != "done"


def test_progress_corrupt_clock_and_id():
    tracker = ProgressTracker(clock=lambda: "now")
    tid = tracker.create_task("goal")
    assert tracker.snapshot()["tasks"][0]["elapsed_s"] == 0.0
    assert tracker.get(["x"]) is None
    assert tid


def test_progress_duplicate_id_different_lane_refused():
    tracker = ProgressTracker(clock=lambda: 1.0)
    assert tracker.create_task("same", task_id="d",
                               lane="terminal") == "d"
    assert tracker.create_task("same", task_id="d",
                               lane="scheduled") == ""


def test_progress_terminal_step_not_reverified_and_cursor_dedup():
    tracker = ProgressTracker(clock=lambda: 1.0)
    tid = tracker.create_task("goal")
    tracker.plan_ready(tid, [{"label": "A"}])
    tracker.step_done(tid, 0)
    tracker.step_verifying(tid, 0)
    assert tracker.get(tid)["state"] != "verifying"
    tracker.task_done(tid)
    for _ in range(3):
        tracker.cursor_intent(tid, {"visible": True,
                                    "phase": "success",
                                    "label": "Done"})
    kinds = [e["kind"] for e in tracker.events_since(0)["events"]]
    assert kinds.count("cursor_intent") == 1


def test_motor_result_corrupt_error_or_abort_not_ok():
    result = MotorResult(ok=True, plan="p", delivery="foreground",
                         steps_done=5, steps_total=2, error=123,
                         aborted="false")
    assert result.to_dict()["ok"] is False
    assert result.to_dict()["steps_done"] == 2


def test_kill_stopped_shape_blocks_pipeline_and_loop():
    class Profile:
        toggle_levels = {"voice_listening": 1}
        wake_phrase = "hey jarvis"
        language = "en"

    class Kill:
        stopped = True
        tripped = False

    pipeline = VoicePipeline(Profile(), kill_checker=Kill())
    assert pipeline._kill_blocked() is True
    loop = VoiceLoop.__new__(VoiceLoop)
    loop.kill = Kill()
    assert loop._kill_tripped() is True


def test_pipeline_corrupt_state_resets():
    class Profile:
        toggle_levels = {"voice_listening": 1}
        wake_phrase = "hey jarvis"
        language = "en"
    pipeline = VoicePipeline(Profile())
    pipeline.state = "bogus"
    pipeline.reset_transient()
    assert pipeline.state is OrbState.IDLE


def test_speaker_resume_corrupt_window():
    speaker = InterruptibleSpeaker(lambda t: b"\x00\x00",
                                   lambda a, s: None)
    speaker._interrupted_rest = ["hello"]
    speaker._interrupted_at = 0.0
    speaker.resume_window_s = "x"
    speaker._clock = lambda: 100.0
    assert speaker.maybe_resume() is False


def test_wake_status_code_and_numpy_score():
    np = pytest.importorskip("numpy")

    class Bad:
        def predict(self, audio):
            return {"hey_jarvis": 0.99, "status_code": 500}

    class Good:
        def predict(self, audio):
            return {"hey_jarvis": np.float32(0.99)}

    frame = b"\x01\x00" * 512
    assert LiveKitWakeDetector(model=Bad()).score(frame) == 0.0
    assert LiveKitWakeDetector(model=Good()).score(frame) > 0.9


def test_vad_extra_logits_unknown():
    np = pytest.importorskip("numpy")

    class Session:
        def run(self, _none, inputs):
            return [np.array([[0.9, 0.1]], dtype=np.float32),
                    np.zeros((2, 1, 128), dtype=np.float32)]

    vad = SileroVAD(session=Session())
    assert vad.probability(b"\x01\x00" * 512) == 0.0


def test_smart_turn_no_inputs_typed():
    class Session:
        def get_inputs(self):
            return []

        def run(self, *args):
            return [[0.0]]

    detector = SmartTurnDetector("x", session=Session())
    with pytest.raises(ValueError):
        detector.probability(b"\x00\x00" * 100)


def test_trail_and_group_corrupt_refused():
    assert trail_points([CursorFrame(0, 1e308, 0),
                         CursorFrame(0, 0, 0)]) == []
    with pytest.raises(MotorRefusal):
        group_by_style([object()])


def test_executor_later_step_mutation_refused():
    backend = RecordingBackend()
    plan = MotorPlan(
        name="p", delivery="foreground", space="screen",
        steps=[MotorStep("move", point=(10, 10)),
               MotorStep("type", text="hello")])
    original_move = backend.move

    def mutating_move(x, y):
        plan.steps[1].text = "changed"
        return original_move(x, y)

    backend.move = mutating_move
    result = MotorExecutor(
        backend, sleeper=lambda s: None,
        return_pointer=False).execute(plan)
    assert result.ok is False
    assert ("type", 7) not in backend.events
    assert all(event[0] != "type" for event in backend.events)


def test_executor_delivery_flip_mid_stroke_refused():
    backend = RecordingBackend()
    stroke = Stroke(points=[(0, 0), (50, 0), (100, 0)],
                    label="line")
    plan = MotorPlan(name="p", delivery="foreground",
                     space="screen",
                     steps=[MotorStep("stroke", stroke=stroke)])
    original_move = backend.move
    calls = {"n": 0}

    def flipping_move(x, y):
        calls["n"] += 1
        if calls["n"] == 3:
            backend.delivery = "virtual"
        return original_move(x, y)

    backend.move = flipping_move
    result = MotorExecutor(
        backend, sleeper=lambda s: None,
        return_pointer=False).execute(plan)
    assert result.ok is False
    assert not backend.buttons_held

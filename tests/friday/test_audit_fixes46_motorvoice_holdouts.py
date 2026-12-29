"""Audit-fixes46 motorvoice holdouts: smallest-residual hunt.

VM-only fakes. No PC/mic/speaker/Windows; voice opt-in is only a
fake profile flag. Pinned preserved: speak truncation flag and
speak True = accepted/played, not heard (not re-asserted here
beyond benign explicit-failure forms staying clean).
"""
import struct

import pytest

from friday.motor.capcut import CapCutDiscovery
from friday.motor.executor import MotorExecutor, RecordingBackend
from friday.motor.executor import _explicit_failure as motor_failure
from friday.motor.paint import PaintElement
from friday.motor.plan import MotorPlan, MotorStep
from friday.motor.settle import settle_poll
from friday.overlay.geometry import Rect
from friday.overlay.privacy import safe_text, step_label
from friday.overlay.progress import ProgressTracker
from friday.overlay.wiring import _contradictory_failure
from friday.profile import Profile
from friday.voice.interfaces import LiveKitWakeDetector, verbalize_for_speech
from friday.voice.pipeline import VoicePipeline
from friday.voice.pipeline import _explicit_failure as pipe_failure
from friday.voice.streaming import _explicit_failure as stream_failure

FAILURE_FORMS = [
    {"status": False}, {"status": 0}, {"status": ["failed"]},
    {"result": False}, {"data": "failed"}, {"outcome": 0},
    {"approved": False}, {"accepted": False}, {"played": False},
    {"spoken": False}, {"complete": False}, {"finished": False},
    {"ok": True, "approved": "denied"},
    {"status": "not ok"}, {"status": "not-ok"},
    {"status": "failed!"}, {"status": "unsuccessful"},
    {"status": "rejected"}, {"status": "declined"},
    {"status": "errored"}, {"status": "not heard"},
    {"timed_out": True}, {"truncated": True, "ok": True},
    {"failed": "maybe"}, {"blocked": "unknown"},
    {"ok": "maybe"}, {"done": None}, {"ok": []},
    [True] * 16 + [False],
]


@pytest.mark.parametrize("value", FAILURE_FORMS)
def test_explicit_failure_residual_forms_all_copies(value):
    assert motor_failure(value) is True
    assert pipe_failure(value) is True
    assert stream_failure(value) is True
    assert _contradictory_failure(value) is True


def test_explicit_failure_benign_forms_stay_clean():
    for value in (True, None, {"ok": True, "status": "done"},
                  {"failed": False, "ok": True}, {"error": ""},
                  {"approved": True, "played": True},
                  {"truncated": False, "ok": True},
                  {"status": "done", "result": {"ok": True}}):
        assert motor_failure(value) is False
        assert pipe_failure(value) is False
        assert _contradictory_failure(value) is False


def test_wake_score_beside_contradictory_failure_not_wake():
    frame = struct.pack("<512h", *([1000] * 512))
    for extra in ({"status": "failed"}, {"ok": False},
                  {"failed": "yes"}, {"approved": False},
                  {"status": False}):
        result = {"hey_jarvis": 0.99, **extra}

        class Model:
            def predict(self, audio, _result=result):
                return _result

        assert LiveKitWakeDetector(model=Model()).score(frame) == 0.0


def _pipe(on_command, on_command_stream):
    profile = Profile(language="en")
    profile.set_enabled("voice_listening", True)

    class Stt:
        def transcribe(self, audio, language="en"):
            return "open gmail"

    class Tts:
        def synthesize(self, text):
            return b"\x01\x00" * 20

    pipe = VoicePipeline(
        profile, stt=Stt(), tts=Tts(), play=lambda audio: True,
        on_command=on_command, on_command_stream=on_command_stream)
    pipe._buffer = [b"\xff\x7f" * 512] * 10
    return pipe


def test_stream_producer_raise_no_sync_duplicate():
    sync_calls = []

    def stream(text):
        raise RuntimeError("producer may have acted")

    pipe = _pipe(lambda t: sync_calls.append(t) or "ok", stream)
    assert pipe._finish_utterance() == "open gmail"
    assert sync_calls == []


def test_stream_reply_form_no_sync_duplicate():
    sync_calls = []
    pipe = _pipe(lambda t: sync_calls.append(t) or "ok",
                 lambda t: "already answered")
    assert pipe._finish_utterance() == "open gmail"
    assert sync_calls == []


def test_stream_none_still_sync_first_execution():
    sync_calls = []
    pipe = _pipe(lambda t: sync_calls.append(t) or "ok",
                 lambda t: None)
    assert pipe._finish_utterance() == "open gmail"
    assert sync_calls == ["open gmail"]


def test_secret_label_residual_forms_masked():
    assert safe_text("pass phrase is hunter2secret") == \
        "pass phrase [redacted]"
    assert safe_text("pwd hunter2secret") == "pwd [redacted]"
    assert safe_text("address is 12 MG Road, Thane") == \
        "address: [address]"
    assert safe_text("born 1 Feb 2009") == "born [date]"
    assert safe_text("social security number 123 45 6789") == \
        "social security number [redacted]"
    assert verbalize_for_speech(
        "pass phrase is hunter2secret") == \
        "pass phrase redacted"
    assert verbalize_for_speech(
        "home address 12 MG Road, Thane") == "home address address"
    assert verbalize_for_speech(
        "date of birth 01/02/2009") == "date of birth date"
    for field in ("passphrase", "seed phrase", "verification code",
                  "ssn", "private key"):
        assert step_label("type", field, typed_chars=12) == \
            "Typing in a secure field", field


def test_settle_corrupt_require_stable_not_downgraded():
    calls = {"n": 0}

    def discover():
        calls["n"] += 1
        return calls["n"]

    now = {"t": 0.0}

    def wait(seconds):
        now["t"] += seconds

    outcome = settle_poll(
        discover, timeout_s=0.25, wait=wait,
        clock=lambda: now["t"], conclusive=lambda v: True,
        require_stable="yes", signature=lambda v: (v,))
    assert outcome.met is False


def test_progress_done_step_not_restarted_or_refailed():
    tracker = ProgressTracker(clock=lambda: 100.0)
    tid = tracker.create_task("g", task_id="t1")
    tracker.plan_ready(tid, [{"action": "click", "target": "A"}])
    tracker.step_started(tid, 0, action="click", target="A")
    tracker.step_done(tid, 0)
    tracker.step_failed(tid, 0, evidence="late", will_retry=True)
    tracker.step_started(tid, 0, action="click", target="A",
                         attempt=2)
    tracker.step_done(tid, 0)
    assert tracker.get(tid)["steps"][0]["status"] == "done"
    kinds = [e["kind"] for e in tracker.events_since(0)["events"]]
    assert kinds.count("step_done") == 1
    assert kinds.count("step_started") == 1


def test_executor_plan_mutation_after_validation_not_executed():
    backend = RecordingBackend()
    steps = [MotorStep("move", point=(10, 10)),
             MotorStep("type", text="hello")]
    plan = MotorPlan(name="p", steps=steps)

    mutated = []

    def on_event(event):
        if event.get("kind") == "step" and not mutated:
            mutated.append(True)
            steps.append(MotorStep("click", point=(5, 5)))
            steps[1].text = "x" * 20000

    executor = MotorExecutor(backend, on_event=on_event,
                             clock=lambda: 0.0,
                             sleeper=lambda s: None,
                             return_pointer=False)
    result = executor.execute(plan)
    assert result.ok is False
    assert ("down", "left", (5.0, 5.0)) not in backend.events
    assert not any(e[0] == "type" and e[1] > 10000
                   for e in backend.events)


def test_capcut_bin_item_duplicate_past_cap_refused():
    disc = CapCutDiscovery()
    disc.bin_items = [
        PaintElement(name="clip.mp4", bounds=Rect(0, 0, 10, 10))]
    disc.bin_items += [
        PaintElement(name=f"other{i}.mp4",
                     bounds=Rect(0, 0, 10, 10))
        for i in range(5000)]
    disc.bin_items.append(
        PaintElement(name="clip.mp4", bounds=Rect(20, 0, 10, 10)))
    assert disc.bin_item("clip.mp4") is None

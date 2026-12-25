"""Audit-fixes43 motorvoice43 holdouts: explicit-failure forms,
fabricated done/heard, truncation-as-clean, duplicate identity,
secret labels, huge geometry, kill gating. Fakes only."""
import pytest

from friday.motor.capcut import CapCutCommand
from friday.motor.drawing import text_strokes
from friday.motor.executor import _explicit_failure as motor_failure
from friday.motor.paint import PaintElement, discover_paint
from friday.motor.plan import (
    AbortToken, MotorPlan, MotorRefusal, MotorStep)
from friday.motor.settle import element_signature
from friday.motor.video_verify import ExportExpectation
from friday.overlay.animation import plan_path
from friday.overlay.cursor import VirtualCursor
from friday.overlay.geometry import GeometryRefusal, Rect, TargetGeometry
from friday.overlay.privacy import safe_text, step_label
from friday.overlay.progress import ProgressTracker
from friday.overlay.render import _display_text, draw_commands, progress_card_commands
from friday.overlay.wiring import TrackedTask, _contradictory_failure
from friday.voice.interfaces import verbalize_for_speech
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import _explicit_failure as pipe_failure
from friday.voice.streaming import _explicit_failure as stream_failure

FAILURE_FORMS = [
    {"status": "partial"}, {"status": "incomplete"},
    {"status": "skipped"}, {"status": "unknown"},
    {"status": "pending"}, {"status": "blocked"},
    {"ok": "no"}, {"heard": "no"}, {"errors": ["x"]},
    {"failed": True}, {"refused": True},
    {"result": {"ok": False}}, [False], "no", "off",
    "fail", "not_done", "unverified",
    {"status": "error: timeout"}, b"false",
    {"ok": 1, "verified": "no"},
]


@pytest.mark.parametrize("value", FAILURE_FORMS)
def test_explicit_failure_forms_all_streams(value):
    assert pipe_failure(value) is True
    assert stream_failure(value) is True
    assert motor_failure(value) is True


def test_explicit_failure_clean_forms_stay_clean():
    for value in (True, None, {"ok": True, "status": "done"},
                  {"failed": False, "ok": True}, {"error": ""}):
        assert pipe_failure(value) is False


def test_wiring_contradictory_failure_forms():
    assert _contradictory_failure(
        {"status": "done", "verified": "no"}) is True
    assert _contradictory_failure(
        {"status": "done", "errors": ["x"]}) is True
    assert _contradictory_failure(
        {"ok": True, "status": "done"}) is False


def test_kill_contradictory_attrs_block():
    class Kill:
        tripped = False
        killed = True
    loop = VoiceLoop.__new__(VoiceLoop)
    loop.kill = Kill()
    assert loop._kill_tripped() is True


def test_secret_labels_masked():
    assert safe_text("call (987) 654-3210") == "call [number]"
    assert safe_text("pass\u200bword: hunter2secret") == \
        "password: [redacted]"
    assert _display_text("address: 12 MG Road") == \
        "address: [address]"
    assert _display_text("date of birth 01/02/2009") == \
        "date of birth [date]"
    assert step_label("key", "hunter2secret") == "Pressing a key"
    assert step_label("key", "ctrl+l") == "Pressing ctrl+l"
    assert verbalize_for_speech(
        "password&#58; hunter2secret please") == \
        "password, redacted please"
    assert verbalize_for_speech(
        "call (987) 654-3210 now") == "call the number now"


def test_card_unknown_state_not_running():
    texts = [c.get("text") for c in progress_card_commands(
        {"goal": "x", "state": "bogus", "steps_total": 3,
         "steps_done": 99, "elapsed_s": 1e308}) if c["op"] == "text"]
    assert texts == ["x", "Unknown",
                     "Done, but not verified", "168h 00m"]


def test_draw_commands_huge_geometry_not_drawn():
    cmds = draw_commands({"cursor": {"x": 1e308, "y": 0},
                          "highlight": {"x": 0, "y": 0,
                                        "w": 1e308, "h": 10}})
    assert cmds == []


def _tracker():
    return ProgressTracker(clock=lambda: 100.0)


def test_task_id_truncation_collision_refused():
    tr = _tracker()
    assert tr.create_task("g", task_id="x" * 200) == ""
    assert tr.create_task("g", task_id="t1") == "t1"


def test_step_terminal_outcome_sticky_and_no_duplicate_event():
    tr = _tracker()
    tid = tr.create_task("g", task_id="t1")
    tr.plan_ready(tid, [{"action": "click", "target": "A"}])
    tr.step_done(tid, 0)
    tr.step_done(tid, 0)
    tr.step_failed(tid, 0)
    assert tr.get(tid)["steps"][0]["status"] == "done"
    kinds = [e["kind"] for e in tr.events_since(0)["events"]]
    assert kinds.count("step_done") == 1


def test_task_done_beside_failed_step_unverified():
    tr = _tracker()
    tid = tr.create_task("g", task_id="t1")
    tr.plan_ready(tid, [{"action": "click", "target": "A"},
                        {"action": "click", "target": "B"}])
    tr.step_failed(tid, 0)
    tr.task_done(tid)
    assert tr.get(tid)["state"] == "unverified"


def test_cancel_paused_is_terminal():
    tr = _tracker()
    tid = tr.create_task("g", task_id="t1")
    tr.mark_paused(tid)
    tr.request_cancel(tid)
    assert tr.get(tid)["state"] == "killed"


def test_tracked_task_exit_waiting_not_done():
    tr = _tracker()
    with TrackedTask(tr, "g") as task:
        tr.waiting_approval(task.id, detail="wait")
    assert tr.get(task.id)["state"] == "waiting_approval"


def test_cursor_tick_huge_int_no_crash():
    cursor = VirtualCursor()
    frame = cursor.tick(now=10 ** 400)
    assert frame == {"visible": False, "phase": "idle",
                     "x": 0, "y": 0, "label": "", "trail": []}


def test_geometry_huge_rect_refused():
    geo = TargetGeometry(space="screen",
                         bounds=Rect(0, 0, 1e308, 10))
    with pytest.raises(GeometryRefusal):
        geo.to_screen()


def test_plan_path_huge_point_refused():
    with pytest.raises(ValueError):
        plan_path((0, 0), (1e308, 0))


def test_abort_token_falsy_event_kept():
    class FalsyEvent:
        def __bool__(self):
            return False
        def is_set(self):
            return True
        def set(self):
            pass
    assert AbortToken(event=FalsyEvent()).aborted is True


def test_plan_telemetry_huge_scale_refused():
    plan = MotorPlan(name="x", steps=[MotorStep("wait")])
    with pytest.raises(
            MotorRefusal,
            match="scale_px must be finite/positive"):
        plan.telemetry(scale_px=10 ** 400)


def test_stroke_summary_redacts_label():
    plan = MotorPlan(name="password: hunter2secret", steps=[MotorStep("wait")])
    assert plan.summary() == {
        "name": "password: [redacted]",
        "delivery": "foreground", "space": "screen",
        "steps": 1, "strokes": 0, "labels": ["wait"]}


def test_settle_role_past_cap_distinguished():
    class El:
        def __init__(self, role):
            self.name, self.role, self.value = "n", role, ""
            self.bounds = Rect(0, 0, 10, 10)
            self.enabled = True
    a = element_signature([El("r" * 150 + "A")])
    b = element_signature([El("r" * 150 + "B")])
    assert a != b
    assert len(a) == len(b)


def test_text_strokes_labels_length_only():
    strokes = text_strokes("hi")
    assert [s.label for s in strokes] == ["text letter"] * 6


def test_capcut_from_dict_truncation_refused():
    data = {f"k{i}": i for i in range(40)}
    data["pro_requested"] = ["x"]
    cmd = CapCutCommand.from_dict(data)
    assert cmd.clarify == "command has too many fields"


def test_export_expectation_dropped_check_flagged():
    data = {f"k{i}": i for i in range(70)}
    exp = ExportExpectation.from_dict(data)
    assert exp.colour_probes == [(-1.0, "red")]


def test_paint_duplicate_canvas_ambiguous():
    els = [PaintElement(name="Canvas", bounds=Rect(0, 300, 800, 600),
                        enabled=True),
           PaintElement(name="Canvas", bounds=Rect(900, 300, 200, 600),
                        enabled=True)]
    assert discover_paint(els).canvas is None

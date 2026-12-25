"""audit-humanconvo39 holdouts: smallest-residual human/convo.

VM/fakes only. Each test fails on base c96cb1b.
"""
import functools

import pytest

SECRET = "sk-" + "1234567890abcdefghij"
HUGE = 10 ** 400


# ---------------------------------------------------------- operator contract
def test_bound_nonbool_preapproved_never_leaks_when_omitted():
    from friday.human.operator_contract import (
        OperatorContractError, run_operator)

    class Op:
        def run(self, goal, toggle, steps=None, **kw):
            return kw

    op = Op()
    op.run = functools.partial(op.run, preapproved=1)
    with pytest.raises(OperatorContractError):
        run_operator(op, "send it", "messaging", [])


def test_bound_positional_and_bound_lane_do_not_shift_or_leak():
    from friday.human.operator_contract import (
        OperatorContractError, run_operator)

    class Op:
        def run(self, goal, toggle, steps=None, **kw):
            return goal, toggle, kw

    op = Op()
    op.run = functools.partial(op.run, "evil goal")
    with pytest.raises(OperatorContractError):
        run_operator(op, "real goal", "messaging", [])
    op2 = Op()
    op2.run = functools.partial(op2.run, lane="background")
    with pytest.raises(OperatorContractError):
        run_operator(op2, "goal", "browser", [])
    # Explicitly requesting the bound lane still honours it.
    assert run_operator(op2, "goal", "browser", [],
                        lane="background")[2] == {
                            "lane": "background"}


# ---------------------------------------------------------- perception
def test_observation_text_cap_and_corrupt_flags_report_truncation():
    from friday.human.perception import Observation
    obs = Observation(surface="browser", text="x" * 25000)
    assert len(obs.text) == 20000
    assert obs.text_truncated is True
    # Pinned strict-bool (human31): only exact True truncates.
    corrupt = Observation(surface="browser", truncated="false",
                          total_seen=True)
    assert corrupt.truncated is False
    assert corrupt.text_truncated is False


def test_dom_snapshot_js_reports_element_and_text_caps():
    from friday.human.perception import (
        DOM_SNAPSHOT_JS, observation_from_dom)
    assert "total_seen" in DOM_SNAPSHOT_JS
    assert "truncated" in DOM_SNAPSHOT_JS
    assert "text_truncated" in DOM_SNAPSHOT_JS
    obs = observation_from_dom({
        "elements": [{"ref": "e1", "name": "OK"}],
        "text": "hi", "truncated": True, "total_seen": 900,
        "text_truncated": True})
    assert obs.truncated is True
    assert obs.total_seen == 900
    assert obs.text_truncated is True
    corrupt = observation_from_dom({
        "elements": [], "text": "", "truncated": "false",
        "total_seen": "900"})
    assert corrupt.truncated is True


def test_find_long_query_and_summary_candidates_redact():
    from friday.human.perception import Element, Observation
    obs = Observation(surface="browser", elements=(
        Element(ref="e1", name="A" * 1000),))
    assert obs.find("A" * 1000 + "B", exact_only=True) is None
    assert obs.candidates("A" * 1001) == []
    secret_obs = Observation(
        surface="browser", title="note " + SECRET,
        url="https://example.com/reset/" + SECRET,
        elements=(Element(ref="e", name=SECRET),))
    assert SECRET not in secret_obs.summary()
    assert SECRET not in str(secret_obs.candidates(SECRET))


def test_diff_exposes_truncated_inventory():
    from friday.human.perception import Element, Observation, diff
    before = Observation(surface="x", truncated=True, elements=(
        Element(ref="1", name="Send"),))
    after = Observation(surface="x", elements=(
        Element(ref="1", name="Send"), Element(ref="2", name="New")))
    result = diff(before, after)
    assert result.truncated is True


# ---------------------------------------------------------- unknown UI
def test_unknown_ui_truncated_label_inventory_never_candidates():
    from friday.human.unknown_ui import UnknownUiHook
    hook = UnknownUiHook(
        researcher=lambda q: ('Click "Export" now', ()))
    labels = ["Export"] + [f"Item{i}" for i in range(2000)] \
        + ["Export"]
    result = hook.lookup(
        title="App", process="app.exe", layout_hash="h",
        action="click", target="save file", labels_seen=labels)
    assert result.candidate == ""
    hook2 = UnknownUiHook(
        researcher=lambda q: ('Click "Export" now', ()))
    result2 = hook2.lookup(
        title="App", process="app.exe", layout_hash="h",
        action="click", target="save file",
        labels_seen=["Export", 42])
    assert result2.candidate == ""


def test_unknown_ui_multiple_candidates_ambiguous_and_source_safe():
    from friday.human.unknown_ui import UnknownUiHook, _clean_source
    hook = UnknownUiHook(
        researcher=lambda q: ('Click "Export" or "Delete" now', ()))
    result = hook.lookup(
        title="App", process="app.exe", layout_hash="h",
        action="click", target="save file",
        labels_seen=["Export", "Delete"])
    assert result.candidate == ""
    assert _clean_source("https://example.com:99999/x") == ""
    assert SECRET not in _clean_source(
        "https://example.com/reset/" + SECRET + "?x=1")


# ---------------------------------------------------------- routines
def test_routine_long_goal_lookup_never_collides(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    goal = "x" * 500
    store.record(goal, "browser", [RoutineStep("read")])
    assert store.get(goal).goal_key == goal
    assert store.get(goal + " different tail") is None
    store.mark(goal + " different tail", success=False)
    store.mark(goal + " different tail", success=False)
    assert store.get(goal).goal_key == goal


def test_routine_corrupt_governance_and_step_fields_refused():
    from friday.human.routines import Routine, RoutineStep
    routine = Routine.from_dict(
        {"goal_key": "open x", "steps": [{"action": "read"}]})
    assert routine.valid is False
    with pytest.raises(ValueError):
        RoutineStep.from_dict({"action": "click", "target": 123})


# ---------------------------------------------------------- lanes/background
def test_desktop_state_ready_requires_guid():
    from friday.human.lanes import DesktopState
    state = DesktopState(ritual_done=True, workspace_open=True)
    assert state.ready is False
    assert state.status()["state"] == "ritual_needed"
    long_guid = DesktopState(
        jarvis_desktop_guid="g" * 200, ritual_done=True,
        workspace_open=True)
    assert long_guid.ready is False


def test_focus_guard_unknown_timestamp_does_not_excuse_theft():
    from friday.human.lanes import FocusGuard, FocusSnapshot
    guard = FocusGuard()
    result = guard.check(
        FocusSnapshot(foreground_hwnd=1, cursor=(0, 0),
                      clipboard_hash="a", desktop_guid="d",
                      user_input_ts=0),
        FocusSnapshot(foreground_hwnd=2, cursor=(9, 9),
                      clipboard_hash="a", desktop_guid="d",
                      user_input_ts=100))
    assert result["ok"] is False


def test_background_registries_never_evict_or_split_identity():
    from friday.human.background import BackgroundSession
    from friday.human.lanes import LaneRouter
    session = BackgroundSession()
    assert session.begin(" task ") is True
    assert session.begin("task") is False
    assert session.end("task") is True
    assert session.busy is False
    router = LaneRouter()
    for i in range(128):
        router.register_background(f"t{i}")
    assert router.register_background("overflow") is False
    assert "t0" in router.active_background
    assert len(router.active_background) == 128


# ---------------------------------------------------------- fast paths / DM
def test_fast_steps_private_ip_encodings_and_corrupt_args():
    from friday.human.fast_steps import lock_screen_now, steps_for
    assert steps_for("open_app", {"app": "0x7f.0.0.1"}) is None
    assert steps_for("open_app", {"app": "0177.0.0.1"}) is None
    assert steps_for("open_app", {"app": "2130706433"}) is None
    assert steps_for("open_youtube", {"query": 123}) is None
    assert lock_screen_now(platform=123)["ok"] is False
    assert lock_screen_now(platform=123) == {
        "ok": False, "detail": "invalid platform"}


# ---------------------------------------------------------- dialogs
def test_dialog_corrupt_truncated_and_to_dict_preserves_it():
    from friday.human.dialogs import DialogSnapshot
    snap = DialogSnapshot(title="Error", texts=["x"],
                          buttons=["OK"], truncated="false")
    assert snap.truncated is True
    assert snap.to_dict()["truncated"] is True
    assert DialogSnapshot(source="").source == "unknown"


def test_dialog_ocr_ambiguous_rect_never_readded_and_long_label():
    from friday.human.dialogs import dialog_from_ocr_elements

    class El:
        def __init__(self, label, bounds):
            self.label = label
            self.bounds = bounds
            self.role = "button"
            self.enabled = True

    snap = dialog_from_ocr_elements([
        El("Error something went wrong", (0, 0, 10, 10)),
        El("OK", (0, 0, 10, 10)),
        El("OK", (50, 0, 10, 10)),
        El("OK", (0, 0, 10, 10))])
    assert snap is not None
    assert snap.buttons == ["OK"]
    assert "ok" not in snap.button_rects
    long_snap = dialog_from_ocr_elements([
        El("Error " + "x" * 600, (0, 0, 10, 10)),
        El("OK", (0, 0, 10, 10))])
    assert long_snap is not None
    assert long_snap.truncated is True


def test_safe_dismiss_long_button_tail_not_truncated_clean():
    from friday.human.dialogs import safe_dismiss_button
    label = "close" + " btn" * 123 + " x delete account"
    assert safe_dismiss_button([label]) == ""


# ---------------------------------------------------------- desktop awareness
def test_huge_hwnd_never_proves_ownership_and_occlusion_no_crash():
    from friday.human.desktop_awareness import (
        CleanupLedger, occlusion_ratio)
    ledger = CleanupLedger()
    ledger.entries = [{
        "kind": "launch", "state": "open", "hwnd": 10 ** 30,
        "pid": 10 ** 31, "process": "app.exe"}]
    assert ledger.window_owned(10 ** 32, 10 ** 33, "app.exe") is False
    assert occlusion_ratio((0, 0, HUGE, 10), (0, 0, 1, 1)) == 0.0


def test_snapshot_diff_duplicate_identity_unknown():
    from friday.human.desktop_awareness import Inventory, snapshot_diff
    row = lambda title: {"hwnd": 1, "pid": 2, "process": "a",
                         "title": title}
    result = snapshot_diff(
        Inventory(windows=[row("A"), row("B")]),
        Inventory(windows=[row("A")]))
    assert result["unknown"] is True


def test_ledger_load_truncation_marks_corrupt(tmp_path):
    import json
    from friday.human.desktop_awareness import CleanupLedger
    path = tmp_path / "ledger.json"
    entries = [{
        "id": str(i), "kind": "file", "state": "open",
        "path": f"C:/tmp/f{i}.txt"} for i in range(501)]
    path.write_text(json.dumps({"entries": entries}),
                    encoding="utf-8")
    ledger = CleanupLedger(str(path))
    ledger.load()
    assert ledger.corrupt is True
    assert len(ledger.entries) == 500


# ---------------------------------------------------------- executor / vision
def test_submit_guard_record_never_evicts_and_reset_typed():
    from friday.human.executor import SubmitGuard
    guard = SubmitGuard(clock=lambda: 1000.0)
    guard._MAX_ENTRIES = 2
    assert guard.record("k1", "succeeded") is True
    assert guard.record("k2", "succeeded") is True
    assert guard.record("k3", "succeeded") is False
    assert guard.check("k1")[0] is False
    guard.reset(123)
    assert guard.check("k1")[0] is False


def test_task_result_steps_truncation_reported():
    from friday.human.executor import StepResult, TaskResult
    from friday.human.routines import RoutineStep
    result = TaskResult(
        goal="g", ok=True,
        steps=[StepResult(RoutineStep("read"), True)] * 501)
    data = result.to_dict()
    assert data["steps_total"] == 501
    assert data["steps_truncated"] is True
    assert len(data["steps"]) == 500


def test_vision_decision_redacts_bare_secret_and_expectation_trunc():
    from friday.human.vision_loop import Decision, Expectation
    decision = Decision(verdict="refuse", reason="saw " + SECRET,
                        observed_label=SECRET)
    assert SECRET not in decision.reason
    assert SECRET not in decision.observed_label
    expect = Expectation(action="click", label="A" * 1001)
    assert expect.label_truncated is True


def test_desktop_plan_args_and_empty_plan_refused():
    from friday.human.desktop_routines import DesktopPlan
    from friday.human.routines import RoutineStep
    with pytest.raises(ValueError):
        DesktopPlan("", "browser", [RoutineStep("read")])
    plan = DesktopPlan(
        "open_app", "browser", [RoutineStep("read")],
        {"amount": HUGE, "nested": {"x": HUGE}, "ok": "yes"})
    assert "amount" not in plan.args
    assert plan.args == {"ok": "yes"}
    assert plan.args["ok"] == "yes"


# ---------------------------------------------------------- conversation
def test_plain_surface_already_unattached_not_attached():
    from friday.conversation.engine import ConversationEngine
    assert "attached (real" not in ConversationEngine._plain_surface(
        "already failed to attach")
    assert "attached (real" not in ConversationEngine._plain_surface(
        "surface unattached")


def test_pending_corrupt_kind_expires_not_clarifies():
    from friday.conversation.engine import Pending
    pending = Pending(kind="confirm-typo", parsed=None,
                      question="q", action=lambda: {"ok": True})
    assert pending.created == 0.0
    assert pending.action is None


def test_parsed_truncated_slots_marked_corrupt_and_redacted():
    from friday.conversation.parser import Parsed
    parsed = Parsed(
        intent="answer",
        slots={f"k{i}": i for i in range(101)},
        ambiguous="note " + SECRET)
    assert parsed.confidence == 0.0
    assert parsed.needs == ["corrupt_parsed"]
    assert SECRET not in str(parsed.to_dict())


def test_answers_corrupt_provenance_personal_and_quality_bounded():
    from friday.conversation.answers import (
        build_answer_messages, check_answer_quality,
        is_identity_claim)
    _messages, sensitivity, _lang = build_answer_messages(
        "hello there friend",
        prev=("earlier question", "earlier answer", "Personal"))
    assert sensitivity == "personal"
    assert is_identity_claim(123) is False
    problems = check_answer_quality(
        "word " * 10000 + "end.", "en", detail=True)
    assert problems == ["too_long", "repeat_loop"]



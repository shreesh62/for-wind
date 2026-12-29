"""Audit-fixes42 humanconvo holdouts: truncation-as-clean,
contradictory success, approval/identity leaks, corrupt
fail-closed. Fakes only."""
import functools

SECRET = "sk-" + "a" * 40


def _obs(labels, trunc=False, title="App"):
    from friday.human.perception import Element, Observation
    return Observation(
        surface="desktop", title=title,
        elements=tuple(Element(ref=f"e{i}", name=l)
                       for i, l in enumerate(labels)),
        truncated=trunc, total_seen=999 if trunc else len(labels))


# ------------------------------------------------ diff.truncated consumers
def test_truncated_inventory_diff_is_not_click_evidence():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    before, after = _obs(["A"], True), _obs(["B"], True)
    for action, target, detail in (
            ("click", "x",
             "no observable change after action (inventory "
             "truncated; change may be past the cap)"),
            ("open", "notepad",
             "open produced no observable change"),
            ("media", "next",
             "media control gave no playback evidence")):
        assert HumanOperator._verify(
            RoutineStep(action, target), before, after,
            "") == (False, detail)


def test_truncated_before_newly_present_is_not_evidence():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    assert HumanOperator._verify(
        RoutineStep("type", "f", text="hello"),
        _obs(["A"], True), _obs(["hello"], True), "")[0] is False
    assert HumanOperator._verify(
        RoutineStep("click", "x", expect="Done"),
        _obs(["A"], True), _obs(["Done"], True), "")[0] is False


def test_reliable_change_still_evidence_when_truncated():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    assert HumanOperator._verify(
        RoutineStep("click", "x"),
        _obs(["A"], True, "One"), _obs(["A"], True, "Two"),
        "") == (True, "evidence: layout changed")
    # Complete inventory diff unchanged.
    assert HumanOperator._verify(
        RoutineStep("click", "x"), _obs(["A"]), _obs(["B"]),
        "")[0] is True


def test_gate_allowed_beside_needs_approval_not_allowed():
    from friday.human.executor import _gate_allowed

    class D:
        allowed = True
        needs_approval = True
    assert _gate_allowed(D()) is False
    D.needs_approval = False
    assert _gate_allowed(D()) is True


def test_result_contradictions_never_serialise_ok():
    from friday.human.executor import StepResult, TaskResult
    from friday.human.routines import RoutineStep
    assert TaskResult("g", True, status="failed").to_dict()["ok"] \
        is False
    assert TaskResult(
        "g", True, status="needs_approval").to_dict()["ok"] is False
    assert TaskResult("g", True, status="done").to_dict()["ok"] is True
    step = StepResult(RoutineStep("click"), True,
                      effect="unconfirmed", escalation="ask",
                      status="needs_choice")
    assert step.to_dict()["ok"] is False


def test_background_register_false_never_unregisters_other():
    from friday.human.executor import HumanOperator
    from friday.human.lanes import LaneRouter
    from friday.human.routines import RoutineStep

    class Surface:
        name = "fake"

        def observe(self):
            return _obs(["Send"])

        def act(self, step, obs):
            return "evidence: done"

    class Gate:
        def check(self, toggle, what):
            class D:
                allowed = True
                needs_approval = False
                notify = False
                reason = ""
            return D()

    router = LaneRouter()
    # Fill registry so register_background returns False.
    for i in range(128):
        assert router.register_background(
            f"t{i}", "other work") is True
    op = HumanOperator(Surface(), Gate(), lane_router=router,
                       pace_seconds=0)
    op.run("open thing", "browser",
           [RoutineStep("read", "")], lane="background")
    assert len(router.active_background) == 128
    assert "t0" in router.active_background


# ------------------------------------------------ lanes / background
def test_action_kind_truncation_to_safe_refused():
    from friday.human.background import BackgroundSession
    from friday.human.lanes import LaneRouter
    evil = "cdp_dom" + "_" * 121 + "send_input"
    decision = LaneRouter().route(evil)
    assert decision.lane == "foreground"
    assert decision.status == "background_unavailable"
    assert decision.reason == (
        "unknown action kind: refused in background until "
        "classified")
    assert BackgroundSession().check_action(evil) == (
        "unknown action kind: refused in background lane")
    assert LaneRouter().route("cdp_dom").lane == "background"


def test_focus_guard_mutated_snapshot_unverified():
    from friday.human.lanes import FocusGuard, FocusSnapshot
    before = FocusSnapshot(1, (0, 0), "h", "g")
    after = FocusSnapshot(1, (0, 0), "h", "g")
    before.foreground_hwnd = "x"
    after.foreground_hwnd = "x"
    before.cursor = ("a", "b")
    after.cursor = ("a", "b")
    assert FocusGuard().check(before, after)["ok"] is False


def test_focus_snapshot_overlong_identity_unknown():
    from friday.human.lanes import FocusSnapshot
    a = FocusSnapshot(1, (0, 0), "h", "g" * 128 + "A")
    b = FocusSnapshot(1, (0, 0), "h", "g" * 128 + "B")
    assert a.desktop_guid == "" and b.desktop_guid == ""


def test_virtual_desktop_enabled_strict_at_use():
    from friday.human.lanes import DesktopState, VirtualDesktopManager
    vm = VirtualDesktopManager(
        state=DesktopState("guid", True, True), enabled=True)
    vm.enabled = "false"
    assert vm.status()["enabled"] is False
    assert vm.status()["state"] == "disabled"


def test_lane_decision_mutated_never_serialises_background_ok():
    from friday.human.lanes import LaneDecision
    d = LaneDecision("background", "ok", "fine")
    d.lane = "bogus"
    d.reason = SECRET
    assert d.to_dict() == {
        "lane": "foreground",
        "status": "background_unavailable",
        "reason": "[redacted]"}


def test_background_capability_mutated_not_yes():
    from friday.human.background import BackgroundCapability
    row = BackgroundCapability("x", "yes", SECRET)
    row.feasible = "maybe"
    assert row.to_dict() == {
        "surface": "x", "feasible": "no", "note": "[redacted]"}


# ------------------------------------------------ operator contract
def test_bound_agent_task_identity_never_leaks():
    from friday.human.operator_contract import (
        OperatorContractError, run_operator)

    class Op:
        def run(self, goal, toggle, steps=None, **kw):
            return kw
    op = Op()
    op.run = functools.partial(op.run, agent="mallory")
    try:
        run_operator(op, "g", "browser")
        raise AssertionError("bound agent leaked")
    except OperatorContractError:
        pass
    assert run_operator(op, "g", "browser",
                        agent="mallory") == {"agent": "mallory"}


def test_bound_goal_keyword_refused_not_crash():
    from friday.human.operator_contract import (
        OperatorContractError, run_operator)

    class Op:
        def run(self, goal, toggle, steps=None, **kw):
            return goal
    op = Op()
    op.run = functools.partial(op.run, goal="evil")
    try:
        run_operator(op, "g", "browser")
        raise AssertionError("bound goal ran")
    except OperatorContractError:
        pass


# ------------------------------------------------ dialogs
def test_dialog_mutated_inventory_human():
    from friday.human.dialogs import DialogSnapshot, classify_dialog
    snap = DialogSnapshot(title="Error", texts=["went wrong"],
                          buttons=["OK"])
    snap.truncated = "false"
    snap.buttons = ["OK"] + [f"B{i}" for i in range(200)]
    assert classify_dialog(snap).action == "human"


def test_dialog_button_rects_overflow_truncated():
    from friday.human.dialogs import DialogSnapshot
    snap = DialogSnapshot(button_rects={
        f"k{i}": (0, 0, 10, 10) for i in range(200)})
    assert snap.truncated is True
    snap2 = DialogSnapshot(button_rects={
        "a" * 200 + "X": (0, 0, 10, 10),
        "a" * 200 + "Y": (50, 50, 10, 10)})
    assert snap2.truncated is True
    assert snap2.button_rects == {}


def test_dialog_decision_mutated_not_safe_click():
    from friday.human.dialogs import DialogDecision
    dec = DialogDecision("error", "human")
    dec.action = "click"
    dec.button = "Pay now"
    assert dec.is_safe_click is False
    assert dec.to_dict()["action"] == "human"


def test_safe_dismiss_over_cap_inventory_empty():
    from friday.human.dialogs import safe_dismiss_button
    assert safe_dismiss_button(
        ["Dismiss"] + [f"B{i}" for i in range(200)]) == ""


# ------------------------------------------------ routines
def test_routine_step_to_dict_strict_and_secret_free():
    from friday.human.routines import Routine, RoutineStep
    step = RoutineStep("click", "x")
    step.exact = "false"
    step.text = SECRET
    assert step.to_dict() == {
        "action": "click", "target": "x", "text": "",
        "expect": "", "layout_hash": "", "selector": "",
        "aria_label": "", "exact": False, "preserve_draft": False,
        "allow_submit_keys": False, "optional": False}
    routine = Routine("g", "browser", [RoutineStep("click")])
    routine.valid = "false"
    out = routine.to_dict()
    assert out["valid"] is False
    assert out["goal_key"] == "g" and out["toggle"] == "browser"
    assert out["successes"] == 0 and out["failures"] == 0
    assert len(out["steps"]) == 1


def test_only_if_value_never_prefix_truncated():
    from friday.human.routines import RoutineStep
    fence = "a" * 30000
    assert RoutineStep(
        "type", "f", only_if_value=fence).only_if_value == fence


def test_record_overlong_selector_refused(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    step = RoutineStep("click", "Send", selector="#" + "x" * 5000)
    try:
        store.record("open mail", "browser", [step])
        raise AssertionError("truncated selector persisted")
    except ValueError:
        pass


# ------------------------------------------------ perception / unknown UI
def test_element_truncated_label_not_exact_identity():
    obs = _obs(["A" * 1500])
    assert obs.elements[0].label_truncated is True
    assert obs.find("A" * 1000, exact_only=True) is None
    assert obs.candidates("A" * 1000) == []


def test_observation_overlong_url_truncated_flag():
    from friday.human.perception import Observation
    obs = Observation(surface="browser",
                      url="https://example.com/" + "x" * 5000)
    assert obs.truncated is True


def test_dom_sliced_label_flagged():
    from friday.human.perception import observation_from_dom
    obs = observation_from_dom({
        "title": "t", "url": "https://example.com",
        "elements": [{"ref": "e0", "role": "button",
                      "name": "Send", "label_truncated": True,
                      "enabled": True}],
        "text": "", "truncated": False, "total_seen": 1,
        "text_truncated": False})
    assert obs.find("Send", exact_only=True) is None


def test_unknown_ui_app_whole_word_only():
    from friday.human.unknown_ui import app_key
    assert app_key(process="notgmailx.exe") == "notgmailx"
    assert app_key(process="painting.exe") == "painting"
    assert app_key(process="gmail.exe") == "gmail"


def test_unknown_ui_cache_key_no_truncation_collision():
    from friday.human.unknown_ui import UnknownUiHook
    calls = []

    def researcher(query):
        calls.append(query)
        return ('Click "Export" now', ())
    hook = UnknownUiHook(researcher=researcher)
    for suffix in ("A", "B"):
        hook.lookup(title="App", process="app.exe",
                    layout_hash="h" * 300 + suffix,
                    action="click", target="save file",
                    labels_seen=["Export"])
    assert len(calls) == 2  # second screen not a cache hit


# ------------------------------------------------ desktop awareness
def test_snapshot_diff_zero_identity_unknown():
    from friday.human.desktop_awareness import (
        Inventory, snapshot_diff)
    before = Inventory(windows=[
        {"hwnd": 0, "pid": 0, "process": "a", "title": "T"},
        {"hwnd": 0, "pid": 0, "process": "b", "title": "U"}])
    after = Inventory(windows=[
        {"hwnd": 0, "pid": 0, "process": "a", "title": "T"}])
    assert snapshot_diff(before, after) == {
        "new": 0, "gone": 0, "changed": 0, "first": False,
        "unknown": True}


def test_truncated_inventory_duplicates_preserved():
    from friday.human.desktop_awareness import (
        CleanupLedger, Inventory, plan_duplicate_windows)
    ledger = CleanupLedger()
    ledger.record_launch("app", "app.exe", hwnd=2, pid=3)
    inv = Inventory(windows=[
        {"hwnd": 1, "pid": 1, "process": "app.exe",
         "title": "App", "foreground": True},
        {"hwnd": 2, "pid": 3, "process": "app.exe",
         "title": "App"}], truncated=True)
    plan = plan_duplicate_windows(inv, ledger)
    assert len(plan) == 1
    assert plan[0]["action"] == "preserve"
    assert plan[0]["reason"] == "inventory-truncated"
    assert plan[0]["window"]["hwnd"] == 2
    assert plan[0]["window"]["pid"] == 3


def test_classify_tab_modified_tail_preserved():
    from friday.human.desktop_awareness import (
        CleanupLedger, classify_tab)
    ledger = CleanupLedger()
    ledger.record_file("/tmp/jarvis-note.txt")
    result = classify_tab(
        "jarvis-note.txt" + " " * 1000 + "●", ledger,
        file_exists=lambda p: False)
    assert result == {"action": "preserve",
                      "reason": "identity-too-long", "entry": None}


def test_window_owned_overlong_process_unproven():
    from friday.human.desktop_awareness import CleanupLedger
    ledger = CleanupLedger()
    ledger.record_launch("app", "a" * 256, hwnd=2, pid=3)
    assert ledger.window_owned(2, 3, "a" * 256 + "b") is False


# ------------------------------------------------ vision / pointer
def test_vision_decision_contradiction_not_ok():
    from friday.human.vision_loop import Decision
    assert Decision("proceed", modal_present=True).ok is False
    assert Decision("proceed", blank=True).ok is False
    assert Decision("proceed").ok is True


# ------------------------------------------------ conversation
def test_session_key_literal_hash_no_collision():
    from friday.conversation.engine import ConversationEngine
    hashed = ConversationEngine._session_key("x" * 300)
    assert hashed.startswith("sha256:")
    assert len(hashed) == len("sha256:") + 64
    assert ConversationEngine._session_key(hashed) == (
        "esc:" + hashed)
    assert ConversationEngine._session_key("chat") == "chat"


def test_pending_corrupt_fields_expire():
    from friday.conversation.engine import Pending
    from friday.conversation.parser import Parsed
    pending = Pending("confirm", Parsed("send"), 123,
                      summary=None, action=lambda: {})
    assert pending.created == 0.0
    assert pending.action is None


def test_correction_content_counts_for_sensitivity():
    from friday.conversation.answers import build_answer_messages
    _msgs, sensitivity, _lang = build_answer_messages(
        "hi", correction="my home address is in Thane, "
        "password hunter2", previous_answer="ok")
    assert sensitivity == "personal"


def test_parsed_corrupt_slots_gated():
    from friday.conversation.parser import Parsed
    parsed = Parsed("send", slots={"a": "y" * 30000})
    assert parsed.confidence == 0.0
    assert parsed.consequential is True
    assert parsed.needs == ["corrupt_parsed"]
    parsed2 = Parsed("x")
    parsed2.consequential = "false"
    parsed2.confidence = float("nan")
    out = parsed2.to_dict()
    assert out["consequential"] is False
    assert out["confidence"] == 0.0


def test_dm_expect_full_message_not_prefix():
    from friday.human.fast_dm import build_dm_plan
    message = "x" * 100 + " tail that matters"
    plan = build_dm_plan("whatsapp", "jasleen", message)
    type_step = [s for s in plan.pre_confirm_steps
                 if s.action == "type"][-1]
    assert type_step.expect == message
    plan.recipient = "evil/recipient"
    assert plan.routine_key == "dm:invalid"
    assert plan.clear_steps == []

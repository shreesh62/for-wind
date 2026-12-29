"""Human31 holdouts: strict-bool, fabricated success, bounds,
privacy and landed-unknown hardening across friday/human
(except surfaces.py). Fakes only."""
import math
from types import SimpleNamespace

import pytest


# --------------------------------------------------------------- background
def test_background_check_action_echo_bounded_and_separator_variants():
    from friday.human.background import BackgroundSession
    s = BackgroundSession()
    assert "foreground" in s.check_action("send.input")
    assert "foreground" in s.check_action("send/input")
    assert len(s.check_action("x" * 5000)) < 300
    assert s.end(["unhashable"]) is False


def test_operator_contract_rejects_malformed_goal_steps():
    from friday.human.operator_contract import (
        OperatorContractError, run_operator)
    calls = []

    class Op:
        def run(self, goal, toggle, steps=None, **kw):
            calls.append(goal)
            return True

    with pytest.raises(OperatorContractError):
        run_operator(Op(), "", "browser", [])
    with pytest.raises(OperatorContractError):
        run_operator(Op(), "goal", "browser", "click send")
    assert calls == []


# ------------------------------------------------------------------ fast_dm


# --------------------------------------------------------------- unknown_ui
def test_unknown_ui_no_title_word_leak_and_string_labels():
    from friday.human.unknown_ui import UnknownUiHook
    seen = []
    hook = UnknownUiHook(
        researcher=lambda q: seen.append(q) or ("click 'Send' now", ()))
    result = hook.lookup(
        title="hunter2secret - App", process="", layout_hash="h",
        action="click", target="export", labels_seen="Send")
    assert "hunter2secret" not in seen[0]
    assert result.candidate == ""  # a string is not a label list


def test_unknown_ui_sensitive_target_shapes_and_bad_layout():
    from friday.human.unknown_ui import UnknownUiHook
    hook = UnknownUiHook(researcher=lambda q: ("x", ()))
    for target in ("4111 1111 1111 1111", "sk-live-1234567890abcdef",
                   "call 98765 43210"):
        result = hook.lookup(
            title="App", process="app.exe", layout_hash=123,
            action="click", target=target, labels_seen=[])
        assert result.researched is False


# --------------------------------------------------------------- fast_steps
def test_fast_steps_strict_action_and_timestamp():
    from friday.human.fast_steps import handler_for, lock_screen_now, steps_for
    assert steps_for("media_control", {"action": 123}) is None
    assert handler_for("unknown_routine", now=float("nan")) is None
    with pytest.raises(ValueError):
        handler_for("tell_time", now=float("inf"))
    assert len(lock_screen_now("x" * 5000)["detail"]) < 200


# ----------------------------------------------------------------- routines
def test_routine_flags_and_valid_strict(tmp_path):
    from friday.human.routines import Routine, RoutineStep, RoutineStore
    step = RoutineStep("click", "Send", exact="false",
                       allow_submit_keys=1, optional="false")
    assert step.exact is False
    assert step.allow_submit_keys is False
    assert step.optional is False
    assert Routine("g", valid="false").valid is False
    store = RoutineStore(tmp_path)
    store.record("open x", "browser", [RoutineStep("click", "Send")])
    store._routines["open x"].valid = "false"
    assert store.get("open x") is None


def test_routine_record_rejects_truncation_and_caps_store(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    with pytest.raises(ValueError):
        store.record("open x", "browser",
                     [RoutineStep("click", "Send")] * 201)
    with pytest.raises(ValueError):
        store.record("g" * 600, "browser",
                     [RoutineStep("click", "Send")])


# --------------------------------------------------------------- perception
def test_perception_substring_duplicate_ambiguous_and_strict_fuzzy():
    from friday.human.perception import Element, Observation
    obs = Observation("desktop", elements=(
        Element("e1", name="Send message", enabled=True),
        Element("e2", name="Send message", enabled=True)))
    with pytest.raises(LookupError):
        obs.find("send")
    obs2 = Observation("desktop", elements=(
        Element("e1", name="Snd", enabled=True),))
    assert obs2.find("send", fuzzy="false") is None
    assert obs.candidates("send", limit=0) == []
    assert obs.candidates("send", limit="false") != []  # default cap


def test_perception_observation_normalisation():
    from friday.human.perception import Element, Observation
    obs = Observation("desktop", elements="abc", taken_at="soon",
                      truncated="false", total_seen=True)
    assert obs.elements == ()
    assert obs.truncated is False
    assert obs.age_s() == float("inf")
    el = Element("e1", name="x", bounds=(0, 0, 10 ** 9, 10),
                 attrs={"api_key": "sekret", "nested": {"a": 1},
                        "selector": "#ok"})
    assert el.bounds is None
    assert "api_key" not in el.attrs and "nested" not in el.attrs
    many = Observation("desktop", elements=tuple(
        Element(f"e{i}", name="x", enabled=True) for i in range(1005)))
    assert many.truncated is True and many.total_seen >= 1005


def test_perception_dom_uia_validation_and_privacy():
    from friday.human.perception import (
        observation_from_dom, observation_from_uia)
    obs = observation_from_dom({
        "title": "t", "url": "https://user:pass@example.com/x?y=1",
        "elements": [{"ref": "e1", "name": "Password",
                      "type": "Password", "value": "hunter2",
                      "bounds": "1234", "enabled": True},
                     "not-a-dict"],
        "geometry": {"viewport_css": [100, 100]}})
    assert len(obs.elements) == 1
    assert obs.elements[0].value == ""
    assert obs.elements[0].bounds is None
    assert obs.geometry["page_visible"] is False
    assert "pass" not in obs.summary()
    uia = observation_from_uia("t", "not-rows")
    assert uia.elements == ()
    assert observation_from_dom("nope").elements == ()


def test_observation_diff_strict_flags():
    from friday.human.perception import ObservationDiff
    diff = ObservationDiff(title_changed="false", appeared="Send")
    assert diff.changed is False
    assert diff.appeared == ()


# -------------------------------------------------------------------- lanes
def test_desktop_state_status_strict():
    from friday.human.lanes import DesktopState
    state = DesktopState("guid", ritual_done="false",
                         workspace_open="false")
    assert state.status()["state"] == "ritual_needed"
    assert state.ready is False


def test_lane_router_separator_variants_not_background():
    from friday.human.lanes import LaneRouter
    router = LaneRouter()
    for kind in ("send-input", "send input", "send.input",
                 "clipboard-write", "mouse-move"):
        assert router.route(kind, read_only=True).lane != "background"
    assert len(router.route(
        "x" * 5000, presence="y" * 5000).reason) < 400
    router.unregister_background(["unhashable"])  # must not raise


def test_focus_guard_unknown_snapshot_not_clean():
    from friday.human.lanes import FocusGuard, FocusSnapshot
    guard = FocusGuard()
    assert guard.check(FocusSnapshot(), FocusSnapshot())["ok"] is False
    bad = FocusSnapshot(foreground_hwnd=1, cursor=(float("nan"), 1))
    assert guard.check(bad, bad)["ok"] is False
    assert guard.check("x", FocusSnapshot())["ok"] is False


def test_dedicated_chrome_profile_subdir_and_url_bounds(tmp_path):
    from friday.human.lanes import dedicated_chrome_command
    profile = tmp_path / "User Data" / "Profile 1"
    result = dedicated_chrome_command(
        "chrome", profile, explicit_fallback=True)
    # chrome exe may be refused first on this platform; either way
    # it must not produce launch args for a real-profile subdir.
    assert result["status"] == "refused"
    assert "args" not in result


# ------------------------------------------------------------------ dialogs
def test_dialog_parenthetical_and_purchase_cta():
    from friday.human.dialogs import is_purchase_cta, safe_dismiss_button
    assert safe_dismiss_button(
        ["Close (delete account)", "Get Premium"]) == ""
    assert safe_dismiss_button("close") == ""
    assert is_purchase_cta("Premium order") is True
    assert safe_dismiss_button(["Close (Esc)"]) == "close"


def test_dialog_ok_only_login_and_unknown_are_human():
    from friday.human.dialogs import DialogSnapshot, classify_dialog
    login = classify_dialog(
        DialogSnapshot(title="Sign in to continue", buttons=["OK"]),
        goal="open paint")
    assert login.action == "human"
    unknown = classify_dialog(DialogSnapshot(
        title="Continue with this action?", buttons=["OK"]))
    assert unknown.action == "human"
    dup = classify_dialog(DialogSnapshot(
        title="Something went wrong, error occurred",
        buttons=["Close", "Close"]))
    assert dup.action == "human"  # ambiguous duplicate button


def test_dialog_snapshot_normalisation():
    from friday.human.dialogs import DialogSnapshot
    snap = DialogSnapshot(title="t" * 5000, texts="hello",
                          buttons="Close", rect=(0, 0, float("nan"), 1))
    assert snap.texts == [] and snap.buttons == []
    assert snap.rect == ()
    assert len(snap.title) <= 1000


# ------------------------------------------------------------ pointer_layout
def test_pointer_return_strict_flags_and_points():
    from friday.human.pointer_layout import PointerReturn
    guard = PointerReturn(lambda: (0, 0), lambda p: None,
                          leave_cursor="false", restore_focus=1,
                          tolerance=float("nan"))
    assert guard.leave_cursor is False
    assert guard.restore_focus is False
    assert 0 <= guard.tolerance <= 100
    assert guard._valid("12") is None
    assert guard._valid((float("nan"), 1)) is None
    assert guard._valid((1, 2, 3)) is None
    with pytest.raises(ValueError):
        guard.set_pointer((float("inf"), 1))


def test_pointer_return_restored_requires_readback():
    from friday.human.pointer_layout import PointerReturn
    state = {"point": (10, 20)}
    guard = PointerReturn(lambda: state["point"], lambda p: None)
    with guard:
        guard.expect((500, 500))
        state["point"] = (500, 500)
    assert guard.restored is False
    assert guard.restore_error


# --------------------------------------------------------- desktop_awareness
def test_ledger_strict_state_and_empty_guards(tmp_path):
    from friday.human.desktop_awareness import CleanupLedger
    ledger = CleanupLedger()
    ledger.record_file("/tmp/jarvis-note.txt")
    assert ledger.mark_file_state("/tmp/jarvis-note.txt",
                                  "tombstone-ish") == 0
    assert ledger.mark_tab_closed("") == 0
    assert ledger.mark_window_closed(0, 0) == 0
    assert ledger.owned_basename("") is None
    assert ledger.window_owned(True, True, "app") is False
    assert ledger.launch_count("") == 0


def test_classify_tab_unknown_existence_preserves():
    from friday.human.desktop_awareness import (
        CleanupLedger, classify_tab)
    ledger = CleanupLedger()
    ledger.record_file("/tmp/jarvis-note.txt")
    for verdict in (None, 0, "false"):
        result = classify_tab("jarvis-note.txt", ledger,
                              file_exists=lambda p, v=verdict: v)
        assert result["action"] == "preserve"
    result = classify_tab(
        "jarvis-note.txt", ledger,
        file_exists=lambda p: (_ for _ in ()).throw(OSError("io")))
    assert result["action"] == "preserve"


def test_inventory_strict_flags_and_reconcile_unknown():
    from friday.human.desktop_awareness import (
        CleanupLedger, inventory_snapshot)
    info = SimpleNamespace(foreground="false", minimized=1, title="x",
                           process="p", hwnd=1, pid=2, rect=(0, 0, 1, 1))
    win = inventory_snapshot([info]).windows[0]
    assert win["foreground"] is False and win["minimized"] is False
    assert inventory_snapshot("abc").windows == []
    ledger = CleanupLedger()
    ledger.record_launch("app", process="app.exe", hwnd=10, pid=20)
    result = ledger.reconcile("not-paths", "not-windows")
    assert result["windows_closed"] == 0
    assert ledger.window_owned(10, 20, "app.exe") is True


def test_awareness_evidence_and_occlusion_validation():
    from friday.human.desktop_awareness import (
        awareness_evidence, content_sha256, occlusion_ratio)
    assert occlusion_ratio("1234", (0, 0, 2, 2)) == 0.0
    assert occlusion_ratio((True, 0, 2, 2), (0, 0, 2, 2)) == 0.0
    with pytest.raises(TypeError):
        content_sha256(5)
    text = awareness_evidence(
        inventory=-1, modals="x", dismissed=0, stale_closed=0,
        preserved=0, vision_counters="evil]\nforged=1" + "x" * 5000,
        diff={"new": "secret", "gone": -3})
    assert "secret" not in text and "\n" not in text
    assert len(text) < 500


# ---------------------------------------------------------- desktop_routines
def test_desktop_plan_and_settings_bounds():
    from friday.human.desktop_routines import (
        DesktopPlan, match_desktop_command,
        preferred_apps_from_settings)
    steps = []
    plan = DesktopPlan("r", "browser", steps, {"a": 1})
    steps.append("mutated")
    assert plan.steps == []
    assert preferred_apps_from_settings(
        {"apps.browser": "x" * 500})["browser"] == ""
    plan2 = match_desktop_command(
        "open chrome and go to example.com:99999")
    assert plan2 is None


# ----------------------------------------------------------------- executor
def _gate(allowed=True, needs=False):
    return SimpleNamespace(check=lambda t, c: SimpleNamespace(
        allowed=allowed, needs_approval=needs, notify=False,
        reason="gate", rule_id="rule"))


class _Surface:
    name = "desktop"

    def __init__(self):
        self.clicks = 0

    def observe(self):
        from friday.human.perception import Element, Observation
        return Observation("desktop", title="App", elements=(
            Element("e1", role="button", name="Refresh", enabled=True),))

    def click(self, element):
        self.clicks += 1


def test_executor_gate_nonbool_allowed_never_runs():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    surface = _Surface()
    op = HumanOperator(surface, _gate(allowed="false"),
                       pace_seconds=0, sleeper=lambda s: None)
    result = op.run("click refresh", "browser",
                    [RoutineStep("click", "Refresh")])
    assert result.ok is False and surface.clicks == 0


def test_executor_act_exception_no_blind_retry():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep

    class Flaky(_Surface):
        def click(self, element):
            self.clicks += 1
            raise RuntimeError("timeout after click may have landed")

    surface = Flaky()
    op = HumanOperator(surface, _gate(), pace_seconds=0,
                       sleeper=lambda s: None)
    result = op.run("click refresh", "browser",
                    [RoutineStep("click", "Refresh")])
    assert result.ok is False
    assert surface.clicks == 1
    assert result.steps[0].effect == "unconfirmed"


def test_executor_result_dicts_strict_and_redacted():
    from friday.human.executor import StepResult, TaskResult, _goal_log
    from friday.human.routines import RoutineStep
    task = TaskResult("goal", "false", status="done",
                      via_routine="false")
    assert task.to_dict()["ok"] is False
    assert task.to_dict()["via_routine"] is False
    step = StepResult(RoutineStep("click", "Send"), True,
                      repaired="false", attempts=-3,
                      evidence="x" * 5000)
    data = step.to_dict()
    assert data["repaired"] is False and data["attempts"] >= 0
    assert len(data["evidence"]) <= 2000
    assert "hunter2" not in _goal_log("password hunter2")


def test_executor_verify_evidence_prefix_and_negated_mute():
    from friday.human.executor import HumanOperator
    from friday.human.perception import Observation
    from friday.human.routines import RoutineStep
    ok, _ = HumanOperator._verify(
        RoutineStep("click", "Send", expect="Sent"),
        Observation("desktop"), Observation("desktop"),
        "evidence: clicked something")
    assert ok is False
    ok, _ = HumanOperator._verify_os_action(
        RoutineStep("volume", "mute"), Observation("desktop"),
        Observation("desktop"), "evidence: muted=false")
    assert ok is False
    ok, _ = HumanOperator._verify(
        RoutineStep("key", "Enter"), Observation("desktop"),
        Observation("desktop"), "not sent")
    assert ok is False


def test_executor_validate_steps_bounds():
    from friday.human.executor import _validate_steps
    from friday.human.routines import RoutineStep
    steps, error = _validate_steps(
        [RoutineStep("click", "x" * 5000)])
    assert steps is None and error
    steps, error = _validate_steps([SimpleNamespace(action="click")])
    assert steps is None and error


def test_submit_guard_clock_and_state_validation():
    from friday.human.executor import SubmitGuard
    guard = SubmitGuard(clock=lambda: float("nan"))
    allowed, _ = guard.reserve("k")
    assert allowed is True
    guard.record("k", "succeeded")
    allowed, state = guard.reserve("k")
    assert allowed is False and state == "succeeded"
    with pytest.raises((TypeError, ValueError)):
        guard.reserve(["unhashable"])
    with pytest.raises(ValueError):
        guard.reserve("")
    with pytest.raises(ValueError):
        guard.reserve("x" * 300)
    with pytest.raises(ValueError):
        guard.record("k2", "bogus-state")


# --------------------------------------------------------------- vision_loop
def test_vision_candidate_expectation_decision_normalisation():
    from friday.human.vision_loop import Candidate, Decision, Expectation
    cand = Candidate("Send", kind=123, bounds="1234", source=123)
    assert cand.resolved_kind() == ""
    assert cand.bounds is None
    expect = Expectation("click", "Send", sensitive_bounds="abc")
    assert expect.sensitive_bounds == ()
    decision = Decision("proceed", cached="false", modal_present=1,
                        vision_calls=-2, latency_ms=float("nan"))
    assert decision.cached is False
    assert decision.modal_present is False
    assert decision.vision_calls == 0
    assert math.isfinite(decision.latency_ms)


def test_vision_coerce_reasons_string_and_confidence():
    from friday.human.vision_loop import (
        Expectation, FrameCapture, VisionClosedLoop, coerce_reasons)
    reasons = coerce_reasons("highlight inferred")
    assert len(reasons) == 1 and reasons[0].is_soft is False
    loop = VisionClosedLoop(vision=lambda p, path: {
        "match": True, "confidence": 500,
        "observed_label": "Send", "observed_kind": "button",
        "modal_present": "yes"})
    decision = loop._run_vision(
        Expectation("click", "Send"), "before",
        FrameCapture(path="/tmp/x"), (0, 0, 100, 100), [], [])
    assert decision.verdict != "proceed"
    assert decision.modal_present is False


def test_vision_sensitive_target_row_not_hinted():
    from friday.human.vision_loop import Expectation, VisionClosedLoop
    hints = VisionClosedLoop._prompt_hint_texts(
        Expectation("click", "Password hunter2"), (0, 0, 200, 100),
        [("Password hunter2", (0, 0, 100, 20)),
         ("Sign in", (0, 30, 100, 20))])
    assert all("hunter2" not in h for h in hints)


def test_vision_assess_malformed_candidates():
    from friday.human.vision_loop import (
        Candidate, Expectation, VisionClosedLoop)
    loop = VisionClosedLoop()
    state, _ = loop.assess(Expectation("click", "Send"), "Send")
    assert state != "conclusive"
    state, _ = loop.assess(
        Expectation("click", "Send"),
        [Candidate("Send", bounds=[0, 0, 10, 10]),
         Candidate("Send", bounds=[20, 0, 10, 10])])
    assert state == "ambiguous"


def test_vision_timeout_and_stats_bounds():
    from friday.human.vision_loop import VisionClosedLoop
    loop = VisionClosedLoop(vision_timeout_s=float("nan"))
    assert math.isfinite(loop.vision_timeout_s)
    assert 0 < loop.vision_timeout_s <= 120
    delta = VisionClosedLoop.stats_delta("nope", None)
    assert delta["captures"] == 0
    decision = loop._finish(
        __import__("friday.human.vision_loop", fromlist=["Decision"])
        .Decision("refuse", withheld="false", blank=1), float("nan"))
    assert decision.withheld is False and decision.blank is False
    assert math.isfinite(decision.latency_ms)

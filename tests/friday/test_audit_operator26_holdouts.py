"""Audit operator26 holdouts: operator / human executor / contract / lanes.

Fake surfaces only; nothing real is sent, deleted, paid or opened.
Each test names a defect demonstrated on base a1c55f6.
"""
from __future__ import annotations

import math
import threading
from functools import partial
from types import SimpleNamespace

import pytest

from friday.human.executor import HumanOperator, StepResult, SubmitGuard
from friday.human.lanes import (
    DesktopState, FocusGuard, FocusSnapshot, LaneRouter,
    VirtualDesktopManager, dedicated_chrome_command)
from friday.human.operator_contract import (
    OperatorContractError, run_operator, supports_preapproved)
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.operator import Operator, OperatorOutcome
from friday.profile import Profile, ProfileGate


def gate(preset="limitless"):
    return ProfileGate(Profile(user_name="T", autonomy_preset=preset))


class Site:
    name = "browser"

    def __init__(self, labels=("Send", "Confirm booking", "Password",
                               "Search", "Submit", "View details")):
        self.labels = list(labels)
        self.actions = []
        self.title = "Page"
        self.text = "Page"
        self.click_error = None
        self.land_then_raise = False

    def observe(self):
        els = tuple(Element(f"e{i}", "textbox" if lab in
                            ("Password", "Search") else "button", lab)
                    for i, lab in enumerate(self.labels))
        return Observation("browser", self.title,
                           "https://example.com/form", els, self.text,
                           source="fake")

    def open(self, target, argument=""):
        self.actions.append(("open", target, argument))
        self.title = "Opened"
        self.text = "Opened " + str(target)
        return "evidence: opened"

    def click(self, element):
        self.actions.append(("click", element.label))
        if self.land_then_raise:
            self.text = "Message sent"
            raise RuntimeError("connection dropped after click")
        if self.click_error:
            raise self.click_error
        self.title = "After " + element.label
        self.text = "After " + element.label + " done"

    def type_text(self, element, text, **kw):
        self.actions.append(("type", element.label if element else "",
                             text))
        self.text = "typed " + text

    def press_key(self, key):
        self.actions.append(("key", key))
        self.title = "After key"
        return "sent"

    def scroll(self, direction="down"):
        self.actions.append(("scroll", direction))
        self.title = "Scrolled"

    def screenshot(self):
        return "error: capture failed"


def op(site=None, **kw):
    kw.setdefault("pace_seconds", 0)
    kw.setdefault("sleeper", lambda s: None)
    return HumanOperator(site or Site(), gate(), **kw)


# ---------------------------------------------------------- contract
def test_partial_bound_nonbool_preapproved_refused():
    seen = {}

    def run(goal, toggle, steps, *, preapproved=False):
        seen["preapproved"] = preapproved
        return "ran"

    class Box:
        pass

    box = Box()
    # 1 == True, so an equality-only bound check would run this
    # as exact-approved; only a real bool True is an approval.
    box.run = partial(run, preapproved=1)
    assert supports_preapproved(box) is False
    with pytest.raises(OperatorContractError):
        run_operator(box, "send it", "messaging", [],
                     preapproved=True)
    assert seen == {}


@pytest.mark.parametrize("bad", ["false", "yes", 1, [True]])
def test_run_operator_nonbool_preapproved_refused(bad):
    calls = []

    class Modern:
        def run(self, goal, toggle, steps, *, preapproved=False):
            calls.append(preapproved)
            return "ran"

    with pytest.raises(OperatorContractError):
        run_operator(Modern(), "send", "messaging", [],
                     preapproved=bad)
    assert calls == []


# ---------------------------------------------------------- executor gates
@pytest.mark.parametrize("bad", ["false", 1, "yes"])
def test_executor_nonbool_preapproved_does_not_release_send(bad):
    site = Site()
    result = op(site).run("send the draft", "messaging",
                          [RoutineStep("click", "Send")],
                          preapproved=bad)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("step", [
    RoutineStep("click", "Confirm booking"),
    RoutineStep("type", "Password", text="hunter2"),
    RoutineStep("click", "", selector=".btn-primary"),
])
def test_frozen_ask_not_cleared_by_free_preset(step):
    site = Site(labels=("Confirm booking", "Password", ""))
    result = op(site).run("look at the page", "browser", [step])
    assert not result.ok, result
    assert result.status == "needs_approval"
    assert site.actions == []


def test_frozen_ask_released_by_exact_preapproval():
    site = Site()
    result = op(site).run("confirm the booking", "browser",
                          [RoutineStep("click", "Confirm booking",
                                       expect="done")],
                          preapproved=True)
    assert result.ok, result.detail


def test_optional_string_false_does_not_skip_failed_step():
    site = Site(labels=("View details",))
    step = RoutineStep("click", "Missing thing")
    step.optional = "false"  # JSON-ish type abuse
    result = op(site).run("open page", "browser", [step])
    assert not result.ok


def test_allow_submit_keys_string_false_does_not_enable_enter():
    site = Site()
    step = RoutineStep("type", "Search", text="hello\n")
    step.allow_submit_keys = "false"
    result = op(site).run("search", "browser", [step])
    assert not result.ok
    assert ("key", "Enter") not in site.actions


def test_open_argument_ssrf_refused():
    site = Site()
    result = op(site).run(
        "open browser", "browser",
        [RoutineStep("open", "chrome",
                     text="http://169.254.169.254/latest/meta-data")])
    assert not result.ok
    assert site.actions == []


def test_steps_cap_and_type_validation():
    site = Site()
    steps = [RoutineStep("wait", "0")] * 501
    result = op(site).run("wait", "browser", steps)
    assert not result.ok
    result = op(site).run("wait", "browser", "wait")
    assert not result.ok
    result = op(site).run("", "browser",
                          [RoutineStep("click", "Send")])
    assert not result.ok
    assert site.actions == []


def test_max_attempts_clamped_and_typed():
    assert op(max_attempts=10 ** 9).max_attempts <= 10
    assert op(max_attempts=0).max_attempts >= 1
    assert op(max_attempts=float("nan")).max_attempts == 3
    assert op(max_attempts="3").max_attempts == 3
    assert op(max_attempts=True).max_attempts == 3


# ---------------------------------------------------------- submit guard
def test_submit_guard_ttl_typed_and_entries_bounded():
    assert SubmitGuard(ttl_s=float("nan")).ttl_s == 600.0
    assert SubmitGuard(ttl_s=float("inf")).ttl_s == 600.0
    assert SubmitGuard(ttl_s=-5).ttl_s >= 1
    guard = SubmitGuard(ttl_s=600, clock=lambda: 1000.0)
    for i in range(5000):
        guard.record(f"k{i}", "succeeded")
    assert len(guard._entries) <= 4096


def test_submit_act_exception_records_unverified_no_duplicate():
    site = Site()
    site.land_then_raise = True
    operator = op(site)
    steps = [RoutineStep("click", "Submit", expect="sent")]
    first = operator.run("submit the form", "browser", steps,
                         preapproved=True)
    assert not first.ok
    # The click may have landed before the drop: neither the
    # in-task retry nor a fresh identical run may click again.
    assert site.actions.count(("click", "Submit")) == 1
    site.land_then_raise = False
    second = operator.run("submit the form", "browser", steps,
                          preapproved=True)
    assert not second.ok
    assert site.actions.count(("click", "Submit")) == 1


def test_submit_reserve_is_atomic_across_operators():
    guard = SubmitGuard(ttl_s=600)
    step = RoutineStep("click", "Submit")
    key = guard.key_for("submit form", step, "https://x.example/f")
    allowed1, _ = guard.reserve(key)
    allowed2, state2 = guard.reserve(key)
    assert allowed1 and not allowed2 and state2 == "in_flight"
    guard.release(key)
    assert guard.reserve(key)[0]


# ---------------------------------------------------------- verify honesty
@pytest.mark.parametrize("action,target,output", [
    ("media", "play", "evidence: playback not playing"),
    ("media", "pause", "evidence: playback playing, not paused"),
    ("volume", "up", "error: volume unchanged"),
    ("volume", "mute", "error: volume control failed"),
    ("screenshot", "", "error: capture failed"),
])
def test_verify_rejects_negated_or_error_readback(action, target,
                                                  output):
    step = RoutineStep(action, target)
    before = Observation("desktop", "t", "", (), "", source="fake")
    ok, _ = HumanOperator._verify(step, before, before, output)
    assert not ok


@pytest.mark.parametrize("bad", ["500", "-20", "101%", "1e3"])
def test_level_out_of_range_refused_not_clamped(bad):
    assert HumanOperator._level_fraction(bad) is None
    assert HumanOperator._level_fraction("30") == 0.30
    assert HumanOperator._level_fraction("0.3") == 0.30


def test_step_result_to_dict_sanitises_timing_and_evidence():
    step = RoutineStep("click", "View")
    result = StepResult(step, True, "x" * 5000,
                        timing_ms=float("nan"),
                        candidates=("not-a-dict",))
    data = result.to_dict()
    assert math.isfinite(data["timing_ms"])
    assert len(data["evidence"]) <= 2000
    assert data["candidates"] == []


# ---------------------------------------------------------- focus / orb / bg
def test_background_focus_guard_missing_before_snapshot_fails():
    from friday.human.lanes import FocusGuard as FG
    site = Site()
    guard = FG(snapshot_fn=lambda: None)
    operator = HumanOperator(site, gate(), pace_seconds=0,
                             sleeper=lambda s: None,
                             focus_guard=guard)
    result = operator.run("read page", "browser",
                          [RoutineStep("read", "")],
                          lane="background")
    assert not result.ok


def test_orb_exception_does_not_mask_needs_approval():
    def bad_orb(state):
        raise RuntimeError("orb dead")

    operator = HumanOperator(Site(), gate("balanced"),
                             pace_seconds=0, sleeper=lambda s: None,
                             on_orb=bad_orb)
    result = operator.run("send the draft", "messaging",
                          [RoutineStep("click", "Send")])
    assert result.status == "needs_approval"


def test_background_register_failure_does_not_leak_or_crash():
    class BadRouter:
        def register_background(self, key, desc):
            raise RuntimeError("registry dead")

        def route(self, kind, **kw):
            return SimpleNamespace(lane="background", reason="ok")

    operator = HumanOperator(Site(), gate(), pace_seconds=0,
                             sleeper=lambda s: None,
                             lane_router=BadRouter())
    result = operator.run("read page", "browser",
                          [RoutineStep("read", "")],
                          lane="background")
    assert result.ok, result.detail


def test_routine_mark_failure_does_not_fail_verified_task():
    class Routines:
        def get(self, goal):
            return SimpleNamespace(
                steps=[RoutineStep("read", "")])

        def mark(self, goal, success):
            raise RuntimeError("store dead")

    operator = HumanOperator(Site(), gate(), pace_seconds=0,
                             sleeper=lambda s: None,
                             routines=Routines())
    result = operator.run("read page", "browser", None)
    assert result.ok, result.detail


def test_wait_step_honours_kill_mid_wait():
    operator = op()
    sleeps = []

    def sleeper(seconds):
        sleeps.append(seconds)
        operator.kill.trip()

    operator._sleep = sleeper
    result = operator.run("wait a bit", "browser",
                          [RoutineStep("wait", "30")])
    assert not result.ok
    assert sum(sleeps) < 30


def test_cursor_wait_nonfinite_does_not_hang():
    operator = op()
    assert operator._bounded_cursor_wait_ms(float("inf")) <= 5000
    assert operator._bounded_cursor_wait_ms(float("nan")) == 0
    assert operator._bounded_cursor_wait_ms(-5) == 0
    assert operator._bounded_cursor_wait_ms(250) == 250


def test_obs_cache_not_shared_across_threads():
    operator = op()
    operator._obs_cache = Observation("browser", "GUI", "", (), "",
                                      source="fake")
    seen = {}

    def other():
        seen["cache"] = operator._obs_cache
        operator._obs_cache = None

    thread = threading.Thread(target=other)
    thread.start()
    thread.join()
    assert seen["cache"] is None
    assert operator._obs_cache is not None


# ---------------------------------------------------------- lanes
@pytest.mark.parametrize("presence,target", [
    ("LOCKED", "normal"), ("locked ", "normal"),
    ("busy", "Elevated"), ("mystery", "normal"),
    ("busy", "mystery"),
])
def test_lane_router_unknown_or_case_states_fail_closed(presence,
                                                        target):
    decision = LaneRouter().route("cdp_input", presence=presence,
                                  target_state=target)
    assert decision.lane != "background" or \
        decision.status == "locked"


def test_lane_router_read_only_string_false_not_background():
    decision = LaneRouter().route("delete_everything",
                                  read_only="false")
    assert decision.lane == "foreground"


def test_lane_register_bounded_and_truncated():
    router = LaneRouter()
    for i in range(300):
        router.register_background(f"t{i}", "x" * 5000)
    view = router.status_view()
    assert len(view["active_background"]) <= 128
    assert all(len(v) <= 200
               for v in view["active_background"].values())


def test_focus_guard_snapshot_exception_is_unknown_not_clean():
    def boom():
        raise RuntimeError("snapshot dead")

    guard = FocusGuard(snapshot_fn=boom)
    assert guard.snapshot() is None
    assert not guard.check(None, FocusSnapshot())["ok"]


def test_focus_guard_violations_bounded_and_ts_typed():
    guard = FocusGuard()
    before = FocusSnapshot(foreground_hwnd=1, user_input_ts=0.0)
    after = FocusSnapshot(foreground_hwnd=2,
                          user_input_ts=float("inf"))
    for _ in range(300):
        verdict = guard.check(before, after, app="app")
    assert not verdict["ok"]  # inf user-input must not explain theft
    assert len(guard.violations) <= 100


def test_desktop_manager_strict_bool_and_backend_honesty():
    manager = VirtualDesktopManager(enabled="false")
    assert manager.status()["state"] == "disabled"
    manager.apply_settings(
        {"background.virtual_desktop_enabled": "false"})
    assert manager.status()["state"] == "disabled"

    class Backend:
        def get_window_desktop_id(self, hwnd):
            return "   "

        def move_window_to_desktop(self, hwnd, guid):
            return "false"

        def is_window_on_current_desktop(self, hwnd):
            raise RuntimeError("com dead")

    manager = VirtualDesktopManager(backend=Backend(), enabled=True)
    assert manager.bootstrap(1)["status"] != "ok"
    manager.state = DesktopState("{guid}", True, False)
    assert manager.park_own_window(1)["status"] != "ok"
    assert not manager.state.workspace_open
    assert manager.is_on_current_desktop(1) is None


def test_dedicated_chrome_strict_fallback_and_symlink(tmp_path):
    chrome = "/opt/google/chrome/chrome"
    result = dedicated_chrome_command(
        chrome, tmp_path / "jarvis", explicit_fallback="false")
    assert result["status"] == "refused"
    real = tmp_path / "google" / "chrome" / "User Data"
    real.mkdir(parents=True)
    link = tmp_path / "innocent"
    link.symlink_to(real, target_is_directory=True)
    result = dedicated_chrome_command(
        chrome, link, explicit_fallback=True)
    assert result["status"] == "refused"
    result = dedicated_chrome_command(
        chrome, tmp_path / "jarvis", explicit_fallback=True,
        start_url="https://user:secret@example.com/")
    assert result["status"] == "refused"
    result = dedicated_chrome_command(
        None, None, explicit_fallback=True, start_url=None)
    assert result["status"] == "refused"


# ---------------------------------------------------------- legacy operator
def test_operator_max_iterations_typed_and_bounded():
    operator = Operator.__new__(Operator)
    # Constructor clamping is the contract; build via __init__ with
    # no router (light) instead of running a goal.
    made = Operator(model_router=None, max_iterations=10 ** 9)
    assert made._max_iterations <= 10
    made = Operator(model_router=None, max_iterations=0)
    assert made._max_iterations >= 1
    made = Operator(model_router=None, max_iterations="3")
    assert made._max_iterations == 3
    del operator


def test_operator_outcome_ratio_clamped():
    outcome = OperatorOutcome("g", True, "s", requirements_total=2,
                              requirements_met=99)
    assert outcome.completion_ratio == 1.0
    outcome = OperatorOutcome("g", False, "s", requirements_total=-1,
                              requirements_met=-5)
    assert outcome.completion_ratio == 0.0


def test_operator_empty_requirements_not_completed():
    operator = Operator(model_router=None, max_iterations=1)
    operator._discovery = SimpleNamespace(
        discover=lambda goal, ctx: SimpleNamespace(
            requirements=[], from_llm=True, reasoning="",
            goal=goal),
        _fallback=lambda goal: SimpleNamespace(
            requirements=[], from_llm=False, reasoning="",
            goal=goal))
    operator._planner = SimpleNamespace(
        plan=lambda *a, **kw: SimpleNamespace(
            total_steps=0, skipped_steps=0))
    operator._executor = SimpleNamespace(
        execute_plan=lambda plan, goal: SimpleNamespace(
            created_files=[], final_content="done?",
            step_log=[], blocked=False, evidence=None))
    operator._observer = SimpleNamespace(snapshot=lambda: None)
    outcome = operator.run("do the thing")
    assert not outcome.completed
    assert outcome.requirements_total == 0


def test_operator_executor_exception_returns_failed_outcome():
    operator = Operator(model_router=None, max_iterations=1)

    def boom(plan, goal):
        raise RuntimeError("executor dead")

    operator._executor = SimpleNamespace(execute_plan=boom)
    outcome = operator.run("write a note and save it")
    assert not outcome.completed
    assert any("executor dead" in line or "failed" in line.lower()
               for line in outcome.trace)


def test_operator_memory_context_capped():
    operator = Operator(model_router=None, max_iterations=1)
    operator._memory = SimpleNamespace(
        get_context=lambda goal: SimpleNamespace(
            to_prompt_string=lambda: "x" * 100000))
    assert len(operator._recall_context("goal")) <= 8000


def test_goal_secret_not_logged_on_failure(caplog):
    site = Site()

    def boom(*a, **kw):
        raise RuntimeError("surface dead")

    operator = op(site)
    operator.gate = SimpleNamespace(check=boom)
    with caplog.at_level("DEBUG", logger="jarvis.operator"):
        result = operator.run(
            "type password hunter2secret into the form", "browser",
            [RoutineStep("click", "View details")])
    assert not result.ok
    assert "hunter2secret" not in caplog.text

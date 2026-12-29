"""Audit exec26 holdouts: executor/bridge/kernel/operator/human routines.

Fake transport only; no PC, no network, no real API calls.
"""
from __future__ import annotations

import json
import math
from types import SimpleNamespace

import pytest

from friday.executor import ExecutionContext, GoalExecutor
from friday.tools.registry import ToolCapability


def _step(cap, target="x", description="step", **kw):
    kw.setdefault("confidence", None)
    return SimpleNamespace(capability=cap, target=target,
                           description=description, can_skip=False,
                           skip_reason="", **kw)


def _executor(**kw):
    ex = GoalExecutor(**kw)
    ex._dry_run = False
    return ex


# --------------------------------------------------------------- executor
def test_dry_run_blocks_delivery_and_registry():
    sent = []
    gate = SimpleNamespace(deliver=lambda req: sent.append(req) or
                           SimpleNamespace(sent=True,
                                           confirmation_detail="ok"))
    allow = SimpleNamespace(authorize=lambda *a, **k: SimpleNamespace(
        allowed=True))
    ex = _executor(delivery_gate=gate, permission_gate=allow)
    ex._dry_run = True
    ctx = ExecutionContext(goal="send hi")
    ctx.generated_content = "hi"
    out = ex._execute_step(_step(ToolCapability.SEND_MESSAGE, "bob"), ctx)
    assert out.startswith("[DRY-RUN]")
    assert sent == []
    ran = []
    tool = SimpleNamespace(name="t", handler=lambda a: ran.append(a) or "done")
    ex2 = _executor(registry=SimpleNamespace(
        find_tools=lambda cap: [tool]), permission_gate=allow)
    ex2._dry_run = True
    out2 = ex2._execute_step(_step(ToolCapability.SCROLL), ctx)
    assert out2.startswith("[DRY-RUN]")
    assert ran == []


def test_verify_goal_failure_string_is_not_success():
    ex = _executor()
    ctx = ExecutionContext(goal="do thing")
    ctx.last_result = "WITHHELD by permission gate: nope"
    assert ex._verify_goal("do thing", ctx) is False
    ctx.last_result = "Navigation failed: boom"
    assert ex._verify_goal("do thing", ctx) is False
    ctx.blocked = True
    ctx.generated_content = "x"
    assert ex._verify_goal("research thing", ctx) is False


def test_execute_plan_step_exception_stops_and_fails():
    ex = _executor()
    calls = []

    def boom(step, ctx):
        calls.append(step.description)
        raise RuntimeError("landed maybe")

    ex._execute_step = boom
    plan = SimpleNamespace(steps=[_step(ToolCapability.SCROLL,
                                        description="a"),
                                  _step(ToolCapability.SCROLL,
                                        description="b")])
    result = ex.execute_plan(plan, "do thing")
    assert result.success is False
    assert calls == ["a"]
    assert "unknown" in " ".join(result.step_log).lower()


def test_gate_allowed_must_be_exact_true():
    decision = SimpleNamespace(allowed="false",
                               decision=SimpleNamespace(value="confirm"),
                               reason="ask")
    gate = SimpleNamespace(authorize=lambda *a, **k: decision)
    ex = _executor(permission_gate=gate)
    ctx = ExecutionContext(goal="g")
    out = ex._execute_step(_step(ToolCapability.SCROLL), ctx)
    assert "WITHHELD" in out


def test_registry_message_only_is_unverified():
    tool = SimpleNamespace(name="t", handler=lambda a: "looks done")
    ex = _executor(registry=SimpleNamespace(find_tools=lambda cap: [tool]))
    out = ex._execute_step(_step(ToolCapability.SCROLL),
                           ExecutionContext(goal="g"))
    assert "unverified" in out.lower()


def test_browser_ok_must_be_exact_true():
    browser = SimpleNamespace(
        available=True,
        navigate=lambda url: {"ok": "false", "url": url},
        read_text=lambda: "hello")
    ex = _executor(browser_controller=browser)
    ctx = ExecutionContext(goal="open")
    out = ex._execute_step(
        _step(ToolCapability.NAVIGATE_URL, "https://example.com"), ctx)
    assert "failed" in out.lower()
    assert not ctx.evidence.artifacts or all(
        not a.is_real for a in ctx.evidence.artifacts)


def test_edit_file_empty_content_refuses_overwrite():
    writes = []
    ft = SimpleNamespace(write_file=lambda p, c: writes.append((p, c)) or
                         SimpleNamespace(is_success=True, message="wrote"))
    ex = _executor(file_tool=ft)
    ctx = ExecutionContext(goal="edit")
    ctx.created_files = ["a.txt"]
    out = ex._execute_step(_step(ToolCapability.EDIT_FILE), ctx)
    assert writes == []
    assert "refus" in out.lower() or "empty" in out.lower()


def test_delivery_empty_body_and_string_sent_refused():
    gate = SimpleNamespace(deliver=lambda req: SimpleNamespace(
        sent="false", confirmation_detail="page says sent"))
    allow = SimpleNamespace(authorize=lambda *a, **k: SimpleNamespace(
        allowed=True))
    ex = _executor(delivery_gate=gate, permission_gate=allow)
    ctx = ExecutionContext(goal="send")
    out = ex._execute_step(_step(ToolCapability.SEND_MESSAGE, "bob", confidence=0.99), ctx)
    assert "not delivered" in out.lower() or "refus" in out.lower()


def test_delivery_verify_negated_sent_not_confirmation():
    # Exercise the verify closure via a fake gate capturing it.
    captured = {}

    class Gate:
        _send_fn = None
        _verify_fn = None

        def deliver(self, req):
            captured["verify"] = self._verify_fn
            return SimpleNamespace(sent=False, reason="no")

    browser = SimpleNamespace(available=True,
                              read_text=lambda n=2000: "Message not sent")
    allow = SimpleNamespace(authorize=lambda *a, **k: SimpleNamespace(
        allowed=True))
    ex = _executor(browser_controller=browser, delivery_gate=Gate(),
                   model_router=object(), permission_gate=allow)
    ctx = ExecutionContext(goal="send")
    ctx.generated_content = "hi"
    ex._execute_step(_step(ToolCapability.SEND_MESSAGE, "bob", confidence=0.99), ctx)
    assert captured["verify"](None) == ""


def test_repair_withheld_is_not_ran_and_dedupes():
    ex = _executor()
    action = SimpleNamespace(capability=ToolCapability.RUN_COMMAND,
                             target="ls", description="run ls")
    prior = SimpleNamespace(evidence=None, final_content="",
                            created_files=[], step_log=[], blocked=False)
    assert ex.execute_repair([action, action], "g", prior) is False


def test_app_resolve_word_boundary_only(monkeypatch):
    import friday.actions.system as system_mod
    launched = []

    class Fake:
        def __init__(self, ok):
            self.is_success = ok
            self.message = "launched"
            self.error = "no"

    def launch(self, target):
        launched.append(target)
        return Fake(target in system_mod._APP_COMMANDS)

    monkeypatch.setattr(system_mod.SystemActions, "launch_app", launch)
    ex = _executor()
    out = ex._execute_step(
        _step(ToolCapability.OPEN_APPLICATION, "knowledge base"),
        ExecutionContext(goal="knowledge"))
    assert "failed" in out.lower()
    assert launched == ["knowledge base"]


# ----------------------------------------------------------------- bridge
def test_bridge_config_string_bools_are_safe():
    from friday.bridge import BridgeConfig
    cfg = BridgeConfig(verify_actions="false",
                       allow_unverified="false",
                       use_kernel_execution="false")
    # The retired legacy-fallback toggle is gone, not dormant.
    assert not hasattr(cfg, "allow_legacy_fallback")
    assert cfg.verify_actions is True
    assert cfg.allow_unverified is False
    assert cfg.use_kernel_execution is False


def test_bridge_unknown_complexity_refuses():
    from friday.bridge import FridayBridge
    bridge = FridayBridge.__new__(FridayBridge)
    bridge._config = SimpleNamespace(use_kernel_execution=False)
    bridge._kernel = None
    out = bridge._handle_friday("open chrome", {}, complexity="weird")
    assert "not executed" in out.lower() or "unknown" in out.lower()


def test_bridge_kernel_capture_filters_goal_and_unsubscribes():
    from friday.bridge import FridayBridge
    bridge = FridayBridge.__new__(FridayBridge)
    handlers = {}
    unsubscribed = []

    class Kernel:
        def subscribe(self, pattern, handler):
            handlers.setdefault(pattern, []).append(handler)
            return f"id-{pattern}"

        def unsubscribe(self, sid):
            unsubscribed.append(sid)
            return True

        def submit_goal(self, text):
            # Another goal completes first; ours fails.
            for h in handlers["goal.completed"]:
                h(SimpleNamespace(event_type="goal.completed", payload={
                    "goal_id": "other", "summary": "theirs",
                    "created_files": []}))
            for h in handlers["goal.failed"]:
                h(SimpleNamespace(event_type="goal.failed", payload={
                    "goal_id": "mine", "error": "mine failed"}))
            return "mine"

    bridge._kernel = Kernel()
    out = bridge._execute_via_kernel("goal")
    assert "mine failed" in out
    assert "theirs" not in out
    assert len(unsubscribed) == 2


def test_bridge_dispatch_negation_and_substring():
    from friday.bridge import FridayBridge
    bridge = FridayBridge.__new__(FridayBridge)
    out = bridge._dispatch_to_automation("don't open chrome", None)
    assert "not executed" in out.lower()
    out2 = bridge._dispatch_to_automation("open knowledge base", None)
    assert "not executed" in out2.lower() or "failed" in out2.lower()


def test_desktop_fallback_string_false_refuses():
    from friday.bridge import desktop_fallback_allowed
    strategy = SimpleNamespace(needs_user_session="false",
                               is_dedicated_fallback=False)
    assert desktop_fallback_allowed(strategy) is False
    assert desktop_fallback_allowed(None) is False


# ----------------------------------------------------------------- kernel
def _kernel(tmp_path):
    from friday.kernel.kernel import CognitiveKernel
    return CognitiveKernel(store_path=str(tmp_path / "events.jsonl"))


def test_kernel_terminal_goal_not_resurrected(tmp_path):
    kernel = _kernel(tmp_path)
    goal_id = kernel.submit_goal("do a thing")
    from friday.events.event import make_event
    kernel.publish_event(make_event(
        event_type="goal.completed", source="test", logical_time=50,
        payload={"goal_id": goal_id, "summary": "done"}))
    assert kernel.interrupt_goal(goal_id) is False
    assert kernel.resume_goal(goal_id) is False
    goals = {g["id"]: g for g in kernel.query_goals()}
    assert goals[goal_id]["state"] == "completed"


def test_kernel_submit_goal_validates():
    from friday.kernel.kernel import CognitiveKernel
    kernel = CognitiveKernel.__new__(CognitiveKernel)
    kernel._goals = {}
    kernel._lock = __import__("threading").RLock()
    kernel._emit = lambda *a, **k: None
    with pytest.raises((ValueError, TypeError)):
        kernel.submit_goal("")
    with pytest.raises((ValueError, TypeError)):
        kernel.submit_goal("x" * 100000)


def test_kernel_register_duplicate_runtime_refused(tmp_path):
    kernel = _kernel(tmp_path)

    class RT:
        name = "dup"
        initialized = 0

        def initialize(self, k):
            RT.initialized += 1

        def receive(self, e):
            pass

        def tick(self, t):
            pass

        def shutdown(self):
            pass

        def health(self):
            return {"status": "ok"}

        def checkpoint(self):
            return {}

        def restore(self, s):
            pass

    kernel.register_runtime(RT())
    with pytest.raises((ValueError, RuntimeError)):
        kernel.register_runtime(RT())
    assert RT.initialized == 1


def test_execution_completed_strict_and_dedupe():
    from friday.kernel.execution import GoalExecutionRuntime
    calls = []

    def factory(text):
        calls.append(text)
        return SimpleNamespace(run=lambda goal: SimpleNamespace(
            completed="false", summary="s", created_files="abc",
            error="nope"))

    runtime = GoalExecutionRuntime(factory)
    record = runtime.execute_goal("g1", "goal")
    assert record.completed is False
    assert record.created_files == ()
    assert record.error == "nope"
    # Same goal.created delivered twice executes once.
    runtime2 = GoalExecutionRuntime(factory)
    published = []
    runtime2._kernel = SimpleNamespace(
        publish_event=lambda e: published.append(e),
        health=lambda: {"tick": 1},
        is_goal_suspended=lambda gid: False)
    event = SimpleNamespace(payload={"goal_id": "g2", "text": "goal"})
    before = len(calls)
    runtime2._on_goal_created(event)
    runtime2._on_goal_created(event)
    assert len(calls) == before + 1
    assert len(published) == 1


def test_execution_restore_count_strict_monotonic():
    from friday.kernel.execution import GoalExecutionRuntime
    runtime = GoalExecutionRuntime(lambda t: None)
    runtime.restore({"executed_count": 5})
    runtime.restore({"executed_count": -3})
    assert runtime._executed_count == 5
    runtime.restore({"executed_count": "9"})
    assert runtime._executed_count == 5
    runtime.restore({"executed_count": True})
    assert runtime._executed_count == 5


def test_clock_rejects_string_fraction_huge():
    from friday.kernel.clock import CognitiveClock
    clock = CognitiveClock()
    for bad in ("5", 1.9, True, float("nan"), float("inf"), 10 ** 400):
        with pytest.raises(ValueError):
            clock.update(bad)


def test_checkpoint_auto_every_strict(tmp_path):
    from friday.kernel.checkpoint import CheckpointManager
    saves = []
    store = SimpleNamespace(
        checkpoint=lambda state, t: saves.append(t) or "p")
    mgr = CheckpointManager(store, lambda: {}, auto_checkpoint_every="2")
    assert mgr.notify_event(1) is None
    assert mgr.notify_event(2) is None
    assert saves == []
    mgr2 = CheckpointManager(store, lambda: {}, auto_checkpoint_every=True)
    assert mgr2.notify_event(1) is None


def test_reactive_loop_attach_idempotent():
    from friday.kernel.reactive_loop import attach_reactive_loop
    kernel = SimpleNamespace()
    attaches = []

    def comp(name):
        return SimpleNamespace(attach=lambda k: attaches.append(name))

    loop1 = attach_reactive_loop(
        kernel, recovery_engine=comp("r"), competence_model=comp("c"),
        reflection_engine=comp("f"), learning_engine=comp("l"),
        enable_logging=False)
    loop2 = attach_reactive_loop(
        kernel, recovery_engine=comp("r2"), competence_model=comp("c2"),
        reflection_engine=comp("f2"), learning_engine=comp("l2"),
        enable_logging=False)
    assert loop1 is loop2
    assert attaches == ["r", "c", "f", "l"]


# ------------------------------------------------------- windows operator
def test_windows_operator_unknown_route_refuses():
    from friday.windows.operator import WindowsOperator
    from friday.windows.probes import Rung
    ran = []
    op = WindowsOperator(
        planner=SimpleNamespace(route=lambda *a, **k: SimpleNamespace(
            route="surprise", reason="?", human_lane=None)),
        kill_switch=SimpleNamespace(tripped=False))
    result = op.run("goal", {Rung.UI_TREE: lambda: ran.append(1) or "ok"},
                    foreground_before=1, foreground_after=lambda: 1)
    assert result.ok is False
    assert ran == []


def test_windows_operator_kill_after_ok_not_success(monkeypatch):
    import friday.windows.operator as op_mod
    from friday.windows.operator import WindowsOperator
    from friday.windows.probes import Rung
    kill = SimpleNamespace(tripped=False)

    def fake_walk(attempts, should_stop=None, **_kw):
        kill.tripped = True
        return SimpleNamespace(ok=True, rung=Rung.UI_TREE,
                               evidence="done", attempts=["bg"],
                               human_lane=None)

    monkeypatch.setattr(op_mod, "walk_ladder", fake_walk)
    op = WindowsOperator(
        planner=SimpleNamespace(route=lambda *a, **k: SimpleNamespace(
            route="gui", reason="", human_lane=None)),
        kill_switch=kill)
    result = op.run("goal", {Rung.UI_TREE: lambda: "ok"},
                    foreground_before=1, foreground_after=lambda: 1,
                    cursor_before=(0, 0), cursor_after=lambda: (0, 0))
    assert result.ok is False
    assert "kill" in result.evidence.lower()


# ------------------------------------------------------------ human lanes
def test_background_session_guards():
    from friday.human.background import BackgroundSession
    session = BackgroundSession()
    assert session.begin("a", "x") is True
    assert session.begin("a", "y") is False
    assert session.status()["tasks"] == {"a": "x"}
    assert session.check_action("Send-Input") is not None
    assert "foreground" in session.check_action("send input")
    assert session.orb_state("banana") == "background_busy"
    assert session.end("missing") is False


def test_routine_from_dict_string_false_not_true():
    from friday.human.routines import Routine, RoutineStep
    step = RoutineStep.from_dict({
        "action": "type", "text": "hi", "exact": "false",
        "allow_submit_keys": "false", "optional": "false",
        "preserve_draft": "false"})
    assert step.exact is False
    assert step.allow_submit_keys is False
    assert step.optional is False
    assert step.preserve_draft is False
    routine = Routine.from_dict({
        "goal_key": "g", "valid": "false", "successes": True,
        "updated_at": float("nan"), "steps": []})
    assert routine.valid is False
    assert routine.successes == 0
    assert math.isfinite(routine.updated_at)


def test_routine_store_salvages_and_preserves_fields(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    (tmp_path / "routines.json").write_text(json.dumps({
        "good": {"goal_key": "good", "toggle": "browser",
                 "valid": True, "steps": [{"action": "open"}]},
        "bad": {"steps": []},
        "junk": 42,
    }), encoding="utf-8")
    store = RoutineStore(tmp_path)
    assert store.get("good") is not None
    step = RoutineStep("click", "Send", exact=True, aria_label="Send",
                       optional=True)
    store.record("goal x", "browser", [step])
    got = store.get("goal x")
    assert got.steps[0].aria_label == "Send"
    assert got.steps[0].optional is True
    listed = store.list()
    listed[0].valid = False
    assert store.get("good") is not None


def test_routine_store_corrupt_top_level(tmp_path):
    from friday.human.routines import RoutineStore
    (tmp_path / "routines.json").write_text("[1, 2, 3]", encoding="utf-8")
    store = RoutineStore(tmp_path)
    assert store.list() == []


def test_fast_steps_volume_and_seek_and_handler():
    from friday.human.fast_steps import handler_for, steps_for
    assert steps_for("volume", {"action": "set", "value": "9999"}) is None
    assert steps_for("volume", {"action": "set", "value": "abc"}) is None
    assert steps_for("media_control",
                     {"action": "seek_back", "seconds": "9" * 5000}) is None
    assert handler_for("tell_time", now=0) is not None
    with pytest.raises((ValueError, OverflowError, OSError)):
        handler_for("tell_time", now=float("nan"))


def test_fast_steps_open_app_userinfo_refused():
    from friday.human.fast_steps import canonical_app, steps_for
    assert steps_for("open_app", {"app": "example.com@evil.example"}) is None
    assert canonical_app("-rf") is None
    assert canonical_app("..") is None


def test_desktop_eval_bounds_and_goto_validation():
    from friday.human.desktop_routines import _eval_expr, match_desktop_command
    assert _eval_expr("9" * 5000 + "*" + "9" * 5000) == ""
    assert _eval_expr("1/0") == ""
    plan = match_desktop_command(
        "open chrome and go to user:pass@evil.example")
    assert plan is None
    assert match_desktop_command("open chrome profile " + "9" * 5000) is None


def test_desktop_notepad_type_preserves_draft():
    from friday.human.desktop_routines import match_desktop_command
    plan = match_desktop_command("open notepad and type hello")
    assert plan is not None
    type_steps = [s for s in plan.steps if s.action == "type"]
    assert type_steps and type_steps[0].preserve_draft is True


def test_desktop_volume_relative_clamped():
    # Stale pin refreshed (crazy125): crazy113 deliberately
    # made out-of-range volume refuse instead of silently
    # clamping ("volume up by 150" refused, not clamped to
    # 100), so 999 now plans nothing; a bounded relative
    # amount still plans exactly.  Refusal is the stricter
    # gate, not a weakened one.
    from friday.human.desktop_routines import match_desktop_command
    assert match_desktop_command(
        "turn the volume up by 999") is None
    assert match_desktop_command(
        "turn the volume up by 101") is None
    plan = match_desktop_command("turn the volume up by 25")
    assert plan is not None
    assert int(plan.steps[0].text) == 25


def test_desktop_input_length_capped():
    from friday.human.desktop_routines import match_desktop_command
    assert match_desktop_command("open " + "a" * 100000) is None

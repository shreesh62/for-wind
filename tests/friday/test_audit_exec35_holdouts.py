"""Audit exec35 holdouts: residual strict-bool / fabricated-success /
truncation / secret-echo / duplicate-side-effect defects in operator,
planner, executor, kernel, bridge and (minimally) conversation.

Fakes/static only: no PC, network, browser, mic or Windows calls.
"""
import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

SECRET = "sk-live-SECRETVALUE123456"


# ---------------------------------------------------------------- operator
def test_operator_outcome_huge_counts_do_not_overflow_ratio():
    from friday.operator import OperatorOutcome
    out = OperatorOutcome("g", True, "s",
                          requirements_total=10 ** 400,
                          requirements_met=10 ** 400,
                          iterations=10 ** 400)
    assert out.requirements_total <= 10 ** 6
    assert 0.0 <= out.completion_ratio <= 1.0


def test_requirement_set_strict_after_mutation():
    from friday.planner.requirements import Requirement, RequirementSet
    r = Requirement("x must hold", satisfied=True)
    rs = RequirementSet("g", [r])
    r.satisfied = "false"
    r.blocking = "false"  # unknown blocking stays blocking
    assert rs.all_satisfied is False
    assert rs.completion_ratio == 0.0
    assert rs.unsatisfied == [r]


def test_requirements_truncation_is_incomplete_not_satisfied():
    from friday.planner.requirements import RequirementsDiscovery

    class Fake:
        async def complete(self, prompt, **kw):
            return SimpleNamespace(text=json.dumps(
                [f"Requirement {i} must hold" for i in range(20)]))

    result = asyncio.run(RequirementsDiscovery(
        model_router=Fake()).discover_async("research x"))
    for r in result.requirements:
        r.satisfied = True
    assert result.incomplete is True
    assert result.all_satisfied is False


def test_requirement_set_dropped_entries_mark_incomplete():
    from friday.planner.requirements import Requirement, RequirementSet
    rs = RequirementSet("g", [Requirement("a must hold"), "junk",
                              Requirement("b must hold")])
    for r in rs.requirements:
        r.satisfied = True
    assert rs.incomplete is True
    assert rs.all_satisfied is False
    many = RequirementSet("g", [Requirement(f"r{i} must hold")
                                for i in range(60)])
    assert many.incomplete is True and len(many.requirements) <= 50


def test_decomposition_truncation_is_incomplete():
    from friday.planner.llm_decomposer import (
        DecomposedStep, DecompositionResult, LLMDecomposer)

    class Fake:
        async def complete(self, prompt, **kw):
            return SimpleNamespace(text=json.dumps([
                {"capability": "SEARCH_WEB", "target": f"t{i}",
                 "description": "s"} for i in range(20)]))

    result = asyncio.run(LLMDecomposer(model_router=Fake()).decompose(
        "research x"))
    assert result.incomplete is True
    direct = DecompositionResult("g", [DecomposedStep(
        "search_web", f"t{i}", "s") for i in range(20)])
    assert direct.incomplete is True


def test_goal_sanitisation_bounds_and_filters():
    from friday.planner.goal_parser import Goal, GoalIntent, GoalParameter
    goal = Goal("x" * 99999, "navigate", target="y" * 99999,
                parameters=[GoalParameter("a", "b"), "junk"],
                sub_goals=["junk"],
                constraints={f"k{i}": "v" * 9999 for i in range(200)})
    assert len(goal.raw_text) <= 4000 and len(goal.target) <= 2000
    assert goal.intent is GoalIntent.NAVIGATE
    assert len(goal.parameters) == 1 and goal.sub_goals == []
    assert len(goal.constraints) <= 50
    assert all(len(v) <= 500 for v in goal.constraints.values())
    bad = Goal("g", "teleport")
    assert bad.intent is GoalIntent.UNKNOWN


def test_repair_diagnosis_strict_bool_and_actions():
    from friday.planner.repair import RepairDiagnosis
    from friday.tools.registry import ToolCapability
    from friday.verification.evidence_law import RequirementKind
    from friday.planner.repair import RepairCause
    diag = RepairDiagnosis("req", RequirementKind.GATHER,
                           RepairCause.NO_SOURCES, actions="abc",
                           repairable="false", note="n" * 9999)
    assert diag.repairable is False
    assert diag.actions == []
    assert len(diag.note) <= 1000
    assert ToolCapability.SEARCH_WEB  # sanity


def test_operator_plan_truncation_incomplete():
    from friday.planner.decomposer import TaskStatus
    from friday.planner.operator_planner import (
        OperatorPlan, OperatorPlanner, OperatorStep)
    from friday.tools.registry import ToolCapability
    steps = [OperatorStep(ToolCapability.SEARCH_WEB, "t", f"t{i}", "d",
                          status=TaskStatus.COMPLETED)
             for i in range(120)]
    plan = OperatorPlan("g", steps=steps)
    assert plan.incomplete is True
    assert plan.is_complete is False
    planner = OperatorPlanner()
    planner._goal_to_capabilities = lambda *a, **k: [
        (ToolCapability.SEARCH_WEB, f"t{i}", "d") for i in range(25)]
    plan2 = planner.plan("research x")
    assert plan2.incomplete is True
    for s in plan2.steps:
        s.status = TaskStatus.COMPLETED
    assert plan2.is_complete is False


# ------------------------------------------------------------------ kernel
def _kernel(tmp_path):
    from friday.events.store import EventStore
    from friday.kernel.kernel import CognitiveKernel
    store = EventStore(str(tmp_path / "events.jsonl"))
    return CognitiveKernel(event_store=store)


def test_kernel_health_runtime_error_is_not_ok(tmp_path):
    kernel = _kernel(tmp_path)
    kernel._runtimes["bad"] = SimpleNamespace(
        health=lambda: {"status": "error", "api_key": SECRET,
                        "ratio": float("nan"), "big": 10 ** 400})
    health = kernel.health()
    assert health["status"] == "degraded"
    assert SECRET not in json.dumps(health, default=str)
    assert health["runtimes"]["bad"]["ratio"] is None


def test_kernel_restore_duplicate_and_corrupt_goals(tmp_path):
    kernel = _kernel(tmp_path)
    kernel._checkpoints.load = lambda path: ({
        "goals": [
            {"id": "g1", "text": "x", "state": "completed"},
            {"id": "g1", "text": "x", "state": "created"},
            {"id": "g2", "text": "y", "state": "COMPLETED-ish"},
        ],
        "suspended_goals": ["g2"],
        "capability_requests": [],
        "degraded_reasons": [],
        "clock": {"logical": 3},
        "runtimes": {},
    }, 3)
    kernel.restore("ignored")
    goals = {g["id"]: g for g in kernel.query_goals()}
    assert goals["g1"]["state"] == "completed"  # no resurrection
    assert goals["g2"]["state"] == "unknown"
    assert kernel.interrupt_goal("g2") is False
    assert kernel.resume_goal("never-existed") is False


def test_execution_runtime_shutdown_and_duplicate_goal():
    from friday.kernel.execution import GoalExecutionRuntime
    calls = []

    def factory(text):
        calls.append(text)
        return SimpleNamespace(run=lambda goal: SimpleNamespace(
            completed=True, summary="done", created_files=[]))

    runtime = GoalExecutionRuntime(factory)
    first = runtime.execute_goal("g1", "do x")
    second = runtime.execute_goal("g1", "do x")
    assert first.completed is True
    assert second.completed is False  # duplicate never re-runs
    assert len(calls) == 1
    runtime.shutdown()
    runtime._on_goal_created(SimpleNamespace(
        payload={"goal_id": "g2", "text": "do y"}))
    assert len(calls) == 1  # stopped runtime executes nothing


def test_clock_and_checkpoint_errors_do_not_echo_corrupt_state():
    from friday.kernel.checkpoint import CheckpointManager
    from friday.kernel.clock import CognitiveClock
    clock = CognitiveClock()
    with pytest.raises(ValueError) as exc:
        clock.restore({"logical": SECRET, "note": SECRET})
    assert SECRET not in str(exc.value)
    with pytest.raises(ValueError) as exc2:
        clock.update(10 ** 5000)
    assert len(str(exc2.value)) < 200
    manager = CheckpointManager(
        SimpleNamespace(load_checkpoint=lambda p: (SECRET, "x")),
        lambda: {})
    with pytest.raises((TypeError, ValueError)):
        manager.load("path")


# ------------------------------------------------------------------ bridge
def _bridge():
    from friday.bridge import FridayBridge
    bridge = FridayBridge.__new__(FridayBridge)
    bridge._automation = None
    bridge._state_cache = None
    bridge._config = SimpleNamespace(use_kernel_execution=True)
    bridge._kernel = None
    return bridge


def test_bridge_process_handled_and_response_strict():
    from friday.router.classifier import ComplexityLevel, RequestMode
    bridge = _bridge()
    bridge._router = SimpleNamespace(route=lambda *a, **k: SimpleNamespace(
        response={"secret": SECRET}, mode="bogus",
        complexity=10 ** 400, handled=False,
        classification=SimpleNamespace(
            reasoning=f"password is {SECRET} " + "x" * 9999),
        action_result=None))
    result = bridge.process("hello")
    assert result.handled is False
    assert SECRET not in result.response
    assert SECRET not in json.dumps(result.metadata, default=str)
    assert result.mode is RequestMode.JARVIS
    assert isinstance(result.complexity, ComplexityLevel)


def test_bridge_kernel_completed_contradiction_is_partial():
    bridge = _bridge()

    class Kernel:
        def subscribe(self, pattern, handler):
            if pattern == "goal.completed":
                self._handler = handler
            return pattern

        def unsubscribe(self, sid):
            return True

        def submit_goal(self, text):
            self._handler(SimpleNamespace(
                event_type="goal.completed",
                payload={"goal_id": "g1", "completed": "false",
                         "summary": "done", "created_files": []}))
            return "g1"

    bridge._kernel = Kernel()
    out = bridge._execute_via_kernel("do x")
    assert out.startswith("Partial")


def test_bridge_browser_available_strict_bool(monkeypatch):
    bridge = _bridge()
    bridge._browser_controller = SimpleNamespace(
        available="false", last_error="")
    bridge._settings_provider = None
    bridge._settings_snapshot = None
    monkeypatch.setenv("CHROME_REMOTE_DEBUG_PORT", "not-a-port")
    assert bridge._get_browser_controller() is None


def test_bridge_simple_action_error_bounded_redacted():
    bridge = _bridge()
    bridge._engine = SimpleNamespace(execute_verified=lambda **kw:
        SimpleNamespace(is_success=False, needs_repair=False,
                        error=f"password is {SECRET} " + "x" * 9999))
    bridge._dispatch_to_automation = lambda *a: "x"
    out = bridge._execute_simple_action("open x", None)
    assert SECRET not in out and len(out) <= 1200


# ---------------------------------------------------------------- executor
def test_execution_result_and_context_sanitised():
    from friday.executor import ExecutionContext, ExecutionResult
    result = ExecutionResult("g" * 99999, "false", "s" * 99999,
                             10 ** 400, -3, created_files="abc",
                             final_content=None, step_log="xyz",
                             blocked="false")
    assert result.success is False
    assert result.blocked is True  # unknown blocked is not clean
    assert result.created_files == [] and result.step_log == []
    assert result.steps_executed <= 10 ** 6
    assert result.steps_skipped == 0
    ctx = ExecutionContext(goal="g", gathered_info="abc",
                           created_files="abc", blocked="false")
    assert ctx.gathered_info == [] and ctx.created_files == []
    assert ctx.blocked is True
    assert ctx.combined_info == ""


def test_legacy_fallback_log_redacts_lane(caplog):
    from friday.executor import record_legacy_fallback
    with caplog.at_level(logging.WARNING):
        record_legacy_fallback(f"password is {SECRET}", "reason")
    assert SECRET not in caplog.text


def test_executor_settings_error_does_not_leak_secret(caplog):
    from friday.executor import GoalExecutor
    executor = GoalExecutor.__new__(GoalExecutor)
    executor._settings_snapshot = {}
    executor._settings_provider = lambda: (_ for _ in ()).throw(
        RuntimeError(f"password is {SECRET}"))
    executor.last_settings_error = ""
    with caplog.at_level(logging.WARNING):
        assert executor._settings == {}
    assert SECRET not in executor.last_settings_error
    assert SECRET not in caplog.text


def test_verify_goal_strict_evidence():
    from friday.executor import ExecutionContext, GoalExecutor
    executor = GoalExecutor.__new__(GoalExecutor)
    ctx = ExecutionContext(goal="create a file")
    ctx.created_files = "abc"  # string is not a file list
    ctx.last_result = "done"
    assert executor._verify_goal("create a file", ctx) is False
    ctx2 = ExecutionContext(goal="research x")
    ctx2.blocked = "false"
    ctx2.gathered_info = ["real info"]
    ctx2.last_result = "done"
    assert executor._verify_goal("research x", ctx2) is False
    ctx3 = ExecutionContext(goal="do x")
    ctx3.evidence = SimpleNamespace(
        artifacts=[SimpleNamespace(is_real="false")])
    ctx3.last_result = "done"
    assert executor._verify_goal("do x", ctx3) is False


def test_observed_change_and_worldstate_strict():
    from friday.executor import GoalExecutor
    before = SimpleNamespace()
    after = SimpleNamespace(diff_from=lambda b: {
        "hash_changed": "false", "url_changed": 1})
    assert GoalExecutor._observed_change(before, after) is False
    ws = SimpleNamespace(ui_elements="abc", ocr_regions=[],
                         browser_elements=[], screenshot_hash="")
    assert GoalExecutor._worldstate_is_real(ws) is False


def test_build_world_state_corrupt_snapshot():
    from friday.executor import GoalExecutor
    executor = GoalExecutor.__new__(GoalExecutor)
    executor._dry_run = True
    executor._state_cache = None
    executor.last_perception_error = ""
    executor._browser = SimpleNamespace(
        available=True,
        current_url=lambda: "https://example.com",
        observe_interactive=lambda: {
            "ok": "false", "url": "https://example.com",
            "title": "t",
            "elements": [{"tag": "button", "text": "Go",
                          "x": float("nan"), "y": float("inf"),
                          "in_view": "false", "editable": "false"}]})
    ws = executor._build_world_state()
    # Corrupt ok flag: not a connected observation with elements.
    assert not getattr(ws, "browser_elements", [])


def test_execute_repair_refuses_unknown_blocked_and_string_actions():
    from friday.executor import ExecutionResult, GoalExecutor
    from friday.planner.repair import RepairAction
    from friday.tools.registry import ToolCapability
    executor = GoalExecutor.__new__(GoalExecutor)
    executor._dry_run = False
    ran = []
    executor._execute_step = lambda step, ctx: ran.append(step) or \
        "Not delivered: gated"
    prior = ExecutionResult("g", False, "", 0, 0, blocked="false")
    action = RepairAction(ToolCapability.SEND_MESSAGE, "Om", "send")
    assert executor.execute_repair([action], "g", prior) is False
    assert ran == []  # unknown blocked: repair does not run
    prior2 = ExecutionResult("g", False, "", 0, 0, blocked=False)
    assert executor.execute_repair("abc", "g", prior2) is False
    assert ran == []
    # A not-delivered repair step did not "run" successfully.
    assert executor.execute_repair([action], "g", prior2) is False
    assert len(ran) == 1


def test_registry_handler_error_redacted():
    from friday.executor import ExecutionContext, GoalExecutor
    from friday.tools.registry import ToolCapability
    executor = GoalExecutor.__new__(GoalExecutor)
    executor._dry_run = False

    def handler(payload):
        raise RuntimeError(f"password is {SECRET}")

    executor._registry = SimpleNamespace(find_tools=lambda cap: [
        SimpleNamespace(name="tool", handler=handler)])
    out = executor._dispatch_via_registry(
        ToolCapability.SEARCH_WEB, "x", ExecutionContext(goal="g"))
    assert SECRET not in out


def test_research_corrupt_result_fields(monkeypatch):
    import friday.capabilities.research as research_mod
    from friday.executor import ExecutionContext, GoalExecutor
    monkeypatch.setattr(research_mod, "research", lambda **kw:
        SimpleNamespace(blocked="false", success="false",
                        gathered_text=None, unknown="abc",
                        source_urls="abc", sources_read=10 ** 400,
                        error=f"password is {SECRET}"))
    executor = GoalExecutor.__new__(GoalExecutor)
    executor._browser = None
    ctx = ExecutionContext(goal="g")
    out = executor._execute_research("laptops", ctx)
    assert SECRET not in out
    assert ctx.blocked is True  # unknown blocked is not clean


def test_generate_error_and_unverified_response(monkeypatch):
    from friday.executor import ExecutionContext, GoalExecutor
    executor = GoalExecutor.__new__(GoalExecutor)
    executor._model_router = SimpleNamespace()
    ctx = ExecutionContext(goal="g")
    ctx.gathered_info = ["info"]
    executor._run_async = lambda fn, **kw: (_ for _ in ()).throw(
        RuntimeError(f"password is {SECRET}"))
    out = executor._generate("write", ctx)
    assert SECRET not in out
    executor._run_async = lambda fn, **kw: SimpleNamespace(
        text="partial answer", ok="false")
    out2 = executor._generate("write", ctx)
    assert "partial answer" not in out2


def test_execute_plan_dedupes_consequential_steps():
    from friday.executor import GoalExecutor
    from friday.planner.operator_planner import OperatorPlan, OperatorStep
    from friday.tools.registry import ToolCapability
    executor = GoalExecutor.__new__(GoalExecutor)
    calls = []
    executor._execute_step = lambda step, ctx: calls.append(
        (step.capability, step.target)) or "done"
    executor._verify_goal = lambda goal, ctx: False
    steps = [
        OperatorStep(ToolCapability.SEND_MESSAGE, "t", "Om", "send"),
        OperatorStep(ToolCapability.SEND_MESSAGE, "t", "Om", "send"),
        OperatorStep(ToolCapability.SEARCH_WEB, "t", "x", "search"),
        OperatorStep(ToolCapability.SEARCH_WEB, "t", "x", "search"),
    ]
    executor.execute_plan(OperatorPlan("g", steps=steps), "g")
    sends = [c for c in calls
             if c[0] is ToolCapability.SEND_MESSAGE]
    assert len(sends) == 1


def test_delivery_outcome_redacted_bounded():
    from friday.executor import ExecutionContext, GoalExecutor
    ctx = ExecutionContext(goal="g")
    out = GoalExecutor._delivery_outcome(
        SimpleNamespace(sent=True,
                        confirmation_detail=f"password is {SECRET} "
                        + "x" * 9999),
        "Om", ctx)
    assert SECRET not in out and len(out) <= 1200


# ------------------------------------------------------------- conversation
def _engine(**kw):
    from friday.conversation.engine import ConversationEngine
    panel = SimpleNamespace(
        profile_dir=None, paused=False,
        kill=SimpleNamespace(tripped=False),
        memory=SimpleNamespace(add_event=lambda *a, **k: None),
        profile=SimpleNamespace(settings={}, timezone="Asia/Kolkata"),
        approvals={}, tasks={})
    return ConversationEngine(panel, clock=lambda: 1_000_000.0, **kw)


def test_pending_future_or_nan_created_expires():
    from friday.conversation.engine import Pending
    from friday.conversation.parser import Parsed
    for created in (2_000_000.0, float("nan"), "false", None):
        engine = _engine()
        engine._pending["chat"] = Pending(
            "confirm", Parsed("operator_task"), "do it?",
            created=created, action=lambda: {"answer": "ran"},
            summary="do it")
        out = engine.handle("haan", session="chat")
        assert out.get("answer") != "ran", created


def test_confirm_without_action_is_not_done():
    from friday.conversation.engine import Pending
    from friday.conversation.parser import Parsed
    engine = _engine()
    engine._pending["chat"] = Pending(
        "confirm", Parsed("operator_task"), "do it?",
        created=999_999.0, action=None, summary="do it")
    out = engine.handle("haan", session="chat")
    assert out["status"] != "done"
    assert "Done" not in out["answer"]


def test_confirm_overwrite_runs_previous_on_cancel():
    # Stale pin refreshed (crazy125): crazy112 made a second
    # confirm queue behind the active one instead of
    # overwriting it (approval for one clause is not
    # approval for another, neither silently dropped), so
    # on_cancel no longer runs at queue time.  The cleanup
    # is preserved, not lost: declining the first runs its
    # on_cancel and surfaces the second, which still needs
    # its own haan and never runs on the first's answer.
    from friday.conversation.parser import Parsed
    engine = _engine()
    cancelled = []
    ran = []
    engine._confirm("chat", Parsed("operator_task"), "first?",
                    lambda: ran.append(1),
                    on_cancel=lambda: cancelled.append(1))
    out = engine._confirm(
        "chat", Parsed("operator_task"), "second?",
        lambda: ran.append(2))
    assert cancelled == []
    assert "second?" in out["answer"], out
    out = engine.handle("nahi", session="chat")
    assert cancelled == [1], out
    assert ran == [], out
    assert "second?" in out["answer"], out
    out = engine.handle("nahi", session="chat")
    assert ran == [], out
    assert "chat" not in engine._pending, out


def test_approval_decide_corrupt_slots_never_approve():
    from friday.conversation.parser import Parsed
    decided = []
    engine = _engine(decide_approval=lambda aid, d: decided.append(
        (aid, d)) or {"status": "denied"})
    approval = SimpleNamespace(
        id="a1", toggle="email", action="send mail", detail="",
        amount=None, status="pending",
        to_dict=lambda: {"id": "a1", "status": "pending"})
    engine._pending_approvals = lambda: [approval]
    # Corrupt decision is not an approval.
    out = engine._do_approval_decide(
        Parsed("approval_decide", slots={"decision": "maybe"}),
        session="chat", original="maybe")
    assert decided == [] and out["status"] != "done"
    # "false" all/always must not widen scope; denied result is
    # not reported as approved.
    out2 = engine._do_approval_decide(
        Parsed("approval_decide", slots={
            "decision": "approve", "all": "false",
            "always": "false", "index": 0}),
        session="chat", original="approve")
    assert decided == [("a1", "once")]
    assert "Approved" not in out2["answer"]


def test_terminal_gate_and_result_strict_bool():
    from friday.conversation.parser import Parsed
    engine = _engine()
    ran = []
    engine.panel.gate = SimpleNamespace(check=lambda *a: SimpleNamespace(
        allowed="false", needs_approval="false", reason="off"))
    engine.panel.terminal = SimpleNamespace(
        classify=lambda argv: SimpleNamespace(level="safe", reason=""),
        run_string=lambda cmd, approved=False: ran.append(cmd) or
        SimpleNamespace(stdout="ok", stderr="", detail="",
                        returncode=0, ok="false",
                        classification="safe_read",
                        to_dict=lambda: {}))
    out = engine._do_terminal(
        Parsed("terminal", slots={"command": "git status"}),
        session="chat", original="git status")
    assert ran == []  # corrupt allowed is not permission
    assert out["status"] == "denied"
    engine.panel.gate = SimpleNamespace(check=lambda *a: SimpleNamespace(
        allowed=True, needs_approval=False, reason=""))
    out2 = engine._do_terminal(
        Parsed("terminal", slots={"command": "git status"}),
        session="chat", original="git status")
    assert out2["status"] != "done"  # ok="false" is not done


def test_key_saved_strict_bool():
    from friday.conversation.parser import Parsed
    engine = _engine()
    engine.panel.router_service = SimpleNamespace(
        providers_view=lambda: [{"id": "nvidia", "quota_today": 0,
                                 "key": {"saved": "false"}}])
    out = engine._do_key_status(
        Parsed("key_status", slots={}), session="chat", original="keys")
    assert "key saved" not in out["answer"]
    assert "not saved" in out["answer"]


def test_model_classifier_ok_strict_bool():
    from friday.conversation.engine import model_classifier
    adapter = SimpleNamespace(complete_text=lambda *a, **k:
        SimpleNamespace(ok="false", text='{"intent": "operator_task"}'))
    assert model_classifier(adapter)("do x") is None


def test_daemon_resume_failure_not_claimed_resumed():
    from friday.conversation.parser import Parsed
    engine = _engine()
    engine.panel.daemon = SimpleNamespace(
        paused=True,
        resume=lambda source=None: {"paused": True, "state": "paused"})
    out = engine._do_resume(Parsed("resume"), session="chat",
                            original="resume")
    assert out["status"] != "done"
    assert "Resumed" not in out["answer"]
    engine.panel.daemon = SimpleNamespace(
        paused=False,
        pause=lambda source=None: {"paused": False, "state": "running"})
    out2 = engine._do_pause(Parsed("pause"), session="chat",
                            original="pause")
    assert out2["status"] != "done"

"""Audit exec38 holdouts: residual strict-bool / truncation / duplicate /
corrupt-state defects in operator/planner/executor/kernel/bridge/engine.

Fakes only: no network, browser, mic, speaker, Windows or model calls.
"""
from types import SimpleNamespace as NS


SECRET = "sk-" + "A" * 40


# --- incomplete flag: corrupt / non-list reads as clean --------------------

def test_requirement_set_corrupt_incomplete_never_satisfied():
    from friday.planner.requirements import Requirement, RequirementSet
    rs = RequirementSet(goal="g", requirements="abc")
    assert rs.incomplete is True
    rs2 = RequirementSet(
        goal="g", requirements=[Requirement("x", satisfied=True)],
        incomplete="false")
    assert rs2.incomplete is True
    assert rs2.all_satisfied is False
    assert rs2.completion_ratio == 0.0
    rs2.incomplete = 1  # mutated after construction
    assert rs2.all_satisfied is False


def test_decomposition_and_operator_plan_corrupt_incomplete():
    from friday.planner.llm_decomposer import DecompositionResult
    from friday.planner.operator_planner import OperatorPlan, OperatorStep
    from friday.tools.registry import ToolCapability
    assert DecompositionResult(goal="g", steps="abc").incomplete is True
    assert OperatorPlan(goal_text="g", steps="abc").incomplete is True
    step = OperatorStep(ToolCapability.CLICK_ELEMENT, "t", "x", "d")
    step.status = "completed"
    plan = OperatorPlan(goal_text="g", steps=[step], incomplete=None)
    assert plan.incomplete is True
    assert plan.is_complete is False
    assert plan.progress == 0.0


def test_requirement_parse_dropped_items_mark_truncated():
    from friday.planner.requirements import RequirementsDiscovery
    d = RequirementsDiscovery()
    reqs = d._parse('["a is done", 123, null, "b is done"]')
    assert [(r.description, r.satisfied) for r in reqs] == [
        ("a is done", False), ("b is done", False)]
    assert d._parse_truncated is True


def test_llm_parse_dropped_items_mark_truncated():
    from friday.planner.llm_decomposer import LLMDecomposer
    llm = LLMDecomposer()
    steps = llm._parse_response(
        '[{"capability":"generate_text","target":"x","description":"y"},'
        '{"capability":"bogus_cap","target":"x","description":"y"},42]')
    assert len(steps) == 1
    assert steps[0].capability == "generate_text"
    assert steps[0].target == "x"
    assert steps[0].description == "y"
    assert llm._parse_truncated is True


# --- operator ---------------------------------------------------------------

def _fake_operator(req_set):
    from friday.operator import Operator
    op = Operator.__new__(Operator)
    op._browser_strategy = None
    op._max_iterations = 1
    op._observer = NS(snapshot=lambda: NS())
    op._recall_context = lambda g: ""
    op._begin_goal = lambda g: None
    op._remember_outcome = lambda o: None
    op._discovery = NS(discover=lambda g, m: req_set,
                       _fallback=lambda g: req_set)
    op._planner = NS(plan=lambda g, env_state=None, memory_context="":
                     NS(total_steps=1, skipped_steps=0))
    op._executor = NS(execute_plan=lambda plan, goal: NS(
        created_files=["x"], final_content="hi", step_log=[],
        blocked=False, evidence=None))
    op._verify_requirements = lambda rs, er: [
        setattr(r, "satisfied", True) for r in rs.requirements]
    return op


def test_operator_slicing_requirements_marks_incomplete():
    from friday.planner.requirements import Requirement, RequirementSet
    rs = RequirementSet(
        goal="g", requirements=[Requirement(f"r{i}") for i in range(50)])
    rs.requirements.append(Requirement("extra"))  # mutated past the cap
    out = _fake_operator(rs).run("do thing")
    assert out.completed is False


def test_operator_outcome_ratio_huge_int_no_overflow():
    from friday.operator import OperatorOutcome
    out = OperatorOutcome("g", True, "s", requirements_total=1,
                          requirements_met=1)
    out.requirements_met = 10 ** 400
    assert out.completion_ratio == 1.0


# --- executor ---------------------------------------------------------------

def _bare_executor():
    from friday.executor import GoalExecutor
    ex = GoalExecutor.__new__(GoalExecutor)
    ex._dry_run = False
    return ex


def test_executor_incomplete_plan_never_success():
    from friday.planner.operator_planner import OperatorPlan, OperatorStep
    from friday.tools.registry import ToolCapability
    ex = _bare_executor()
    ex._execute_step = lambda step, ctx: (
        ctx.created_files.append("x.txt"), "Created file: x.txt")[1]
    plan = OperatorPlan(
        goal_text="create file",
        steps=[OperatorStep(ToolCapability.CREATE_FILE, "t", "x.txt", "c")],
        incomplete=True)
    assert ex.execute_plan(plan, "create file").success is False


def test_executor_completed_step_not_reexecuted():
    from friday.planner.decomposer import TaskStatus
    from friday.planner.operator_planner import OperatorPlan, OperatorStep
    from friday.tools.registry import ToolCapability
    ex = _bare_executor()
    calls = []
    ex._execute_step = lambda step, ctx: calls.append(step) or "done"
    step = OperatorStep(ToolCapability.SEND_MESSAGE, "t", "Om", "send")
    step.status = TaskStatus.COMPLETED
    plan = OperatorPlan(goal_text="send", steps=[step])
    result = ex.execute_plan(plan, "send hi")
    assert calls == []
    assert result.steps_skipped == 1


def test_executor_failed_step_not_reexecuted_and_not_success():
    from friday.planner.decomposer import TaskStatus
    from friday.planner.operator_planner import OperatorPlan, OperatorStep
    from friday.tools.registry import ToolCapability
    ex = _bare_executor()
    calls = []
    ex._execute_step = lambda step, ctx: (
        calls.append(step), ctx.generated_content.__class__ and "hi")[1]
    step = OperatorStep(ToolCapability.SEND_MESSAGE, "t", "Om", "send")
    step.status = TaskStatus.FAILED
    plan = OperatorPlan(goal_text="send", steps=[step])
    result = ex.execute_plan(plan, "send message")
    assert calls == []
    assert result.success is False


def test_executor_duplicate_consequential_normalised_target():
    from friday.planner.operator_planner import OperatorPlan, OperatorStep
    from friday.tools.registry import ToolCapability
    ex = _bare_executor()
    calls = []
    ex._execute_step = lambda step, ctx: calls.append(step.target) or "sent"
    steps = [OperatorStep(ToolCapability.SEND_MESSAGE, "t", " Om ", "s"),
             OperatorStep(ToolCapability.SEND_MESSAGE, "t", "om", "s")]
    ex.execute_plan(OperatorPlan(goal_text="send", steps=steps), "send")
    assert len(calls) == 1


def test_executor_verify_goal_earlier_failure_not_success():
    from friday.executor import ExecutionContext
    ex = _bare_executor()
    ctx = ExecutionContext(goal="send message")
    ctx.generated_content = "hi"
    ctx.last_result = "Intermediate check: 1 artifact"
    ctx.step_log = ["[done] send -> Not delivered: failed"]
    assert ex._verify_goal("send message", ctx) is False


def test_executor_world_state_huge_coord_no_overflow():
    ex = _bare_executor()
    ex._dry_run = True
    ex._state_cache = None

    class Browser:
        available = True

        def current_url(self):
            return "https://example.com"

        def observe_interactive(self):
            return {"ok": True, "url": "https://example.com",
                    "title": "t",
                    "elements": [{"x": 10 ** 400, "y": 1, "tag": "button",
                                  "text": "hi", "editable": False,
                                  "in_view": True}]}

    ex._browser = Browser()
    ws = ex._build_world_state()  # must not raise OverflowError
    assert ws is not None
    assert ws.browser_url == "https://example.com"
    assert ws.browser_title == "t"
    assert ws.browser_connected is True
    # Huge-coordinate element kept with unknown bbox, never
    # overflowed or clamped to a fabricated position.
    assert len(ws.browser_elements) == 1
    assert ws.browser_elements[0].text == "hi"
    assert ws.browser_elements[0].bbox is None


def test_executor_delivery_long_body_not_truncated_send(monkeypatch):
    import friday.capabilities.web_agent as wa
    from friday.executor import ExecutionContext
    from friday.tools.registry import ToolCapability
    captured = []

    class FakeAgent:
        def __init__(self, *a, **k):
            pass

        def run(self, goal, evidence=None):
            captured.append(goal)
            return NS(achieved=True)

    monkeypatch.setattr(wa, "WebAgent", FakeAgent)
    ex = _bare_executor()
    ex._browser = NS(available=True, read_text=lambda n=2000: "delivered")
    ex._model_router = NS()

    class Gate:
        _send_fn = None
        _verify_fn = None

        def deliver(self, request):
            sent = self._send_fn(request)
            return NS(sent=sent, confirmation_detail="delivered",
                      reason="")

    ex._delivery_gate = Gate()
    ctx = ExecutionContext(goal="send")
    ctx.generated_content = "x" * 600
    result = ex._execute_delivery(ToolCapability.SEND_MESSAGE, "Om", ctx)
    # Either refused before sending, or the full body reached the sender;
    # a silently truncated 500-char body claimed delivered is the defect.
    assert captured == []
    assert result.startswith("Not delivered")


def test_executor_withheld_note_redacts_secret():
    from friday.executor import ExecutionContext
    from friday.planner.operator_planner import OperatorStep
    from friday.tools.registry import ToolCapability
    ex = _bare_executor()
    ex._dry_run = False
    ex._permission_gate = NS(authorize=lambda cap, target, confidence=None:
                             NS(allowed=False, decision=NS(value="deny"),
                                reason=f"no {SECRET}"))
    ex._registry = None
    ctx = ExecutionContext(goal="g")
    step = OperatorStep(ToolCapability.GENERATE_TEXT, "t", SECRET, "gen")
    result = ex._execute_step(step, ctx)
    assert SECRET not in result
    assert result == (
        "WITHHELD by permission gate (deny): "
        "generate_text -> [redacted] — no [redacted]")
    assert len(ctx.withheld) == 1
    assert SECRET not in ctx.withheld[0]
    assert ctx.withheld == [result]


# --- kernel execution --------------------------------------------------------

def test_kernel_execute_goal_invalid_id_never_runs():
    from friday.kernel.execution import GoalExecutionRuntime
    calls = []

    class Op:
        def run(self, goal):
            calls.append(goal)
            return NS(completed=True, summary="ok", created_files=[])

    rt = GoalExecutionRuntime(lambda g: Op())
    for bad_id in ("", None, 123, "x" * 201):
        record = rt.execute_goal(bad_id, "goal")
        assert record.completed is False
    assert calls == []


def test_kernel_execute_goal_invalid_text_never_runs():
    from friday.kernel.execution import GoalExecutionRuntime
    calls = []
    rt = GoalExecutionRuntime(
        lambda g: NS(run=lambda goal: calls.append(goal)))
    assert rt.execute_goal("g1", "").completed is False
    assert rt.execute_goal("g2", None).completed is False
    assert rt.execute_goal("g3", "x" * 20001).completed is False
    assert calls == []


def test_kernel_checkpoint_seen_ids_not_truncated():
    from friday.kernel.execution import GoalExecutionRuntime
    rt = GoalExecutionRuntime(lambda g: NS())
    rt._seen_goal_ids = {f"g{i:05d}" for i in range(2000)}
    assert len(rt.checkpoint()["seen_goal_ids"]) == 2000


def test_kernel_restore_corrupt_seen_degrades():
    from friday.kernel.execution import GoalExecutionRuntime
    rt = GoalExecutionRuntime(lambda g: NS())
    rt.restore({"executed_count": 0, "seen_goal_ids": "g00001"})
    assert rt.health() == {
        "name": "goal_execution", "status": "degraded",
        "executed_count": 0,
        "degraded_reasons": ["restore_seen_goal_ids_malformed"]}


def test_kernel_restore_corrupt_sections_preserve_and_degrade(tmp_path):
    from friday.events.store import EventStore
    from friday.kernel.kernel import CognitiveKernel
    kernel = CognitiveKernel(
        event_store=EventStore(str(tmp_path / "e.jsonl")))
    kernel._goals["g1"] = {"id": "g1", "text": "hi", "state": "created",
                           "constraints": {}}
    kernel._checkpoints = NS(load=lambda p: (
        {"goals": "corrupt", "degraded_reasons": "bad",
         "clock": {"logical": 0}}, 0))
    kernel.restore("x")
    assert [g["id"] for g in kernel.query_goals()] == ["g1"]
    assert kernel.health()["status"] == "degraded"


def test_kernel_shutdown_corrupt_runtime_result_degrades(tmp_path):
    from friday.events.store import EventStore
    from friday.kernel.kernel import CognitiveKernel
    kernel = CognitiveKernel(
        event_store=EventStore(str(tmp_path / "e.jsonl")))
    kernel._running = True
    kernel._scheduler = NS(stop=lambda: True, running=False)
    kernel._runtimes = {"r": NS(shutdown=lambda: "false",
                                health=lambda: {"status": "ok"})}
    kernel.shutdown()
    assert kernel.health()["status"] == "degraded"
    assert kernel.health()["degraded_reasons"] == [
        "runtime_shutdown_failed"]


# --- bridge ------------------------------------------------------------------

def test_bridge_multi_step_summary_and_files_redacted(monkeypatch):
    import friday.actions.browser_strategy as bs
    import friday.operator as opmod
    from friday.bridge import FridayBridge

    class FakeOp:
        def __init__(self, **kwargs):
            pass

        def run(self, text):
            return NS(completed=True, summary=f"done {SECRET}",
                      created_files=[f"/tmp/{SECRET}.txt"],
                      requirements_total=1, requirements_met=1)

    monkeypatch.setattr(opmod, "Operator", FakeOp)
    monkeypatch.setattr(
        bs, "resolve_browser_strategy",
        lambda goal_text=None: NS(uses_cdp=False, uses_desktop=False,
                                  mode=NS(value="x"), reason="r"))
    bridge = FridayBridge.__new__(FridayBridge)
    bridge._model_router = None
    bridge._state_cache = None
    bridge._memory = None
    bridge._settings_provider = None
    bridge._settings_snapshot = {}
    msg = bridge._execute_multi_step("goal", None)
    assert SECRET not in msg
    assert msg == (
        "Completed: done [redacted]\n\n"
        "Files: /tmp/[redacted].txt")


def test_bridge_legacy_execute_retired():
    # Retired lane removed outright: no dormant method a
    # future caller could resurrect into an LLM-as-execution
    # claim.
    from friday.bridge import FridayBridge
    assert not hasattr(FridayBridge, "_legacy_execute")


# --- conversation engine (minimal) -------------------------------------------

def test_engine_plain_surface_not_ready_is_not_attached():
    from friday.conversation.engine import ConversationEngine
    expected = ("your laptop surface is not attached here yet; "
                "the task is queued honestly for the PC")
    assert ConversationEngine._plain_surface(
        "surface not ready") == expected
    assert ConversationEngine._plain_surface(
        "{'ok': false, 'attached': false}") == expected


def test_engine_remember_non_dict_result_no_crash():
    from friday.conversation.engine import ConversationEngine
    engine = ConversationEngine.__new__(ConversationEngine)
    engine.history = []
    engine._expired_notes = {}
    engine._pending = {}
    engine.panel = NS(profile_dir=None,
                      memory=NS(add_event=lambda *a, **k: None))
    engine.clock = lambda: 1000.0
    result = engine._remember("chat", "hello", "not-a-dict")
    assert result["status"] == "unknown"
    assert result.get("task") is None


def test_engine_dispatch_non_dict_handler_result_unknown():
    from friday.conversation.engine import ConversationEngine
    engine = ConversationEngine.__new__(ConversationEngine)
    engine._do_status = lambda parsed, session, original: "done!"
    out = engine._dispatch(NS(intent="status"), session="chat",
                           source="chat", original="status")
    assert out["status"] == "unknown"
    assert out.get("task") is None

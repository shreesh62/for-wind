"""audit-fixes41 exec holdouts: residual fabricated-success/truncation defects."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from friday.executor import ExecutionContext


# --- kernel ---------------------------------------------------------------

def test_clock_never_issues_beyond_bound():
    from friday.kernel.clock import CognitiveClock
    c = CognitiveClock(2 ** 62)
    with pytest.raises((ValueError, OverflowError)):
        c.tick()
    with pytest.raises((ValueError, OverflowError)):
        c.update(2 ** 62)


def test_execution_completed_plus_error_and_raising_outcome():
    from friday.kernel.execution import GoalExecutionRuntime
    out = SimpleNamespace(completed=True, summary="done", created_files=[],
                          error="send failed")
    rt = GoalExecutionRuntime(lambda g: SimpleNamespace(run=lambda goal: out))
    rec = rt.execute_goal("g1", "do it")
    assert rec.completed is False and "send failed" in rec.error

    class Bad:
        @property
        def completed(self):
            raise RuntimeError("boom")
    rt2 = GoalExecutionRuntime(lambda g: SimpleNamespace(run=lambda goal: Bad()))
    rec2 = rt2.execute_goal("g2", "do it")
    assert rec2.completed is False


def test_execution_long_created_path_not_truncated_evidence():
    from friday.kernel.execution import GoalExecutionRuntime
    out = SimpleNamespace(completed=True, summary="done",
                          created_files=["/" + "a" * 1500], error="")
    rt = GoalExecutionRuntime(lambda g: SimpleNamespace(run=lambda goal: out))
    assert rt.execute_goal("g1", "do it").completed is False


def _kernel(tmp_path):
    from friday.events.store import EventStore
    from friday.kernel.kernel import CognitiveKernel
    return CognitiveKernel(event_store=EventStore(str(tmp_path / "e.jsonl")))


def test_kernel_completed_event_contradiction(tmp_path):
    from friday.events.event import make_event
    k = _kernel(tmp_path)
    gid = k.submit_goal("do thing")
    k.publish_event(make_event(
        event_type="goal.completed", source="x",
        logical_time=k.health()["tick"] + 1,
        payload={"goal_id": gid, "completed": False, "error": "failed"}))
    goal = [g for g in k.query_goals() if g["id"] == gid][0]
    assert goal["state"] != "completed"


def test_kernel_health_runtime_degraded_and_huge_tick_errors(tmp_path):
    k = _kernel(tmp_path)

    class RT:
        name = "rt"
        def initialize(self, kernel): pass
        def tick(self, t): pass
        def observe(self): return []
        def receive(self, e): pass
        def publish(self, e): pass
        def checkpoint(self): return {}
        def restore(self, s): pass
        def shutdown(self): pass
        def health(self):
            return {"status": "ok", "degraded_reasons": ["broken"]}
    k.register_runtime(RT())
    assert k.health()["status"] == "degraded"
    k._scheduler._tick_errors = 10 ** 100000
    h = k.health()  # must not crash formatting huge int
    assert h["status"] == "degraded"


def test_kernel_register_initialize_false_rolls_back(tmp_path):
    k = _kernel(tmp_path)

    class RT:
        name = "bad"
        def initialize(self, kernel): return False
        def tick(self, t): pass
        def observe(self): return []
        def receive(self, e): pass
        def publish(self, e): pass
        def checkpoint(self): return {}
        def restore(self, s): pass
        def shutdown(self): pass
        def health(self): return {"status": "ok"}
    with pytest.raises((ValueError, RuntimeError)):
        k.register_runtime(RT())
    assert "bad" not in k.query_world()["runtimes"]


# --- planner --------------------------------------------------------------

def test_constraints_curly_apostrophe_prohibition():
    from friday.planner._constraints import prohibited_categories, positive_text
    text = "research laptops, don’t email anyone"
    assert "communicate" in prohibited_categories(text)
    assert "email" not in positive_text(text)


def test_query_secret_straddling_truncation():
    from friday.planner.query_extractor import extract_search_query
    secret = "sk-abcdefgh12345678"
    goal = "research " + ("topic " * 164) + secret
    q = extract_search_query(goal)
    assert "sk-" not in q and "abcdefgh" not in q


def test_repair_diagnosis_truncated_actions_not_repairable():
    from friday.planner.repair import RepairAction, RepairCause, RepairDiagnosis
    from friday.tools.registry import ToolCapability
    from friday.verification.evidence_law import RequirementKind
    actions = [RepairAction(ToolCapability.SEARCH_WEB, "t", "d")] * 21
    d = RepairDiagnosis("req", RequirementKind.GATHER,
                        RepairCause.NO_SOURCES, actions=actions)
    assert d.repairable is False
    bad = RepairDiagnosis("req", "bogus", "bogus",
                          actions=actions[:1])
    assert bad.repairable is False


def test_requirement_set_mutated_fake_not_satisfied():
    from friday.planner.requirements import Requirement, RequirementSet
    rs = RequirementSet(goal="g", requirements=[
        Requirement("a", satisfied=True)])
    assert rs.all_satisfied is True
    rs.requirements = [SimpleNamespace(satisfied=True, blocking=True,
                                       description="a")]
    assert rs.all_satisfied is False
    rs2 = RequirementSet(goal="g", requirements=[
        Requirement("password: hunter2secretvalue", satisfied=True,
                    evidence="api_key=abcdefgh12345678")])
    assert "hunter2" not in rs2.requirements[0].description
    assert "abcdefgh" not in rs2.requirements[0].evidence


def test_requirements_parse_long_desc_incomplete_and_response_error():
    from friday.planner.requirements import RequirementsDiscovery

    class Router:
        async def complete(self, *a, **k):
            return SimpleNamespace(
                text=json.dumps(["x" * 600]), error="provider failed",
                finish_reason="error")
    rd = RequirementsDiscovery(model_router=Router())
    rs = asyncio.run(rd.discover_async("write a note"))
    assert rs.incomplete is True and rs.from_llm is False
    rd2 = RequirementsDiscovery()
    rd2._parse(json.dumps(["x" * 600]))
    assert rd2._parse_truncated is True


def test_goal_parser_oversized_not_confident_prefix():
    from friday.planner.goal_parser import GoalIntent, GoalParser
    goal = GoalParser().parse("open chrome " + "and more " * 600)
    assert goal.intent is GoalIntent.UNKNOWN
    assert goal.confidence <= 0.3


def test_llm_decomposer_timeout_fallback_incomplete(monkeypatch):
    from friday.planner import llm_decomposer as mod

    def boom(*a, **k):
        raise TimeoutError()
    monkeypatch.setattr("friday.bounded_async.run_async_bounded", boom)
    result = mod.LLMDecomposer(model_router=object()).decompose_sync(
        "research laptops")
    assert result.incomplete is True


def test_llm_parse_truncated_target_and_duplicate_message():
    from friday.planner.llm_decomposer import LLMDecomposer
    d = LLMDecomposer()
    steps = d._parse_response(json.dumps([
        {"capability": "send_message", "target": "x" * 2001,
         "description": "hi"}]))
    assert steps == [] and d._parse_truncated is True
    steps = d._parse_response(json.dumps([
        {"capability": "send_message", "target": "sam",
         "description": "first message"},
        {"capability": "send_message", "target": "sam",
         "description": "second different message"}]))
    assert len(steps) == 1 and d._parse_truncated is True
    steps = d._parse_response(json.dumps([
        {"capability": "search_web", "target": "x",
         "description": "d", "ok": False, "error": "failed"}]))
    assert steps == [] and d._parse_truncated is True


def test_operator_planner_dropped_llm_step_incomplete_and_skip_substring():
    from friday.planner.operator_planner import OperatorPlanner
    from friday.tools.registry import ToolCapability
    planner = OperatorPlanner()
    env = SimpleNamespace(foreground_window="Password Manager",
                          is_app_running=lambda a: False,
                          is_window_open=lambda a: False,
                          is_tab_open=lambda t: False)
    can_skip, _ = planner._check_skippable(
        ToolCapability.SWITCH_WINDOW, "word", env)
    assert can_skip is False
    # LLM result whose consequential step is prohibited by the goal:
    # dropping it must mark the plan incomplete, not silently shrink it.
    planner._llm_decomposer = SimpleNamespace(decompose_sync=lambda *a, **k:
        SimpleNamespace(from_llm=True, incomplete=False, steps=[
            SimpleNamespace(capability="search_web", target="laptops",
                            description="search"),
            SimpleNamespace(capability="send_email", target="sam",
                            description="email sam")]))
    plan = planner.plan("research laptops, do not email anyone")
    assert plan.incomplete is True
    assert all(s.capability is not ToolCapability.SEND_EMAIL
               for s in plan.steps)


# --- executor / operator / bridge -----------------------------------------

def _executor():
    from friday.executor import GoalExecutor
    ex = GoalExecutor.__new__(GoalExecutor)
    ex._model_router = None
    ex._browser = None
    ex._dry_run = False
    ex._delivery_gate = None
    ex._state_cache = None
    ex._permission_gate = SimpleNamespace(
        authorize=lambda *a, **k: SimpleNamespace(allowed=True))
    ex._registry = None
    ex._settings_snapshot = {}
    ex._settings_provider = None
    ex._injected_file_tool = None
    ex._file_tool_cache = {}
    ex.last_settings_error = ""
    ex.last_perception_error = ""
    return ex


def test_executor_duplicate_after_can_skip_still_runs():
    from friday.planner.decomposer import TaskStatus
    from friday.planner.operator_planner import OperatorStep
    from friday.tools.registry import ToolCapability
    ex = _executor()
    ran = []
    ex._execute_step = lambda step, ctx: ran.append(step.description) or "ok"
    steps = [
        OperatorStep(ToolCapability.SEND_MESSAGE, "t", "sam", "send hi",
                     can_skip=True, status=TaskStatus.PENDING),
        OperatorStep(ToolCapability.SEND_MESSAGE, "t", "sam", "send hi",
                     can_skip=False, status=TaskStatus.PENDING),
    ]
    plan = SimpleNamespace(steps=steps, incomplete=False)
    ex.execute_plan(plan, "send hi to sam")
    assert ran == ["send hi"]


def test_executor_verify_goal_unknown_step_not_success():
    ex = _executor()
    ctx = ExecutionContext(goal="research laptops")
    ctx.gathered_info = ["some info"]
    ctx.step_log = ["[done] x -> Navigation outcome unknown for url"]
    ctx.last_result = "Intermediate check: 1 artifact"
    assert ex._verify_goal("research laptops", ctx) is False


def test_executor_registry_success_plus_error_unverified():
    from friday.tools.registry import ToolCapability
    ex = _executor()
    tool = SimpleNamespace(name="tool", handler=lambda payload:
        SimpleNamespace(is_success=True, message="done",
                        error="actually failed", status="failed"))
    ex._registry = SimpleNamespace(find_tools=lambda cap: [tool])
    out = ex._dispatch_via_registry(
        ToolCapability.DELETE_FILE, "x", ExecutionContext(goal="g"))
    assert "unverified" in out.lower()


def test_executor_navigate_ok_plus_error_no_evidence():
    ex = _executor()
    ex._browser = SimpleNamespace(
        available=True,
        navigate=lambda url: {"ok": True, "url": url,
                              "error": "navigation failed",
                              "success": False},
        read_text=lambda: "page")
    ctx = ExecutionContext(goal="open example")
    out = ex._dispatch_navigate("https://example.com", None, ctx)
    assert "unknown" in out.lower() or "failed" in out.lower()
    assert not ctx.evidence.artifacts


def test_executor_delivery_undelivered_not_confirmation():
    # _verify_sent is a closure; exercise via a fake gate capturing it.
    from friday.tools.registry import ToolCapability
    ex = _executor()
    ex._model_router = object()
    ex._browser = SimpleNamespace(
        available=True, read_text=lambda *a: "Status: undelivered")
    captured = {}

    class Gate:
        def deliver(self, request):
            captured["verify"] = self._verify_fn(request)
            return SimpleNamespace(sent=False, reason="no",
                                   confirmation_detail="")
    ex._delivery_gate = Gate()
    ctx = ExecutionContext(goal="send hi")
    ctx.generated_content = "hi"
    ex._execute_delivery(ToolCapability.SEND_MESSAGE, "sam", ctx)
    assert captured["verify"] == ""


def test_executor_delivery_too_many_attachments_refused():
    from friday.tools.registry import ToolCapability
    ex = _executor()
    ctx = ExecutionContext(goal="send files")
    ctx.generated_content = "hi"
    ctx.created_files = [f"f{i}.txt" for i in range(51)]
    out = ex._execute_delivery(ToolCapability.SEND_MESSAGE, "sam", ctx)
    assert "not delivered" in out.lower()


def test_executor_research_success_without_sources_unverified(monkeypatch):
    import friday.capabilities.research as research_mod
    monkeypatch.setattr(research_mod, "research", lambda **k:
        SimpleNamespace(success=True, blocked=False, gathered_text="",
                        source_urls=[], sources_read=0, unknown=[],
                        error=""))
    ex = _executor()
    out = ex._execute_research("laptops", ExecutionContext(goal="g"))
    assert "failed" in out.lower() or "unverified" in out.lower()


def test_executor_run_command_nonzero_and_corrupt_timeout(monkeypatch):
    import friday.terminal as terminal_mod
    monkeypatch.setattr(terminal_mod, "TerminalRunner", lambda root, **kw:
        SimpleNamespace(run_string=lambda target: SimpleNamespace(
            classification="safe_read", timed_out="false",
            detail="", stdout="out", stderr="", returncode=1)))
    ex = _executor()
    out = ex._dispatch_run_command("ls", None, ExecutionContext(goal="g"))
    assert "refused" in out.lower() or "unverified" in out.lower() \
        or "failed" in out.lower()


def test_executor_generate_unknown_finish_reason():
    ex = _executor()
    ex._model_router = SimpleNamespace(complete=lambda *a, **k: None)

    async def complete(*a, **k):
        return SimpleNamespace(text="partial content", ok=True,
                               finish_reason="weird_new_reason",
                               error="provider error")
    ex._model_router = SimpleNamespace(complete=complete)
    out = ex._generate("write note", ExecutionContext(goal="g"))
    assert out.startswith("[Generation failed") or \
        out.startswith("[Generation error")


def test_execution_result_success_plus_blocked():
    from friday.executor import ExecutionResult
    r = ExecutionResult(goal="g", success=True, summary="s",
                        steps_executed=1, steps_skipped=0, blocked=True)
    assert r.success is False


def test_operator_outcome_completed_but_requirements_unmet():
    from friday.operator import OperatorOutcome
    o = OperatorOutcome(goal="g", completed=True, summary="s",
                        requirements_total=3, requirements_met=1)
    assert o.completed is False


def test_bridge_kernel_contradictory_events_and_completed_error():
    from friday.bridge import FridayBridge
    bridge = FridayBridge.__new__(FridayBridge)
    bridge._config = SimpleNamespace(use_kernel_execution=True)

    class Kernel:
        def subscribe(self, pattern, handler):
            self.handlers = getattr(self, "handlers", {})
            self.handlers[pattern] = handler
            return pattern
        def unsubscribe(self, sid):
            return True
        def submit_goal(self, text):
            for etype, payload in (
                    ("goal.completed", {"goal_id": "g1", "completed": True,
                                        "summary": "done",
                                        "error": "send failed"}),
                    ("goal.failed", {"goal_id": "g1",
                                     "error": "send failed"})):
                for handler in self.handlers.values():
                    handler(SimpleNamespace(event_type=etype,
                                            payload=payload))
            return "g1"
    bridge._kernel = Kernel()
    out = bridge._execute_via_kernel("do it")
    assert out.startswith("Partial")


def test_bridge_kernel_subscribe_false_no_submit():
    from friday.bridge import FridayBridge
    bridge = FridayBridge.__new__(FridayBridge)
    submitted = []
    bridge._kernel = SimpleNamespace(
        subscribe=lambda p, h: False,
        unsubscribe=lambda sid: True,
        submit_goal=lambda text: submitted.append(text) or "g1")
    bridge._execute_multi_step = lambda text, automation: "legacy"
    out = bridge._execute_via_kernel("do it")
    assert out == "legacy" and submitted == []


def test_bridge_simple_success_plus_error_not_done():
    from friday.bridge import FridayBridge
    bridge = FridayBridge.__new__(FridayBridge)
    bridge._engine = SimpleNamespace(execute_verified=lambda **k:
        SimpleNamespace(is_success=True, message="done",
                        error="actually failed", needs_repair=True))
    bridge._dispatch_to_automation = lambda text, automation: "x"
    out = bridge._execute_simple_action("open chrome", None)
    assert out.startswith("Action needs repair") or out.startswith("Action failed")

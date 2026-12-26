"""audit-fixes44 exec holdouts: residual defects beyond fixes41.

Classes: strict-bool / contradictory outcomes, truncation-as-complete,
duplicate evidence/execution, secret redact-before-truncate, corrupt
numerics, post-construction mutation, ambiguous identity first-match.
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from friday.executor import ExecutionContext


def _straddle(cap):
    """Text whose secret token is cut in half by a cap-char truncation."""
    return "x " * (cap // 2 - 5) + "sk-abcdefgh12345678rest"


# --- kernel: smallest files ------------------------------------------------

def test_clock_mutated_corrupt_state_never_issues_time():
    from friday.kernel.clock import CognitiveClock
    for bad in (float("nan"), float("inf"), "5", -1, 2 ** 63, True):
        c = CognitiveClock()
        c._t = bad
        with pytest.raises((ValueError, OverflowError)):
            c.tick()
        with pytest.raises((ValueError, OverflowError)):
            c.now()
        with pytest.raises((ValueError, OverflowError)):
            c.serialize()


def test_checkpoint_mutated_counter_and_threshold():
    from friday.kernel.checkpoint import CheckpointManager
    saves = []
    store = SimpleNamespace(
        checkpoint=lambda state, t: saves.append(t) or "/tmp/x.json")
    cm = CheckpointManager(store, lambda: {}, auto_checkpoint_every=2)
    cm._events_since_checkpoint = "corrupt"
    assert cm.notify_event(1) is None  # no crash, no fabricated save
    cm._auto_every = "2"  # corrupt threshold is not a threshold
    cm._events_since_checkpoint = 10 ** 30
    assert cm.notify_event(2) is None
    assert saves == []


def test_memory_sink_secret_straddle_key_collision_and_dedupe():
    from friday.kernel.memory_sink import MemorySink
    seen = []

    class Backend:
        def record_episode(self, episode):
            seen.append(episode)
            return True

    sink = MemorySink(Backend())
    assert sink.record_episode({"summary": _straddle(20000)}) is True
    assert "sk-" not in seen[-1]["summary"]
    # Secret used as a key, and two keys colliding after truncation:
    # neither may leak or silently overwrite the other.
    assert sink.record_episode(
        {"sk-abcdefgh12345678rest": 1,
         "k" * 100 + "a": "first", "k" * 100 + "b": "second"}) is True
    ep = seen[-1]
    assert not any("sk-" in str(k) for k in ep)
    assert "first" in ep.values() and "second" in ep.values()
    # Oversized episode: dropped fields must be marked, not silent.
    assert sink.record_episode(
        {f"f{i}": i for i in range(70)}) is True
    assert seen[-1].get("_truncated") is True
    # Non-string / overlong ids still dedupe (no double evidence).
    assert sink.record_episode({"id": 12345, "goal": "g"}) is True
    n = len(seen)
    assert sink.record_episode({"id": 12345, "goal": "g"}) is True
    assert len(seen) == n
    long_id = "i" * 600
    assert sink.record_episode({"id": long_id, "goal": "g"}) is True
    n = len(seen)
    assert sink.record_episode({"id": long_id, "goal": "g"}) is True
    assert len(seen) == n


def test_scheduler_mutated_interval_and_tick_errors():
    import math
    from friday.kernel.scheduler import CognitiveScheduler
    sched = CognitiveScheduler(lambda: False)
    sched._interval = float("nan")
    sched._min_interval = "corrupt"
    sched._max_interval = float("inf")
    sched._tick_errors = "corrupt"

    def tick():
        sched._stop.set()
        raise RuntimeError("boom")
    sched._on_tick = tick
    sched._loop()  # one iteration; must not crash or keep NaN interval
    assert math.isfinite(sched._interval)
    assert 0 < sched._interval <= 60.0
    assert isinstance(sched.tick_errors, int) \
        and not isinstance(sched.tick_errors, bool)


def test_reactive_loop_same_component_two_roles_refused():
    from friday.kernel.reactive_loop import attach_reactive_loop
    attaches = []

    class Comp:
        def attach(self, kernel):
            attaches.append(self)
            return True
    shared = Comp()
    kernel = SimpleNamespace()
    with pytest.raises((ValueError, RuntimeError)):
        attach_reactive_loop(
            kernel, recovery_engine=shared, competence_model=shared,
            reflection_engine=Comp(), learning_engine=Comp(),
            enable_logging=False)
    assert attaches == []  # refused before any duplicate subscription


def test_execution_contradictory_status_and_secret_straddle():
    from friday.kernel.execution import GoalExecutionRuntime
    for extra in ({"status": "failed"}, {"blocked": True},
                  {"ok": False}, {"success": "false"},
                  {"needs_repair": True}, {"truncated": "false"}):
        out = SimpleNamespace(completed=True, summary="done",
                              created_files=[], error="", **extra)
        rt = GoalExecutionRuntime(
            lambda g: SimpleNamespace(run=lambda goal: out))
        assert rt.execute_goal("g1", "do it").completed is False, extra
    out = SimpleNamespace(completed=True, summary=_straddle(4000),
                          created_files=[], error="")
    rt = GoalExecutionRuntime(lambda g: SimpleNamespace(run=lambda goal: out))
    rec = rt.execute_goal("g1", "do it")
    assert "sk-" not in rec.summary


def test_execution_initialize_subscribe_false_and_twice():
    from friday.kernel.execution import GoalExecutionRuntime
    rt = GoalExecutionRuntime(lambda g: None)
    subs = []
    kernel = SimpleNamespace(
        subscribe=lambda p, h: subs.append(p) or False)
    rt.initialize(kernel)
    assert rt.health()["status"] == "degraded"
    rt2 = GoalExecutionRuntime(lambda g: None)
    subs2 = []
    kernel2 = SimpleNamespace(
        subscribe=lambda p, h: subs2.append(p) or "sid")
    rt2.initialize(kernel2)
    rt2.initialize(kernel2)  # duplicate subscription = double delivery
    assert subs2 == ["goal.created"]


def _kernel(tmp_path):
    from friday.events.store import EventStore
    from friday.kernel.kernel import CognitiveKernel
    return CognitiveKernel(event_store=EventStore(str(tmp_path / "e.jsonl")))


def test_kernel_interrupt_reason_secret_straddle(tmp_path):
    from friday.events.event import make_event
    k = _kernel(tmp_path)
    gid = k.submit_goal("do thing")
    assert k.interrupt_goal(gid, _straddle(500)) is True
    # The emitted/stored reason must not carry the secret prefix.
    events = list(k._store.replay())
    reasons = [e.payload.get("reason", "") for e in events
               if e.event_type == "goal.suspended"]
    assert reasons and all("sk-" not in r for r in reasons)
    # goal.completed beside a failed/blocked status is contradictory.
    k2 = _kernel(tmp_path)
    gid2 = k2.submit_goal("do thing")
    k2.publish_event(make_event(
        event_type="goal.completed", source="x",
        logical_time=k2.health()["tick"] + 1,
        payload={"goal_id": gid2, "completed": True,
                 "status": "failed", "blocked": True}))
    goal = [g for g in k2.query_goals() if g["id"] == gid2][0]
    assert goal["state"] != "completed"


def test_kernel_health_degraded_beyond_key_cap_and_same_runtime(tmp_path):
    from friday.kernel.kernel import CognitiveKernel
    health = {f"k{i}": i for i in range(35)}
    health["status"] = "ok"
    health["degraded_reasons"] = ["broken"]
    safe = CognitiveKernel._safe_runtime_health(
        SimpleNamespace(health=lambda: health))
    assert safe.get("degraded_reasons") == ["broken"]
    # Same runtime object re-registered under a mutated name would
    # double-deliver every event.
    k = _kernel(tmp_path)

    class RT:
        def __init__(self):
            self._name = "one"

        @property
        def name(self):
            return self._name

        def initialize(self, kernel):
            return True

        def tick(self, t):
            pass

        def observe(self):
            return []

        def receive(self, e):
            pass

        def publish(self, e):
            pass

        def checkpoint(self):
            return {}

        def restore(self, s):
            pass

        def shutdown(self):
            pass

        def health(self):
            return {"status": "ok"}
    rt = RT()
    k.register_runtime(rt)
    rt._name = "two"
    with pytest.raises((ValueError, RuntimeError)):
        k.register_runtime(rt)


# --- planner ---------------------------------------------------------------

def test_constraints_cannot_parenthetical_and_not_only():
    from friday.planner._constraints import (
        bounded_goal, prohibited_categories, positive_text)
    for text in ("research laptops, cannot email anyone",
                 "research laptops, can't email anyone",
                 "research laptops, can’t email anyone",
                 "research laptops, do not, under any circumstances, "
                 "email anyone",
                 "not only research laptops do not email anyone"):
        assert "communicate" in prohibited_categories(text), text
        assert "email" not in positive_text(text), text
    # bounded_goal feeds prompts: secrets redact before truncation.
    assert "sk-" not in bounded_goal(_straddle(4000), 4000)


def test_goal_parser_curly_and_cannot_prohibition_and_dup_param():
    from friday.planner.goal_parser import (
        Goal, GoalIntent, GoalParameter, GoalParser)
    for text in ("don’t send hi to sam", "cannot send hi to sam",
                 "can't email sam"):
        goal = GoalParser().parse(text)
        assert goal.intent is GoalIntent.UNKNOWN, text
    goal = Goal(raw_text="send", intent=GoalIntent.COMMUNICATE,
                parameters=[GoalParameter("recipient", "sam"),
                            GoalParameter("recipient", "alex")])
    # Ambiguous identity: first-match must not pick a recipient.
    assert goal.get_param("recipient") is None


def test_requirements_redact_straddle_and_mutated_fakes():
    from friday.planner.requirements import (
        Requirement, RequirementSet, RequirementsDiscovery)
    r = Requirement(_straddle(500), satisfied=True,
                    evidence=_straddle(1000))
    assert "sk-" not in r.description and "sk-" not in r.evidence
    rs = RequirementSet(goal="g", requirements=[
        Requirement("a", satisfied=True)])
    rs.requirements = [SimpleNamespace(
        satisfied=True, blocking=True, description="a")]
    assert rs.completion_ratio == 0.0
    assert rs.unsatisfied == [] or all(
        isinstance(x, Requirement) for x in rs.unsatisfied)

    class Router:
        async def complete(self, *a, **k):
            return SimpleNamespace(
                text=json.dumps(["A note is composed"]),
                error="", finish_reason="stop", ok=False,
                status="failed")
    rd = RequirementsDiscovery(model_router=Router())
    out = asyncio.run(rd.discover_async("write a note"))
    assert out.incomplete is True and out.from_llm is False


def test_repair_invalid_capability_duplicates_and_secret():
    from friday.planner.repair import (
        RepairAction, RepairCause, RepairDiagnosis, RepairDiagnoser)
    from friday.tools.registry import ToolCapability
    from friday.verification.evidence_law import (
        ExecutionEvidence, RequirementKind)
    bad = RepairDiagnosis(
        "req", RequirementKind.GATHER, RepairCause.NO_SOURCES,
        actions=[RepairAction("bogus_capability", "t", "d")])
    assert bad.repairable is False
    act = RepairAction(ToolCapability.SEARCH_WEB, "t", "d")
    dup = RepairDiagnosis(
        "req", RequirementKind.GATHER, RepairCause.NO_SOURCES,
        actions=[act, RepairAction(
            ToolCapability.SEARCH_WEB, "t", "d")])
    assert len(dup.actions) == 1  # identical repair must not run twice
    secret_act = RepairAction(
        ToolCapability.SEARCH_WEB, _straddle(2000), "d")
    assert "sk-" not in secret_act.target
    diag = RepairDiagnoser().diagnose(
        _straddle(500), ExecutionEvidence())
    assert "sk-" not in diag.requirement
    assert all("sk-" not in a.target for a in diag.actions)


def test_llm_decomposer_response_contradiction_and_parse_forms():
    from friday.planner.llm_decomposer import LLMDecomposer

    class Router:
        async def complete(self, *a, **k):
            return SimpleNamespace(
                text=json.dumps([{"capability": "search_web",
                                  "target": "laptops",
                                  "description": "search"}]),
                error="provider failed", ok=False,
                finish_reason="length", truncated=True)
    result = asyncio.run(
        LLMDecomposer(model_router=Router()).decompose(
            "research laptops"))
    assert result.incomplete is True and result.from_llm is False
    d = LLMDecomposer()
    for extra in ({"ok": "false"}, {"success": "false"},
                  {"status": "failed"}, {"blocked": True},
                  {"truncated": True}):
        steps = d._parse_response(json.dumps([
            {"capability": "search_web", "target": "x",
             "description": "d", **extra}]))
        assert steps == [] and d._parse_truncated is True, extra
    steps = d._parse_response(json.dumps([
        {"capability": "create_file", "target": "a.txt",
         "description": "write"},
        {"capability": "create_file", "target": "a.txt",
         "description": "write"}]))
    assert len(steps) == 1 and d._parse_truncated is True


def test_operator_planner_ungated_interaction_capabilities():
    from friday.planner.operator_planner import OperatorPlanner
    from friday.tools.registry import ToolCapability
    planner = OperatorPlanner()
    planner._llm_decomposer = SimpleNamespace(decompose_sync=lambda *a, **k:
        SimpleNamespace(from_llm=True, incomplete=False, steps=[
            SimpleNamespace(capability="search_web", target="laptops",
                            description="search"),
            SimpleNamespace(capability="operate_website",
                            target="send a message to sam",
                            description="operate"),
            SimpleNamespace(capability="click_element",
                            target="send button",
                            description="click send"),
            SimpleNamespace(capability="type_text",
                            target="hi sam", description="type message to sam")]))
    plan = planner.plan("research laptops, do not email anyone")
    caps = [s.capability for s in plan.steps]
    assert ToolCapability.OPERATE_WEBSITE not in caps
    assert ToolCapability.CLICK_ELEMENT not in caps
    assert ToolCapability.TYPE_TEXT not in caps
    assert plan.incomplete is True


def test_operator_plan_invalid_capability_and_repr_secret():
    from friday.planner.operator_planner import OperatorPlan, OperatorStep
    from friday.tools.registry import ToolCapability
    step = OperatorStep("bogus_capability", "tool", "t", "d")
    plan = OperatorPlan(goal_text="g", steps=[step])
    assert plan.incomplete is True
    ok_step = OperatorStep(
        ToolCapability.TYPE_TEXT, "tool", "box", "type",
        parameters={"text": "sk-abcdefgh12345678rest"})
    assert "sk-abcdefgh" not in repr(ok_step)


# --- executor / operator / bridge / conversation ---------------------------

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


def test_executor_registry_and_navigate_contradictions():
    from friday.tools.registry import ToolCapability
    ex = _executor()
    for extra in ({"blocked": True}, {"status": "blocked"},
                  {"ok": False}, {"needs_repair": True}):
        tool = SimpleNamespace(name="tool", handler=lambda payload, e=extra:
            SimpleNamespace(is_success=True, message="done",
                            error="", **e))
        ex._registry = SimpleNamespace(find_tools=lambda cap: [tool])
        out = ex._dispatch_via_registry(
            ToolCapability.DELETE_FILE, "x", ExecutionContext(goal="g"))
        assert "unverified" in out.lower(), extra
    for payload in ({"ok": True, "url": "https://example.com",
                     "error": "", "success": "false"},
                    {"ok": True, "url": "https://example.com",
                     "error": "", "status": "failed"},
                    {"ok": True, "url": "https://example.com",
                     "error": "", "blocked": True}):
        ex._browser = SimpleNamespace(
            available=True, navigate=lambda url, p=payload: p,
            read_text=lambda: "page")
        ctx = ExecutionContext(goal="open example")
        out = ex._dispatch_navigate("https://example.com", None, ctx)
        assert "failed" in out.lower() or "unknown" in out.lower(), payload
        assert not ctx.evidence.artifacts


def test_executor_click_type_browser_contradictions(monkeypatch):
    import friday.actions.primitives as primitives
    monkeypatch.setattr(primitives, "get_resolver", lambda: None)
    ex = _executor()
    ex._browser = SimpleNamespace(
        available=True,
        click=lambda t: {"ok": True, "error": "click failed",
                         "success": False},
        type_text=lambda t: {"ok": True, "error": "",
                             "verified": "false"})
    out = ex._execute_click("send", ExecutionContext(goal="g"))
    assert not out.startswith("Clicked")
    assert "failed" in out.lower() or "unknown" in out.lower()
    out = ex._execute_type("hi", ExecutionContext(goal="g"))
    assert "not verified" in out.lower() or \
        "unverified" in out.lower()


def test_executor_research_and_delivery_contradictions(monkeypatch):
    import friday.capabilities.research as research_mod
    ex = _executor()
    for extra in ({"error": "provider failed"}, {"status": "failed"},
                  {"truncated": True}):
        monkeypatch.setattr(research_mod, "research", lambda e=extra, **k:
            SimpleNamespace(success=True, blocked=False,
                            gathered_text="info",
                            source_urls=["https://example.com"],
                            sources_read=1, unknown=[], **e))
        out = ex._execute_research("laptops", ExecutionContext(goal="g"))
        assert not out.startswith("Researched"), extra
    # sources_read=True / bare-string source_urls are not source counts.
    monkeypatch.setattr(research_mod, "research", lambda **k:
        SimpleNamespace(success=True, blocked=False,
                        gathered_text="info", source_urls="https://x",
                        sources_read=True, unknown=[], error=""))
    out = ex._execute_research("laptops", ExecutionContext(goal="g"))
    assert not out.startswith("Researched")
    ctx = ExecutionContext(goal="send hi")
    for extra in ({"status": "failed"}, {"blocked": True},
                  {"ok": False}):
        result = SimpleNamespace(
            sent=True, confirmation_detail="delivered", error="",
            reason="", **extra)
        out = ex._delivery_outcome(result, "sam", ctx)
        assert not out.startswith("Delivered"), extra
    assert not ctx.evidence.artifacts
    result = SimpleNamespace(
        sent=True, confirmation_detail=_straddle(1000), error="",
        reason="")
    out = ex._delivery_outcome(result, "sam", ExecutionContext(goal="g"))
    assert "sk-" not in out


def test_executor_file_success_plus_error_and_repair_bound():
    ex = _executor()
    ctx = ExecutionContext(goal="write note")
    ctx.generated_content = "hello"
    ex._injected_file_tool = SimpleNamespace(
        create_file=lambda name, content: SimpleNamespace(
            is_success=True, target="/tmp/note.txt",
            error="write failed", evidence=None),
        write_file=lambda path, content: SimpleNamespace(
            is_success=True, message="edited", error="write failed"))
    out = ex._dispatch_create_file("note.txt", None, ctx)
    assert "failed" in out.lower() or "unverified" in out.lower()
    assert not ctx.created_files
    ctx.created_files = ["/tmp/note.txt"]
    out = ex._dispatch_edit_file("note.txt", None, ctx)
    assert "failed" in out.lower() or "unverified" in out.lower()
    # Repair beyond the bound must not partially run and claim repair.
    from friday.executor import ExecutionResult
    from friday.planner.repair import RepairAction
    from friday.tools.registry import ToolCapability
    ran = []
    ex._execute_step = lambda step, c: ran.append(step) or "ok"
    actions = [RepairAction(ToolCapability.SEARCH_WEB, f"t{i}", "d")
               for i in range(51)]
    prior = ExecutionResult(goal="g", success=False, summary="s",
                            steps_executed=0, steps_skipped=0)
    assert ex.execute_repair(actions, "g", prior) is False
    assert ran == []


def test_operator_outcome_met_over_total_and_verdict_contradiction():
    from friday.operator import Operator, OperatorOutcome
    o = OperatorOutcome(goal="g", completed=True, summary="s",
                        requirements_total=2, requirements_met=3)
    assert o.completed is False
    from friday.planner.requirements import Requirement, RequirementSet
    req_set = RequirementSet(goal="g", requirements=[Requirement("a")])
    op = Operator.__new__(Operator)
    op._verdict_publisher = SimpleNamespace(
        publish_verdict=lambda **k: None)
    # Verdict source is evidence law; simulate via a requirement whose
    # description classifies, with evidence that cannot satisfy it,
    # then check a contradictory satisfied verdict is not trusted by
    # monkeypatching the verifier class used inside the method.
    import friday.verification.evidence_law as law
    orig = law.EvidenceVerifier

    class FakeVerifier:
        def verify_one(self, desc, evidence):
            return SimpleNamespace(
                satisfied=True, kind=law.RequirementKind.GATHER,
                evidence_detail=_straddle(1000),
                error="actually failed", blocked=True,
                status="failed", reason="no")
    law.EvidenceVerifier = FakeVerifier
    try:
        op._verify_requirements(
            req_set, SimpleNamespace(evidence=None, blocked=False))
    finally:
        law.EvidenceVerifier = orig
    assert req_set.requirements[0].satisfied is False
    assert "sk-" not in req_set.requirements[0].evidence


def test_bridge_contradictions_and_unhandled_response():
    from friday.bridge import FridayBridge
    bridge = FridayBridge.__new__(FridayBridge)
    bridge._engine = SimpleNamespace(execute_verified=lambda **k:
        SimpleNamespace(is_success=True, message="done", error="",
                        needs_repair=False, status="failed",
                        blocked=True))
    bridge._dispatch_to_automation = lambda text, automation: "x"
    out = bridge._execute_simple_action("open chrome", None)
    assert out.startswith("Action failed") or \
        out.startswith("Action needs repair")
    # Router result with no handled flag and a not-executed response
    # is not handled work.
    bridge._router = SimpleNamespace(route=lambda *a, **k: SimpleNamespace(
        response="Not executed: no automation path", mode="jarvis",
        complexity=1, classification=None, action_result=None))
    bridge._automation = None
    bridge._state_cache = None
    result = bridge.process("do a thing")
    assert result.handled is False


def test_conversation_terminal_unknown_level_and_bad_result():
    from friday.conversation.engine import ConversationEngine
    eng = ConversationEngine.__new__(ConversationEngine)
    ran = []
    runner = SimpleNamespace(
        classify=lambda argv: SimpleNamespace(
            level="blocked", reason="blocked"),
        run_string=lambda command, approved=False: ran.append(command))
    eng.panel = SimpleNamespace(terminal=runner, gate=None)
    parsed = SimpleNamespace(slots={"command": "ls"})
    out = eng._do_terminal(parsed, session="chat", original="ls")
    assert ran == []
    assert out["status"] != "done"
    runner.classify = lambda argv: SimpleNamespace(
        level="safe", reason="")
    runner.run_string = lambda command, approved=False: SimpleNamespace(
        ok=True, stdout="out", stderr="", detail="", returncode=1,
        classification="safe_read", timed_out=True, truncated=False,
        to_dict=lambda: {})
    out = eng._do_terminal(parsed, session="chat", original="ls")
    assert out["status"] != "done"


def test_conversation_operator_task_unknown_status():
    from friday.conversation.engine import ConversationEngine
    eng = ConversationEngine.__new__(ConversationEngine)
    eng.panel = SimpleNamespace(
        surface_status={}, kill=None,
        profile=SimpleNamespace(settings={}))
    eng.submit_task = lambda goal: {"status": "weird_new_status",
                                    "result": "done"}
    parsed = SimpleNamespace(
        slots={"goal": "do a thing"}, consequential=False)
    out = eng._do_operator_task(
        parsed, session="chat", original="do a thing")
    assert out["status"] == "unknown"
    eng.submit_task = lambda goal: "not a dict"
    out = eng._do_operator_task(
        parsed, session="chat", original="do a thing")
    assert out["status"] == "unknown"

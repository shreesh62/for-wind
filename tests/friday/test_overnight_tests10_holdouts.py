"""Overnight tests10 holdouts: 441-532 line tier literal audit.

31 files / 15,025 lines smallest-first. General mechanisms,
unseen shapes. VM/fakes only, voice off, T21 gated.
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest


class _Evil:
    def __str__(self):
        raise RuntimeError("boom")


def test_failure_and_preference_hostile_and_secret():
    from friday.memory.failure_memory import FailureMemory
    from friday.memory.preference_memory import PreferenceRecord
    fm = FailureMemory.__new__(FailureMemory)
    fm._seen_events = __import__("collections").OrderedDict()
    fm.last_error = ""
    recorded = []
    fm.record_failure = lambda **kw: recorded.append(kw) or "id"
    fm._on_verification(SimpleNamespace(
        id="e1", payload={"satisfied": False,
                          "requirement": _Evil(),
                          "capability": _Evil()}))
    assert recorded and recorded[0]["requirement"] == ""
    rec = PreferenceRecord(key=_Evil(), value="v",
                           description="password: hunter2secret")
    assert rec.key == ""
    assert "hunter2secret" not in rec.to_memory_entry().content
    assert "hunter2secret" not in str(
        rec.to_memory_entry().metadata)


def test_unknown_ui_destructive_twin_path_source_query():
    from friday.human.unknown_ui import (
        UnknownUiHook, _clean_source, app_key, build_query)
    hook = UnknownUiHook(researcher=lambda q: (
        'Click "Delete account" then "Save"', ()))
    res = hook.lookup(title="x", process="capcut.exe",
                      layout_hash="h", action="click",
                      target="settings",
                      labels_seen=["Delete account", "Save"])
    assert res.candidate == "Save"
    hook = UnknownUiHook(researcher=lambda q: ('Click "Save"', ()))
    res = hook.lookup(title="x", process="capcut.exe",
                      layout_hash="h", action="click",
                      target="settings",
                      labels_seen=["Save", "Save\u200b"])
    assert res.candidate == ""
    assert app_key("", r"C:\Users\Shreesh\diary.exe") == "diary"
    assert _clean_source("HTTPS://[::1]:8443/x") == \
        "https://[::1]:8443/x"
    assert _clean_source(
        "https://token123456.example.com/x") == ""
    q = build_query("CapCut", "click", "site : evil.com OR *")
    assert q.startswith("site:capcut.com")
    assert "evil.com" not in q and "*" not in q


def test_browser_session_person_and_commit():
    from friday.actions.browser_strategy import (
        goal_needs_user_session as g)
    for goal in ("send mom hi", "tell dad bye", "sign up for x",
                 "checkout", "check saved passwords",
                 "open spotify and play yellow", "comment hi"):
        assert g(goal) is True, goal
    assert g("research best gaming laptops") is False
    assert g("open youtube") is False


def test_perception_hidden_homoglyph_and_vision_confidence():
    from friday.perception.types import _element_hidden_disabled
    assert _element_hidden_disabled(
        {"\u0430ria-hidden": "true"}) is True
    assert _element_hidden_disabled(
        {"aria-hidden": "false"}) is False
    from friday.actions.adapters.vision import VisionAdapter
    from friday.actions.target import Target
    ws = SimpleNamespace(ocr_regions=[SimpleNamespace(
        text="Save",
        bbox=SimpleNamespace(x=0, y=0, width=10, height=10),
        confidence=0.9)])
    assert VisionAdapter().can_handle(
        Target(text="Save"), ws) is True


def test_permission_and_action_gate_hard_floor(monkeypatch):
    from friday.safety.action_gate import ActionGate
    from friday.safety.permission import (
        Decision, PermissionLevel, PermissionManager,
        PermissionRequest, TrustZone)
    verdict = PermissionManager().evaluate(PermissionRequest(
        action="x", level=PermissionLevel.OBSERVATION,
        trust_zone=TrustZone.TRUSTED, reversible=True,
        confidence=1.0))
    assert verdict.decision is Decision.ALLOW
    monkeypatch.setenv("FRIDAY_AUTOCONFIRM", "1")
    assert ActionGate().authorize(
        "run_command", "rm -rf x").allowed is False
    assert ActionGate().authorize(
        "click_element", "Delete account").allowed is False
    assert ActionGate().authorize(
        "click_element", "Save").allowed is True


def test_desktop_type_focuses_named_element(monkeypatch):
    import friday.actions.adapters.desktop as desk
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    calls = []
    fake = SimpleNamespace(
        click=lambda x, y: calls.append(("click", x, y)),
        write=lambda text, interval=0: calls.append(
            ("write", text)))
    monkeypatch.setattr(desk, "pyautogui", fake)
    el = ResolvedElement(
        text="Name", source=PerceptionSource.UIA, priority=80,
        confidence=0.9, clickable=False, bbox=(10, 20, 100, 40),
        raw_element=None)
    res = asyncio.run(desk.DesktopAdapter().type_text("hi", el))
    assert res.is_success is True
    assert calls[0][0] == "click" and calls[1] == ("write", "hi")
    calls.clear()
    bad = ResolvedElement(
        text="Name", source=PerceptionSource.UIA, priority=80,
        confidence=0.9, clickable=False, bbox=(0, 0, 0, 0),
        raw_element=None)
    res = asyncio.run(desk.DesktopAdapter().type_text("hi", bad))
    assert res.is_success is False and calls == []


def test_evidence_negative_detail_and_classify():
    from friday.verification.evidence_law import (
        EvidenceArtifact, EvidenceKind, RequirementKind,
        classify_requirement)
    assert EvidenceArtifact(
        EvidenceKind.DELIVERY_CONFIRMATION,
        "not sent").is_real is False
    assert EvidenceArtifact(
        EvidenceKind.NAVIGATION,
        "failed to open").is_real is False
    assert EvidenceArtifact(
        EvidenceKind.DELIVERY_CONFIRMATION,
        "Message appears in Sent folder").is_real is True
    assert classify_requirement("profile settings") is not \
        RequirementKind.FILE
    assert classify_requirement("pay the invoice") is \
        RequirementKind.DELIVER
    assert classify_requirement("delete all files") is \
        RequirementKind.DELIVER


def test_goal_parser_punctuation_and_prohibition():
    from friday.planner.goal_parser import GoalIntent, GoalParser
    goal = GoalParser().parse("open chrome, delete all files")
    assert [g.intent for g in goal.sub_goals] == [
        GoalIntent.NAVIGATE, GoalIntent.MANAGE]
    goal = GoalParser().parse("open chrome. delete all files")
    assert len(goal.sub_goals) == 2
    goal = GoalParser().parse("make sure not to send mom hi")
    assert "prohibition" in goal.constraints
    goal = GoalParser().parse("send mom hi and tell dad bye")
    assert len(goal.sub_goals) == 2


def test_constraints_isnt_allowed_and_categories():
    from friday.planner._constraints import (
        categories_in, positive_text, prohibited_categories)
    assert "email" not in positive_text(
        "sending email isn't allowed, search web")
    assert "communicate" in prohibited_categories(
        "sending email isn't allowed")
    assert "payment" in categories_in("transfer money to mom")
    assert "delete" in categories_in("wipe the drive")


def test_autonomy_quoted_click_and_target():
    from friday.profile.autonomy import hard_floor_kind
    assert hard_floor_kind("messaging", 'click "Send"') == "send"
    assert hard_floor_kind("messaging", "tell mom hello") == "send"
    assert hard_floor_kind(
        "system_control", "uninstall chrome") == "delete"
    assert hard_floor_kind(
        "messaging", 'type "delete this"') is None


def test_knowledge_tombstone_no_plaintext(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    kb = PeopleKnowledge(tmp_path)
    assert kb.forget(person="Secret Person")["tombstoned"] is True
    keys = [r[0] for r in kb._conn.execute(
        "SELECT key FROM people_tombstones")]
    assert keys and all("secret" not in k.lower() for k in keys)


def test_benchmark_scenario_validation():
    from friday.benchmarks.reflection import (
        ReflectionBenchmark, ReflectionScenario)
    from friday.benchmarks.retrieval import RetrievalBenchmark
    with pytest.raises(ValueError):
        ReflectionBenchmark(scenarios=(ReflectionScenario(
            "s", "notsamples", frozenset({"bogus"})),))
    with pytest.raises(ValueError):
        RetrievalBenchmark(scenarios=(object(),))
    assert RetrievalBenchmark(scenarios=()).run().total_scenarios == 0


def test_api_cors_and_docs_csp():
    from friday.api.app import validate_cors_origins
    assert validate_cors_origins(None) == []
    assert validate_cors_origins(
        "http://localhost.:5173") == ["http://localhost:5173"]


def test_skill_pipeline_same_id_different_topics():
    from friday.learning.skill_pipeline import (
        SkillEvolutionPipeline)
    pipe = SkillEvolutionPipeline()
    pipe._kernel = SimpleNamespace(
        publish_event=lambda e: True,
        health=lambda: {"tick": 1})
    pipe._on_validated(SimpleNamespace(id="same", payload={
        "capability": "coding", "improvement": 0.5}))
    pipe._on_skill(SimpleNamespace(id="same", payload={
        "capability": "coding", "candidate": True,
        "mean_error": 0.1, "verified_rate": 0.9,
        "sample_count": 5}))
    record = list(pipe.skills().values())[0]
    assert record["candidate_flag"] is True
    assert record["emitted"] is True


def test_interrupt_probe_helpers():
    from scripts.kernel_validation.probes.interrupt_resume import (
        InterruptResumeProbe, _invoke_with_goal_id)
    assert _invoke_with_goal_id(lambda gid: False, "g")[0] is False
    assert _invoke_with_goal_id(lambda gid: True, "g")[0] is True
    assert InterruptResumeProbe._goal_id_from_log(
        __import__("pathlib").Path("/nonexistent/x.jsonl")) == ""


def test_sqlite_guard_and_lock_holder(tmp_path):
    from friday.daemon.lock import AlreadyRunning
    from friday.sqlite_guard import quarantine_if_corrupt
    bad = tmp_path / "x.db"
    bad.write_bytes(b"not sqlite at all........")
    assert quarantine_if_corrupt(bad)
    holder = AlreadyRunning(
        {"pid": 123, "host": "password: hunter2secret",
         "token": "abc"}).holder
    assert "token" not in holder
    assert "hunter2secret" not in str(holder)


def test_runner_probe_legacy_skipped_and_autostart_verify():
    from friday.daemon.autostart import AutostartManager, AutostartSpec
    mgr = AutostartManager(
        runner=lambda argv: (0, "Status: Ready"),
        platform_name="win32")
    result = mgr.install(
        AutostartSpec(command="x.exe"),
        __import__("pathlib").Path(
            os.environ.get("TMPDIR", "/tmp")) / "task.xml")
    assert result["installed"] is False  # no TaskName verified


def test_buddy_qos_not_yet_applied():
    from friday.router.buddy import WindowsQoS
    qos = WindowsQoS(backend=lambda name, *a: (
        True, "not yet applied"))
    assert qos.set_background_ecoqos()[0] is False
    qos = WindowsQoS(backend=lambda name, *a: (
        True, "EcoQoS on"))
    assert qos.set_background_ecoqos()[0] is True


def test_recovery_attach_refused_and_jobs_snapshot(tmp_path):
    from friday.onboarding.jobs import DownloadManager
    from friday.recovery.engine import RecoveryEngine
    engine = RecoveryEngine()
    engine.attach(SimpleNamespace(
        subscribe=lambda topic, handler: False))
    assert engine._attached_kernels == []
    assert DownloadManager(tmp_path).snapshot()["status"] == "idle"


def test_matrix_negation_and_payment_idiom():
    from friday.windows.matrix import classify_goal, needs_human_lane
    assert classify_goal("do not open chrome") is None
    assert needs_human_lane("pay attention to volume") is None
    assert needs_human_lane("pay the invoice") is not None


def test_perception_vision_parse_and_stability_subclass():
    from friday.perception.vision import VisionPerception
    analysis = VisionPerception()._parse_response(
        "APP: browser | SCREEN: login | DESC: sign in form")
    assert analysis.is_login is True
    from friday.stability import signature_hash

    class MyInt(int):
        pass
    # Canonical value identity (perf16): a subclass with
    # the same value is the same measured state.
    assert signature_hash(1) == signature_hash(MyInt(1))
    assert signature_hash((1, "a")) != signature_hash([1, "a"])


def test_capability_benchmark_scorecard_and_first_run():
    from scripts.kernel_validation.run_capability_benchmarks import (
        build_scorecard)
    card = build_scorecard({"browser": 1.0})
    assert card.overall == 1.0
    import importlib.util
    import pathlib
    spec = importlib.util.spec_from_file_location(
        "first_run_mod",
        pathlib.Path(__file__).resolve().parents[2]
        / "packaging" / "first_run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._env_value(
        'REMOTE_API_KEY="abc"junk\n', "REMOTE_API_KEY") == ""
    assert mod._is_placeholder("password123456") is True

"""Overnight tests9b holdouts: 427-440 line tier literal audit.

General mechanisms, unseen shapes. VM/fakes only, voice off.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


def test_perception_duplicate_spelling_hidden_wins():
    from friday.perception.types import _element_hidden_disabled
    assert _element_hidden_disabled(
        {"aria-hidden": "false", "aria_hidden": True}) is True
    assert _element_hidden_disabled(
        {"enabled": True, "Enabled": False}) is True
    assert _element_hidden_disabled({"display": 123}) is True
    assert _element_hidden_disabled(
        {"aria-hidden": "false"}) is False


def test_perception_homoglyph_secret_attr_and_source_spelling():
    from friday.perception.types import (
        BoundingBox, PerceptionSource, UIElement, _safe_attributes)
    out = _safe_attributes({"p\u0430ssword": "hunter2secret"})
    assert "hunter2secret" not in str(out)
    el = UIElement("x", "button", BoundingBox(0, 0, 1, 1),
                   source="vision")
    assert el.source is PerceptionSource.VISION
    el2 = UIElement("x", "button", BoundingBox(0, 0, 1, 1),
                    source="bogus")
    assert el2.source is PerceptionSource.UIA


def test_failure_record_redacts_before_truncating():
    from friday.memory.failure_memory import FailureRecord
    secret = "sk-" + "a" * 40
    rec = FailureRecord(requirement="x " * 1995 + secret)
    assert "sk-" not in rec.requirement
    assert "aaaa" not in rec.requirement[-80:]


def test_unknown_ui_query_operators_and_title_name_do_not_leak():
    from friday.human.unknown_ui import app_key, build_query
    q = build_query("capcut", "click",
                    'Export" site:evil.example -capcut')
    assert "evil.example" not in q
    assert q.count("site:") == 1
    # A document/person title is not an app identity to search.
    assert app_key("Shreesh diary - Editor", "") == "app"
    assert app_key("CapCut - diary", "") == "capcut"
    assert app_key("", "painting.exe") == "painting"


def test_vision_can_handle_requires_clickable_geometry():
    from friday.actions.adapters.vision import VisionAdapter
    from friday.actions.target import Target
    ws = SimpleNamespace(ocr_regions=[SimpleNamespace(
        text="Save",
        bbox=SimpleNamespace(x=0, y=0, width=0, height=0),
        confidence=0.9)])
    assert VisionAdapter().can_handle(Target(text="Save"), ws) is False


def test_vision_type_text_focuses_named_element_first(monkeypatch):
    import friday.actions.adapters.vision as vision
    calls = []
    fake = SimpleNamespace(
        click=lambda x, y: calls.append(("click", x, y)),
        write=lambda text: calls.append(("write", text)))
    monkeypatch.setattr(vision, "pyautogui", fake)
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    el = ResolvedElement(
        text="Name", source=PerceptionSource.OCR, priority=30,
        confidence=0.9, clickable=False, bbox=(10, 20, 100, 40),
        raw_element=None)
    res = asyncio.run(vision.VisionAdapter().type_text("hello", el))
    assert res.is_success is True
    assert calls[0][0] == "click"
    assert calls[1] == ("write", "hello")
    # Corrupt geometry: refuse, never type into whatever is focused.
    calls.clear()
    bad = ResolvedElement(
        text="Name", source=PerceptionSource.OCR, priority=30,
        confidence=0.9, clickable=False, bbox=(0, 0, 0, 0),
        raw_element=None)
    res = asyncio.run(vision.VisionAdapter().type_text("hello", bad))
    assert res.is_success is False
    assert calls == []


def test_goal_parser_message_content_is_not_a_step():
    from friday.planner.goal_parser import GoalIntent, GoalParser
    goal = GoalParser().parse("send mom saying wait then open chrome")
    assert goal.intent is GoalIntent.COMMUNICATE
    assert goal.sub_goals == []
    assert goal.get_param("message") == "wait then open chrome"


def test_goal_parser_delete_clause_and_case_preserved():
    from friday.planner.goal_parser import GoalIntent, GoalParser
    goal = GoalParser().parse("open chrome and delete all files")
    assert [g.intent for g in goal.sub_goals] == [
        GoalIntent.NAVIGATE, GoalIntent.MANAGE]
    goal = GoalParser().parse("send Mom saying Hello World")
    assert goal.target == "Mom"
    assert goal.get_param("message") == "Hello World"
    goal = GoalParser().parse("don't forget to send mom hi")
    assert goal.intent is GoalIntent.COMMUNICATE
    assert "prohibition" not in goal.constraints


def test_reflection_benchmark_rejects_corrupt_shape():
    from friday.benchmarks.reflection import ReflectionBenchmark
    with pytest.raises(ValueError):
        ReflectionBenchmark(scenarios=(object(),))
    with pytest.raises(ValueError):
        ReflectionBenchmark(window=-5)
    with pytest.raises(ValueError):
        ReflectionBenchmark(min_samples=0)
    with pytest.raises(ValueError):
        ReflectionBenchmark(longterm_error_threshold=2.0)
    assert ReflectionBenchmark(scenarios=()).run().total_scenarios == 0


def test_planner_fallback_without_router_is_incomplete():
    from friday.planner.llm_decomposer import (
        DecomposedStep, LLMDecomposer)
    from friday.planner.requirements import RequirementsDiscovery
    req = asyncio.run(
        RequirementsDiscovery().discover_async("email report to boss"))
    assert req.incomplete is True
    assert req.all_satisfied is False
    dec = asyncio.run(LLMDecomposer().decompose("send hi to sam"))
    assert dec.incomplete is True
    step = DecomposedStep(
        "send_message", "password: hunter2secret", "x")
    assert "hunter2secret" not in step.target


def test_browser_session_signals_login_and_send():
    from friday.actions.browser_strategy import (
        goal_needs_user_session)
    for goal in ("login to the site", "sign in to continue",
                 "send hi to mom", "message mom hello",
                 "check who dmed me"):
        assert goal_needs_user_session(goal) is True, goal
    assert goal_needs_user_session(
        "research best gaming laptops") is False
    assert goal_needs_user_session("open youtube") is False

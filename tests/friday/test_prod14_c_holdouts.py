"""Prod14-c holdouts (2026-12-31 live free-key audit defects).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base b0143362,
NVIDIA lightning thinking-off payload, super-vl/qwen
vision, OpenRouter :free 429 stop): planner strict-usable
EN/Hinglish/Hindi-Dev/Marathi-roman (model 2.0-3.1s) but
Marathi-Dev purpose clause ("so mould should not form")
rejected whole as a file prohibition at 7.5s; Marathi-
roman query "new milk storage options" dropped the
distinctive topic words; first goal wall 13.9s vs model
2.6s (cold compile racing warmup, 5.3s vs 1.2s cold
alone); classifier 10/10 Indic action/question; repair
proposed exact; post-read replan grounded exact findings;
escalation verify missed word-spelled fraction; vision
super-vl 503 + qwen timeout (unproven, no guessed click);
OpenRouter gemma :free 429, stopped. Fixes are general;
holdouts use unseen wordings.
"""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner


def _plan(goal, raw_text):
    class _Stub:
        async def complete(self, prompt, *, privacy, capability,
                           system_prompt=None):
            return SimpleNamespace(text=raw_text)
    return asyncio.run(
        GoalPlanner(privacy_router=_Stub()).plan(goal))


def _steps_json(steps):
    return json.dumps({"rationale": "plan", "steps": steps})


def _research(browser, query, filename, label):
    return [
        {"action": "open", "target": browser, "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": query, "expect": "query typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "read", "target": "results", "text": "",
         "expect": "tips visible"},
        {"action": "write_file", "target": filename,
         "text": label, "expect": "file saved"},
    ]


# ---- (1) purpose-clause negation is not a file prohibition --

def test_devanagari_purpose_clause_save_accepted():
    goal = ("ब्रेव्ह उघडा, पावसाळ्यात तांदळाला कीड लागू नये "
            "म्हणून तीन उपाय शोधा आणि सारांश tandul-keed.md "
            "मध्ये जतन करा")
    plan = _plan(goal, _steps_json(_research(
        "brave", "तांदळाला कीड उपाय", "tandul-keed.md",
        "tandul keed")))
    assert plan.source == "model", plan.rationale
    assert plan.steps[-1].target == "tandul-keed.md"


def test_explicit_do_not_save_still_prohibited():
    from friday.brain.planner import _effective_prohibited
    for goal in (
            "search rice pest tips, do not save any file",
            "तांदूळ कीड उपाय शोधा, फाइल जतन करू नका",
            "tandul keed upay shodha, file save karu naka",
            "search tips and save summary to rice.md, "
            "but do not write the file"):
        assert "file" in _effective_prohibited(goal), goal


def test_other_prohibition_beside_save_kept():
    from friday.brain.planner import _effective_prohibited
    got = _effective_prohibited(
        "do not email anyone, save a summary to notes.md")
    assert "communicate" in got
    assert "file" not in got


def test_purpose_clause_plan_still_obeys_email_ban():
    goal = ("ब्रेव्ह उघडा, तांदळाला कीड लागू नये म्हणून उपाय "
            "शोधा, सारांश tandul.md मध्ये जतन करा, "
            "कोणालाही ईमेल पाठवू नका")
    steps = _research("brave", "तांदूळ कीड", "tandul.md",
                      "tandul")
    steps.append({"action": "click", "target": "Send email",
                  "text": "", "expect": "sent"})
    plan = _plan(goal, _steps_json(steps))
    assert plan.source == "none", plan.rationale


# ---- (2) short generic query drops distinctive topic --------

def test_short_generic_query_replaced_by_goal_topic():
    goal = ("chrome ughad, pavsalyat kapdyanna kujat vaas "
            "yeu naye mhanun upay shodha ani summary "
            "kapde-vaas.md madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "chrome", "new clothes care options",
        "kapde-vaas.md", "kapde vaas")))
    assert plan.source == "model", plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "kapdyanna" in typed and "vaas" in typed
    assert "naye" not in typed and "mhanun" not in typed


def test_verbatim_topic_query_untouched():
    goal = ("chrome ughad, pavsalyat kapdyanna kujat vaas "
            "yeu naye mhanun upay shodha ani summary "
            "kapde-vaas.md madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "chrome", "pavsalyat kapdyanna kujat vaas upay",
        "kapde-vaas.md", "kapde vaas")))
    assert plan.source == "model", plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert typed == "pavsalyat kapdyanna kujat vaas upay"


# ---- (3) warmup foreground lease -----------------------------

def test_warmup_lease_covers_compile_burst_bounded():
    from friday import warmup
    assert warmup._FOREGROUND_QUIET_S >= 1.0
    # Bounded: continuous foreground still lets warmup run.
    assert warmup._FOREGROUND_MAX_YIELD_S < 5.0
    warmup.note_foreground_activity()
    slept = []
    start = time.monotonic()
    warmup._yield_to_foreground(
        lambda s: (slept.append(s), time.sleep(0.001),
                   warmup.note_foreground_activity()))
    assert time.monotonic() - start < 5.0
    assert slept


def test_warmup_self_note_ignored():
    from friday import warmup
    warmup._foreground_at = 0.0
    warmup._in_warmup.active = True
    try:
        warmup.note_foreground_activity()
    finally:
        warmup._in_warmup.active = False
    assert warmup._foreground_at == 0.0
    slept = []
    warmup._yield_to_foreground(slept.append)
    assert slept == []


def test_planner_plan_notes_foreground(monkeypatch):
    from friday import warmup
    notes = []
    monkeypatch.setattr(
        warmup, "note_foreground_activity",
        lambda: notes.append(1))
    goal = ("open brave, compare ways to stop window "
            "condensation and save a summary to window.md")
    plan = _plan(goal, _steps_json(_research(
        "brave", "window condensation", "window.md",
        "window")))
    assert plan.source == "model", plan.rationale
    assert notes


# ---- (4) adapter stripped-retry deadline honesty -------------

def _adapter(handler):
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import SEED_PROVIDERS
    nv = next(p for p in SEED_PROVIDERS if p.id == "nvidia")
    return OpenAIAdapter(
        nv, nv.base_url, handler,
        headers_fn=lambda: {
            "Authorization": "Bearer holdout-fake"}), nv


def test_stripped_retry_sent_counts_two():
    from friday.router.adapter import TransportResponse
    from friday.router.providers import Role
    calls = []

    def handler(method, url, headers, payload, timeout):
        calls.append(timeout)
        if len(calls) == 1:
            return TransportResponse(
                400, {}, {"error": {"message":
                                    "unknown parameter"}},
                latency_s=0.01)
        return TransportResponse(
            200, {}, {"choices": [{"message": {
                "content": "ok"}}]}, latency_s=0.01)

    adapter, nv = _adapter(handler)
    result = adapter.chat(
        nv.models[0].id, [{"role": "user", "content": "hi"}],
        role=Role.PLANNER, timeout_s=30.0)
    assert result.ok, result.detail
    assert len(calls) == 2
    assert result.requests_made == 2
    assert calls[1] <= 30.0


def test_stripped_retry_suppressed_by_deadline_counts_one():
    from friday.router.adapter import TransportResponse
    from friday.router.providers import Role
    calls = []

    def handler(method, url, headers, payload, timeout):
        calls.append(timeout)
        # Slow 400: the role deadline is already spent when
        # it lands, so no retry may leave or be counted.
        time.sleep(0.4)
        return TransportResponse(
            400, {}, {"error": {"message":
                                "unknown parameter"}},
            latency_s=0.4)

    adapter, nv = _adapter(handler)
    result = adapter.chat(
        nv.models[0].id, [{"role": "user", "content": "hi"}],
        role=Role.CLASSIFIER, timeout_s=0.3)
    assert not result.ok
    assert len(calls) == 1
    assert result.requests_made == 1


# ---- (5) escalation verify: word fractions -------------------

def test_verify_word_fraction_covered():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="pipe",
        difficulty=80, verify_terms=["3/16", "16 minutes"])
    text = ("Net rate is three-sixteenths of the tank per "
            "minute, so it fills in 16 minutes from empty "
            "with both pipes open together now. " * 4)
    ver = verify_result(
        req, AdapterResult(status="ok", text=text))
    assert ver.ok, ver.reasons


def test_verify_word_fraction_negated_or_wrong_fails():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="pipe",
        difficulty=80, verify_terms=["3/16", "16 minutes"])
    text = ("The rate is not three-sixteenths and it does "
            "not take 16 minutes; something else happens "
            "with these pipes entirely instead here. " * 4)
    assert not verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    text = ("Net rate is three-fifteenths of the tank per "
            "minute, so it fills in 16 minutes from empty "
            "with both pipes open together now. " * 4)
    assert not verify_result(
        req, AdapterResult(status="ok", text=text)).ok


def test_verify_unicode_fraction_slash_covered():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="pipe",
        difficulty=80, verify_terms=["3/16", "16 minutes"])
    text = ("Net rate is 3\u204416 of the tank per minute, "
            "so it fills in 16 minutes from empty with "
            "both pipes open together now today. " * 4)
    ver = verify_result(
        req, AdapterResult(status="ok", text=text))
    assert ver.ok, ver.reasons


# ---- (6) classifier Indic neighbours (live 10/10) ------------

def test_classifier_indic_unseen_neighbours():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in (
            "chrome ughad, tandlala keed lagu naye mhanun "
            "upay shodha ani tandul.md madhe jatan kara",
            "ब्राउज़र खोलो और चावल में कीड़े रोकने के तरीके खोजो",
            "notepad ughad ani udyachi yadi liha"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal
    for goal in ("tandlala keed ka lagte?",
                 "चावल में कीड़े क्यों लगते हैं",
                 "kapdyanna kujat vaas ka yeto"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal


def test_cross_script_invented_topic_replaced():
    goal = ("ब्रेव्ह उघडा, पावसाळ्यात तांदळाला कीड लागू नये "
            "म्हणून तीन उपाय शोधा आणि सारांश tandul-keed.md "
            "मध्ये जतन करा")
    plan = _plan(goal, _steps_json(_research(
        "brave", "best ceiling fan dust cleaning methods",
        "tandul-keed.md", "fan dust")))
    assert plan.source == "model", plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "तांदळाला" in typed and "कीड" in typed


def test_cross_script_translated_topic_with_stem_label_kept():
    goal = ("ब्रेव्ह उघडा, पावसाळ्यात तांदळाला कीड लागू नये "
            "म्हणून तीन उपाय शोधा आणि सारांश tandul-keed.md "
            "मध्ये जतन करा")
    plan = _plan(goal, _steps_json(_research(
        "brave", "rice pest prevention monsoon",
        "tandul-keed.md", "tandul keed")))
    assert plan.source == "model", plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert typed == "rice pest prevention monsoon"

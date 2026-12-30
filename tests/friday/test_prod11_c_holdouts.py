"""Prod11-c holdouts (2026-12-30 live free-key audit defects).

Mocked/offline only: no real keys, no network, zero quota.
Live evidence (base f6784b5b, NVIDIA lightning thinking-off,
10 calls + 2 diagnosis): planner strict-usable 1/5 -- a
correct Hinglish plan closed with a stray extra quote and
was rejected whole by the greedy JSON regex; a Marathi plan
prefixed the save filename ("summary olepana-tips.md") and
mistranslated the topic; a smartphone plan clicked the
generic "first result"; public research about smartphones/
email clients/banks and a Wikipedia navigation goal routed
personal (no free provider eligible); classifier called a
Marathi weather question "status" (prompt carried bare
intent names); escalation verify scored a correct answer
2/4 because "millimeters"/"emptied" did not substring-match
"millimetre"/"empty". Repair proposed a correct clamp fix;
vision timed out (unproven). Fixes are general; holdouts
use unseen wordings.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.brain.providers import PrivacyClass, classify_privacy
from friday.escalation.core import (
    AdapterResult, EscalationRequest, verify_result)


def _plan(goal, raw_text, **kwargs):
    class _Stub:
        async def complete(self, prompt, *, privacy, capability,
                           system_prompt=None):
            return SimpleNamespace(text=raw_text)
    return asyncio.run(
        GoalPlanner(privacy_router=_Stub()).plan(goal, **kwargs))


def _steps_json(steps):
    return json.dumps({"rationale": "plan", "steps": steps})


_RESEARCH = [
    {"action": "open", "target": "brave", "text": "",
     "expect": "browser open"},
    {"action": "type", "target": "search box",
     "text": "budget kettle descaling tips",
     "expect": "query typed"},
    {"action": "key", "target": "enter", "text": "",
     "expect": "results loaded"},
    {"action": "read", "target": "results", "text": "",
     "expect": "tips visible"},
    {"action": "write_file", "target": "kettle-tips.md",
     "text": "kettle tips", "expect": "file saved"},
]
_GOAL = ("brave kholo, kettle descaling tips compare karo "
         "aur summary kettle-tips.md me save karo")


# ---- (1) balanced JSON extraction -----------------------------

def test_stray_trailing_quote_after_plan_accepted():
    plan = _plan(_GOAL, _steps_json(_RESEARCH) + '"')
    assert plan.source == "model", plan.rationale
    assert plan.steps[-1].action == "write_file"


def test_trailing_junk_and_prose_refusal_still_rejected():
    steps, _why = GoalPlanner._parse(
        _steps_json(_RESEARCH)
        + " I cannot actually do this task.")
    assert steps == []


def test_braces_inside_step_text_do_not_end_object():
    steps = [dict(_RESEARCH[1],
                  text="kettle {descaling} tips"),
             dict(_RESEARCH[4])]
    plan = _plan(_GOAL, _steps_json(steps) + " ]")
    assert plan.source == "model", plan.rationale


# ---- (2) exact save filename ----------------------------------

def test_prefixed_write_filename_normalised_to_goal_name():
    steps = [dict(s) for s in _RESEARCH]
    steps[-1] = dict(steps[-1],
                     target="summary kettle-tips.md")
    plan = _plan(_GOAL, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].target == "kettle-tips.md"


def test_planner_instructions_click_identity_and_filename():
    instructions = GoalPlanner._instructions()
    assert "exact visible label" in instructions
    assert "first result" in instructions
    assert "exactly the filename named" in instructions
    assert "topic" in instructions and "verbatim" in instructions


# ---- (3) post-read findings grounded in supplied evidence -----

def test_findings_body_grounded_in_read_evidence_kept():
    body = ("Vinegar soak removes kettle scale safely; "
            "citric acid works faster on heavy scale; "
            "rinse twice before boiling drinking water.")
    steps = [dict(s) for s in _RESEARCH]
    steps[-1] = dict(steps[-1], text=body)
    plan = _plan(
        _GOAL, _steps_json(steps),
        observation_summary=(
            "read results: vinegar soak removes kettle "
            "scale safely, citric acid works faster on "
            "heavy scale, rinse twice before boiling "
            "drinking water"))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].text == body


def test_invented_body_without_evidence_still_label():
    body = ("Model Alpha boils in ninety seconds and "
            "costs less than Model Beta with a steel body.")
    steps = [dict(s) for s in _RESEARCH]
    steps[-1] = dict(steps[-1], text=body)
    plan = _plan(_GOAL, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].text == "kettle tips"


# ---- (4) privacy: public research / navigation near-misses ----

def test_public_research_about_personal_domain_topics():
    for goal in (
            "research best budget tablets under 15000 and "
            "compare displays",
            "compare calendar apps for android, which is "
            "best",
            "research how insurers calculate motor premiums, "
            "compare quotes",
            "explain how email delivery works, why does "
            "mail bounce"):
        assert classify_privacy(goal) is PrivacyClass.PUBLIC, goal


def test_public_web_navigation_goal():
    assert classify_privacy(
        "In edge, open the Wikipedia page for the Western "
        "Ghats, click the Geography link, and read the "
        "first heading") is PrivacyClass.PUBLIC


def test_personal_near_misses_stay_personal():
    for goal in (
            "compare bank statements and check my balance",
            "research my college options and compare fees",
            "open chrome and read my inbox",
            "mera email check karo, invoice aaya kya",
            "check the weather and my calendar for tomorrow"):
        assert classify_privacy(goal) is PrivacyClass.PERSONAL, goal


# ---- (5) classifier prompt carries intent definitions ---------

def test_classifier_prompt_defines_status_vs_answer():
    from friday.conversation.engine import model_classifier
    seen = {}

    class _Adapter:
        def complete_text(self, prompt, *, role, sensitivity):
            seen["prompt"] = prompt
            return SimpleNamespace(
                ok=True, text='{"intent": "answer"}')

    classify = model_classifier(_Adapter())
    assert classify(
        "udya pavus padel ka, havaaman kay ahe?") == {
            "intent": "answer"}
    assert "weather" in seen["prompt"]
    assert "about this" in seen["prompt"]


# ---- (6) escalation verify inflection coverage ----------------

def test_verify_terms_match_inflected_forms():
    req = EscalationRequest(
        kind="critical_reasoning", goal="rain gauge",
        verify_terms=["funnel", "cylinder", "millimetre",
                      "empty"])
    text = (
        "Rain enters a wide funnel and drains into a "
        "narrow measuring cylinder, where the depth is "
        "read in millimeters against the scale. The "
        "collector is emptied after every reading so the "
        "next measurement starts from zero, and the "
        "funnel area ratio converts the collected volume "
        "into an equivalent depth over the ground. "
        "Observers record the value each morning and "
        "note any overflow during heavy monsoon showers "
        "so totals stay comparable across stations.")
    result = verify_result(
        req, AdapterResult(status="ok", text=text))
    assert result.ok, result


def test_verify_terms_unrelated_prefix_not_covered():
    req = EscalationRequest(
        kind="critical_reasoning", goal="x",
        verify_terms=["empty", "funnel"])
    text = ("The emptiness of the hall and the funnelled "
            "crowd moved slowly through the station "
            "concourse during the evening rush hour peak. "
            * 4)
    result = verify_result(
        req, AdapterResult(status="ok", text=text))
    assert not result.ok, result


# ---- (7) generic click / mistranslated topic normalisation ----

def test_generic_first_result_click_dropped_in_research_plan():
    steps = [dict(s) for s in _RESEARCH]
    steps.insert(3, {"action": "click",
                     "target": "first result", "text": "",
                     "expect": "result opened"})
    plan = _plan(_GOAL, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    assert all(s.action != "click" for s in plan.steps)


def test_generic_click_without_read_still_rejected():
    steps = [dict(s) for s in _RESEARCH
             if s["action"] != "read"]
    steps.insert(3, {"action": "click",
                     "target": "first result", "text": "",
                     "expect": "result opened"})
    plan = _plan(_GOAL, _steps_json(steps))
    assert plan.source == "none", plan.rationale


def test_mistranslated_query_replaced_with_goal_topic():
    steps = [dict(s) for s in _RESEARCH]
    steps[0] = dict(steps[0], target="firefox")
    steps[1] = dict(steps[1],
                    text="laptop cooling pad upay methods")
    steps[-1] = dict(steps[-1], target="olepana-tips.md",
                     text="olepana tips")
    plan = _plan(
        "firefox ughad, pavsalyat bhintivaril olepana "
        "kami karayche upay shodha, teen upay compare "
        "kara ani summary olepana-tips.md madhe jatan kara",
        _steps_json(steps))
    assert plan.source == "model", plan.rationale
    typed = [s for s in plan.steps if s.action == "type"]
    assert "olepana" in typed[0].text
    assert "laptop" not in typed[0].text


def test_overlapping_query_kept():
    plan = _plan(_GOAL, _steps_json(_RESEARCH))
    assert plan.source == "model", plan.rationale
    typed = [s for s in plan.steps if s.action == "type"]
    assert typed[0].text == "budget kettle descaling tips"

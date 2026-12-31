"""Prod13-c holdouts (2026-12-31 live free-key audit defects).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base 353aa780,
NVIDIA lightning/super-vl/qwen, OpenRouter :free 429 stop):
planner strict-usable 5/5 EN/Hinglish/Hindi-Dev/Marathi-Dev/
Marathi-roman (model 1.9-3.0s) but Marathi-roman write
target invented "summary tips.md" for goal-named file and
first-goal wall 13.7s vs model 3.0s (cold lane compile);
classifier role 2/2, local RequestClassifier routed pure
Indic action goals to JARVIS simple-question; Marathi-roman
answer clean on super-vl; repair proposed correct patch;
post-read replan grounded exact findings, public route;
privacy classify personal EN/Hinglish/Devanagari; escalation
assess+answer ok, verify term "1/18" missed LaTeX fraction;
vision super-vl and qwen both 503 (unproven); OpenRouter
gemma :free 429, stopped. Fixes are general; holdouts use
unseen wordings.
"""
from __future__ import annotations

import asyncio
import json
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


_RESEARCH = [
    {"action": "open", "target": "brave", "text": "",
     "expect": "browser open"},
    {"action": "type", "target": "search box",
     "text": "balcony herbs watering schedule",
     "expect": "query typed"},
    {"action": "key", "target": "enter", "text": "",
     "expect": "results loaded"},
    {"action": "read", "target": "results", "text": "",
     "expect": "tips visible"},
    {"action": "write_file", "target": "herb-watering.md",
     "text": "herb watering", "expect": "file saved"},
]
_GOAL = ("brave kholo, balcony herbs watering tips compare "
         "karo aur summary herb-watering.md me save karo")


# ---- (1) classifier: Indic action goals route to FRIDAY ------

def test_classifier_indic_action_goals_are_friday():
    from friday.router.classifier import (
        ComplexityLevel, RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in (
            "chrome ughad, unhalyat panyachi tanki thand "
            "thevnyache upay shodha ani tanki-tips.md madhe "
            "jatan kara",
            "ब्राउज़र खोलो, सर्दियों में पौधों को पाले से बचाने "
            "के तरीके खोजो और सारांश paudhe.md में सहेजो",
            "ब्रेव्ह उघडा, पावसाळ्यात चप्पल घसरू नये म्हणून "
            "उपाय शोधा आणि सारांश chappal.md मध्ये जतन करा"):
        r = c.classify(goal)
        assert r.mode is RequestMode.FRIDAY, goal
        assert r.complexity >= ComplexityLevel.MULTI_STEP


def test_classifier_indic_questions_stay_jarvis():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("ropanna paani kevha dyayche",
                 "pavsalyat bhinti olepana ka hoto?",
                 "सर्दियों में पौधों को पानी कब देना चाहिए",
                 "aur batao, aaj mausam kaisa hai?"):
        r = c.classify(goal)
        assert r.mode is RequestMode.JARVIS, goal


def test_classifier_english_neighbours_unchanged():
    from friday.router.classifier import (
        ComplexityLevel, RequestClassifier, RequestMode)
    c = RequestClassifier()
    r = c.classify("what is the capital of France?")
    assert r.mode is RequestMode.JARVIS
    r = c.classify("open chrome and play music")
    assert r.mode is RequestMode.FRIDAY
    assert r.complexity >= ComplexityLevel.MULTI_STEP


# ---- (2) invented write filename retargets to goal file ------

def test_invented_write_filename_retargeted():
    steps = [dict(s) for s in _RESEARCH]
    steps[-1] = dict(steps[-1], target="summary notes.md",
                     text="summary notes")
    plan = _plan(_GOAL, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].target == "herb-watering.md"


def test_jatan_frame_invented_filename_retargeted():
    steps = [dict(s) for s in _RESEARCH]
    steps[0] = dict(steps[0], target="firefox")
    steps[-1] = dict(steps[-1], target="summary tips.md",
                     text="summary tips")
    plan = _plan(
        "firefox ughad, pavsalyat bhinti olepana kami "
        "karnyache teen upay shodha ani summary "
        "olepana-tips.md madhe jatan kara",
        _steps_json(steps))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].target == "olepana-tips.md"
    assert "summary tips" != written[0].text


def test_two_named_files_never_retargeted():
    steps = [dict(s) for s in _RESEARCH]
    steps[-1] = dict(steps[-1], target="other.md",
                     text="herb watering")
    plan = _plan(
        "brave kholo, balcony herbs watering tips compare "
        "karo, summary herb-watering.md me save karo aur "
        "backup copy backup-herbs.md me bhi save karo",
        _steps_json(steps))
    # Two destinations: no retarget guess; the wrong-file
    # gate declines the invented target whole.
    assert plan.source == "none", plan.rationale


def test_input_file_never_becomes_write_target():
    steps = [dict(s) for s in _RESEARCH]
    steps[-1] = dict(steps[-1], target="summary.md",
                     text="herb watering")
    plan = _plan(
        "brave kholo, balcony herbs watering tips compare "
        "karo, readings readings.csv se lo aur summary "
        "save karo",
        _steps_json(steps))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].target == "summary.md"


# ---- (3) JSON recovery: trailing commas, missing brace -------

def test_trailing_commas_recovered():
    raw = _steps_json(_RESEARCH).replace("}]", ",}]")
    plan = _plan(_GOAL, raw)
    assert plan.source == "model", plan.rationale
    assert len(plan.steps) == 5
    raw = _steps_json(_RESEARCH)[:-1] + ",}"
    plan = _plan(_GOAL, raw)
    assert plan.source == "model", plan.rationale


def test_missing_final_brace_recovered():
    plan = _plan(_GOAL, _steps_json(_RESEARCH)[:-1])
    assert plan.source == "model", plan.rationale
    assert plan.steps[-1].action == "write_file"


def test_recovery_never_launders_refusal_or_garbage():
    raw = _steps_json(_RESEARCH)[:-1] + " I cannot do this."
    assert _plan(_GOAL, raw).source == "none"
    raw = _steps_json(_RESEARCH).replace("}]", ",}]") \
        + " I cannot do this."
    assert _plan(_GOAL, raw).source == "none"
    assert _plan(_GOAL, "{not json at all").source == "none"
    # Comma inside a string is content, never edited away.
    steps = [dict(s) for s in _RESEARCH]
    steps[1] = dict(steps[1], text="herbs, watering, schedule")
    plan = _plan(_GOAL, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    typed = [s for s in plan.steps if s.action == "type"]
    assert typed[0].text == "herbs, watering, schedule"


# ---- (4) duplicated steps collapse ---------------------------

def test_repeated_search_cycle_collapsed():
    steps = (_RESEARCH[:4] + _RESEARCH[1:4]
             + _RESEARCH[4:])
    plan = _plan(_GOAL, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    assert [s.action for s in plan.steps] == [
        "open", "type", "key", "read", "write_file"]


def test_consecutive_identical_read_write_collapsed():
    steps = (_RESEARCH[:4] + [_RESEARCH[3], _RESEARCH[4],
                              _RESEARCH[4]])
    plan = _plan(_GOAL, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    assert [s.action for s in plan.steps] == [
        "open", "type", "key", "read", "write_file"]


def test_second_different_search_survives():
    steps = [dict(s) for s in _RESEARCH]
    second = [dict(steps[1], text="herb fertiliser schedule"),
              dict(steps[2]), dict(steps[3])]
    plan = _plan(_GOAL, _steps_json(
        steps[:4] + second + steps[4:]))
    assert plan.source == "model", plan.rationale
    typed = [s for s in plan.steps if s.action == "type"]
    assert len(typed) == 2


# ---- (5) escalation verify: fraction spellings ---------------

def test_verify_fraction_latex_and_spaced():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="tank",
        difficulty=80, verify_terms=["1/18", "9 hours"])
    text = ("Net rate is $\\frac{1}{18}$ tank per hour, so "
            "the half-full tank fills in 9 hours. " * 4)
    ver = verify_result(
        req, AdapterResult(status="ok", text=text))
    assert ver.ok, ver.reasons
    text = ("Net rate is 1 / 18 tank per hour, so the "
            "half-full tank fills in 9 hours. " * 4)
    ver = verify_result(
        req, AdapterResult(status="ok", text=text))
    assert ver.ok, ver.reasons


def test_verify_fraction_negated_or_wrong_still_fails():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="tank",
        difficulty=80, verify_terms=["1/18", "9 hours"])
    text = ("The rate is not 1/18 and it does not take "
            "9 hours; something else happens entirely. " * 4)
    ver = verify_result(
        req, AdapterResult(status="ok", text=text))
    assert not ver.ok
    text = ("Net rate is 11/180 tank per hour and the tank "
            "fills in 9 hours from half full. " * 4)
    ver = verify_result(
        req, AdapterResult(status="ok", text=text))
    assert not ver.ok


# ---- (6) warmup covers the model-bound fall-through ----------

def test_warmup_planner_shapes_include_research_save():
    from friday.warmup import _PLANNER_SHAPES
    assert any("save a summary to" in s
               and s.endswith(".md") for s in _PLANNER_SHAPES)
    assert any("jatan kara" in s for s in _PLANNER_SHAPES)

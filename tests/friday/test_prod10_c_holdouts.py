"""Prod10-c holdouts (2026-12-30 live free-key audit defects).

Mocked/offline only: no real keys, no network, zero quota.
Live evidence (base f419e2fe, NVIDIA lightning planner lane,
5 goals): source=model 2/5 but strict-usable 0/5 -- type
steps carried the query in target with empty/duplicated
text or named the browser/domain as the field, write_file
bodies were invented findings instead of the <=40-char
label (rejected whole, or accepted with no read step, or
rejected for mentioning the prohibition inside the body),
one write_file body was empty, and a public headphones
research goal routed personal because the substring hint
"phone" matched inside "headphones". Planner sampling
also ran at the legacy 0.7 temperature. Fixes are general;
holdouts use unseen wordings.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.brain.providers import PrivacyClass, classify_privacy


def _plan(goal, steps):
    class _Stub:
        async def complete(self, prompt, *, privacy, capability,
                           system_prompt=None):
            return SimpleNamespace(text=json.dumps(
                {"rationale": "plan", "steps": steps}))
    return asyncio.run(
        GoalPlanner(privacy_router=_Stub()).plan(goal))


def _research_steps(write_text, type_step=None):
    return [
        {"action": "open", "target": "firefox", "text": "",
         "expect": "browser open"},
        type_step or {"action": "type", "target": "search box",
                      "text": "budget earbuds comparison",
                      "expect": "query typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "read", "target": "results", "text": "",
         "expect": "options visible"},
        {"action": "write_file", "target": "earbuds-notes.md",
         "text": write_text, "expect": "file saved"},
    ]


_GOAL = ("In firefox, research budget earbuds, compare three "
         "options, and save the summary to earbuds-notes.md")


# ---- (1) type field semantics --------------------------------

def test_type_query_in_target_empty_text_normalised():
    plan = _plan(_GOAL, _research_steps(
        "earbuds notes",
        {"action": "type",
         "target": "best budget earbuds under 3000",
         "text": "", "expect": "results"}))
    assert plan.source == "model", plan.rationale
    typed = [s for s in plan.steps if s.action == "type"]
    assert typed[0].target == ""
    assert typed[0].text == "best budget earbuds under 3000"


def test_type_query_duplicated_into_target_normalised():
    plan = _plan(_GOAL, _research_steps(
        "earbuds notes",
        {"action": "type",
         "target": "waterproof earbuds battery life",
         "text": "waterproof earbuds battery life",
         "expect": "results"}))
    assert plan.source == "model", plan.rationale
    typed = [s for s in plan.steps if s.action == "type"]
    assert typed[0].target == ""
    assert typed[0].text == "waterproof earbuds battery life"


def test_type_browser_or_domain_as_field_normalised():
    for field in ("browser", "chrome", "google.com"):
        plan = _plan(_GOAL, _research_steps(
            "earbuds notes",
            {"action": "type", "target": field,
             "text": "earbuds price comparison",
             "expect": "results"}))
        assert plan.source == "model", (field, plan.rationale)
        typed = [s for s in plan.steps if s.action == "type"]
        assert typed[0].target == "", field
        assert typed[0].text == "earbuds price comparison"


def test_type_real_field_label_kept():
    plan = _plan(_GOAL, _research_steps("earbuds notes"))
    assert plan.source == "model", plan.rationale
    typed = [s for s in plan.steps if s.action == "type"]
    assert typed[0].target == "search box"
    assert typed[0].text == "budget earbuds comparison"


def test_type_step_that_types_nothing_dropped():
    steps, _why = GoalPlanner._parse(json.dumps(
        {"rationale": "x", "steps": [
            {"action": "type", "target": "search box",
             "text": "", "expect": ""},
            {"action": "read", "target": "results",
             "text": "", "expect": "visible"}]}))
    assert [s.action for s in steps] == ["read"]


def test_planner_instructions_type_field_semantics():
    instructions = GoalPlanner._instructions()
    assert "never put the query in" in instructions
    assert '"target": "search box"' in instructions
    assert '"action": "write_file"' in instructions


# ---- (2) research-then-save write_file label ------------------

def test_invented_write_body_becomes_filename_label():
    plan = _plan(_GOAL, _research_steps(
        "Earbuds Summary: Model A has 30h battery and costs "
        "2999, Model B has better bass, Model C is waterproof."))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].text == "earbuds notes"
    assert len(written[0].text) <= 40


def test_empty_write_body_becomes_filename_label():
    plan = _plan(_GOAL, _research_steps(""))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].text == "earbuds notes"


def test_short_label_write_body_kept():
    plan = _plan(_GOAL, _research_steps("earbuds comparison"))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].text == "earbuds comparison"


def test_long_body_without_research_kept():
    # A poem written to a file is generated content, not
    # invented research findings: no search/read step
    # precedes it, so the body survives whole.
    poem = ("The monsoon drums on the tin roof tonight, "
            "and the lane outside shines like a river.")
    plan = _plan(
        "Write a short poem about monsoon rain and save it "
        "to poem.txt",
        [{"action": "write_file", "target": "poem.txt",
          "text": poem, "expect": "file saved"}])
    assert plan.source == "model", plan.rationale
    assert plan.steps[0].text == poem


def test_quoted_write_body_kept():
    body = "Reminder: water the plants every morning at seven."
    plan = _plan(
        'Research plant care and save "' + body +
        '" to plants.md',
        [{"action": "open", "target": "brave", "text": "",
          "expect": "open"},
         {"action": "type", "target": "search box",
          "text": "plant care", "expect": "typed"},
         {"action": "key", "target": "enter", "text": "",
          "expect": "results"},
         {"action": "read", "target": "results", "text": "",
          "expect": "tips visible"},
         {"action": "write_file", "target": "plants.md",
          "text": body, "expect": "saved"}])
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].text == body


# ---- (3) privacy hints match whole words ----------------------

def test_headphones_research_is_public():
    assert classify_privacy(
        "In firefox, research budget headphones, compare "
        "three options, and save the summary to "
        "headphones.md") is PrivacyClass.PUBLIC
    assert classify_privacy(
        "compare smartphone prices online and save the "
        "summary to smartphones.md") is PrivacyClass.PUBLIC


def test_real_phone_surface_stays_personal():
    assert classify_privacy(
        "search my phone for the invoice") \
        is PrivacyClass.PERSONAL
    assert classify_privacy(
        "open my emails and read the latest message") \
        is PrivacyClass.PERSONAL
    assert classify_privacy(
        "माझा ईमेल शोधा") is PrivacyClass.PERSONAL


def test_profile_howto_not_file_surface():
    assert classify_privacy(
        "how do I change my profile picture") \
        is PrivacyClass.PUBLIC


# ---- (4) planner sampling temperature -------------------------

def test_privacy_router_defaults_cool_temperature():
    import inspect

    from friday.brain.providers import PrivacyRouter
    sig = inspect.signature(PrivacyRouter.complete)
    assert sig.parameters["temperature"].default == 0.2

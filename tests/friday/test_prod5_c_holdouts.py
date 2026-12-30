"""Prod5-c holdouts (2026-12-30 live free-key audit defects).

Mocked/offline only: no real keys, no network, zero quota.
Live evidence (base 5c946753, NVIDIA 8 chat / OpenRouter
1x429): (1) escalation packet + vision coordinate prompt
upgraded public->personal by instruction wording, no free
model eligible; (2) model classifier hardcoded personal
(never routed on NVIDIA/OpenRouter keys) and, probed
public, named chrome_profile_set for a search command;
(3) planner accepted open-brave for explicit Chrome and
placeholder/invented write_file content after a read step;
(4) Marathi-roman question tied Hinglish and was answered
in Hindi. Fixes are general; holdouts use unseen wordings.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.conversation.answers import (
    answer_language_for, is_personal_question)
from friday.conversation.engine import model_classifier
from friday.wiring import upgrade_sensitivity


# ---- (1) instruction wording is not personal data ----------------

def test_instruction_shapes_stay_public():
    for text in (
            "Task (deep_research): Explain in detail how a "
            "thermos keeps tea hot",
            "Reply only with the Save button's centre as "
            "normalized coordinates between 0 and 1",
            "Return the coordinates of the red icon as JSON",
            "what are coordinates"):
        assert upgrade_sensitivity(
            "public", [{"role": "user", "content": text}]
        ) == "public", text
        assert not is_personal_question(text), text


def test_packet_segments_do_not_join_across_lines():
    packet = (
        "Task (deep_research): Explain how a sailboat moves "
        "when the wind is against it\n\n"
        "Context (only what is needed):\n"
        "[note] synthetic public note about lift\n\n"
        "Return: a clear explanation\n"
        "Make sure the answer covers: keel, tacking, balance\n\n"
        "Answer directly and completely.")
    assert upgrade_sensitivity(
        "public", [{"role": "user", "content": packet}]
    ) == "public"
    # A personal segment inside a public blob still upgrades.
    assert upgrade_sensitivity("public", [{
        "role": "user",
        "content": packet + "\nMy exam is on 15 March."}]
    ) == "personal"


def test_personal_coordinates_and_supplied_text_stay_personal():
    for text in (
            "what are my home coordinates",
            "ghar ke coordinates kahan hai",
            "explain this letter: dear sir, my salary is "
            "delayed again this month",
            "translate this note: main kal nahi aa paunga, "
            "meeting aage badha do please",
            "explain: the tenant has not paid rent for "
            "three months and keeps avoiding calls"):
        assert upgrade_sensitivity(
            "public", [{"role": "user", "content": text}]
        ) == "personal", text


# ---- (2) classifier sensitivity + safe intents -------------------

class _Adapter:
    def __init__(self, text):
        self.text = text
        self.calls = []

    def complete_text(self, prompt, *, role, sensitivity):
        self.calls.append((role, sensitivity))
        return SimpleNamespace(ok=True, text=self.text)


def test_classifier_public_command_routes_public():
    adapter = _Adapter('{"intent": "operator_task"}')
    out = model_classifier(adapter)(
        "browser kholo aur monsoon safety search karo")
    assert out == {"intent": "operator_task"}
    assert adapter.calls == [("classifier", "public")]


def test_classifier_personal_command_stays_personal():
    adapter = _Adapter('{"intent": "answer"}')
    model_classifier(adapter)("mera exam kab hai")
    assert adapter.calls == [("classifier", "personal")]


def test_classifier_mutating_intents_never_returned():
    for intent in ("chrome_profile_set", "settings_set",
                   "toggle_set", "schedule_create",
                   "memory_remember", "sign_out", "terminal",
                   "pause", "confirm_yes", "escalation"):
        adapter = _Adapter(json.dumps({"intent": intent}))
        assert model_classifier(adapter)(
            "browser kholo aur kuch search karo") is None, intent


def test_classifier_strict_json_only():
    for text in ('{"intent": "operator_task", "intent": '
                 '"answer"}',
                 '{"intent": "operator_task", "ok": true}',
                 '{"intent": "bogus"}', "operator_task"):
        assert model_classifier(_Adapter(text))(
            "kuch search karo") is None, text


# ---- (3) planner placeholder / browser / dataflow ----------------

class _Router:
    def __init__(self, text):
        self.text = text

    def get_available_providers(self):
        return ["nvidia"]

    async def complete(self, prompt, **kwargs):
        return SimpleNamespace(text=self.text)


def _plan(goal, steps):
    text = json.dumps({"rationale": "ok", "steps": steps})
    gp = GoalPlanner(privacy_router=_Router(text))
    return asyncio.run(gp.plan(goal))


def test_placeholder_write_file_rejected():
    for body in ("[summary of the article]", "<insert tips>",
                 "TODO fill this in",
                 "Tips found from the search results"):
        plan = _plan(
            "search for monsoon shoe care and save the tips "
            "to shoe-care.md, do not message anyone",
            [{"action": "open", "target": "chrome"},
             {"action": "write_file", "target": "shoe-care.md",
              "text": body}])
        assert plan.source == "none" and plan.steps == [], body


def test_placeholder_type_rejected():
    plan = _plan(
        "search for umbrella care and save tips to care.md",
        [{"action": "open", "target": "chrome"},
         {"action": "type", "target": "care.md editor",
          "text": "[extracted tips from the page]"}])
    assert plan.source == "none" and plan.steps == []


def test_explicit_browser_mismatch_rejected():
    plan = _plan(
        "open firefox, search for kettle descaling, save "
        "steps to kettle.md",
        [{"action": "open", "target": "chrome"},
         {"action": "write_file", "target": "kettle.md",
          "text": "vinegar steps"}])
    assert plan.source == "none" and plan.steps == []
    # Named browser honoured, and generic browser goal with
    # any known browser, both stay planned.
    for goal, browser in (
            ("open firefox, search for kettle descaling, "
             "save steps to kettle.md", "firefox"),
            ("open browser, search for kettle descaling, "
             "save steps to kettle.md", "brave")):
        plan = _plan(goal, [
            {"action": "open", "target": browser},
            {"action": "write_file", "target": "kettle.md",
             "text": "vinegar steps"}])
        assert plan.source == "model", (goal, plan.rationale)


def test_invented_file_body_after_read_rejected():
    plan = _plan(
        "search for how to descale a kettle and save the "
        "steps to kettle.md",
        [{"action": "open", "target": "chrome"},
         {"action": "read", "target": "search results"},
         {"action": "write_file", "target": "kettle.md",
          "text": "1. Mix vinegar and water. 2. Boil it. "
                  "3. Wait twenty minutes. 4. Rinse well."}])
    assert plan.source == "none" and plan.steps == []


def test_dictated_file_body_accepted():
    plan = _plan(
        'search for grocery timing and save exactly '
        '"buy milk, eggs, bread and butter tomorrow morning please" to list.md',
        [{"action": "open", "target": "chrome"},
         {"action": "read", "target": "search results"},
         {"action": "write_file", "target": "list.md",
          "text": "buy milk, eggs, bread and butter tomorrow morning please"}])
    assert plan.steps and any(
        s.action == "write_file"
        and "buy milk" in (s.text or "")
        for s in plan.steps), plan.rationale


# ---- (4) Marathi roman morphology --------------------------------

def test_marathi_roman_morphology_detected():
    for text in (
            "pausaat chhatri ughadli ki vaaryane ti ulti "
            "ka hote?",
            "gharat paani padli ki bhinti olya ka hotat?",
            "vaara aala ki zadachi paana ka haltat?"):
        assert answer_language_for(text) == "mr-roman", text


def test_hinglish_neighbours_stay_hinglish():
    for text in (
            "pani garam karne par bhaap kyun banti hai?",
            "barsaat me chhatri kyun ulta ho jati hai?",
            "bijli jaane par pankha kyun band ho jata hai?"):
        assert answer_language_for(text) == "hinglish", text

"""Prod6-c holdouts (2026-12-30 live free-key audit defects).

Mocked/offline only: no real keys, no network, zero quota.
Live evidence (base a6d1e58b, NVIDIA 13 chat / OpenRouter
1x429): (1) Marathi-roman "thandi hawa aali ki khidkyaan
var dhuka ka yete?" tied Hinglish 4-4 and was answered in
Hindi; (2) planner browser gate crashed (IndexError) on a
correction word with no named vehicle and accepted the
wrong browser for postposition naming ("firefox madhe");
(3) placeholder "{tips}" / "Your text here", a wrong
destination file, and unasked delete/send steps were
accepted whole; (4) a compound search+save goal fastpathed
a web search for the whole instruction. Fixes are general;
holdouts use unseen wordings.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.conversation.answers import answer_language_for


# ---- (1) Marathi roman why-frame / morphology --------------------

def test_marathi_why_frame_detected():
    for text in (
            "sakali thandi padli ki khidkivar paani ka yete?",
            "vaara sutla ki zadachi paana ka haltat?",
            "dhuka aale ki rastyavar kaahi ka diste nahi?",
            "pani ukadale ki bhaandya var vaaf ka yete?"):
        assert answer_language_for(text) == "mr-roman", text


def test_hinglish_neighbours_stay_hinglish():
    for text in (
            "bijli jaane par pankha kyun band ho jata hai?",
            "titli phool par kyun baithti hai?",
            "barsaat me sadak par paani kyun bhar jata hai?",
            "garam chai me cheeni jaldi kyun ghul jati hai?"):
        assert answer_language_for(text) == "hinglish", text


# ---- planner harness ----------------------------------------------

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


# ---- (2) browser gate: no crash, negation, postposition ----------

def test_correction_word_without_named_browser_no_crash():
    for goal in (
            "search for kettle care and actually save the "
            "steps to kettle.md",
            "cycle care search karo, file nahi banana, bas "
            "steps batao"):
        plan = _plan(goal, [
            {"action": "open", "target": "chrome"},
            {"action": "write_file", "target": "kettle.md",
             "text": "steps"}])
        assert plan.source in ("model", "none"), goal


def test_postposition_named_browser_honoured():
    plan = _plan(
        "brave madhe kettle care search kar ani steps "
        "kettle.md madhe save kar",
        [{"action": "open", "target": "chrome"},
         {"action": "write_file", "target": "kettle.md",
          "text": "steps"}])
    assert plan.source == "none" and plan.steps == []
    plan = _plan(
        "brave madhe kettle care search kar ani steps "
        "kettle.md madhe save kar",
        [{"action": "open", "target": "brave"},
         {"action": "write_file", "target": "kettle.md",
          "text": "steps"}])
    assert plan.source == "model", plan.rationale


def test_negated_browser_never_opened():
    for goal in (
            "edge nako, firefox madhe kettle care search "
            "kar ani steps kettle.md madhe save kar",
            "search kettle care in firefox, not edge, save "
            "steps to kettle.md"):
        plan = _plan(goal, [
            {"action": "open", "target": "edge"},
            {"action": "write_file", "target": "kettle.md",
             "text": "steps"}])
        assert plan.source == "none" and plan.steps == [], goal


# ---- (3) placeholder / wrong file / unasked consequential --------

def test_template_placeholder_content_rejected():
    for body in ("{summary}", "{insert steps}",
                 "Your summary here", "Sample text",
                 "placeholder notes"):
        plan = _plan(
            "search for kettle care and save the steps to "
            "kettle.md",
            [{"action": "open", "target": "chrome"},
             {"action": "write_file", "target": "kettle.md",
              "text": body}])
        assert plan.source == "none" and plan.steps == [], body


def test_wrong_destination_file_rejected():
    plan = _plan(
        "search for kettle care and save the steps to "
        "kettle.md",
        [{"action": "open", "target": "chrome"},
         {"action": "write_file", "target": "notes.md",
          "text": "steps"}])
    assert plan.source == "none" and plan.steps == []
    # Input file named, destination unnamed: a new summary
    # file is the ordered output, not a wrong destination.
    plan = _plan(
        "search for kettle care tips and save a short "
        "summary",
        [{"action": "open", "target": "chrome"},
         {"action": "write_file", "target": "summary.md",
          "text": "summary"}])
    assert plan.steps, plan.rationale


def test_unasked_consequential_steps_rejected():
    base = [{"action": "open", "target": "chrome"}]
    tail = [{"action": "write_file", "target": "kettle.md",
             "text": "steps"}]
    goal = ("search for kettle care and save the steps to "
            "kettle.md")
    for extra in (
            {"action": "delete_file", "target": "old.md"},
            {"action": "click", "target": "Send message"},
            {"action": "click", "target": "Buy now"},
            {"action": "click", "target": "Post"},
            {"action": "click", "target": "Delete"}):
        plan = _plan(goal, base + [extra] + tail)
        assert plan.source == "none" and plan.steps == [], extra


def test_asked_consequential_steps_stay_planned():
    plan = _plan(
        "search for kettle care, save the steps to "
        "kettle.md and send the summary to the group",
        [{"action": "open", "target": "chrome"},
         {"action": "write_file", "target": "kettle.md",
          "text": "steps"},
         {"action": "click", "target": "Send message"}])
    assert plan.source == "model", plan.rationale
    plan = _plan(
        "delete old.md and save the kettle steps to "
        "kettle.md",
        [{"action": "delete_file", "target": "old.md"},
         {"action": "write_file", "target": "kettle.md",
          "text": "steps"}])
    assert plan.steps, plan.rationale


# ---- (4) compound save clause is not a search query --------------

def test_compound_save_goal_not_fastpath_search():
    plan = _plan(
        "search kettle care in firefox, not chrome, save "
        "steps to kettle.md",
        [{"action": "open", "target": "firefox"},
         {"action": "write_file", "target": "kettle.md",
          "text": "steps"}])
    # Never a google search for the whole instruction.
    assert not any(
        "google.com/search" in (s.target or "")
        and "save" in (s.target or "")
        for s in plan.steps), plan.steps

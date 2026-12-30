"""Suite43 fix-a holdouts (2026-12-30).

Regression: prod6-c's unasked-consequential gate in
_polluted_step_reason recognised only delete/remove/trash/
hata/mita/kadhun (roman) as naming the delete category, so
every legitimate recycle-lane plan phrased as a disposal
destination (recycle bin / dustbin / bin / kachra...) or in
Devanagari (hatao/kadhun-tak/kachryat) was declined whole
(steps=0, needs_model). Fix aligns the gate vocabulary with
the spellings the delete lane itself accepts, judging the
same Devanagari-normalised clause the lanes judge. Bare
"bin" counts only in a disposal construction, permanent
delete vocabulary is not added, and unasked consequential
steps still decline. Holdouts use unseen wordings/files.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from friday.brain.planner import GoalPlanner


def _one(text):
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is not None and len(plan.steps) == 1, (text, plan)
    return plan.steps[0]


def _no_delete(text):
    plan = GoalPlanner().heuristic_plan(text)
    steps = plan.steps if plan is not None else []
    assert not any(s.action == "delete_file" for s in steps), (
        text, steps)


# ---- unseen disposal-destination phrasings plan delete ----

@pytest.mark.parametrize("text", [
    "notes.txt dustbin madhe taak",
    "bin madhe notes.txt tak",
    "dustbin madhe notes.txt taak",
    "Throw notes.txt into the dustbin",
    "notes.txt ko recycle bin me bhej do",
    "notes.txt kachrapeti madhe tak",
    "notes.txt ko kachre me daalo",
    "Move notes.txt to the trash",
    "notes.txt कचऱ्यात टाका",
    "notes.txt कूड़ेदान में डालो",
    "notes.txt हटाओ",
    "notes.txt काढून टाक",
])
def test_unseen_trash_vocab_is_recycle_delete(text):
    step = _one(text)
    assert (step.action, step.target) == ("delete_file", "notes.txt")


# ---- permanent / ambiguous / negated still never delete ----

@pytest.mark.parametrize("text", [
    "Shred notes.txt",
    "Empty the dustbin",
    "Empty kachrapeti",
    "notes.txt ko hamesha ke liye mita do",
    "notes.txt permanently delete karo",
    "delete it",
    "notes.txt delete mat karo",
    "do not delete notes.txt",
])
def test_permanent_ambiguous_negated_never_delete(text):
    _no_delete(text)


# ---- model-plan gate: asked vs unasked consequential ----

class _Router:
    def __init__(self, text):
        self.text = text

    def get_available_providers(self):
        return ["nvidia"]

    async def complete(self, prompt, **kwargs):
        return SimpleNamespace(text=self.text)


def _model_plan(goal, steps):
    text = json.dumps({"rationale": "ok", "steps": steps})
    gp = GoalPlanner(privacy_router=_Router(text))
    return asyncio.run(gp.plan(goal))


def test_model_delete_asked_by_disposal_destination_stays():
    for goal in (
            "notes.txt dustbin madhe taak",
            "notes.txt कचऱ्यात टाका",
            "move notes.txt to the recycle bin"):
        plan = _model_plan(goal, [
            {"action": "delete_file", "target": "notes.txt"}])
        assert plan.steps, (goal, plan.rationale)


def test_model_unasked_delete_still_declined():
    # A bin mentioned as a topic is not a disposal order.
    for goal in (
            "search for kettle care and save the steps to "
            "kettle.md",
            "search storage bin ideas and save the steps to "
            "kettle.md"):
        plan = _model_plan(goal, [
            {"action": "open", "target": "chrome"},
            {"action": "delete_file", "target": "old.md"},
            {"action": "write_file", "target": "kettle.md",
             "text": "steps"}])
        assert plan.source == "none" and plan.steps == [], goal


def test_model_permanent_delete_wording_not_recycle_lane():
    # Shred names permanent deletion, which this gate must
    # not bless as an ordinary recycle delete step.
    plan = _model_plan("shred notes.txt", [
        {"action": "delete_file", "target": "notes.txt"}])
    assert plan.source == "none" and plan.steps == []


def test_model_send_asked_in_marathi_devanagari_stays():
    for goal in ("summary group la pathva",
                 "summary group ला पाठव"):
        plan = _model_plan(goal, [
            {"action": "click", "target": "Send message"}])
        assert plan.steps, (goal, plan.rationale)

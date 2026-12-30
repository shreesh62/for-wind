"""Prod8-c holdouts (2026-12-30 live free-key audit defects).

Mocked/offline only: no real keys, no network, zero quota.
Live evidence (base bf452b59, NVIDIA 12 chat / OpenRouter
1x429, lane stopped): (1) classifier called "opera ughad
ani udyacha havaaman shodha" status (prod7-c fix only
corrected "answer"); (2) repair model returned a correct
clamp_ratio diff twice whose context line lacked the
leading space, refused whole as "unexpected hunk line";
(3) planner model declined two compare+save goals for a
missing folder/starting point the goals had supplied, and
the caller reported only "no usable steps", hiding the
reason. Fixes are general; holdouts use unseen wordings.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.conversation.engine import model_classifier
from friday.repair.model_lane import propose_model_patch


# ---- (1) classifier action compound, any intent ---------------

class _Adapter:
    def __init__(self, intent):
        self.intent = intent

    def complete_text(self, *args, **kwargs):
        return SimpleNamespace(
            ok=True, text=json.dumps({"intent": self.intent}))


def test_classifier_action_compound_any_intent():
    for intent in ("status", "help", "briefing",
                   "memory_list", "answer"):
        classify = model_classifier(_Adapter(intent))
        for text in (
                "firefox ughad ani train timing shodha",
                "edge kholo aur monsoon tips search karo",
                "notepad open and write hello and save"):
            assert classify(text) == {
                "intent": "operator_task"}, (intent, text)


def test_classifier_question_shape_still_reaches_model():
    classify = model_classifier(_Adapter("answer"))
    assert classify(
        "notepad kholo to kya hoga, kyun band ho jata hai?"
    ) == {"intent": "answer"}
    classify = model_classifier(_Adapter("status"))
    assert classify("jarvis status kya hai?") == {
        "intent": "status"}


# ---- (2) repair bare exact context line ------------------------

def _propose(tmp_path, name, content, diff):
    # newline="": the stated content is the file, on
    # every host -- Windows text mode would translate
    # LF to CRLF and the proposal would (correctly)
    # preserve CRLF instead of the LF asserted (run52).
    (tmp_path / name).write_text(
        content, encoding="utf-8", newline="")
    return propose_model_patch(
        f"AssertionError in {name}: guard missing",
        source_root=tmp_path,
        model_complete=lambda messages: SimpleNamespace(
            ok=True, provider="nvidia", model="m",
            text=json.dumps(
                {"rationale": "add guard", "diff": diff})),
        target_paths=[name])


def test_repair_bare_context_line_accepted(tmp_path):
    out = _propose(
        tmp_path, "guard.py",
        "def halve(x):\n    return x / 2\n",
        "--- a/guard.py\n+++ b/guard.py\n"
        "@@ -1,2 +1,4 @@\n"
        "def halve(x):\n"
        "-    return x / 2\n"
        "+    if x is None:\n"
        "+        raise ValueError('x required')\n"
        "+    return x / 2")
    assert out.status == "proposed", out.detail
    assert "raise ValueError" in out.proposal.files["guard.py"]


def test_repair_bare_context_only_hunk_accepted(tmp_path):
    # Hunk whose only old line is bare context (seen_old
    # simulation must still place the hunk at old_start).
    out = _propose(
        tmp_path, "top.py",
        "VALUE = 1\nOTHER = 2\n",
        "--- a/top.py\n+++ b/top.py\n"
        "@@ -1,1 +1,2 @@\n"
        "VALUE = 1\n"
        "+EXTRA = 3")
    assert out.status == "proposed", out.detail
    assert out.proposal.files["top.py"] == \
        "VALUE = 1\nEXTRA = 3\nOTHER = 2\n"


def test_repair_bare_nonmatching_line_still_refused(tmp_path):
    out = _propose(
        tmp_path, "guard.py",
        "def halve(x):\n    return x / 2\n",
        "--- a/guard.py\n+++ b/guard.py\n"
        "@@ -1,2 +1,3 @@\n"
        "def invented(x):\n"
        "-    return x / 2\n"
        "+    return x / 3")
    assert out.status == "refused"
    assert "unexpected hunk line" in out.detail


def test_repair_bare_added_line_still_refused(tmp_path):
    # Only context may lose its tag; a bare line that is not
    # the source line at its position cannot smuggle an add.
    out = _propose(
        tmp_path, "guard.py",
        "def halve(x):\n    return x / 2\n",
        "--- a/guard.py\n+++ b/guard.py\n"
        "@@ -1,2 +1,3 @@\n"
        " def halve(x):\n"
        "import os\n"
        "     return x / 2")
    assert out.status == "refused"


# ---- (3) planner decline reason surfaced -----------------------

class _Router:
    def __init__(self, text):
        self.text = text

    def get_available_providers(self):
        return ["nvidia"]

    async def complete(self, prompt, **kwargs):
        return SimpleNamespace(text=self.text)


def test_planner_decline_reason_surfaced():
    text = json.dumps({
        "decline": True,
        "reason": "Missing destination folder for helmet9.md"})
    plan = asyncio.run(GoalPlanner(
        privacy_router=_Router(text)).plan(
            "compare two helmet sizes in brave, not edge, "
            "and save the better fit to helmet9.md"))
    assert plan.source == "none" and plan.steps == []
    assert plan.rationale.startswith("model declined:")
    assert "helmet9.md" in plan.rationale


def test_planner_no_steps_without_decline_stays_generic():
    plan = asyncio.run(GoalPlanner(
        privacy_router=_Router('{"steps": []}')).plan(
            "compare two helmet sizes in brave, not edge, "
            "and save the better fit to helmet9.md"))
    assert plan.source == "none"
    assert "no usable steps" in plan.rationale


def test_planner_instructions_name_file_destination():
    instructions = GoalPlanner._instructions()
    assert "no folder clarification" in instructions
    assert "starting" in instructions

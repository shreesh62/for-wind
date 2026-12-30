"""Prod9-c holdouts (2026-12-30 live free-key audit defects).

Mocked/offline only: no real keys, no network, zero quota.
Live evidence (base fc7d0f02, NVIDIA 12 chat + 1 planner
retest, OpenRouter pinned probe): (1) planner opened brave
for firefox/edge goals and omitted write_file on a save
goal -- instructions listed only brave as a browser token
and never said the save step must be write_file; (2)
repair model emitted "@@ -1,4 @@" twice for a correct
guard fix, refused whole as malformed hunk header; (3)
Hinglish mechanism question "phone charge hote time
garam kyun hota hai, kya ye normal hai?" routed personal
(stored noun + distant wh), so no free model was eligible
and it went unanswered. Fixes are general; holdouts use
unseen wordings.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.conversation.answers import build_answer_messages
from friday.repair.model_lane import propose_model_patch


# ---- (1) planner instructions: named browser + write_file ---

def test_planner_instructions_named_browser_hard_constraint():
    instructions = GoalPlanner._instructions()
    assert "never a different browser" in instructions
    for token in ("brave", "chrome", "edge", "firefox"):
        assert token in instructions
    # Only proven browser lanes are named: a token the
    # parser vocabulary drops would silently lose the step.
    assert " opera" not in instructions.replace(
        "operator", "")
    assert "vivaldi" not in instructions
    assert "never return only the first step" in instructions


def test_planner_instructions_save_goal_ends_write_file():
    instructions = GoalPlanner._instructions()
    assert "must end" in instructions
    assert "write_file step whose target is that" in instructions
    assert "notepad" in instructions
    # Accepted shape is a short label, not invented
    # findings; prohibition words in step text trip the
    # prohibition gate; key target is the chord.
    assert "at most 40 characters" in instructions
    assert "Never mention a prohibition" in instructions
    assert "key step target is the chord" in instructions


# ---- (2) repair hunk header without new side ----------------

def _propose(tmp_path, name, content, diff):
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


def test_repair_hunk_without_new_side_accepted(tmp_path):
    out = _propose(
        tmp_path, "ratio.py",
        "def ratio(a, b):\n    return a / b\n",
        "--- a/ratio.py\n+++ b/ratio.py\n"
        "@@ -1,2 @@\n"
        " def ratio(a, b):\n"
        "-    return a / b\n"
        "+    if b == 0:\n"
        "+        raise ValueError('b must not be zero')\n"
        "+    return a / b")
    assert out.status == "proposed", out.detail
    assert "raise ValueError" in out.proposal.files["ratio.py"]


def test_repair_hunk_without_new_side_midfile(tmp_path):
    # Derived new start must still place a mid-file hunk at
    # its exact context, not at the top of the file.
    out = _propose(
        tmp_path, "mid.py",
        "A = 1\nB = 2\nC = 3\nD = 4\n",
        "--- a/mid.py\n+++ b/mid.py\n"
        "@@ -3,2 @@\n"
        " C = 3\n"
        "-D = 4\n"
        "+D = 40")
    assert out.status == "proposed", out.detail
    assert out.proposal.files["mid.py"] == \
        "A = 1\nB = 2\nC = 3\nD = 40\n"


def test_repair_hunk_wrong_context_still_refused(tmp_path):
    # Missing +start is metadata tolerance only: context
    # that does not match the file at old_start refuses.
    out = _propose(
        tmp_path, "ratio.py",
        "def ratio(a, b):\n    return a / b\n",
        "--- a/ratio.py\n+++ b/ratio.py\n"
        "@@ -1,2 @@\n"
        " def invented(a, b):\n"
        "-    return a / b\n"
        "+    return a / (b or 1)")
    assert out.status == "refused"
    assert "context mismatch" in out.detail


def test_repair_hunk_lying_new_start_still_refused(tmp_path):
    out = _propose(
        tmp_path, "ratio.py",
        "def ratio(a, b):\n    return a / b\n",
        "--- a/ratio.py\n+++ b/ratio.py\n"
        "@@ -1,2 +9,3 @@\n"
        " def ratio(a, b):\n"
        "-    return a / b\n"
        "+    return a / (b or 1)")
    assert out.status == "refused"
    assert "new-start mismatch" in out.detail


# ---- (3) mechanism question stays public ---------------------

def test_mechanism_question_public_unseen():
    for q in (
            "laptop charge hote time fan kyun tez chalta hai, "
            "kya ye normal hai?",
            "email kyun bounce hota hai, kya karu",
            "फोन गरम का होतो, हे सामान्य आहे का?"):
        _msgs, sensitivity, _lang = build_answer_messages(q)
        assert sensitivity == "public", q


def test_stored_fact_beside_mechanism_stays_personal():
    for q in (
            "mera phone number kya hai, kyun nahi batate",
            "exam kab hai, kyun nahi bataya",
            "ghar ka address kya hai, kyun chahiye",
            "salary kitni hai, kyun puch rahe ho",
            "माझा फोन नंबर काय आहे"):
        _msgs, sensitivity, _lang = build_answer_messages(q)
        assert sensitivity == "personal", q

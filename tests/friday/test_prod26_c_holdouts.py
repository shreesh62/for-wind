"""Prod26-c holdouts (planner query quality).

Mocked/offline replay only; live evidence is recorded in
the lane report. Prod25-c live regression: Hinglish typed
query dropped the subject, Marathi-roman catastrophic
destructive misplan (gated in prod25), Marathi-Dev polluted
query "safarchand tapkiri stop clipboard copy" accepted.
Fix: a general search-query quality gate (subject word
must survive, browser-UI pollution and unrequested
settings surface rejected) inside the polluted-plan check,
prompt hardening, and one corrective retry carrying the
exact rejection reason in plan() and replan alike. The
destructive gate stays whole.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner


def _steps_json(steps):
    return json.dumps({"rationale": "plan", "steps": steps})


def _research(browser, query, filename, label="summary"):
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


class _SequenceStub:
    """Returns each reply in turn; records prompts."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    async def complete(self, prompt, *, privacy,
                       capability, system_prompt=None):
        self.prompts.append(prompt)
        reply = self.replies[min(
            len(self.prompts) - 1, len(self.replies) - 1)]
        return SimpleNamespace(text=reply)


def _plan(goal, replies):
    stub = _SequenceStub(replies)
    plan = asyncio.run(
        GoalPlanner(privacy_router=stub).plan(goal))
    return plan, stub


def test_polluted_marathi_dev_query_retried_clean():
    goal = ("क्रोम उघडा, कापलेलं सफरचंद तपकिरी होऊ नये "
            "म्हणून तीन उपाय शोधा आणि सारांश "
            "safarchand-tapkiri.md मध्ये जतन करा")
    bad = _steps_json(_research(
        "chrome", "safarchand tapkiri stop clipboard copy",
        "safarchand-tapkiri.md"))
    good = _steps_json(_research(
        "chrome", "safarchand tapkiri hou naye upay",
        "safarchand-tapkiri.md"))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert "clipboard" in stub.prompts[1]
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "clipboard" not in typed
    assert "safarchand" in typed


def test_polluted_query_declined_after_retry():
    goal = ("क्रोम उघडा, कापलेलं सफरचंद तपकिरी होऊ नये "
            "म्हणून तीन उपाय शोधा आणि सारांश "
            "safarchand-tapkiri.md मध्ये जतन करा")
    bad = _steps_json(_research(
        "chrome", "safarchand tapkiri stop clipboard copy",
        "safarchand-tapkiri.md"))
    plan, stub = _plan(goal, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert plan.needs_model is True
    assert len(stub.prompts) == 2


def test_subject_dropped_hinglish_query_retried():
    goal = ("chrome kholo, kate hue seb ko bhura hone se "
            "rokne ke teen tareeke khojo aur summary "
            "seb-bhura.md mein save karo")
    bad = _steps_json(_research(
        "chrome", "keep fruit fresh longer", "seb-bhura.md"))
    good = _steps_json(_research(
        "chrome", "kate hue seb bhura rokne tareeke",
        "seb-bhura.md"))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    # Either the deterministic mistranslation rescue
    # rewrites the query to goal words in one call, or
    # the quality gate rejects and the retry recovers;
    # both must end with the subject in the query.
    assert len(stub.prompts) in (1, 2)
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "seb" in typed


def test_subject_dropped_english_query_declined():
    goal = ("open edge, compare three ways to keep cut "
            "avocado green longer and save a summary to "
            "avocado-green.md")
    bad = _steps_json(_research(
        "edge", "keep produce fresh longer",
        "avocado-green.md"))
    plan, stub = _plan(goal, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2


def test_destructive_misplan_retried_to_research():
    goal = ("firefox ughad, kapleli keli tapkiri "
            "honyapasun thambavnyache teen upay shodha ani "
            "summary keli-tapkiri.md madhe jatan kara")
    bad = _steps_json([
        {"action": "open", "target": "firefox", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "address bar",
         "text": "about:preferences",
         "expect": "settings"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "settings loaded"},
        {"action": "click",
         "target": "Clear Recent History", "text": "",
         "expect": "dialog"},
        {"action": "click", "target": "Cookies",
         "text": "", "expect": "cookies selected"},
        {"action": "click", "target": "Clear Now",
         "text": "", "expect": "history cleared"},
        {"action": "write_file",
         "target": "keli-tapkiri.md",
         "text": "summary of download stops",
         "expect": "file saved"}])
    good = _steps_json(_research(
        "firefox", "kapleli keli tapkiri thambavnyache",
        "keli-tapkiri.md"))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert not any(
        "clear" in s.target.lower()
        or "preferences" in (s.target + s.text).lower()
        for s in plan.steps)
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "keli" in typed


def test_destructive_misplan_still_declined_twice():
    goal = ("firefox ughad, kapleli keli tapkiri "
            "honyapasun thambavnyache teen upay shodha ani "
            "summary keli-tapkiri.md madhe jatan kara")
    bad = _steps_json([
        {"action": "open", "target": "firefox", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "address bar",
         "text": "about:preferences",
         "expect": "settings"},
        {"action": "click",
         "target": "Clear Recent History", "text": "",
         "expect": "dialog"},
        {"action": "click", "target": "Clear Now",
         "text": "", "expect": "history cleared"},
        {"action": "write_file",
         "target": "keli-tapkiri.md", "text": "summary",
         "expect": "file saved"}])
    plan, stub = _plan(goal, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2


def test_good_shapes_single_call_unchanged():
    cases = [
        ("open brave, compare three ways to stop sliced "
         "pears browning and save a summary to "
         "pear-browning.md", "brave",
         "ways to stop sliced pears from browning",
         "pear-browning.md"),
        ("chrome kholo, kate hue kheere ko zyada din "
         "taaza rakhne ke teen tareeke khojo aur summary "
         "kheera-taaza.md mein save karo", "chrome",
         "kheere ko zyada din taaza rakhne ke",
         "kheera-taaza.md"),
        ("फ़ायरफ़ॉक्स खोलो, कटी नाशपाती भूरी होने से रोकने "
         "के तीन उपाय खोजो और सारांश nashpati-bhuri.md "
         "में सहेजो", "firefox",
         "कटी नाशपाती भूरी होने रोकने उपाय",
         "nashpati-bhuri.md"),
        ("ब्रेव खोलो, कटी हुई गाजर को ज़्यादा दिन ताज़ा "
         "रखने के तीन उपाय खोजो और सारांश "
         "gajar-taaza.md में सहेजो", "brave",
         "kati hui gajar ko zyada din taaza rakhne ke "
         "upay", "gajar-taaza.md"),
    ]
    for goal, browser, query, filename in cases:
        plan, stub = _plan(goal, [_steps_json(_research(
            browser, query, filename))])
        assert plan.source == "model", (goal, plan.rationale)
        assert len(stub.prompts) == 1, goal


def test_ui_topic_goal_query_kept():
    # Clipboard/copy IS the topic here; the goal mentions
    # it, so the pollution gate must not fire.
    goal = ("open chrome, compare three ways to copy "
            "text to the clipboard on windows and save a "
            "summary to clipboard-copy.md")
    plan, stub = _plan(goal, [_steps_json(_research(
        "chrome", "copy text clipboard windows",
        "clipboard-copy.md"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_requested_settings_surface_kept():
    goal = ("in firefox, clear recent history and "
            "cookies and save a note to cleared.md")
    steps = [
        {"action": "open", "target": "firefox", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "address bar",
         "text": "about:preferences",
         "expect": "settings"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "settings loaded"},
        {"action": "click",
         "target": "Clear Recent History", "text": "",
         "expect": "dialog"},
        {"action": "click", "target": "Clear Now",
         "text": "", "expect": "history cleared"},
        {"action": "write_file", "target": "cleared.md",
         "text": "history cleared",
         "expect": "file saved"}]
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_replan_polluted_query_retried():
    goal = ("open brave, compare three ways to stop "
            "sliced pears browning and save a summary to "
            "pear-browning.md")
    bad = _steps_json(_research(
        "brave", "pears browning clipboard copy",
        "pear-browning.md"))
    good = _steps_json(_research(
        "brave", "sliced pears browning",
        "pear-browning.md"))
    stub = _SequenceStub([bad, good])
    obs = SimpleNamespace(
        source="screen", title="Brave", url="",
        elements=[], text="", truncated=False)
    steps = GoalPlanner(
        privacy_router=stub).replan_steps(goal, obs)
    assert len(stub.prompts) == 2
    typed = [s.text for s in steps if s.action == "type"]
    assert typed and "clipboard" not in typed[0]


def test_missing_save_file_retried():
    goal = ("open brave, compare three ways to stop "
            "sliced pears browning and save a summary to "
            "pear-browning.md")
    bad_steps = _research(
        "brave", "sliced pears browning",
        "pear-browning.md")[:-1]
    good = _steps_json(_research(
        "brave", "sliced pears browning",
        "pear-browning.md"))
    plan, stub = _plan(
        goal, [_steps_json(bad_steps), good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert plan.steps[-1].action == "write_file"
    assert plan.steps[-1].target == "pear-browning.md"

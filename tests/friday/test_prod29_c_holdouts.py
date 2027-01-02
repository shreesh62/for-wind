# -*- coding: utf-8 -*-
"""Prod29-c holdouts (planner exactness, live).

Mocked/offline replay only; live evidence is recorded in
the lane report. Live defects (NVIDIA lightning, thinking
off per router budget): round 1 a Marathi-roman draw typed
the whole instruction clause "Kunal la 'udya sakali 7 la
ground var ye' asa message pathav" into the message box
and the quoted-message substring gate passed it; the
grounded replan draw typed "Kunal la 'udya ... ye'" the
same way. A Hinglish query trailed the search verb
("...safed tareeke dhundho") and a Marathi-roman query
trailed the conjunction ("...upay aani"); only the
Devanagari clause-edge gate existed, and it sat after the
verbatim-substring pass. Fixes are general: the quoted
body must equal a message-target type step (copied quote
marks stripped), and roman instruction/conjunction query
edges are clause leakage checked before the substring
pass. Destructive gate untouched.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner


def _steps_json(steps):
    return json.dumps({"rationale": "plan", "steps": steps})


def _send(recipient, message):
    return [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram open"},
        {"action": "type", "target": "search box",
         "text": recipient, "expect": "chat appears"},
        {"action": "click",
         "target": f"{recipient} profile", "text": "",
         "expect": "chat opened"},
        {"action": "type", "target": "message input",
         "text": message, "expect": "message typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"},
    ]


class _SequenceStub:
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


GOAL = ("instagram ughad, Kunal la 'udya sakali 7 la "
        "ground var ye' asa message pathav")
EXACT = "udya sakali 7 la ground var ye"


def test_instruction_wrapper_message_retried_exact():
    bad = _steps_json(_send(
        "Kunal",
        "Kunal la 'udya sakali 7 la ground var ye' "
        "asa message pathav"))
    good = _steps_json(_send("Kunal", EXACT))
    plan, stub = _plan(GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    typed = [s.text for s in plan.steps
             if s.action == "type"]
    assert EXACT in typed


def test_prefixed_message_declined_twice():
    bad = _steps_json(_send(
        "Kunal", f"Kunal la '{EXACT}'"))
    plan, stub = _plan(GOAL, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2
    assert "word for word" in plan.rationale


def test_exact_message_in_search_box_only_retried():
    steps = _send("Kunal", "come tomorrow morning")
    steps[1] = {"action": "type", "target": "search box",
                "text": EXACT, "expect": "chat appears"}
    bad = _steps_json(steps)
    good = _steps_json(_send("Kunal", EXACT))
    plan, stub = _plan(GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_copied_quote_marks_still_exact():
    cases = [
        (GOAL, "Kunal", f"'{EXACT}'"),
        ("instagram kholo, Meera ko 'kal subah library "
         "chalte hain' message bhejo", "Meera",
         "kal subah library chalte hain"),
        ('open instagram, message Aarav "practice at 6 '
         'today"', "Aarav", "practice at 6 today"),
    ]
    for goal, recipient, message in cases:
        plan, stub = _plan(goal, [_steps_json(
            _send(recipient, message))])
        assert plan.source == "model", (
            goal, plan.rationale)
        assert len(stub.prompts) == 1, goal


def _research(browser, query, filename):
    return [
        {"action": "open", "target": browser, "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": query, "expect": "query typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "read", "target": "results",
         "text": "", "expect": "tips visible"},
        {"action": "write_file", "target": filename,
         "text": "summary", "expect": "file saved"},
    ]


HINGLISH_GOAL = (
    "chrome kholo, kata hua seb zyada der safed rakhne "
    "ke teen tareeke dhundho aur summary seb-safed.md "
    "mein save karo")
MARATHI_GOAL = (
    "brave ughad, kapleli mirchi jast divas taazi "
    "thevnyache teen upay shodha aani summary "
    "mirchi-taazi.md madhe save kara")


def test_trailing_search_verb_query_retried_clean():
    bad = _steps_json(_research(
        "chrome", "kata hua seb der safed tareeke dhundho",
        "seb-safed.md"))
    good = _steps_json(_research(
        "chrome",
        "kata hua seb zyada der safed rakhne ke tareeke",
        "seb-safed.md"))
    plan, stub = _plan(HINGLISH_GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "dhundho" not in typed


def test_trailing_conjunction_query_retried_clean():
    bad = _steps_json(_research(
        "brave",
        "kapleli mirchi jast divas taazi thevnyache "
        "upay aani",
        "mirchi-taazi.md"))
    good = _steps_json(_research(
        "brave",
        "kapleli mirchi jast divas taazi thevnyache upay",
        "mirchi-taazi.md"))
    plan, stub = _plan(MARATHI_GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_leading_open_verb_roman_query_retried():
    bad = _steps_json(_research(
        "brave",
        "ughad kapleli mirchi jast divas taazi "
        "thevnyache upay",
        "mirchi-taazi.md"))
    good = _steps_json(_research(
        "brave",
        "kapleli mirchi jast divas taazi thevnyache upay",
        "mirchi-taazi.md"))
    plan, stub = _plan(MARATHI_GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_clean_roman_query_single_call():
    plan, stub = _plan(HINGLISH_GOAL, [_steps_json(
        _research(
            "chrome",
            "kata hua seb zyada der safed rakhne ke "
            "tareeke",
            "seb-safed.md"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_searched_but_unselected_recipient_retried():
    goal = ("instagram kholo, Neha ko 'kal dopahar 2 "
            "baje notes le aana' message bhejo")
    bad_steps = [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram open"},
        {"action": "type", "target": "search box",
         "text": "Neha", "expect": "results"},
        {"action": "key", "target": "down", "text": "",
         "expect": "highlighted"},
        {"action": "click", "target": "message button",
         "text": "", "expect": "chat opened"},
        {"action": "type", "target": "message input",
         "text": "kal dopahar 2 baje notes le aana",
         "expect": "typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "sent"},
    ]
    plan, stub = _plan(goal, [
        _steps_json(bad_steps),
        _steps_json(_send(
            "Neha", "kal dopahar 2 baje notes le aana"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    clicks = [s.target for s in plan.steps
              if s.action == "click"]
    assert any("Neha" in c for c in clicks)


def test_substituted_app_retried_named_app():
    goal = ("instagram ughad, Priya la 'aaj ratri 9 la "
            "call kar' asa message pathav")
    bad_steps = _send("Priya", "aaj ratri 9 la call kar")
    bad_steps[0] = {"action": "open", "target": "whatsapp",
                    "text": "", "expect": "whatsapp open"}
    plan, stub = _plan(goal, [
        _steps_json(bad_steps),
        _steps_json(_send(
            "Priya", "aaj ratri 9 la call kar"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert plan.steps[0].target == "instagram"


def test_app_as_research_topic_exempt():
    goal = ("open chrome, find three whatsapp privacy "
            "tips and save a summary to wa-privacy.md")
    plan, stub = _plan(goal, [_steps_json(_research(
        "chrome", "whatsapp privacy tips",
        "wa-privacy.md"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_message_typed_into_search_box_declined():
    goal = ("इन्स्टाग्राम उघड, मीराला 'आज दुपारी "
            "जेवायला ये' असा संदेश पाठव")
    bad_steps = [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram open"},
        {"action": "type", "target": "search box",
         "text": "आज दुपारी जेवायला ये",
         "expect": "results"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "searched"},
    ]
    plan, stub = _plan(goal, [_steps_json(bad_steps)] * 2)
    assert plan.source != "model"
    assert plan.steps == []
    assert "unproven chat" in plan.rationale


def test_devanagari_recipient_unselected_retried():
    goal = ("इन्स्टाग्राम उघड, साराला 'आज रात्री "
            "जेवणाला ये' असा संदेश पाठव")
    bad_steps = [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram open"},
        {"action": "type", "target": "search box",
         "text": "आज रात्री जेवणाला ये",
         "expect": "results"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "searched"},
        {"action": "read", "target": "recipient name",
         "text": "", "expect": "name visible"},
        {"action": "type", "target": "message input",
         "text": "आज रात्री जेवणाला ये",
         "expect": "typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "sent"},
    ]
    good_steps = _send("Sara", "आज रात्री जेवणाला ये")
    plan, stub = _plan(goal, [
        _steps_json(bad_steps), _steps_json(good_steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_devanagari_recipient_selected_single_call():
    goal = ("इन्स्टाग्राम उघड, स्नेहाला 'आज संध्याकाळी "
            "घरी ये' असा संदेश पाठव")
    plan, stub = _plan(goal, [_steps_json(
        _send("Sneha", "आज संध्याकाळी घरी ये"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1

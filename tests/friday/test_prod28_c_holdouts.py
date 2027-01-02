"""Prod28-c holdouts (quoted-message exactness, live).

Mocked/offline replay only; live evidence is recorded in
the lane report. Live defect: two Marathi-roman draws
typed "4th class" for the quoted message 'udya dupari
4 la class la ye' and were accepted; the recipient
would receive a paraphrase the user never wrote. Fix is
general: a quoted span in a send goal is dictation and
some type step must carry it word for word (whitespace/
case normalised), in plan() and replan alike, with the
retry feedback and system prompt saying so. Quoted
app/filename spans and open/search-governed spans stay
exempt; unquoted send goals are untouched.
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


GOAL = ("instagram ughad, Sneha la 'udya dupari 4 la "
        "class la ye' asa message pathav")
EXACT = "udya dupari 4 la class la ye"


def test_paraphrased_quoted_message_retried_exact():
    bad = _steps_json(_send("Sneha", "4th class"))
    good = _steps_json(_send("Sneha", EXACT))
    plan, stub = _plan(GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert EXACT in stub.prompts[1]
    typed = [s.text for s in plan.steps
             if s.action == "type"]
    assert EXACT in typed


def test_paraphrased_quoted_message_declined_twice():
    bad = _steps_json(_send("Sneha", "4th class"))
    plan, stub = _plan(GOAL, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2
    assert "word for word" in plan.rationale


def test_exact_quoted_message_single_call():
    cases = [
        (GOAL, "Sneha", EXACT),
        ("instagram kholo, Meera ko 'kal subah library "
         "chalte hain' message bhejo", "Meera",
         "kal subah library chalte hain"),
        ('open instagram, message Aarav "practice at 6 '
         'today"', "Aarav", "practice at 6 today"),
        # Case/whitespace drift is still the same words.
        (GOAL, "Sneha", "Udya  dupari 4 la class la ye"),
    ]
    for goal, recipient, message in cases:
        plan, stub = _plan(goal, [_steps_json(
            _send(recipient, message))])
        assert plan.source == "model", (
            goal, plan.rationale)
        assert len(stub.prompts) == 1, goal


def test_translated_quoted_message_retried():
    goal = ("instagram kholo, Meera ko 'kal subah "
            "library chalte hain' message bhejo")
    bad = _steps_json(_send(
        "Meera", "let us go to the library tomorrow"))
    good = _steps_json(_send(
        "Meera", "kal subah library chalte hain"))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_quoted_app_span_exempt():
    # A quoted app name governed by open is not the body;
    # only the message span must be typed verbatim.
    goal = ("open 'instagram', message Aarav "
            "'practice at 6 today'")
    plan, stub = _plan(goal, [_steps_json(
        _send("Aarav", "practice at 6 today"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_unquoted_send_goal_untouched():
    goal = "instagram kholo, Meera ko message bhejo ki kal library chalte hain"
    plan, stub = _plan(goal, [_steps_json(_send(
        "Meera", "kal library chalte hain"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_quoted_search_goal_untouched():
    # No send verb: a quoted search phrase is a topic,
    # the query-quality gate owns it, not this fence.
    goal = ("open edge, search 'cut avocado browning' "
            "and save a summary to avocado-brown.md")
    steps = [
        {"action": "open", "target": "edge", "text": "",
         "expect": "edge open"},
        {"action": "type", "target": "search box",
         "text": "avocado browning longer",
         "expect": "results"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "loaded"},
        {"action": "read", "target": "results",
         "text": "", "expect": "tips visible"},
        {"action": "write_file",
         "target": "avocado-brown.md",
         "text": "avocado brown",
         "expect": "file saved"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1



def test_typed_but_unsent_retried_sent():
    # Live prod28-c round 4: exact message typed, plan
    # stopped before any send action, accepted.
    bad_steps = _send("Sneha", EXACT)[:-1]
    bad = _steps_json(bad_steps)
    good = _steps_json(_send("Sneha", EXACT))
    plan, stub = _plan(GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert plan.steps[-1].action == "key"


def test_typed_but_unsent_declined_twice():
    bad = _steps_json(_send("Sneha", EXACT)[:-1])
    plan, stub = _plan(GOAL, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert "never sends" in plan.rationale


def test_send_click_completes_send():
    steps = _send("Sneha", EXACT)[:-1] + [
        {"action": "click", "target": "send button",
         "text": "", "expect": "message sent"}]
    plan, stub = _plan(GOAL, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def _research(browser, query, filename):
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
         "text": "summary", "expect": "file saved"},
    ]


HINDI_GOAL = ("क्रोम खोलो, कटे हुए प्याज को ज़्यादा दिन "
              "ताज़ा रखने के तीन तरीके खोजो और सारांश "
              "pyaaz-taaza.md में सहेजो")
MARATHI_DEV_GOAL = ("फायरफॉक्स उघड, कापलेली भेंडी जास्त "
                    "दिवस ताजी ठेवण्याचे तीन उपाय शोधा "
                    "आणि सारांश bhendi-taaza.md मध्ये "
                    "जतन करा")


def test_trailing_save_verb_query_retried_clean():
    # Live prod28-c: query ended in सहेजो (save it).
    bad = _steps_json(_research(
        "chrome", "कटे हुए प्याज ज़्यादा दिन ताज़ा रखने सहेजो",
        "pyaaz-taaza.md"))
    good = _steps_json(_research(
        "chrome", "कटे हुए प्याज ज्यादा दिन ताजा रखने के तरीके",
        "pyaaz-taaza.md"))
    plan, stub = _plan(HINDI_GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "सहेजो" not in typed


def test_leading_open_verb_query_retried_clean():
    # Live prod28-c: query started with उघड (open).
    bad = _steps_json(_research(
        "firefox", "उघड कापलेली भेंडी जास्त दिवस ताजी ठेवण्याचे",
        "bhendi-taaza.md"))
    good = _steps_json(_research(
        "firefox", "कापलेली भेंडी जास्त दिवस ताजी ठेवण्याचे उपाय",
        "bhendi-taaza.md"))
    plan, stub = _plan(MARATHI_DEV_GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_clean_devanagari_query_single_call():
    plan, stub = _plan(HINDI_GOAL, [_steps_json(
        _research(
            "chrome",
            "कटे हुए प्याज ज्यादा दिन ताजा रखने के तरीके",
            "pyaaz-taaza.md"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1



EN_GOAL = ("open edge, find three ways to keep cut "
           "avocado from browning longer and save a "
           "summary to avocado-brown.md")


def test_unsubmitted_address_query_repaired():
    # Live prod28-c round 5: query typed into the
    # address bar, then read/write with no submit.
    bad_steps = [
        {"action": "open", "target": "edge", "text": "",
         "expect": "edge open"},
        {"action": "type", "target": "address bar",
         "text": "ways to keep cut avocado from browning",
         "expect": "query typed"},
        {"action": "read", "target": "results",
         "text": "", "expect": "tips visible"},
        {"action": "write_file",
         "target": "avocado-brown.md",
         "text": "avocado brown",
         "expect": "file saved"},
    ]
    plan, stub = _plan(EN_GOAL, [_steps_json(bad_steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1
    actions = [s.action for s in plan.steps]
    assert actions == ["open", "type", "key", "read",
                       "write_file"], actions


def test_unsubmitted_query_write_repaired():
    # Suite65 reconciliation: query -> write_file in a
    # research goal is repaired by inserting submit +
    # read (the ordered end state completed), not
    # accepted as-is and not declined whole. The
    # unsubmitted gate still declines shapes the repair
    # does not cover (see suite65-fix-a holdouts:
    # search-then-read with a step between).
    bad_steps = [
        {"action": "open", "target": "edge", "text": "",
         "expect": "edge open"},
        {"action": "type", "target": "search box",
         "text": "keep cut avocado from browning longer",
         "expect": "query typed"},
        {"action": "write_file",
         "target": "avocado-brown.md",
         "text": "avocado brown",
         "expect": "file saved"},
    ]
    plan, stub = _plan(EN_GOAL, [_steps_json(bad_steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1
    actions = [s.action for s in plan.steps]
    assert actions == ["open", "type", "key", "read",
                       "write_file"], actions

"""Prod27-c holdouts (planner quality, multi-round live).

Mocked/offline replay only; live evidence is recorded in
the lane report. Three live defects from 3 rounds x 5
EN/Hinglish/Hindi-Dev/Marathi-roman/Marathi-Dev goals:

- Marathi-roman research draw dropped the subject
  (kakdi) and searched "taazi thevnyache teen upay
  browser tabs fresh"; purpose words shared with the
  goal grounded it past the prod26-c query gate.
- Both accepted send plans ended with an invented
  write_file (instagram_message.txt) the goal never
  named; the retry feedback's unconditional write_file
  clause taught the draw to add one.
- An EN instagram draw typed and sent the message
  without ever locating the named recipient; the send
  would land in whatever chat was open.

Fixes are general: purpose/state/verb words never count
as subject preservation, an unrequested write_file is
rejected, a send plan must locate its named recipient,
and the retry feedback's file clause is conditional.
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


def _send(recipient, message, extra_file=False):
    steps = [
        {"action": "open", "target": "brave", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": f"{recipient} instagram profile",
         "expect": "profile visible"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "click",
         "target": f"{recipient} profile", "text": "",
         "expect": "profile opened"},
        {"action": "click", "target": "message button",
         "text": "", "expect": "chat opened"},
        {"action": "type", "target": "message input",
         "text": message, "expect": "message typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"},
    ]
    if extra_file:
        steps.append(
            {"action": "write_file",
             "target": "instagram_message.txt",
             "text": f"sent to {recipient}",
             "expect": "file saved"})
    return steps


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


KAKDI_GOAL = (
    "firefox ughad, kapleli kakdi jast divas taazi "
    "thevnyache teen upay shodha ani summary "
    "kakdi-taaza.md madhe jatan kara")


def test_purpose_only_query_retried_with_subject():
    bad = _steps_json(_research(
        "firefox",
        "taazi thevnyache teen upay browser tabs fresh",
        "kakdi-taaza.md"))
    good = _steps_json(_research(
        "firefox", "kapleli kakdi taazi thevnyache upay",
        "kakdi-taaza.md"))
    plan, stub = _plan(KAKDI_GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "kakdi" in typed
    assert "tabs" not in typed


def test_purpose_only_query_declined_after_retry():
    bad = _steps_json(_research(
        "firefox",
        "taazi thevnyache teen upay browser tabs fresh",
        "kakdi-taaza.md"))
    plan, stub = _plan(KAKDI_GOAL, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2


def test_subject_plus_purpose_query_single_call():
    # Purpose words beside the subject are fine; they
    # just cannot ground the query alone.
    cases = [
        (KAKDI_GOAL, "firefox",
         "kapleli kakdi taazi thevnyache upay",
         "kakdi-taaza.md"),
        ("chrome kholo, kate hue ananas ko zyada din "
         "taaza rakhne ke teen tareeke khojo aur summary "
         "ananas-taaza.md mein save karo", "chrome",
         "kate hue ananas taaza rakhne ke tareeke",
         "ananas-taaza.md"),
        ("open edge, compare three ways to keep cut "
         "celery crisp longer and save a summary to "
         "celery-crisp.md", "edge",
         "cut celery crisp longer", "celery-crisp.md"),
    ]
    for goal, browser, query, filename in cases:
        plan, stub = _plan(goal, [_steps_json(_research(
            browser, query, filename))])
        assert plan.source == "model", (goal, plan.rationale)
        assert len(stub.prompts) == 1, goal


def test_send_invented_write_file_retried_clean():
    goal = ("instagram kholo, Kabir ko 'kal match "
            "dekhne chalte hain' message bhejo")
    bad = _steps_json(_send(
        "Kabir", "kal match dekhne chalte hain",
        extra_file=True))
    good = _steps_json(_send(
        "Kabir", "kal match dekhne chalte hain"))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert plan.toggle == "messaging"
    assert len(stub.prompts) == 2
    assert "no write_file" in stub.prompts[1]
    assert not any(s.action == "write_file"
                   for s in plan.steps)


def test_send_invented_write_file_declined_twice():
    goal = ("instagram ughad, Yojit la 'udya sakali 7 "
            "la bhetu' asa message pathav")
    bad = _steps_json(_send(
        "Yojit", "udya sakali 7 la bhetu",
        extra_file=True))
    plan, stub = _plan(goal, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2


def test_recipient_less_send_retried_located():
    goal = "open instagram, message Aarav 'practice at 6 today'"
    bad = _steps_json([
        {"action": "open", "target": "brave", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": "instagram", "expect": "results"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "loaded"},
        {"action": "type", "target": "message input",
         "text": "practice at 6 today",
         "expect": "typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"}])
    good = _steps_json(_send("Aarav", "practice at 6 today"))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert "Aarav" in stub.prompts[1]
    surfaces = " ".join(
        f"{s.target} {s.text} {s.expect}"
        for s in plan.steps)
    assert "Aarav" in surfaces


def test_recipient_less_send_declined_twice():
    goal = "open instagram, message Aarav 'practice at 6 today'"
    bad = _steps_json([
        {"action": "open", "target": "brave", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": "instagram", "expect": "results"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "loaded"},
        {"action": "type", "target": "message input",
         "text": "practice at 6 today",
         "expect": "typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"}])
    plan, stub = _plan(goal, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2


def test_located_send_single_call_unchanged():
    goal = ("instagram ughad, Yojit la 'udya sakali 7 "
            "la bhetu' asa message pathav")
    plan, stub = _plan(goal, [_steps_json(_send(
        "Yojit", "udya sakali 7 la bhetu"))])
    assert plan.source == "model", plan.rationale
    assert plan.toggle == "messaging"
    assert len(stub.prompts) == 1


def test_requested_save_file_kept():
    # A named save file still ends the research plan in
    # one call; the retry feedback names the file.
    goal = ("open brave, compare three ways to stop "
            "sliced mushrooms turning slimy in the fridge "
            "and save a summary to mushroom-slimy.md")
    bad = _steps_json(_research(
        "brave", "mushrooms slimy clipboard copy",
        "mushroom-slimy.md"))
    good = _steps_json(_research(
        "brave", "sliced mushrooms turning slimy fridge",
        "mushroom-slimy.md"))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert "exact filename" in stub.prompts[1]
    assert plan.steps[-1].action == "write_file"
    assert plan.steps[-1].target == "mushroom-slimy.md"


def test_invented_login_typing_retried_clean():
    goal = ("instagram kholo, Kabir ko 'kal match "
            "dekhne chalte hain' message bhejo")
    bad_steps = _send(
        "Kabir", "kal match dekhne chalte hain")
    bad_steps[3:3] = [
        {"action": "type", "target": "username field",
         "text": "your_username", "expect": "entered"},
        {"action": "type", "target": "password field",
         "text": "your_password", "expect": "entered"}]
    good = _steps_json(_send(
        "Kabir", "kal match dekhne chalte hain"))
    plan, stub = _plan(goal, [_steps_json(bad_steps), good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert not any(
        "password" in s.target.lower()
        or "your_" in s.text.lower()
        for s in plan.steps)


def test_invented_login_typing_declined_twice():
    goal = "open instagram, message Aarav 'practice at 6 today'"
    bad_steps = _send("Aarav", "practice at 6 today")
    bad_steps[3:3] = [
        {"action": "type", "target": "password field",
         "text": "your_password", "expect": "entered"}]
    bad = _steps_json(bad_steps)
    plan, stub = _plan(goal, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2


def test_open_instagram_send_plan_single_call():
    # Live prod27-c: "open instagram" was dropped by the
    # open-target allowlist and the partial-plan fence
    # rejected the whole (otherwise correct) send plan
    # on every draw.
    goal = "open instagram, message Aarav 'practice at 6 today'"
    steps = [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram app open"},
        {"action": "read", "target": "search or chat list",
         "text": "", "expect": "chat list visible"},
        {"action": "type", "target": "search box",
         "text": "Aarav", "expect": "Aarav chat appears"},
        {"action": "click", "target": "Aarav profile",
         "text": "", "expect": "chat opened"},
        {"action": "type", "target": "message input",
         "text": "practice at 6 today",
         "expect": "message typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"}]
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert plan.toggle == "messaging"
    assert len(stub.prompts) == 1
    assert plan.steps[0].action == "open"
    assert plan.steps[0].target == "instagram"

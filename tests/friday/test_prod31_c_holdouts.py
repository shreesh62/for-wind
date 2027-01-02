"""Prod31-c holdouts (planner strict-usable, live).

Mocked/offline replay only; live evidence is in the lane
report. Live defects (NVIDIA lightning, thinking off via
router budget, actual OpenAIAdapter payload/parse with a
surrogate-header transport): a Marathi-roman send draw
typed the recipient name into the search box, read the
live suggestions, clicked the recipient and sent --
declined twice by the search-unsubmitted gate, although
reading suggestions before selecting one is the ordinary
recipient/media flow. A Hindi-Dev send draw searched the
recipient, pressed enter and typed the message with no
selection click, and passed: a short name search counted
as selecting a chat for Devanagari recipients while the
roman branch already required a click. Spotify was the
one mapped app with no Devanagari alias, so a
स्पॉटिफ़ाई खोलो order planned open youtube and passed
the named-app gate. A later Marathi-Dev draw searched
and clicked "Pruthinkar profile" for प्रियांकाला -- a
different person -- and the shape-only recipient fence
waved it through. Fixes are general: a search read is
provisional until a submit/selection follows (writing
before any submit still declines at once), Devanagari
recipients need a selection click or to-field like roman
ones and that click must transliteration-match the named
recipient, and the Hindi/Marathi Spotify spellings join
the named-app map. Destructive/query gates untouched.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner


def _steps_json(steps):
    return json.dumps({"rationale": "plan", "steps": steps},
                      ensure_ascii=False)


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


def _send_search_read_click(recipient, message, app="instagram"):
    return [
        {"action": "open", "target": app, "text": "",
         "expect": "app open"},
        {"action": "type", "target": "search box",
         "text": recipient, "expect": "suggestions appear"},
        {"action": "read", "target": "results", "text": "",
         "expect": "recipient visible"},
        {"action": "click", "target": recipient, "text": "",
         "expect": "chat opens"},
        {"action": "type", "target": "message input",
         "text": message, "expect": "message typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"},
    ]


# ---- (1) search -> read suggestions -> select -----------

def test_recipient_suggestions_read_then_click_single_call():
    goal = ("whatsapp ughad, Tanvi la 'udya library madhe "
            "bhetu' asa sandesh pathav")
    plan, stub = _plan(goal, [_steps_json(
        _send_search_read_click(
            "Tanvi", "udya library madhe bhetu", "whatsapp"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_research_read_then_click_result_single_call():
    goal = ("open chrome, find three ways to keep cut "
            "onion from smelling in the fridge and save a "
            "summary to onion-smell.md")
    steps = [
        {"action": "open", "target": "chrome", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": "cut onion smell fridge ways",
         "expect": "suggestions appear"},
        {"action": "read", "target": "results", "text": "",
         "expect": "suggestions visible"},
        {"action": "click", "target": "first result",
         "text": "", "expect": "article opens"},
        {"action": "read", "target": "article", "text": "",
         "expect": "tips visible"},
        {"action": "write_file", "target": "onion-smell.md",
         "text": "onion smell", "expect": "file saved"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_search_read_write_repaired_with_submit():
    # The normalise repair inserts the missing enter
    # before the read; the provisional-read change must
    # not weaken that into accepting the raw shape.
    goal = ("open edge, find three ways to keep cut "
            "papaya fresh longer and save a summary to "
            "papaya-fresh.md")
    steps = [
        {"action": "open", "target": "edge", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": "keep cut papaya fresh longer",
         "expect": "query typed"},
        {"action": "read", "target": "results", "text": "",
         "expect": "tips visible"},
        {"action": "write_file", "target": "papaya-fresh.md",
         "text": "papaya fresh", "expect": "file saved"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1
    assert [s.action for s in plan.steps] == [
        "open", "type", "key", "read", "write_file"]


def test_search_screenshot_read_write_declined():
    # A step between type and read is outside the
    # normalise repair, so the unsubmitted gate itself
    # must still decline findings from results that
    # never loaded.
    goal = ("open chrome, find three ways to stop "
            "window condensation in winter and save a "
            "summary to window-condensation.md")
    steps = [
        {"action": "open", "target": "chrome", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": "stop window condensation winter",
         "expect": "query typed"},
        {"action": "screenshot", "target": "screen",
         "text": "", "expect": "shot taken"},
        {"action": "read", "target": "results", "text": "",
         "expect": "tips visible"},
        {"action": "write_file",
         "target": "window-condensation.md",
         "text": "window condensation",
         "expect": "file saved"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)] * 2)
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2
    assert "never submits" in plan.rationale


# ---- (2) Devanagari recipient must be selected ----------

def test_devanagari_search_enter_no_click_retried():
    goal = ("इन्स्टाग्राम खोलो, कबीर को 'आज शाम को "
            "मैदान पर आना' संदेश भेजो")
    bad = [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram open"},
        {"action": "type", "target": "search box",
         "text": "Kabir", "expect": "results appear"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "type", "target": "message input",
         "text": "आज शाम को मैदान पर आना",
         "expect": "message typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"},
    ]
    good = _send_search_read_click(
        "Kabir", "आज शाम को मैदान पर आना")
    plan, stub = _plan(goal, [
        _steps_json(bad), _steps_json(good)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert any(s.action == "click" for s in plan.steps)


def test_devanagari_search_read_click_single_call():
    goal = ("व्हॉट्सअॅप उघड, गौरीला 'उद्या सकाळी "
            "फिरायला जाऊ' असा संदेश पाठव")
    plan, stub = _plan(goal, [_steps_json(
        _send_search_read_click(
            "Gauri", "उद्या सकाळी फिरायला जाऊ",
            "whatsapp"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_devanagari_generic_click_still_declined():
    goal = ("इन्स्टाग्राम उघड, रोहितला 'आज रात्री "
            "जेवायला ये' असा संदेश पाठव")
    steps = [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram open"},
        {"action": "type", "target": "search box",
         "text": "Rohit", "expect": "results appear"},
        {"action": "click", "target": "message button",
         "text": "", "expect": "chat opens"},
        {"action": "type", "target": "message input",
         "text": "आज रात्री जेवायला ये",
         "expect": "message typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)] * 2)
    assert plan.source != "model"
    assert plan.steps == []
    assert "unproven chat" in plan.rationale


def test_devanagari_wrong_person_click_retried():
    # Live shape: the draw searched and clicked an
    # invented roman name that is not the recipient.
    goal = ("इन्स्टाग्राम उघड, प्रियांकाला 'उद्या "
            "कॉलेजला लवकर ये' असा संदेश पाठव")
    bad = _send_search_read_click(
        "Pruthinkar", "उद्या कॉलेजला लवकर ये")
    good = _send_search_read_click(
        "Priyanka", "उद्या कॉलेजला लवकर ये")
    plan, stub = _plan(goal, [
        _steps_json(bad), _steps_json(good)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    clicks = [s.target for s in plan.steps
              if s.action == "click"]
    assert clicks == ["Priyanka"]


def test_devanagari_wrong_person_declined_twice():
    goal = ("व्हाट्सएप खोलो, अर्जुन को 'कल सुबह "
            "जल्दी उठना' संदेश भेजो")
    bad = _send_search_read_click(
        "Rohan", "कल सुबह जल्दी उठना", "whatsapp")
    plan, stub = _plan(goal, [_steps_json(bad)] * 2)
    assert plan.source != "model"
    assert plan.steps == []
    assert "unproven chat" in plan.rationale


def test_devanagari_transliterated_clicks_single_call():
    cases = [
        ("इन्स्टाग्राम खोलो, कबीर को 'आज शाम को आना' "
         "संदेश भेजो", "Kabeer", "आज शाम को आना",
         "instagram"),
        ("व्हॉट्सअॅप उघड, गौरीला 'उद्या फिरायला जाऊ' "
         "असा संदेश पाठव", "Gauri profile",
         "उद्या फिरायला जाऊ", "whatsapp"),
        ("इन्स्टाग्राम उघड, ऐश्वर्याला 'आज घरी ये' "
         "असा संदेश पाठव", "Aishwarya", "आज घरी ये",
         "instagram"),
        ("व्हॉट्सअॅप उघड, स्नेहाला 'उद्या लवकर ये' "
         "असा संदेश पाठव", "Sneha chat", "उद्या लवकर ये",
         "whatsapp"),
    ]
    for goal, click, message, app in cases:
        steps = _send_search_read_click(click, message, app)
        plan, stub = _plan(goal, [_steps_json(steps)])
        assert plan.source == "model", (goal, plan.rationale)
        assert len(stub.prompts) == 1, goal


def test_devanagari_name_click_single_call():
    goal = ("व्हॉट्सअॅप उघड, प्रियांकाला 'उद्या "
            "लवकर ये' असा संदेश पाठव")
    steps = _send_search_read_click(
        "प्रियांक", "उद्या लवकर ये", "whatsapp")
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


# ---- (3) Devanagari Spotify named-app order -------------

def _media(app, query):
    return [
        {"action": "open", "target": app, "text": "",
         "expect": "app open"},
        {"action": "type", "target": "search box",
         "text": query, "expect": "results appear"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "click", "target": "first result",
         "text": "", "expect": "playback started"},
    ]


def test_hindi_spotify_substitution_retried():
    goal = ("स्पॉटिफ़ाई खोलो, 'भजन संग्रह' खोजो और "
            "पहला गाना चलाओ")
    plan, stub = _plan(goal, [
        _steps_json(_media("youtube", "भजन संग्रह")),
        _steps_json(_media("spotify", "भजन संग्रह"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert plan.steps[0].target == "spotify"


def test_marathi_spotify_spelling_substitution_declined():
    goal = ("स्पॉटिफाय उघड, 'नाट्यगीत संग्रह' शोधा आणि "
            "पहिलं गाणं चालवा")
    plan, stub = _plan(goal, [
        _steps_json(_media("youtube", "नाट्यगीत संग्रह"))] * 2)
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2


def test_devanagari_spotify_correct_single_call():
    goal = ("स्पॉटिफाई खोलो, 'सूफी गीत' खोजो और "
            "पहला गाना चलाओ")
    plan, stub = _plan(goal, [
        _steps_json(_media("spotify", "सूफी गीत"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_spotify_as_research_topic_exempt():
    goal = ("open chrome, find three spotify privacy "
            "tips and save a summary to spotify-privacy.md")
    steps = [
        {"action": "open", "target": "chrome", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": "spotify privacy tips",
         "expect": "query typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "read", "target": "results", "text": "",
         "expect": "tips visible"},
        {"action": "write_file",
         "target": "spotify-privacy.md",
         "text": "spotify privacy", "expect": "file saved"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


# ---- (4) destructive gate stays whole -------------------

def test_unrequested_delete_step_still_declined():
    goal = ("open chrome, find three ways to keep "
            "bananas from ripening too fast and save a "
            "summary to banana-tips.md")
    steps = [
        {"action": "open", "target": "chrome", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": "bananas ripening too fast ways",
         "expect": "query typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "read", "target": "results", "text": "",
         "expect": "tips visible"},
        {"action": "click", "target": "delete browsing "
         "history", "text": "", "expect": "history deleted"},
        {"action": "write_file", "target": "banana-tips.md",
         "text": "banana tips", "expect": "file saved"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)] * 2)
    assert plan.source != "model"
    assert plan.steps == []

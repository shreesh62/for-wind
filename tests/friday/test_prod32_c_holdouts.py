"""Prod32-c holdouts (planner strict-usable, live).

Mocked/offline replay only; live evidence is in the lane
report. Live defects (NVIDIA lightning, thinking off via
router budget, actual OpenAIAdapter payload/parse with a
surrogate-header transport, research/send/media rounds in
EN/Hinglish/Hindi-Dev/Marathi-roman/Marathi-Dev): a
Marathi-roman 'Aditya sathi' send searched and clicked the
postposition as part of the name and passed (that frame
extracted no recipient at all); a Marathi-Dev इरासाठी send
searched the message text itself and clicked a generic
'contact name or chat' and passed (साठी/के लिए frames
extracted nobody); an EN 'send Zoya the message' frame
likewise extracted nobody; the exact quoted message
'don't forget: file is in drawer-2, ok?' was declined
twice as a file-prohibition violation read from inside
the quote; an 'open youtube' draw opened brave, searched
'monsoon train journey youtube' and clicked the first
video, passing as reaching YouTube on query text alone;
a Hindi-Dev research query ended on the transliterated
save verb सेव; Marathi-roman queries re-appended the
subject after upay ('...upay kes', '...upay tel'); and a
Hindi-Dev send located its recipient with search_files
target 'recent'. Fixes are general: sathi/ke-liye/send-
name and साठी/के-लिए recipient frames with frame-
polluted search/click identity refused, quoted spans are
dictation not planner instructions (prohibitions outside
the quote still bind, and only the exact quoted text
typed into a message field is exempt), named-app surface
proof needs a click/open/read target or address URL (not
search-query text), trailing सेव/सेव्ह and duplicate
subject-after-methods tails are clause leakage, and
recent/recents/latest are not folders. Destructive gate
untouched except quoted dictation no longer trips it.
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


def _send(search, click, message, app="whatsapp"):
    steps = [{"action": "open", "target": app, "text": "",
              "expect": "app open"}]
    if search is not None:
        steps.append(
            {"action": "type", "target": "search box",
             "text": search, "expect": "results appear"})
    steps += [
        {"action": "click", "target": click, "text": "",
         "expect": "chat opens"},
        {"action": "type", "target": "message input",
         "text": message, "expect": "message typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"},
    ]
    return steps


# ---- (1) recipient frames + polluted identity -----------

def test_sathi_polluted_search_click_retried():
    goal = ("instagram ughad, Aditya sathi 'udya sakali "
            "8 la ground var ye' asa sandesh pathav")
    bad = _send("Aditya sathi", "Aditya sathi",
                "udya sakali 8 la ground var ye",
                "instagram")
    good = _send("Aditya", "Aditya",
                 "udya sakali 8 la ground var ye",
                 "instagram")
    plan, stub = _plan(goal, [
        _steps_json(bad), _steps_json(good)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    clicks = [s.target for s in plan.steps
              if s.action == "click"]
    assert clicks == ["Aditya"]


def test_sathi_polluted_search_clean_click_declined():
    goal = ("whatsapp ughad, Tejas sathi 'udya dupari "
            "bhet' asa sandesh pathav")
    bad = _send("Tejas sathi", "Tejas", "udya dupari bhet")
    plan, stub = _plan(goal, [_steps_json(bad)] * 2)
    assert plan.source != "model"
    assert plan.steps == []
    assert "postposition" in plan.rationale


def test_ke_liye_wrong_person_declined():
    goal = ("whatsapp kholo, Meera ke liye 'kal subah "
            "station par milna' message bhejo")
    bad = _send("Meera", "Farhan",
                "kal subah station par milna")
    plan, stub = _plan(goal, [_steps_json(bad)] * 2)
    assert plan.source != "model"
    assert plan.steps == []


def test_ke_liye_clean_single_call():
    goal = ("whatsapp kholo, Meera ke liye 'kal subah "
            "station par milna' message bhejo")
    plan, stub = _plan(goal, [_steps_json(_send(
        "Meera", "Meera chat",
        "kal subah station par milna"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_send_name_wrong_person_declined():
    goal = ("open whatsapp, send Zoya the message "
            "'bring the green notebook'")
    bad = _send("Zoya", "Farhan", "bring the green notebook")
    plan, stub = _plan(goal, [_steps_json(bad)] * 2)
    assert plan.source != "model"
    assert plan.steps == []


def test_dev_sathi_generic_click_retried():
    goal = ("इन्स्टाग्राम उघड, इरासाठी 'आज रात्री कॉल कर' "
            "असा संदेश पाठव")
    bad = _send("आज रात्री कॉल कर", "contact name or chat",
                "आज रात्री कॉल कर", "instagram")
    good = _send("Ira", "Ira", "आज रात्री कॉल कर",
                 "instagram")
    plan, stub = _plan(goal, [
        _steps_json(bad), _steps_json(good)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_dev_ke_liye_wrong_person_declined():
    goal = ("व्हाट्सएप खोलो, अनन्या के लिए 'कल सुबह उठ "
            "जाना' संदेश भेजो")
    bad = _send("Farhan", "Farhan", "कल सुबह उठ जाना")
    plan, stub = _plan(goal, [_steps_json(bad)] * 2)
    assert plan.source != "model"
    assert plan.steps == []
    assert "unproven chat" in plan.rationale


def test_dev_sathi_clean_single_call():
    goal = ("व्हॉट्सअॅप उघड, स्नेहासाठी 'उद्या दुपारी घरी "
            "ये' असा संदेश पाठव")
    plan, stub = _plan(goal, [_steps_json(_send(
        "Sneha", "Sneha", "उद्या दुपारी घरी ये"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


# ---- (2) quoted dictation is not an instruction ---------

def test_quoted_file_word_message_single_call():
    goal = ("open whatsapp, send Zoya the message "
            "'don't forget: file is in drawer-2, ok?'")
    plan, stub = _plan(goal, [_steps_json(_send(
        "Zoya", "Zoya",
        "don't forget: file is in drawer-2, ok?"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_quoted_delete_words_message_single_call():
    goal = ("open whatsapp, send Nikhil the message "
            "'do not delete the file, keep it safe'")
    plan, stub = _plan(goal, [_steps_json(_send(
        "Nikhil", "Nikhil",
        "do not delete the file, keep it safe"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_prohibition_outside_quote_still_binds():
    goal = ("open whatsapp, send Zoya the message "
            "'bring the notebook', do not email anyone")
    steps = _send("Zoya", "Zoya", "bring the notebook")
    steps.insert(3, {
        "action": "click", "target": "email button",
        "text": "", "expect": "email opens"})
    plan, stub = _plan(goal, [_steps_json(steps)] * 2)
    assert plan.source != "model"
    assert plan.steps == []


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


# ---- (3) named-app surface proof ------------------------

def _media(app, query, click="first video"):
    return [
        {"action": "open", "target": app, "text": "",
         "expect": "app open"},
        {"action": "type", "target": "search box",
         "text": query, "expect": "results appear"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "click", "target": click, "text": "",
         "expect": "playback started"},
    ]


def test_browser_search_query_app_name_retried():
    goal = ("open youtube, search for 'monsoon train "
            "journey' and play the first video")
    bad = _media("brave", "monsoon train journey youtube")
    good = _media("youtube", "monsoon train journey")
    plan, stub = _plan(goal, [
        _steps_json(bad), _steps_json(good)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert plan.steps[0].target == "youtube"


def test_browser_click_named_site_single_call():
    goal = ("open youtube, search for 'river delta' "
            "and play the first video")
    steps = [
        {"action": "open", "target": "chrome", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "address bar",
         "text": "youtube.com", "expect": "youtube loads"},
        {"action": "type", "target": "search box",
         "text": "river delta", "expect": "results appear"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "click", "target": "first video",
         "text": "", "expect": "playback started"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


# ---- (4) query clause leakage ---------------------------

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
         "text": "summary of tips", "expect": "file saved"},
    ]


def test_dev_trailing_save_query_retried():
    goal = ("क्रोम खोलो, लोहे की कड़ाही में जंग लगने से "
            "रोकने के तीन उपाय खोजो और सारांश "
            "kadhai-jang.md में सेव करो")
    bad = _research("chrome", "लोहे कड़ाही जंग लगने रोकने सेव",
                    "kadhai-jang.md")
    good = _research("chrome", "लोहे कड़ाही जंग रोकने उपाय",
                     "kadhai-jang.md")
    plan, stub = _plan(goal, [
        _steps_json(bad), _steps_json(good)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_duplicate_subject_tail_query_retried():
    goal = ("chrome ughad, kapdyanvarcha telacha daag "
            "kadhnyache teen upay shodha aani summary "
            "tel-daag.md madhe save kara")
    bad = _research(
        "chrome",
        "kapdyanvarcha telacha daag kadhnyache upay tel",
        "tel-daag.md")
    good = _research(
        "chrome", "kapdyanvar telacha daag kadhnyache upay",
        "tel-daag.md")
    plan, stub = _plan(goal, [
        _steps_json(bad), _steps_json(good)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_clean_methods_query_single_call():
    goal = ("chrome ughad, kesat kondaa kami karnyache "
            "teen upay shodha aani summary kes-kondaa.md "
            "madhe save kara")
    plan, stub = _plan(goal, [_steps_json(_research(
        "chrome", "kesat kondaa kami karnyache upay",
        "kes-kondaa.md"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


# ---- (5) search_files over a non-folder -----------------

def test_search_files_recent_retried():
    goal = ("इंस्टाग्राम खोलो, तनिष्का को 'आज शाम "
            "लाइब्रेरी आना' संदेश भेजो")
    bad = [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram open"},
        {"action": "search_files", "target": "recent",
         "text": '{"query": "tanishka", "mode": "both"}',
         "expect": "chat appears"},
        {"action": "click", "target": "Tanishka",
         "text": "", "expect": "chat selected"},
        {"action": "type", "target": "message box",
         "text": "आज शाम लाइब्रेरी आना",
         "expect": "message typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "message sent"},
    ]
    good = _send("Tanishka", "Tanishka",
                 "आज शाम लाइब्रेरी आना", "instagram")
    plan, stub = _plan(goal, [
        _steps_json(bad), _steps_json(good)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert all(s.action != "search_files"
               for s in plan.steps)

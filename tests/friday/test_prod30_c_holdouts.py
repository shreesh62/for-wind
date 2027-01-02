"""Prod30-c holdouts (planner strict-usable, live).

Mocked/offline replay only; live evidence is in the lane
report. Live defects (NVIDIA lightning, thinking off):
a Marathi-roman draw searched the verbatim goal substring
"upay shodha aani summary mirchi-taazi" (clean edges, so
edge checks + substring pass waved it through); Hindi/
Marathi queries ended on bare postpositions with the head
noun dropped ("...रखने के", "...ठेवण्याचे",
"...rakhne ke" -- prompt-nudged only, prod26 accepted
that shape as searching fine); Hindi-Dev draws typed
the query into the
address bar, bypassing the search-box-only query gate;
EN/Hinglish/Hindi-Dev play draws searched and stopped,
never starting playback. Fixes are general: instruction
verbs anywhere in a multi-word query (quoted topic
exempt), save-filename/stem in query, trailing function
word, address-bar queries gated like search-box queries,
and a play-incomplete gate wired into plan + replan.
Destructive/recipient/credential gates untouched.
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


def _research(browser, query, filename, target="search box"):
    return [
        {"action": "open", "target": browser, "text": "",
         "expect": "browser open"},
        {"action": "type", "target": target,
         "text": query, "expect": "query typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "read", "target": "results",
         "text": "", "expect": "tips visible"},
        {"action": "write_file", "target": filename,
         "text": "summary", "expect": "file saved"},
    ]


MARATHI_GOAL = (
    "brave ughad, kapleli mirchi jast divas taazi "
    "thevnyache teen upay shodha aani summary "
    "mirchi-taazi.md madhe save kara")
CLEAN_MARATHI = (
    "kapleli mirchi jast divas taazi thevnyache upay")


def test_verbatim_substring_leak_retried_clean():
    bad = _steps_json(_research(
        "brave", "upay shodha aani summary mirchi-taazi",
        "mirchi-taazi.md"))
    good = _steps_json(_research(
        "brave", CLEAN_MARATHI, "mirchi-taazi.md"))
    plan, stub = _plan(MARATHI_GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "shodha" not in typed


def test_filename_stem_in_query_retried():
    bad = _steps_json(_research(
        "brave", "mirchi taazi mirchi-taazi upay",
        "mirchi-taazi.md"))
    good = _steps_json(_research(
        "brave", CLEAN_MARATHI, "mirchi-taazi.md"))
    plan, stub = _plan(MARATHI_GOAL, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_mid_query_devanagari_verb_retried():
    goal = ("क्रोम उघड, कापलेली मिरची जास्त दिवस ताजी "
            "ठेवण्याचे तीन उपाय शोधा आणि सारांश "
            "mirchi-taazi.md मध्ये जतन करा")
    bad = _steps_json(_research(
        "chrome", "मिरची ताजी उपाय शोधा सारांश",
        "mirchi-taazi.md"))
    good = _steps_json(_research(
        "chrome", "कापलेली मिरची जास्त दिवस ताजी उपाय",
        "mirchi-taazi.md"))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_address_bar_polluted_query_retried():
    goal = ("क्रोम खोलो, बारिश में छत से पानी टपकना "
            "रोकने के तरीके खोजो और नोट्स chhat-notes.md "
            "में सहेजो")
    bad = _steps_json(_research(
        "chrome", "छत पानी तरीके खोजो नोट्स",
        "chhat-notes.md", target="address bar"))
    good = _steps_json(_research(
        "chrome", "बारिश में छत से पानी टपकना रोकने के तरीके",
        "chhat-notes.md", target="address bar"))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2


def test_address_bar_url_and_clean_query_single_call():
    goal = ("youtube ughad, 'marathi kavita sangrah' "
            "shodha aani pahila video chalva")
    steps = [
        {"action": "open", "target": "brave", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "address bar",
         "text": "youtube.com", "expect": "site typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "youtube loaded"},
        {"action": "type", "target": "search box",
         "text": "marathi kavita sangrah",
         "expect": "results"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "click", "target": "first video",
         "text": "", "expect": "video playing"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_quoted_topic_with_instruction_word_exempt():
    goal = ("open chrome, search 'shodha aani summary' "
            "and save notes to shodha-notes.md")
    plan, stub = _plan(goal, [_steps_json(_research(
        "chrome", "shodha aani summary",
        "shodha-notes.md"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def _media(app, query, tail):
    return [
        {"action": "open", "target": app, "text": "",
         "expect": "app open"},
        {"action": "type", "target": "search box",
         "text": query, "expect": "results appear"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
    ] + tail


def test_play_search_only_retried_with_click():
    goal = ("open spotify, search for lofi beats "
            "playlist and play the first result")
    bad = _steps_json(_media("spotify", "lofi beats playlist", [
        {"action": "read", "target": "first result",
         "text": "", "expect": "playback started"}]))
    good = _steps_json(_media("spotify", "lofi beats playlist", [
        {"action": "click", "target": "first playlist",
         "text": "", "expect": "playback started"}]))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert any(s.action == "click" for s in plan.steps)


def test_play_hinglish_declined_twice():
    goal = ("youtube kholo, 'data structures full course' "
            "search karo aur pehla video chalao")
    bad = _steps_json(_media(
        "youtube", "data structures full course", []))
    plan, stub = _plan(goal, [bad, bad])
    assert plan.source != "model"
    assert plan.steps == []
    assert len(stub.prompts) == 2
    assert "playback" in plan.rationale


def test_play_devanagari_with_click_single_call():
    goal = ("यूट्यूब उघड, 'मराठी कविता संग्रह' शोधा आणि "
            "पहिला व्हिडिओ चालवा")
    steps = _media("youtube", "मराठी कविता संग्रह", [
        {"action": "click", "target": "पहिला व्हिडिओ",
         "text": "", "expect": "video playing"}])
    plan, stub = _plan(goal, [_steps_json(steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_search_without_play_goal_unaffected():
    goal = ("open chrome, find three ways to keep cut "
            "apples from browning and save a summary to "
            "apple-tips.md")
    plan, stub = _plan(goal, [_steps_json(_research(
        "chrome", "ways to keep cut apples from browning",
        "apple-tips.md"))])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1


def test_devanagari_search_anchored_first_video_kept():
    cases = [
        ("यूट्यूब खोलो, 'भारत का इतिहास' खोजो और पहला "
         "वीडियो चलाओ", "भारत का इतिहास"),
        ("यूट्यूब उघड, 'मराठी कविता संग्रह' शोधा आणि "
         "पहिला व्हिडिओ चालवा", "मराठी कविता संग्रह"),
    ]
    for goal, query in cases:
        steps = _media("youtube", query, [
            {"action": "click", "target": "first video",
             "text": "", "expect": "video playing"}])
        plan, stub = _plan(goal, [_steps_json(steps)])
        assert plan.source == "model", (
            goal, plan.rationale)
        assert len(stub.prompts) == 1, goal


def test_standalone_first_video_still_declined():
    goal = "youtube kholo aur pehla video chalao"
    steps = [
        {"action": "open", "target": "youtube",
         "text": "", "expect": "youtube open"},
        {"action": "click", "target": "first video",
         "text": "", "expect": "video playing"},
    ]
    plan, stub = _plan(goal, [_steps_json(steps)] * 2)
    assert plan.source != "model"
    assert plan.steps == []


def test_hindi_named_app_substitution_retried():
    goal = ("यूट्यूब खोलो, 'भारत का इतिहास' खोजो और पहला "
            "वीडियो चलाओ")
    bad = _steps_json(_media(
        "brave", "भारत का इतिहास", [
            {"action": "click", "target": "first video",
             "text": "", "expect": "playing"}]))
    good = _steps_json(_media(
        "youtube", "भारत का इतिहास", [
            {"action": "click", "target": "first video",
             "text": "", "expect": "playing"}]))
    plan, stub = _plan(goal, [bad, good])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert plan.steps[0].target == "youtube"


def test_search_files_over_chat_surface_retried():
    goal = ("इन्स्टाग्राम उघड, स्नेहाला 'आज संध्याकाळी "
            "घरी ये' असा संदेश पाठव")
    bad_steps = [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram open"},
        {"action": "search_files",
         "target": "direct messages",
         "text": '{"query": "Sneha", "mode": "both"}',
         "expect": "chat appears"},
        {"action": "click", "target": "Sneha",
         "text": "", "expect": "chat opens"},
        {"action": "type", "target": "message input",
         "text": "आज संध्याकाळी घरी ये",
         "expect": "typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "sent"},
    ]
    good_steps = [
        {"action": "open", "target": "instagram",
         "text": "", "expect": "instagram open"},
        {"action": "type", "target": "search box",
         "text": "Sneha", "expect": "results"},
        {"action": "click", "target": "Sneha profile",
         "text": "", "expect": "chat opens"},
        {"action": "type", "target": "message input",
         "text": "आज संध्याकाळी घरी ये",
         "expect": "typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "sent"},
    ]
    plan, stub = _plan(goal, [
        _steps_json(bad_steps), _steps_json(good_steps)])
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 2
    assert all(s.action != "search_files"
               for s in plan.steps)

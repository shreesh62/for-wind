"""Overnight crazy round 15 holdouts (2026-12-25).

Fresh unseen: set/create-an-alarm goal, bimonthly/biannually
(ambiguous period words ask, never kind=none), biennially and
every-N-years recurrence, every-N-months goal strip;
discount-amount, how-much-more, time-to-cover, perimeter,
sum-of-first-N, bmi, profit/loss, split-among and next-prime
arithmetic; planner format-file/indent edits, grammar/
proofread reads, shutdown never DELETE_FILE; English
without-<noun/verb-ing> and noun-mat+postposition
constraints; stay-safe/festival-day/regional-greeting/
feeling-well lanes; offer/coupon commitment vs how-to info
CTAs.  Mechanisms, not phrases.  Fakes only; voice off,
T21 gated.
"""
from __future__ import annotations

import datetime
import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, **kw):
    from friday.conversation.parser import parse
    kw.setdefault("now", NOW)
    kw.setdefault("tz", "Asia/Kolkata")
    return parse(text, **kw)


def _at(day_offset, hour, minute=0):
    base = datetime.datetime.fromtimestamp(NOW, IST)
    return (base + datetime.timedelta(days=day_offset)).replace(
        hour=hour, minute=minute, second=0,
        microsecond=0).timestamp()


# ------------- A. scheduling shapes
@pytest.mark.parametrize("text", [
    "set an alarm for tomorrow 7am to wake up",
    "set alarm for tomorrow 7am to wake up",
    "create an alarm for tomorrow 7am to wake up",
    "set an alarm tomorrow at 7am to wake up",
])
def test_set_create_alarm_goal_clean(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(1, 7)}, (text, p.slots)
    assert p.slots["goal"] == "wake up", (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("remind me bimonthly to pay rent", "pay rent"),
    ("remind me biannually to pay tax", "pay tax"),
    ("remind me semimonthly to pay rent", "pay rent"),
    ("remind me semi monthly to pay rent", "pay rent"),
])
def test_ambiguous_period_words_ask(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    assert p.slots["when"].get("question"), (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "remind me biennially to renew passport",
    "remind me every 2 years to renew passport",
    "remind me every two years to renew passport",
])
def test_every_two_years_recurrence(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    assert p.slots["when"]["interval_years"] == 2, (text, p.slots)
    assert p.slots["goal"] == "renew passport", (text, p.slots)


def test_every_n_months_goal_clean():
    p = _parse("remind me every 2 months to pay rent")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["when"]["interval_months"] == 2, p.slots
    assert p.slots["goal"] == "pay rent", p.slots


# ------------- B. arithmetic shapes
@pytest.mark.parametrize("text,result", [
    ("discount of 20 percent on 500", 100.0),
    ("discount amount of 20 percent on 500", 100.0),
    ("how much discount on 500 at 20 percent", 100.0),
    ("how much more is 50 than 20", 30.0),
    ("how much less is 20 than 50", 30.0),
    ("time to cover 120 km at 60 kmph", 2.0),
    ("time to travel 120 km at 60 kmph", 2.0),
    ("perimeter of rectangle length 5 width 4", 18.0),
    ("perimeter of a rectangle with length 5 and width 4", 18.0),
    ("perimeter of square side 5", 20.0),
    ("perimeter of triangle sides 3 4 5", 12.0),
    ("sum of first 10 numbers", 55.0),
    ("sum of first 10 natural numbers", 55.0),
    ("bmi for weight 70 kg height 1.75 m", 22.8571),
    ("profit if cost 80 selling 100", 20.0),
    ("loss if cost 100 selling 80", 20.0),
    ("profit percent if cost 80 selling 100", 25.0),
    ("loss percent if cost 100 selling 80", 20.0),
    ("split 1000 rupees among 5 people", 200.0),
    ("split 1000 among 5", 200.0),
    ("next prime after 10", 11.0),
    ("next prime number after 20", 23.0),
])
def test_arithmetic_shape_exact(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == pytest.approx(
        result, abs=1e-3), (text, p.slots)


@pytest.mark.parametrize("text", [
    "discount code for shoes",
    "perimeter of park",
    "split bill with mom",
])
def test_arithmetic_neighbours_stay_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- C. planner compounds / local shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


@pytest.mark.parametrize("goal", [
    "format notes.txt",
    "format main.py",
    "format code in main.py",
    "indent code in main.py",
    "indent main.py",
])
def test_format_indent_file_edits(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.EDIT_FILE
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.DELETE_FILE
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "grammar check notes.txt",
    "check grammar in notes.txt",
    "proofread notes.txt",
])
def test_grammar_proofread_reads_never_web(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.READ_FILE
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "shutdown computer",
    "shutdown the pc",
])
def test_shutdown_never_delete_file(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert not any(c is ToolCapability.DELETE_FILE
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is True, (goal, caps)


@pytest.mark.parametrize("goal", [
    "delete notes.txt",
    "format the drive",
    "wipe the disk",
])
def test_real_delete_shapes_still_delete(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.DELETE_FILE
               for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


# ------------- D. without / noun-mat constraints
@pytest.mark.parametrize("text,pos", [
    ("without internet batao", "batao"),
    ("without phone dekho", "dekho"),
    ("without using phone batao", "batao"),
    ("without opening camera batao", "batao"),
    ("without internet offline chalao", "offline chalao"),
    ("mat par baitho", "mat par baitho"),
    ("mat pe baitho", "mat pe baitho"),
    ("mat ke upar baitho", "mat ke upar baitho"),
])
def test_without_and_noun_mat_positive(text, pos):
    from friday.planner._constraints import positive_text
    assert positive_text(text) == pos, text


# ------------- E. conversation lanes
@pytest.mark.parametrize("text,intent", [
    ("stay safe", "greeting"),
    ("happy fathers day", "greeting"),
    ("happy mothers day", "greeting"),
    ("happy independence day", "greeting"),
    ("happy republic day", "greeting"),
    ("salaam", "greeting"),
    ("sat sri akal", "greeting"),
    ("vanakkam", "greeting"),
    ("kem cho", "greeting"),
    ("condolences", "greeting"),
    ("love you", "thanks"),
    ("excuse me", "ack"),
    ("i am fine", "feeling"),
    ("i am okay", "feeling"),
    ("i am good", "feeling"),
    ("i feel better", "feeling"),
    ("feeling better", "feeling"),
])
def test_conversation_lanes(text, intent):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == intent, \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "wish mom happy mothers day",
    "tell mom i am fine",
    "send condolences to mom",
])
def test_wish_person_stays_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- F. purchase CTA dialogs
@pytest.mark.parametrize("button", [
    "Sign up", "Activate offer", "Apply promo",
    "Apply coupon", "Use coupon", "Avail offer",
    "Grab offer", "Unlock offer", "Apply offer",
    "Use offer",
])
def test_purchase_cta_shapes(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is True, button


@pytest.mark.parametrize("button", [
    "How to join", "How to sign up", "Offer details",
    "Coupon details", "Sign up details", "Joining details",
    "How to apply coupon",
])
def test_howto_info_not_cta(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is False, button

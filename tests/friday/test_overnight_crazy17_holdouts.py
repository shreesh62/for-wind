"""Overnight crazy round 17 holdouts (2026-12-25).

Fresh unseen: parson/narson/tarson day offsets, bare
ordinal/tarikh dates, month-end dates, postpone/delay/
push-back/reschedule of an existing reminder; split-bill
word orders, kmph abbreviation, time-to-cover, average /
sum-of-squares/cubes of first N; Hinglish rename/move
planner shapes plus compound uncovered-half honesty
(tabs/window/volume/new-tab); exclusivity constraints
(ke-alawa, sirf...aur kuch nahi, except), reported/quoted
instructions not executing, sirf-padho-likho-mat; apology/
congratulation/praise/take-care lanes; info-vs-commitment
CTA (guide/terms vs auto-renew/become-member/use-code).
Mechanisms, not phrases.  Fakes only; voice off, T21 gated.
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


def _at(day, hour=9, month=12, year=2026):
    return datetime.datetime(
        year, month, day, hour, 0, tzinfo=IST).timestamp()


# ------------- A. scheduling shapes
@pytest.mark.parametrize("text,run_at,goal", [
    # parson = day after tomorrow, narson/tarson step on.
    ("remind me parson subah 9 baje dawai", _at(27), "dawai"),
    ("remind me parso subah 9 baje dawai", _at(27), "dawai"),
    ("remind me narson subah 9 baje dawai", _at(28), "dawai"),
    ("remind me tarson subah 9 baje dawai", _at(29), "dawai"),
    # Bare ordinal / tarikh date is that calendar date
    # (next occurrence), never tomorrow.
    ("remind me 3rd ko subah 9 baje rent",
     _at(3, month=1, year=2027), "rent"),
    ("remind me 28 tarikh ko 9 am rent", _at(28), "rent"),
    ("remind me 31 tarikh ko 9 am rent", _at(31), "rent"),
    ("remind me 3 tarikh subah 9 baje rent",
     _at(3, month=1, year=2027), "rent"),
    # Month-end is the last day of this month.
    ("remind me month end 9 am report", _at(31), "report"),
    ("remind me end of month 9 am report", _at(31), "report"),
    ("remind me last day of month 9 am report",
     _at(31), "report"),
    ("remind me mahine ke aakhir mein subah 9 baje report",
     _at(31), "report"),
    # "of next month" is timing, never goal content.
    ("remind me on the 5th of next month at 9 am rent",
     _at(5, month=1, year=2027), "rent"),
])
def test_schedule_date_shapes_exact(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "remind me 3rd ko rent",
    "remind me month end report",
    "remind me mahine ke aakhir mein report",
])
def test_schedule_date_no_time_asks(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)


@pytest.mark.parametrize("text,secs", [
    ("postpone reminder by 1 hour", 3600),
    ("postpone the reminder by 2 hours", 7200),
    ("delay the alarm by 10 minutes", 600),
    ("push back reminder 30 minutes", 1800),
    ("push reminder back by 1 hour", 3600),
    ("reminder postpone karo 1 ghanta", 3600),
])
def test_postpone_existing_is_snooze_edit(text, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("snooze_seconds") == secs, (text, p.slots)


def test_reschedule_existing_to_absolute_time():
    p = _parse("reschedule reminder to tomorrow 9 am")
    assert p.intent == "schedule_edit", (p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(26)}, p.slots


@pytest.mark.parametrize("text", [
    "postpone the meeting by 1 hour",
    "delay the train announcement",
    "reschedule the meeting to tomorrow",
])
def test_postpone_neighbours_stay_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- B. arithmetic shapes
@pytest.mark.parametrize("text,result", [
    ("split the bill 1000 among 4", 250.0),
    ("split bill of 1000 among 4 people", 250.0),
    ("bill 1000 split among 4", 250.0),
    ("per person share 1200 among 3", 400.0),
    ("each share if 1000 split among 4", 250.0),
    ("60 kmph in m/s", 16.6667),
    ("36 kmph kitna m/s", 10.0),
    ("time taken to cover 120 km at 60 kmph", 2.0),
    ("time if distance 120 speed 60", 2.0),
    ("average of first 10 natural numbers", 5.5),
    ("sum of squares of first 3 numbers", 14.0),
    ("sum of cubes of first 3 numbers", 36.0),
])
def test_arithmetic_shape_exact(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == pytest.approx(
        result, abs=1e-3), (text, p.slots)


@pytest.mark.parametrize("text", [
    "split the bill",
    "split bill with friends",
    "average student",
])
def test_arithmetic_neighbours_not_arithmetic(text):
    p = _parse(text)
    assert p.slots.get("answer_intent") != "arithmetic", \
        (text, p.intent, p.slots)


# ------------- C. planner shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


@pytest.mark.parametrize("goal", [
    "notes.txt ka naam final.txt karo",
    "notes.txt ko final.txt naam do",
    "notes.txt documents folder mein daalo",
    "notes.txt ko documents folder mein bhejo",
])
def test_hinglish_rename_move_is_move_file(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.MOVE_FILE
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.DELETE_FILE
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    # Uncovered half (tabs/window/volume/new tab) must say
    # incomplete, never claim the covered half is the goal.
    "open chrome and close other tabs",
    "close other tabs and search for laptops",
    "baaki tabs band karo",
    "close all tabs except this one",
    "minimize window and open notepad",
    "snap window to left",
    "volume thoda kam karo",
    "brightness badhao thoda",
    "open new tab",
    "take screenshot and save it",
    "zip notes.txt",
    "copy notes.txt to backup folder",
])
def test_uncovered_shapes_honest_incomplete(goal):
    plan, caps = _caps(goal)
    assert plan.incomplete is True, (goal, caps)


# ------------- D. exclusivity / quoted constraints
@pytest.mark.parametrize("text,pos", [
    ("chrome ke alawa kuch nahi kholo", "chrome kholo"),
    ("notes.txt ke alawa kuch mat kholo", "notes.txt kholo"),
    ("sirf chrome kholo aur kuch nahi", "sirf chrome kholo"),
    ("do not open anything except notes.txt",
     "open notes.txt"),
    ("open nothing except chrome", "open chrome"),
    ("sirf padho likho mat", "sirf padho"),
    ("only read do not write", "only read"),
    # Reported / quoted instruction is content, not a
    # command to execute.
    ("usne bola chrome kholo, tum mat kholo", ""),
    ("'chrome kholo' ye likho", "ye likho"),
])
def test_exclusivity_and_quoted_positive(text, pos):
    from friday.planner._constraints import positive_text
    assert positive_text(text) == pos, text


# ------------- E. conversation lanes
@pytest.mark.parametrize("text,intent", [
    ("maaf karo", "ack"),
    ("mujhe maaf karo", "ack"),
    ("maaf kar do", "ack"),
    ("badhai ho", "greeting"),
    ("badhai ho bhai", "greeting"),
    ("janamdin mubarak", "greeting"),
    ("janamdin ki badhai", "greeting"),
    ("shubhkamnayein", "greeting"),
    ("many many happy returns", "greeting"),
    ("zabardast", "thanks"),
    ("zabardast kaam kiya", "thanks"),
    ("khayal rakho", "greeting"),
    ("apna khayal rakho", "greeting"),
    ("dhyaan rakho", "greeting"),
])
def test_conversation_lanes(text, intent):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == intent, \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "tell mom badhai ho",
    "tell mom maaf karo",
    "weather batao kal ka",
])
def test_lane_neighbours(text):
    p = _parse(text)
    if text.startswith("weather"):
        assert p.intent == "answer", (text, p.intent, p.slots)
        assert p.slots.get("answer_intent") == "question", \
            (text, p.slots)
    else:
        assert p.intent == "operator_task", \
            (text, p.intent, p.slots)


# ------------- F. purchase CTA dialogs
@pytest.mark.parametrize("button", [
    "Turn on auto-renew", "Become member", "Use code",
    "Start free trial", "Upgrade now",
])
def test_commitment_cta_shapes(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is True, button


@pytest.mark.parametrize("button", [
    "Upgrade guide", "Trial terms", "How to upgrade",
    "Subscription details", "Cancel subscription",
    "Manage subscription", "Premium features",
    "Trial FAQ",
])
def test_info_not_cta(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is False, button

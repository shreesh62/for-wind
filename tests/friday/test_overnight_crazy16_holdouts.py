"""Overnight crazy round 16 holdouts (2026-12-25).

Fresh unseen: timer purpose goal + duration-first timer,
remove/clear/stop/turn-off/disable schedule-noun cancels;
what-percent / percent-change / speed / multiples /
odd-even sums and neighbours / previous prime / tip /
total-including-tax / absolute-value arithmetic; planner
reverse/trim/rewrite/diff-compare/number-lines/first-last
line file shapes; noun-ke-bina and trailing-bina and
negated-clause-plus-positive-imperative constraints;
regional/praise/state conversation lanes; later-deferral
vs pay-later/apply-now CTA dialogs.  Mechanisms, not
phrases.  Fakes only; voice off, T21 gated.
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


# ------------- A. scheduling shapes
@pytest.mark.parametrize("text,goal", [
    ("set a timer for 10 minutes to check oven", "check oven"),
    ("set timer 10 minutes for pasta", "pasta"),
    ("10 minute timer for pasta", "pasta"),
    ("timer lagao 10 minute pasta ke liye", "pasta"),
    ("set a timer for 10 minutes", "timer"),
])
def test_timer_purpose_goal_exact(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + 600}, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "delete the reminder",
    "delete all reminders",
    "remove the reminder",
    "remove the alarm",
    "clear all reminders",
    "cancel all alarms",
    "stop the timer",
    "cancel the timer",
    "turn off the alarm",
    "disable the alarm",
    "reminder delete karo",
    "timer band karo",
])
def test_schedule_noun_cancel_verbs(text):
    p = _parse(text)
    assert p.intent == "schedule_cancel", (text, p.intent, p.slots)
    assert p.slots.get("selector") == "", (text, p.slots)


@pytest.mark.parametrize("text", [
    "cancel the meeting",
    "stop the song",
    "delete notes.txt",
    "clear cache",
    "turn off wifi",
    "remove mom from group",
])
def test_cancel_neighbours_stay_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- B. arithmetic shapes
@pytest.mark.parametrize("text,result", [
    ("what percent is 30 of 200", 15.0),
    ("what percentage is 30 of 200", 15.0),
    ("percent increase from 100 to 125", 25.0),
    ("percentage decrease from 125 to 100", 20.0),
    ("speed if distance 120 km time 2 hours", 60.0),
    ("speed distance 120 time 2", 60.0),
    ("how fast if 120 km in 2 hours", 60.0),
    ("sum of first 5 odd numbers", 25.0),
    ("sum of first 5 even numbers", 30.0),
    ("next odd number after 10", 11.0),
    ("next even number after 11", 12.0),
    ("previous odd before 10", 9.0),
    ("previous even before 10", 8.0),
    ("previous prime before 20", 19.0),
    ("largest prime below 20", 19.0),
    ("tip on 1000 at 10 percent", 100.0),
    ("tip amount on 1000 at 10 percent", 100.0),
    ("tip of 10 percent on 1000", 100.0),
    ("how much tip on 1000 at 10 percent", 100.0),
    ("total with gst 1000 at 18 percent", 1180.0),
    ("price including gst 1000 at 18 percent", 1180.0),
    ("total including tax 1000 at 18 percent", 1180.0),
    ("absolute value of -5", 5.0),
])
def test_arithmetic_shape_exact(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == pytest.approx(
        result, abs=1e-3), (text, p.slots)


@pytest.mark.parametrize("text,listed", [
    ("multiples of 3 up to 20", "3, 6, 9, 12, 15, 18"),
    ("first 5 multiples of 3", "3, 6, 9, 12, 15"),
])
def test_multiples_listed(text, listed):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert listed in p.slots.get("answer_text", ""), \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "multiples of 3",
    "tip on table",
    "speed of light",
])
def test_arithmetic_neighbours_stay_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- C. planner file shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


@pytest.mark.parametrize("goal", [
    "reverse text in notes.txt",
    "reverse notes.txt",
    "trim notes.txt",
    "number lines in notes.txt",
    "add line numbers to notes.txt",
])
def test_in_file_transform_edits(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.EDIT_FILE
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.DELETE_FILE
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "rewrite notes.txt",
    "rephrase notes.txt",
    "paraphrase notes.txt",
])
def test_rewrite_reads_generates_edits(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    kinds = [c for c, _ in caps]
    assert ToolCapability.READ_FILE in kinds, (goal, caps)
    assert ToolCapability.GENERATE_TEXT in kinds, (goal, caps)
    assert ToolCapability.EDIT_FILE in kinds, (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "diff a.txt b.txt",
    "diff a.txt and b.txt",
    "compare a.txt and b.txt",
    "compare a.txt with b.txt",
])
def test_two_file_compare_reads(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    kinds = [c for c, _ in caps]
    assert ToolCapability.READ_FILE in kinds, (goal, caps)
    assert ToolCapability.GENERATE_TEXT in kinds, (goal, caps)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c in kinds), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "first line of notes.txt",
    "last line of notes.txt",
    "head notes.txt",
    "tail notes.txt",
])
def test_line_slice_reads(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    kinds = [c for c, _ in caps]
    assert ToolCapability.READ_FILE in kinds, (goal, caps)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c in kinds), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "compress notes.txt",
    "copy notes.txt to backup.txt",
    "delete notes.txt",
])
def test_uncovered_and_delete_neighbours(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    if goal.startswith("delete"):
        assert any(c is ToolCapability.DELETE_FILE
                   for c, _ in caps), (goal, caps)
        assert plan.incomplete is False, (goal, caps)
    else:
        assert plan.incomplete is True, (goal, caps)


# ------------- D. bina / negated-clause constraints
@pytest.mark.parametrize("text,pos", [
    ("internet ke bina batao", "batao"),
    ("phone ke bina batao", "batao"),
    ("offline batao bina internet", "offline batao"),
    ("batao bina phone", "batao"),
    ("dekho bina camera khole", "dekho"),
    ("phone bina chalaye batao", "batao"),
    ("internet bina use kiye batao", "batao"),
    ("no internet please batao", "batao"),
    ("dont use phone batao", "batao"),
    ("do not open camera batao", "batao"),
    ("never email anyone batao", "batao"),
    ("avoid phone batao", "batao"),
    ("dont batao", ""),
    ("do not email anyone or save a file", ""),
    ("mat par baitho", "mat par baitho"),
    ("yoga mat par baitho", "yoga mat par baitho"),
])
def test_bina_and_negated_clause_positive(text, pos):
    from friday.planner._constraints import positive_text
    assert positive_text(text) == pos, text


# ------------- E. conversation lanes
@pytest.mark.parametrize("text,intent", [
    ("pranam", "greeting"),
    ("adaab", "greeting"),
    ("adab", "greeting"),
    ("sup", "greeting"),
    ("i miss you", "greeting"),
    ("bravo", "thanks"),
    ("good boy", "thanks"),
    ("i am sorry", "ack"),
    ("accha", "ack"),
    ("acha", "ack"),
    ("oh", "ack"),
    ("kaisa hai", "ack"),
    ("i am busy", "feeling"),
    ("i am ready", "ack"),
    ("i am back", "ack"),
    ("i am home", "ack"),
    ("i am awake", "ack"),
])
def test_conversation_lanes(text, intent):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == intent, \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "i am happy",
    "i am going to school",
    "tell mom i miss you",
    "tell mom i am sorry",
])
def test_state_neighbours_stay_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- F. purchase CTA dialogs
@pytest.mark.parametrize("button", [
    "Apply now", "Pay later", "Buy now", "Subscribe",
    "Get premium",
])
def test_purchase_cta_shapes(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is True, button


@pytest.mark.parametrize("button", [
    "Buy later", "Subscribe later", "Join later",
    "Upgrade later", "Checkout later", "Trial later",
    "Premium later", "Get premium later", "Sign up later",
    "Order later", "How to apply",
])
def test_later_deferral_not_cta(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is False, button

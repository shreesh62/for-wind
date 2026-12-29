"""Overnight crazy round 12 holdouts (2026-12-25).

Fresh unseen: nudge/ping/alert/notify-me scheduling,
relative days/weeks/months honouring the named clock,
every-ordinal-of-the-month monthly, alarm/wake goal
cleaning; twice/thrice, base-plus/minus-percent, tip
total, rupees/paise, divisible-by, mph/kmph, items-at-
each arithmetic; planner count-in-file, replace-in-file,
read-answer/tell, local ip/ram/memory never web;
kuch-mat-karo / skip-ads / bina-internet / retry-mat
constraints; sorry-about/goodbye/got-it/praise/feeling/
yes-please/no-thanks/keep-in-mind/note-down-that/
delete-that-memory lanes; transfer/deposit/unlock/
rent/hire/order-food/load-wallet/appointment CTAs.
Mechanisms, not phrases. Fakes only; voice off, T21 gated.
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
@pytest.mark.parametrize("text,run_at,goal", [
    ("nudge me tomorrow at 9am to pay rent", _at(1, 9),
     "pay rent"),
    ("ping me tomorrow at 9am to pay rent", _at(1, 9),
     "pay rent"),
    ("alert me tomorrow at 9am to pay rent", _at(1, 9),
     "pay rent"),
    ("notify me tomorrow at 9am to pay rent", _at(1, 9),
     "pay rent"),
    # Relative span + named clock: the clock wins, never
    # now+span at the current time of day.
    ("remind me in 3 days at 9am to pay rent", _at(3, 9),
     "pay rent"),
    ("remind me in a week at 9am to pay rent", _at(7, 9),
     "pay rent"),
    ("remind me in a month at 9am to pay rent", _at(31, 9),
     "pay rent"),
    ("remind me in 2 months at 9am to pay rent", _at(62, 9),
     "pay rent"),
    ("remind me a month from now at 9am to pay rent",
     _at(31, 9), "pay rent"),
    ("set an alarm for 6am tomorrow", _at(1, 6), "alarm"),
    ("wake me at 6am tomorrow", _at(1, 6), "wake up"),
])
def test_schedule_shape_exact(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,day", [
    ("remind me every 1st of the month at 9am to pay rent", 1),
    ("remind me every 15th of the month at 9am to pay rent", 15),
])
def test_every_ordinal_of_month_is_monthly(text, day):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {
        "kind": "monthly", "month_day": day,
        "daily_time": "09:00"}, (text, p.slots)
    assert p.slots["goal"] == "pay rent", (text, p.slots)


def test_ping_person_stays_operator():
    p = _parse("ping mom tomorrow")
    assert p.intent == "operator_task", (p.intent, p.slots)


# ------------- B. arithmetic shapes
@pytest.mark.parametrize("text,result", [
    ("what is twice 25", 50.0),
    ("what is twice of 25", 50.0),
    ("what is thrice 25", 75.0),
    ("what is 500 plus 10%", 550.0),
    ("what is 500 minus 10%", 450.0),
    ("500 minus 20 percent", 400.0),
    ("add 10% tip to 1000", 1100.0),
    ("what is 1000 plus 10% tip", 1100.0),
    ("what is 100 rupees in paise", 10000.0),
    ("how many paise in 5 rupees", 500.0),
    ("what is 500 paise in rupees", 5.0),
    ("is 15 divisible by 3", 1.0),
    ("is 15 divisible by 4", 0.0),
    ("what is 60 mph in kmph", 96.5606),
    ("what is 100 kmph in mph", 62.1371),
    ("convert 60 mph to km/h", 96.5606),
    ("how much is 3 items at 250 each", 750.0),
    ("total for 4 items at 100 each", 400.0),
])
def test_arithmetic_shape_exact(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == pytest.approx(
        result, abs=1e-3), (text, p.slots)


@pytest.mark.parametrize("text", [
    "add tip to the invoice",
    "500 plus 10",
])
def test_arithmetic_neighbour(text):
    p = _parse(text)
    if "invoice" in text:
        assert p.intent == "operator_task", (text, p.intent)
    else:
        assert p.slots.get("result") == 510.0, (text, p.slots)


# ------------- C. planner compounds / local shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


@pytest.mark.parametrize("goal", [
    "count lines in notes.txt",
    "how many lines in notes.txt",
    "count words in notes.txt",
])
def test_count_in_file_reads_never_web(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.READ_FILE
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "replace hello with hi in notes.txt",
    "find and replace cat with dog in notes.txt",
])
def test_replace_in_file_edits(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.EDIT_FILE
               for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "read notes.txt and answer my question",
    "read notes.txt and tell me the total",
])
def test_read_and_answer_generates(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.READ_FILE
               for c, _ in caps), (goal, caps)
    assert any(c is ToolCapability.GENERATE_TEXT
               for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "what is my ip",
    "how much ram is free",
    "how much memory is free",
])
def test_local_state_never_web(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is True, (goal, caps)


# ------------- D. kuch-mat / skip-ads / bina / retry
@pytest.mark.parametrize("text,pos", [
    ("sirf dekho, kuch mat karo", "sirf dekho"),
    ("kuch mat karo, sirf dekho", "sirf dekho"),
    ("sirf dekho, kuch bhi mat karo", "sirf dekho"),
    ("skip the ads, play song", "play song"),
    ("ads skip karo, song chalao", "song chalao"),
    ("bina internet ke dekho", "dekho"),
    ("internet use mat karo, offline dekho", "offline dekho"),
    ("retry mat karo, ek baar try karo", "ek baar try karo"),
    ("dobara try mat karo, ek baar karo", "ek baar karo"),
])
def test_mat_ads_bina_retry_positive(text, pos):
    from friday.planner._constraints import positive_text
    assert positive_text(text) == pos, text


def test_skip_song_stays_positive():
    from friday.planner._constraints import positive_text
    assert positive_text("skip this song") == "skip this song"


# ------------- E. conversation lanes
@pytest.mark.parametrize("text,intent", [
    ("sorry about that", "ack"),
    ("sorry for the delay", "ack"),
    ("got it", "ack"),
    ("understood", "ack"),
    ("goodbye", "greeting"),
    ("goodbye jarvis", "greeting"),
    ("great job", "thanks"),
    ("nice work", "thanks"),
    ("i am nervous", "feeling"),
    ("i am angry", "feeling"),
    ("i feel sick", "feeling"),
    ("i am feeling angry", "feeling"),
])
def test_conversation_lanes(text, intent):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == intent, \
        (text, p.slots)


@pytest.mark.parametrize("text", ["yes please", "yeah please"])
def test_yes_please_is_confirm(text):
    p = _parse(text)
    assert p.intent == "confirm_yes", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", ["no thanks", "no thank you"])
def test_no_thanks_is_confirm_no(text):
    p = _parse(text)
    assert p.intent == "confirm_no", (text, p.intent, p.slots)


@pytest.mark.parametrize("text,fact", [
    ("keep in mind i am vegetarian", "i am vegetarian"),
    ("keep in mind that i am vegetarian", "i am vegetarian"),
    ("note down that mom called", "mom called"),
])
def test_keep_in_mind_note_down_remember(text, fact):
    p = _parse(text)
    assert p.intent == "memory_remember", (text, p.intent, p.slots)
    assert p.slots.get("text") == fact, (text, p.slots)


@pytest.mark.parametrize("text", [
    "delete that memory",
    "erase that memory",
    "remove that memory",
])
def test_delete_that_memory_forgets(text):
    p = _parse(text)
    assert p.intent == "memory_forget", (text, p.intent, p.slots)


def test_yes_please_open_stays_operator():
    p = _parse("yes please open chrome")
    assert p.intent == "operator_task", (p.intent, p.slots)


# ------------- F. purchase CTA dialogs
@pytest.mark.parametrize("button", [
    "Transfer now", "Deposit now", "Deposit money",
    "Unlock now", "Rent now", "Rent a car", "Hire now",
    "Hire a cab", "Order food", "Load wallet",
    "Book appointment", "Schedule appointment",
])
def test_purchase_cta_shapes(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is True, button


@pytest.mark.parametrize("button", [
    "Transfer details", "Deposit slip", "Unlock screen",
    "Rent receipt", "Order history", "Load more",
    "Appointment details", "Hire history",
])
def test_non_purchase_buttons_not_cta(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is False, button

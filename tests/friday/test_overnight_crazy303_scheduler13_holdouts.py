"""Overnight crazy303 scheduler round 13 holdouts.

Beyond rounds 6-12: joined Devanagari fraction-bara
clocks, word-minutes past/to noon/midnight and twelve
thirty noon/midnight, sakali/subah baara is noon,
pachas/aishi/sau/shambhar/hundred word relatives (the
shopping amount words must not clobber scheduler word
numbers, and shopping amounts never schedule), rozana
daily, monthly word-tarikh, nth-weekday clarify with a
clean goal, snooze till tomorrow/kal tak, shift/bring
forward earlier/later edits, don-divas snooze, bare
move earlier/later clarifies, list completed/daily/
weekly/weekday/clock scope and next-job identity,
event-conditional inert frames (wake/reach home),
roz-subah language is immediate not scheduled,
minitancha/half-hour timers, dupari-bara alarm,
word-date august, and then/semicolon compound tails
confirm-gated.  Snooze/shift preserves recurrence,
absolute move of a recurring job becomes once, bare
snooze is 600s, vague snooze clarifies.  Fakes/tmp
only; voice off, T21 gated, nothing sent.
"""
from __future__ import annotations

import datetime
import os
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.datetime(2026, 12, 25, 10, 0,
                        tzinfo=IST).timestamp()


def _parse(text, now=NOW):
    from friday.conversation.parser import parse
    return parse(text, now=now, tz="Asia/Kolkata")


def _at(y, m, d, h=9, mi=0, tz=IST):
    return datetime.datetime(y, m, d, h, mi,
                             tzinfo=tz).timestamp()


def _panel(tmp_path, now=NOW):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.conversation.clock = lambda: now
    panel.scheduler.clock = lambda: now
    return panel


def _once(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- A. noon/midnight word clocks ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("आज रात्री साडेबारा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 0, 30), "जिम"),
    ("आज रात्री सव्वाबारा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 0, 15), "जिम"),
    ("आज रात्री पावणेबारा वाजता जिम आठवण कर",
     _at(2026, 12, 25, 23, 45), "जिम"),
    ("उद्या दुपारी साडेबारा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 12, 30), "जिम"),
    ("कल रात साढ़ेबारह बजे जिम याद दिलाना",
     _at(2026, 12, 27, 0, 30), "जिम"),
    ("remind me tomorrow at five minutes to noon gym",
     _at(2026, 12, 26, 11, 55), "gym"),
    ("remind me tomorrow at five minutes past noon gym",
     _at(2026, 12, 26, 12, 5), "gym"),
    ("remind me tonight at ten minutes to midnight gym",
     _at(2026, 12, 25, 23, 50), "gym"),
    ("remind me tonight at ten minutes past midnight gym",
     _at(2026, 12, 26, 0, 10), "gym"),
    ("remind me tomorrow at twelve thirty noon gym",
     _at(2026, 12, 26, 12, 30), "gym"),
    ("remind me tonight at twelve thirty midnight gym",
     _at(2026, 12, 26, 0, 30), "gym"),
    ("udya sakali baara vajta gym athavan kar",
     _at(2026, 12, 26, 12), "gym"),
    ("kal subah barah baje gym remind karo",
     _at(2026, 12, 26, 12), "gym"),
    ("remind me tomorrow at half past noon gym",
     _at(2026, 12, 26, 12, 30), "gym"),
    ("remind me tonight at quarter past midnight gym",
     _at(2026, 12, 26, 0, 15), "gym"),
])
def test_noon_midnight_word_clocks13(text, run_at, goal):
    _once(text, run_at, goal)


# ---------- B. word relatives / amount neighbours ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("pachas minute baad dawai yaad dilana", 3000,
     "dawai"),
    ("पचास मिनट बाद दवाई याद दिलाना", 3000, "दवाई"),
    ("aishi minitanni dawai athavan kar", 4800, "dawai"),
    ("sau minute baad dawai yaad dilana", 6000, "dawai"),
    ("shambhar minitanni dawai athavan kar", 6000,
     "dawai"),
    ("ek sau minute baad dawai yaad dilana", 6000,
     "dawai"),
    ("remind me in one hundred minutes dawai", 6000,
     "dawai"),
    ("remind me in a hundred minutes dawai", 6000,
     "dawai"),
    ("pannas minitanni dawai athavan kar", 3000, "dawai"),
    ("remind me in fifty minutes dawai", 3000, "dawai"),
])
def test_word_relatives13(text, secs, goal):
    _once(text, NOW + secs, goal)


@pytest.mark.parametrize("text", [
    "pachas rupaye ke aalu lao",
    "sau rupaye ka doodh lao",
    "shambhar rupayache doodh aan",
    "buy milk for fifty rupees",
])
def test_shopping_amount_never_schedules13(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel"), (text, p.intent, p.slots)


# ---------- C. recurrence ----------
@pytest.mark.parametrize("text,when,goal", [
    ("rozana subah 9 baje gym remind karo",
     {"kind": "daily", "daily_time": "09:00"}, "gym"),
    ("har rozana subah nau baje gym remind karo",
     {"kind": "daily", "daily_time": "09:00"}, "gym"),
    ("har mahine ki pandrah tarikh subah 9 baje bill "
     "remind karo",
     {"kind": "monthly", "month_day": 15,
      "daily_time": "09:00"}, "bill"),
    ("dar mahinyachya pandhra tarkhela sakali 9 vajta "
     "bill athavan kar",
     {"kind": "monthly", "month_day": 15,
      "daily_time": "09:00"}, "bill"),
    ("har mahine ki pandrahvi tarikh subah 9 baje bill "
     "remind karo",
     {"kind": "monthly", "month_day": 15,
      "daily_time": "09:00"}, "bill"),
    ("dar mahinyachya pandhravya tarkhela sakali 9 vajta "
     "bill athavan kar",
     {"kind": "monthly", "month_day": 15,
      "daily_time": "09:00"}, "bill"),
])
def test_recurrence13(text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "every month second tuesday 9 am remind me gym",
    "every month on the second tuesday 9 am remind me gym",
    "har mahine ke dusre mangalvar subah 9 baje gym "
    "remind karo",
    "dar mahinyachya dusrya mangalvari sakali 9 vajta gym "
    "athavan kar",
])
def test_nth_weekday_clarifies13(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == "gym", (text, p.slots)


def test_nth_weekday_panel_creates_nothing13(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "every month second tuesday 9 am remind me gym",
        session="s")
    assert out["status"] != "done", out
    assert panel.scheduler.list() == []


# ---------- D. snooze / shift / move identity ----------
@pytest.mark.parametrize("text,selector,secs", [
    ("shift gym reminder earlier by 10 minutes",
     "gym", -600),
    ("shift gym bag reminder earlier by 10 minutes",
     "gym bag", -600),
    ("shift gym reminder later by 10 minutes", "gym", 600),
    ("shift gym reminder by 10 minutes", "gym", 600),
    ("bring gym reminder forward by 1 hour", "gym", -3600),
    ("gym reminder don divas pudhe dhakal", "gym", 172800),
    ("gym bag reminder don divas pudhe dhakal",
     "gym bag", 172800),
    ("snooze gym reminder", "gym", 600),
    ("snooze gym bag reminder", "gym bag", 600),
])
def test_shift_snooze_exact13(text, selector, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots
    assert p.slots.get("snooze_seconds") == secs, p.slots


@pytest.mark.parametrize("text,run_at", [
    ("snooze gym reminder till tomorrow 9 am",
     _at(2026, 12, 26)),
    ("snooze gym reminder until tomorrow 9 am",
     _at(2026, 12, 26)),
    ("move gym reminder to midnight tonight",
     _at(2026, 12, 26, 0)),
    ("move gym bag reminder to midnight tonight",
     _at(2026, 12, 26, 0)),
    ("postpone gym reminder to friday 9 am",
     _at(2027, 1, 1)),
])
def test_absolute_edit13(text, run_at):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots["when"]["run_at"] == run_at, p.slots


@pytest.mark.parametrize("text", [
    "move gym reminder earlier",
    "move gym reminder later",
    "snooze gym reminder by a bit",
    "snooze gym reminder by minus ten minutes",
    "snooze gym reminder by zero minutes",
    "gym reminder kal tak snooze karo",
    "gym reminder udya paryant snooze kar",
])
def test_vague_edit_clarifies13(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert not p.slots.get("snooze_seconds"), p.slots
    assert p.slots.get("when", {}).get("kind") == \
        "ambiguous", p.slots


def test_shift_earlier_preserves_recurrence13(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("every day 10 am remind me gym bag", session="s")
    say("shift gym bag reminder earlier by 10 minutes",
        session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].kind == "daily"
    assert jobs["gym"].next_run == _at(2026, 12, 26)
    assert jobs["gym bag"].kind == "daily"
    assert jobs["gym bag"].next_run == \
        _at(2026, 12, 26, 9, 50)


def test_bare_snooze_recurring_600s13(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every monday 9 am remind me gym", session="s")
    say("snooze gym reminder", session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "weekly", job.to_dict()
    assert job.next_run == _at(2026, 12, 28, 9, 10)


def test_absolute_move_recurring_becomes_once13(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("move gym reminder to midnight tonight",
        session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "once", job.to_dict()
    assert job.next_run == _at(2026, 12, 26, 0)


def test_snooze_till_tomorrow_recurring_once13(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("snooze gym reminder till tomorrow 11 am",
        session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "once", job.to_dict()
    assert job.next_run == _at(2026, 12, 26, 11)


# ---------- E. list scope / identity ----------
@pytest.mark.parametrize("text,slots", [
    ("show completed reminders",
     {"scope": "reminder", "status": "completed"}),
    ("show daily reminders",
     {"scope": "reminder", "kind": "daily"}),
    ("show weekly reminders",
     {"scope": "reminder", "kind": "weekly"}),
    ("rozche reminder dakhva",
     {"scope": "reminder", "kind": "daily"}),
    ("har roz ke reminder dikhao",
     {"scope": "reminder", "kind": "daily"}),
    ("show reminders on friday",
     {"scope": "reminder", "weekday": 4}),
    ("show friday reminders",
     {"scope": "reminder", "weekday": 4}),
    ("shukravarche reminder dakhva",
     {"scope": "reminder", "weekday": 4}),
    ("shukravar ke reminder dikhao",
     {"scope": "reminder", "weekday": 4}),
    ("show reminders at 9 am",
     {"scope": "reminder", "clock": "09:00"}),
    ("show 9 am reminders",
     {"scope": "reminder", "clock": "09:00"}),
    ("sakali 9 vajta che reminder dakhva",
     {"scope": "reminder", "clock": "09:00"}),
    ("subah 9 baje ke reminder dikhao",
     {"scope": "reminder", "clock": "09:00"}),
])
def test_list_scope13(text, slots):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    for k, v in slots.items():
        assert p.slots.get(k) == v, (text, p.slots)


@pytest.mark.parametrize("text,selector", [
    ("next gym reminder kab hai", "gym"),
    ("gym cha pudhcha reminder kadhi aahe", "gym"),
    ("gym ka agla reminder kab hai", "gym"),
    ("next gym bag reminder kab hai", "gym bag"),
])
def test_next_job_identity13(text, selector):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots


def test_list_kind_weekday_clock_panel13(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("every monday 10 am remind me bill", session="s")
    say("remind me friday 9 am dawai", session="s")
    out = say("show daily reminders", session="s")
    assert "gym" in out["answer"], out
    assert "bill" not in out["answer"], out
    assert "dawai" not in out["answer"], out
    out = say("show reminders on monday", session="s")
    assert "bill" in out["answer"], out
    assert "dawai" not in out["answer"], out
    assert "gym" not in out["answer"], out
    out = say("show reminders at 9 am", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" in out["answer"], out
    assert "bill" not in out["answer"], out


# ---------- F. inert conditional / reported ----------
@pytest.mark.parametrize("text", [
    "when i wake up remind me gym",
    "mi uthlyavar gym athavan kar",
    "main uthun tab gym yaad dilana",
    "when i reach home remind me gym",
    "mi ghari pohochlyavar gym athavan kar",
    "main ghar pahunchu tab gym yaad dilana",
    "after reaching home remind me gym",
    "ghari aalyavar gym athavan kar",
    "ghar aane ke baad gym yaad dilana",
    "dost ne kaha kal subah 9 baje gym yaad dilana",
    "mitra mhanala udya sakali 9 vajta gym athavan kar",
])
def test_inert13(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "when i wake up remind me gym",
    "ghari aalyavar gym athavan kar",
])
def test_inert_creates_nothing13(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say(text, session="s")
    say("9 am", session="s")
    assert panel.scheduler.list() == []


# ---------- G. language immediate, timers, alarms ----------
@pytest.mark.parametrize("text,value", [
    ("roz subah hindi me jawab do", "hi"),
    ("roz subah marathi me jawab do", "mr"),
    ("roz subah marathit bol", "mr"),
    ("darroj sakali marathit uttar de", "mr"),
    ("har roz subah hindi me baat karo", "hi"),
])
def test_roz_subah_language_immediate13(text, value):
    p = _parse(text)
    assert p.intent == "settings_set", (text, p.intent,
                                        p.slots)
    assert p.slots.get("field") == "language", p.slots
    assert p.slots.get("value") == value, p.slots


@pytest.mark.parametrize("text,run_at,goal", [
    ("daha minitancha timer lav", NOW + 600, "timer"),
    ("10 minitancha timer lav", NOW + 600, "timer"),
    ("दहा मिनिटांचा टायमर लाव", NOW + 600, "timer"),
    ("timer for half hour", NOW + 1800, "timer"),
    ("set a timer for half an hour", NOW + 1800,
     "timer"),
    ("udya dupari bara vajta alarm lav",
     _at(2026, 12, 26, 12), "alarm"),
    ("kal dopahar baara baje alarm lagao",
     _at(2026, 12, 26, 12), "alarm"),
    ("udya dupari 12 vajta alarm lav",
     _at(2026, 12, 26, 12), "alarm"),
])
def test_timer_alarm13(text, run_at, goal):
    _once(text, run_at, goal)


# ---------- H. word dates ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("pandhra august la sakali 9 vajta flag athavan kar",
     _at(2027, 8, 15), "flag"),
    ("pandrah august ko subah 9 baje flag yaad dilana",
     _at(2027, 8, 15), "flag"),
    ("pandhra august 2027 la sakali 9 vajta flag "
     "athavan kar", _at(2027, 8, 15), "flag"),
    ("remind me august 15 2027 9 am flag",
     _at(2027, 8, 15), "flag"),
    ("15 august la sakali 9 vajta flag athavan kar",
     _at(2027, 8, 15), "flag"),
])
def test_word_date13(text, run_at, goal):
    _once(text, run_at, goal)


# ---------- I. compound tails gated ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym then open chrome",
    "remind me tomorrow 9 am gym; open chrome",
    "remind me tomorrow 9 am gym and send hi to mom",
    "udya sakali 9 vajta gym athavan kar aani aaila hi "
    "pathav",
    "kal subah 9 baje gym yaad dilana aur mom ko hi bhejo",
])
def test_compound_tail_gated13(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say(text, session="s")
    assert out["status"] == "confirm", (text, out)
    assert panel.scheduler.list() == [], text
    say("nahi", session="s")
    assert panel.scheduler.list() == [], text


def test_reminder_about_send_not_gated13(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "remind me tomorrow 9 am to send hi to mom",
        session="s")
    assert out["status"] != "confirm", out
    assert len(panel.scheduler.list()) == 1


def test_snooze_cancel_compound_no_wrong_edit13(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am bill", session="s")
    out = say("snooze gym reminder and cancel bill "
              "reminder", session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    # Never silently snooze a mangled selector or cancel
    # bill without its confirm; either gated or untouched.
    assert set(jobs) == {"gym", "bill"}, jobs
    assert jobs["bill"].next_run == _at(2026, 12, 26, 10)
    if out["status"] != "confirm":
        assert jobs["gym"].next_run == _at(2026, 12, 26)

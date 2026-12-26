"""Overnight crazy286 scheduler round 12 holdouts.

Beyond rounds 6-11: English word-minutes past/to
noon/midnight and quarter-to-twelve-noon, Indic
paune/pauna/saade-ek clocks at noon and midnight,
Indic word hour+minute and bare word-hour clocks,
35/45/55 word-minute relatives in EN/HI/MR/Devanagari,
alternate-weekday interval multipliers (har teesre is
three weeks, dar-don-aathvadyanni weekday), nth-weekday
clarify pins, bare snooze = 10 minutes and vague snooze
clarifies, exact snooze/move identity among similar
goals (gym vs gym bag) incl. half/decimal hours,
reported aai-mhanali and shayad inert frames, compound
open/play tails confirm-gated, and year/weekend/
after-tomorrow/paused-tomorrow/named-month-year list
scope.  Snooze preserves recurrence, absolute move of a
recurring job becomes once.  Fakes/tmp only; voice off,
T21 gated, nothing sent.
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


# ---------- A. noon/midnight word fractions ----------
@pytest.mark.parametrize("text,run_at", [
    ("remind me tomorrow at quarter to twelve noon gym",
     _at(2026, 12, 26, 11, 45)),
    ("remind me tomorrow at ten past noon gym",
     _at(2026, 12, 26, 12, 10)),
    ("remind me tomorrow at twenty past noon gym",
     _at(2026, 12, 26, 12, 20)),
    ("remind me tomorrow at twenty to noon gym",
     _at(2026, 12, 26, 11, 40)),
    ("remind me tomorrow at five to noon gym",
     _at(2026, 12, 26, 11, 55)),
    ("remind me tomorrow at ten past twelve noon gym",
     _at(2026, 12, 26, 12, 10)),
    ("remind me tonight at ten past midnight gym",
     _at(2026, 12, 26, 0, 10)),
    ("remind me tonight at twenty to midnight gym",
     _at(2026, 12, 25, 23, 40)),
    ("remind me tonight at five past midnight gym",
     _at(2026, 12, 26, 0, 5)),
    ("remind me tonight at twenty five past midnight gym",
     _at(2026, 12, 26, 0, 25)),
])
def test_en_word_past_to_noon_midnight(text, run_at):
    _once(text, run_at, "gym")


@pytest.mark.parametrize("text,run_at,goal", [
    ("aaj ratri paune ek vajta gym athavan kar",
     _at(2026, 12, 26, 0, 45), "gym"),
    ("आज रात्री पावणे एक वाजता जिम आठवण कर",
     _at(2026, 12, 26, 0, 45), "जिम"),
    ("aaj raat pauna ek baje gym remind karo",
     _at(2026, 12, 26, 0, 45), "gym"),
    ("kal raat pauna ek baje gym remind karo",
     _at(2026, 12, 26, 0, 45), "gym"),
    ("kal dopahar pauna ek baje gym remind karo",
     _at(2026, 12, 26, 12, 45), "gym"),
    ("kal dopahar saade ek baje gym remind karo",
     _at(2026, 12, 26, 13, 30), "gym"),
    ("aaj ratri saade ek vajta gym athavan kar",
     _at(2026, 12, 26, 1, 30), "gym"),
    ("udya dupari paune ek vajta gym athavan kar",
     _at(2026, 12, 26, 12, 45), "gym"),
])
def test_indic_fraction_ek_clocks(text, run_at, goal):
    _once(text, run_at, goal)


# ---------- B. word clocks / word relatives ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("remind me tomorrow at ten fifteen am gym",
     _at(2026, 12, 26, 10, 15), "gym"),
    ("remind me tomorrow at twelve fifteen pm gym",
     _at(2026, 12, 26, 12, 15), "gym"),
    ("udya sakali daha pandhra vajta gym athavan kar",
     _at(2026, 12, 26, 10, 15), "gym"),
    ("udya sakali daha panchavan vajta gym athavan kar",
     _at(2026, 12, 26, 10, 55), "gym"),
    ("kal subah das pandrah baje gym remind karo",
     _at(2026, 12, 26, 10, 15), "gym"),
    ("kal subah das pachpan baje gym remind karo",
     _at(2026, 12, 26, 10, 55), "gym"),
    ("उद्या सकाळी दहा पंधरा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 10, 15), "जिम"),
    ("कल सुबह दस पंद्रह बजे जिम याद दिलाना",
     _at(2026, 12, 26, 10, 15), "जिम"),
    ("udya sakali akra vajta gym athavan kar",
     _at(2026, 12, 26, 11, 0), "gym"),
    ("kal subah gyarah baje gym remind karo",
     _at(2026, 12, 26, 11, 0), "gym"),
])
def test_word_clocks12(text, run_at, goal):
    _once(text, run_at, goal)


@pytest.mark.parametrize("text,secs,goal", [
    ("pastis minitanni dawai athavan kar", 2100, "dawai"),
    ("panchtalis minitanni dawai athavan kar", 2700,
     "dawai"),
    ("panchavan minitanni dawai athavan kar", 3300,
     "dawai"),
    ("paintis minute baad dawai yaad dilana", 2100,
     "dawai"),
    ("paintalis minute baad dawai yaad dilana", 2700,
     "dawai"),
    ("pachpan minute baad dawai yaad dilana", 3300,
     "dawai"),
    ("पस्तीस मिनिटांनी औषध आठवण कर", 2100, "औषध"),
    ("पंचेचाळीस मिनिटांनी औषध आठवण कर", 2700, "औषध"),
    ("पचपन मिनट बाद दवाई याद दिलाना", 3300, "दवाई"),
])
def test_word_minute_relatives12(text, secs, goal):
    _once(text, NOW + secs, goal)


# ---------- C. recurrence alternate / nth clarify ----------
@pytest.mark.parametrize("text,secs,run_at", [
    ("har teesre shukravar subah 9 baje gym remind karo",
     1814400, _at(2027, 1, 1)),
    ("har chauthe shukravar subah 9 baje gym remind karo",
     2419200, _at(2027, 1, 1)),
    ("dar don aathvadyanni shukravari sakali 9 vajta "
     "gym athavan kar", 1209600, _at(2027, 1, 1)),
    ("dar teen aathvadyanni shukravari sakali 9 vajta "
     "gym athavan kar", 1814400, _at(2027, 1, 1)),
    ("ek din chhod ke subah 9 baje gym remind karo",
     172800, _at(2026, 12, 26)),
    ("every other monday 9 am remind me gym",
     1209600, _at(2026, 12, 28)),
])
def test_alternate_recurrence12(text, secs, run_at):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["kind"] == "interval", p.slots
    assert p.slots["when"]["interval_seconds"] == secs
    assert p.slots["when"]["run_at"] == run_at, p.slots
    assert p.slots["goal"] == "gym", (text, p.slots)


@pytest.mark.parametrize("text", [
    "every second monday 9 am remind me gym",
    "every third friday 9 am remind me gym",
    "every month on the third monday 9 am remind me gym",
    "every month on the fourth friday 9 am remind me gym",
    "last monday of every month 9 am remind me gym",
    "dar mahinyachya tisrya somvari sakali 9 vajta gym "
    "athavan kar",
    "har mahine ke teesre somvar subah 9 baje gym "
    "remind karo",
])
def test_nth_weekday_clarifies12(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == "gym", (text, p.slots)


# ---------- D. snooze bare/vague/exact ----------
@pytest.mark.parametrize("text,selector,secs", [
    ("snooze gym reminder", "gym", 600),
    ("snooze gym bag reminder", "gym bag", 600),
    ("snooze gym bag reminder by 15 minutes",
     "gym bag", 900),
    ("snooze gym bag reminder by half hour",
     "gym bag", 1800),
    ("snooze gym reminder by half hour", "gym", 1800),
    ("snooze gym reminder by 0.5 hours", "gym", 1800),
    ("snooze gym reminder by 1.5 hours", "gym", 5400),
    ("gym bag reminder pandhra minit pudhe dhakal",
     "gym bag", 900),
    ("gym reminder snooze kar", "gym", 600),
])
def test_snooze_exact12(text, selector, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots
    assert p.slots.get("snooze_seconds") == secs, p.slots


@pytest.mark.parametrize("text", [
    "snooze gym reminder by a bit",
    "snooze gym reminder by some time",
    "gym reminder thoda pudhe dhakal",
    "gym reminder thodi der aage badha do",
])
def test_snooze_vague_clarifies12(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert not p.slots.get("snooze_seconds"), p.slots
    assert p.slots.get("when", {}).get("kind") == \
        "ambiguous", p.slots


def test_bare_snooze_panel_10min_recurrence_kept(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    out = say("snooze gym reminder", session="s")
    assert out["status"] == "done", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].kind == "daily", jobs[0].to_dict()
    assert jobs[0].next_run == _at(2026, 12, 26, 9, 10)


def test_snooze_preserves_weekly_absolute_once(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every monday 9 am remind me gym", session="s")
    say("snooze gym reminder by 15 minutes", session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "weekly", job.to_dict()
    assert job.next_run == _at(2026, 12, 28, 9, 15)
    say("move gym reminder to tomorrow 11 am", session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "once", job.to_dict()
    assert job.next_run == _at(2026, 12, 26, 11)


def test_snooze_twin_exact_panel(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    say("snooze gym bag reminder by 15 minutes",
        session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].next_run == _at(2026, 12, 26, 9)
    assert jobs["gym bag"].next_run == \
        _at(2026, 12, 26, 10, 15)


def test_move_halav_word_clock_twin(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    say("gym bag reminder udya sakali akra vajta halav",
        session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].next_run == _at(2026, 12, 26, 9)
    assert jobs["gym bag"].next_run == \
        _at(2026, 12, 26, 11)


@pytest.mark.parametrize("act,goal", [
    ("pause gym bag reminder", "gym bag"),
    ("resume gym bag reminder", "gym bag"),
])
def test_pause_resume_bag_exact(tmp_path, act, goal):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    if act.startswith("resume"):
        say("pause gym reminder", session="s")
        say("pause gym bag reminder", session="s")
    say(act, session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    want = "paused" if act.startswith("pause") else "active"
    other = "active" if want == "paused" else "paused"
    assert jobs[goal].status == want, jobs
    assert jobs["gym"].status == other, jobs


def test_cancel_bag_exact_confirm(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    out = say("cancel gym bag reminder", session="s")
    assert out["status"] == "confirm", out
    assert "gym bag" in out["answer"], out
    say("haan", session="s")
    goals = [j.goal for j in panel.scheduler.list()]
    assert goals == ["gym"], goals


# ---------- E. list scope ----------
@pytest.mark.parametrize("text,slots", [
    ("show reminders next year",
     {"scope": "reminder", "year_offset": 1}),
    ("pudhchya varshache reminder dakhva",
     {"scope": "reminder", "year_offset": 1}),
    ("agle saal ke reminder dikhao",
     {"scope": "reminder", "year_offset": 1}),
    ("show reminders this weekend",
     {"scope": "reminder", "weekend_offset": 0}),
    ("show reminders next weekend",
     {"scope": "reminder", "weekend_offset": 1}),
    ("ya weekend che reminder dakhva",
     {"scope": "reminder", "weekend_offset": 0}),
    ("show reminders after tomorrow",
     {"scope": "reminder", "day_offset": 2}),
    ("show reminders day after tomorrow",
     {"scope": "reminder", "day_offset": 2}),
    ("parson ke reminder dikhao",
     {"scope": "reminder", "day_offset": 2}),
    ("udya alarm dakhva",
     {"scope": "alarm", "day_offset": 1}),
    ("show reminders in january 2027",
     {"scope": "reminder", "month_offset": 1}),
    ("show reminders in december 2026",
     {"scope": "reminder", "month_offset": 0}),
    ("show paused reminders tomorrow",
     {"scope": "reminder", "status": "paused",
      "day_offset": 1}),
])
def test_list_scope12(text, slots):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    for k, v in slots.items():
        assert p.slots.get(k) == v, (text, p.slots)


def test_list_scope_panel_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me in 20 days dawai", session="s")
    say("remind me in 40 days bill", session="s")
    out = say("show reminders next year", session="s")
    assert "dawai" in out["answer"], out
    assert "bill" in out["answer"], out
    assert "gym" not in out["answer"], out
    out = say("show reminders this weekend", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out
    out = say("show reminders after tomorrow",
              session="s")
    assert "gym" not in out["answer"], out
    assert "dawai" not in out["answer"], out


# ---------- F. inert reported/conditional ----------
@pytest.mark.parametrize("text", [
    "aai mhanali udya sakali 9 vajta gym athavan kar",
    "आई म्हणाली उद्या सकाळी ९ वाजता जिम आठवण कर",
    "baba mhanale udya sakali 9 vajta gym athavan kar",
    "shayad kal subah 9 baje gym yaad dilana",
    "shaayad kal subah 9 baje gym yaad dilana",
    "mom said remind me tomorrow 9 am gym",
    "paus asel tar udya sakali 9 vajta gym athavan kar",
    "baarish ho to kal subah 9 baje gym yaad dilana",
])
def test_inert12(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "aai mhanali udya sakali 9 vajta gym athavan kar",
    "shayad kal subah 9 baje gym yaad dilana",
])
def test_inert_creates_nothing12(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say(text, session="s")
    say("9 am", session="s")
    assert panel.scheduler.list() == []


# ---------- G. compound tails gated ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym and open chrome",
    "remind me tomorrow 9 am gym and play music",
    "udya sakali 9 vajta gym athavan kar aani chrome "
    "ughad",
    "kal subah 9 baje gym yaad dilana aur chrome khol do",
    "remind me tomorrow 9 am gym and delete mom photo",
    "remind me tomorrow 9 am gym and pay mom 500",
])
def test_compound_tail_gated12(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say(text, session="s")
    assert out["status"] == "confirm", (text, out)
    assert panel.scheduler.list() == [], text
    say("nahi", session="s")
    assert panel.scheduler.list() == [], text


def test_reminder_about_open_not_gated(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "remind me tomorrow 9 am to open chrome",
        session="s")
    assert out["status"] != "confirm", out
    assert len(panel.scheduler.list()) == 1


# ---------- H. month-end / leap / TZ pins ----------
@pytest.mark.parametrize("text,run_at", [
    ("remind me tomorrow 9 am Perth time gym",
     _at(2026, 12, 26, 6, 30)),
    ("remind me tomorrow 9 am Auckland time gym",
     _at(2026, 12, 26, 1, 30)),
    ("remind me tomorrow 9 am Los Angeles time gym",
     _at(2026, 12, 26, 22, 30)),
    ("remind me tomorrow 9 am Paris time gym",
     _at(2026, 12, 26, 13, 30)),
    ("remind me tomorrow 9 am Dhaka time gym",
     _at(2026, 12, 26, 8, 30)),
    ("remind me 31 january 2027 9 am bill",
     _at(2027, 1, 31)),
    ("remind me 29 february 2028 9 am bill",
     _at(2028, 2, 29)),
])
def test_tz_monthend_pins12(text, run_at):
    p = _parse(text)
    assert p.slots["when"]["run_at"] == run_at, p.slots


@pytest.mark.parametrize("text", [
    "remind me 30 february 2028 9 am bill",
    "remind me 29 february 2027 9 am bill",
    "remind me 31 june 2027 9 am bill",
])
def test_invalid_dates_clarify12(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots

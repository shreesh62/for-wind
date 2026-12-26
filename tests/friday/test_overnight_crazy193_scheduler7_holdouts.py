"""Overnight crazy193 scheduler/proactive round 7 holdouts.

Deeper than crazy175: adich/ardha fractions and Devanagari
number words, aathvadyanni/mahinyanni relatives, calendar
months with month-end clamp, compound tas+minit durations,
saade clocks in three scripts, ya-weekday and numeric-date
goal identity, som-te-shukra weekday ranges, biweekly
dar-don-aathvadyanni, dar-minitanni/tasala intervals,
monthly bill reminders (never a shopping operator task),
duration-before-verb snooze, sagale/sarv cancel-all,
aani compound cancel, pudhcha/agla next-reminder list,
today/tomorrow/next list truth, conditional suffixes and
Hindi mat-dilana negation inert, compound two-create
binding, DST weekly/monthly/London/Sydney wall times,
yearly Feb-29 and monthly-30 clamp-and-return, dedupe
identity across tz/weekday/month-day/bounds, missed
weekly/interval late honesty, pause/resume/snooze/cancel
identity, and corrupt-row quarantine.  Fakes/tmp only;
voice off, T21 gated, nothing sent.
"""
from __future__ import annotations

import datetime
import os
from pathlib import Path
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


def _sched(tmp_path, now=NOW, runner=None, gate=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    sched = Scheduler(
        Path(tmp_path), gate or ProfileGate(profile),
        runner=runner or (lambda j: {"status": "done"}),
        clock=lambda: now)
    sched.timezone_name = "Asia/Kolkata"
    return sched


# ---------- A. relative fractions / weeks / months ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("adich tasaanantar dawai athavan kar", 9000, "dawai"),
    ("अर्धा तासानंतर औषध आठवण कर", 1800, "औषध"),
    ("अर्ध्या तासानंतर औषध आठवण कर", 1800, "औषध"),
    ("अडीच तासानंतर औषध आठवण कर", 9000, "औषध"),
    ("पंधरा मिनिटांनी औषध आठवण कर", 900, "औषध"),
    ("पंचेचाळीस मिनिटांनी औषध आठवण कर", 2700, "औषध"),
    ("don aathvadyanni dawai athavan kar", 14 * 86400,
     "dawai"),
    ("teen aathvadyanni dawai athavan kar", 21 * 86400,
     "dawai"),
    ("दोन आठवड्यांनी औषध आठवण कर", 14 * 86400, "औषध"),
    ("1 tas 15 minitanni dawai athavan kar", 4500, "dawai"),
    ("2 tas 15 minitanni dawai athavan kar", 8100, "dawai"),
    ("ek tas pandhra minitanni dawai athavan kar", 4500,
     "dawai"),
    ("१ तास १५ मिनिटांनी औषध आठवण कर", 4500, "औषध"),
])
def test_relative_fractions_weeks_compound(text, secs, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + secs}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,run_at", [
    ("in 1 month remind me dawai", _at(2027, 1, 25, 10)),
    ("in 2 months remind me dawai", _at(2027, 2, 25, 10)),
    ("ek mahine baad dawai yaad dilana", _at(2027, 1, 25, 10)),
    ("do mahine baad dawai yaad dilana", _at(2027, 2, 25, 10)),
    ("ek mahinyanni dawai athavan kar", _at(2027, 1, 25, 10)),
    ("don mahinyanni dawai athavan kar", _at(2027, 2, 25, 10)),
    ("एक महिन्यांनी औषध आठवण कर", _at(2027, 1, 25, 10)),
])
def test_relative_calendar_months(text, run_at):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, p.slots


@pytest.mark.parametrize("text", [
    "in 1 month remind me dawai",
    "ek mahine baad dawai yaad dilana",
    "ek mahinyanni dawai athavan kar",
])
@pytest.mark.parametrize("year,feb_day", [(2027, 28),
                                          (2028, 29)])
def test_relative_month_jan31_clamp(text, year, feb_day):
    now = _at(year, 1, 31, 10)
    p = _parse(text, now=now)
    assert p.slots["when"] == {
        "kind": "once",
        "run_at": _at(year, 2, feb_day, 10)}, p.slots


# ---------- B. saade clocks / goal identity ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("sakali saade nau vajta dawai athavan kar",
     _at(2026, 12, 26, 9, 30), "dawai"),
    ("sakali saade daha vajta dawai athavan kar",
     _at(2026, 12, 25, 10, 30), "dawai"),
    ("subah saade nau baje dawai remind karo",
     _at(2026, 12, 26, 9, 30), "dawai"),
    ("subah saade das baje dawai remind karo",
     _at(2026, 12, 25, 10, 30), "dawai"),
    ("सकाळी साडे नऊ वाजता औषध आठवण कर",
     _at(2026, 12, 26, 9, 30), "औषध"),
    ("सकाळी साडे दहा वाजता औषध आठवण कर",
     _at(2026, 12, 25, 10, 30), "औषध"),
    ("sakali saadhe nau vajta dawai athavan kar",
     _at(2026, 12, 26, 9, 30), "dawai"),
    ("paune daha sakali dawai athavan kar",
     _at(2026, 12, 26, 9, 45), "dawai"),
    ("sava daha sakali dawai athavan kar",
     _at(2026, 12, 25, 10, 15), "dawai"),
    ("ya somvari sakali 9 vajta dawai athavan kar",
     _at(2026, 12, 28), "dawai"),
    ("ya ravivari sakali 9 vajta dawai athavan kar",
     _at(2026, 12, 27), "dawai"),
    ("31/01/2027 9 am remind me bill",
     _at(2027, 1, 31), "bill"),
    ("2027-01-31 9 am remind me bill",
     _at(2027, 1, 31), "bill"),
    ("31-01-2027 sakali 9 vajta bill athavan kar",
     _at(2027, 1, 31), "bill"),
])
def test_saade_clock_and_goal_identity(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"]["run_at"] == run_at, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)
    assert p.consequential is False, (text, p.slots)


def test_bare_saade_nau_ambiguous_half_hour():
    p = _parse("saade nau vajta dawai athavan kar")
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["when"]["hour"] == 9, p.slots
    assert p.slots["when"]["minute"] == 30, p.slots
    assert p.slots["goal"] == "dawai", p.slots


# ---------- C. recurrence ranges / intervals / monthly ----
@pytest.mark.parametrize("text,when,goal", [
    ("som te shukra sakali 9 vajta gym athavan kar",
     {"kind": "weekly", "weekday": 0,
      "weekdays": [0, 1, 2, 3, 4], "daily_time": "09:00"},
     "gym"),
    ("somvar te shukravar sakali 9 vajta gym athavan kar",
     {"kind": "weekly", "weekday": 0,
      "weekdays": [0, 1, 2, 3, 4], "daily_time": "09:00"},
     "gym"),
    ("सोम ते शुक्र सकाळी ९ वाजता व्यायाम आठवण कर",
     {"kind": "weekly", "weekday": 0,
      "weekdays": [0, 1, 2, 3, 4], "daily_time": "09:00"},
     "व्यायाम"),
    ("monday to friday 9 am remind me gym",
     {"kind": "weekly", "weekday": 0,
      "weekdays": [0, 1, 2, 3, 4], "daily_time": "09:00"},
     "gym"),
    ("dar don aathvadyanni somvari sakali 9 vajta gym "
     "athavan kar",
     {"kind": "interval", "run_at": _at(2026, 12, 28),
      "interval_seconds": 1209600, "daily_time": "09:00",
      "weekday": 0}, "gym"),
    ("dar 15 minitanni dawai athavan kar",
     {"kind": "interval", "interval_seconds": 900}, "dawai"),
    ("दर १५ मिनिटांनी औषध आठवण कर",
     {"kind": "interval", "interval_seconds": 900}, "औषध"),
    ("dar tasala dawai athavan kar",
     {"kind": "interval", "interval_seconds": 3600}, "dawai"),
    ("tasatasala dawai athavan kar",
     {"kind": "interval", "interval_seconds": 3600}, "dawai"),
    ("दर दोन तासांनी औषध आठवण कर",
     {"kind": "interval", "interval_seconds": 7200}, "औषध"),
    ("दररोज सकाळी ६ वाजता व्यायाम आठवण कर",
     {"kind": "daily", "daily_time": "06:00"}, "व्यायाम"),
    ("dar mahinyachya 5 tarkhela sakali 9 vajta bill "
     "athavan kar",
     {"kind": "monthly", "month_day": 5,
      "daily_time": "09:00"}, "bill"),
    ("dar mahinyachya 31 tarkhela sakali 9 vajta bill "
     "athavan kar",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("har mahine ki 5 tarikh subah 9 baje bill remind karo",
     {"kind": "monthly", "month_day": 5,
      "daily_time": "09:00"}, "bill"),
    ("दर महिन्याच्या ५ तारखेला सकाळी ९ वाजता बिल आठवण कर",
     {"kind": "monthly", "month_day": 5,
      "daily_time": "09:00"}, "बिल"),
    ("dar mahinyachya 5 tarkhela sakali 9 vajta rent "
     "athavan kar",
     {"kind": "monthly", "month_day": 5,
      "daily_time": "09:00"}, "rent"),
])
def test_recurrence_ranges_intervals_monthly(text, when,
                                             goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)
    assert p.consequential is False, (text, p.slots)
    assert p.slots.get("toggle") == "proactive_scheduled", \
        p.slots


def test_monthly_bill_reminder_creates_no_confirm(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "dar mahinyachya 5 tarkhela sakali 9 vajta bill "
        "athavan kar", session="s")
    assert out["status"] != "confirm", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert (jobs[0].kind, jobs[0].month_day) == ("monthly", 5)


def test_weekday_range_panel_five_jobs(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "som te shukra sakali 9 vajta gym athavan kar",
        session="s")
    jobs = panel.scheduler.list()
    assert sorted(j.weekday for j in jobs) == [0, 1, 2, 3, 4]
    assert all(j.goal == "gym" for j in jobs), jobs


# ---------- D. snooze / cancel / list identity ----------
@pytest.mark.parametrize("text,sel,secs", [
    ("gym reminder 15 minit pudhe dhakal", "gym", 900),
    ("gym reminder pandhra minit pudhe dhakal", "gym", 900),
    ("gym reminder don tas pudhe dhakal", "gym", 7200),
    ("gym reminder 15 minute aage badha do", "gym", 900),
    ("gym reminder 15 minit pudhe kar", "gym", 900),
])
def test_snooze_duration_before_verb(text, sel, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, p.slots


@pytest.mark.parametrize("text", [
    "sagale reminder radda kar",
    "sarv reminder radda kar",
    "sagale reminder cancel kar",
    "sagle reminder band kar",
])
def test_cancel_all_spellings(text):
    p = _parse(text)
    assert p.intent == "schedule_cancel", (text, p.intent,
                                           p.slots)
    assert p.slots.get("all") is True, (text, p.slots)


def test_compound_cancel_aani_selectors():
    p = _parse("gym aani dawai reminder radda kar")
    assert p.intent == "schedule_cancel", p.slots
    assert p.slots.get("selectors") == ["gym", "dawai"], \
        p.slots


@pytest.mark.parametrize("text", [
    "pudhcha reminder dakhva",
    "pudhcha reminder konta",
    "pudhcha reminder kay ahe",
    "पुढचा रिमाइंडर दाखव",
    "mera agla reminder dikhao",
    "मेरा अगला रिमाइंडर दिखाओ",
    "show next reminder",
])
def test_next_reminder_list_parse(text):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("next_only") is True, (text, p.slots)


@pytest.mark.parametrize("text,offset", [
    ("show reminders today", 0),
    ("show reminders tomorrow", 1),
    ("aajche reminder dakhva", 0),
    ("udyache reminder dakhva", 1),
    ("how many reminders tomorrow", 1),
    ("how many reminders today", 0),
])
def test_list_day_scope_parse(text, offset):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("day_offset") == offset, (text,
                                                 p.slots)


def _seed_three(panel):
    say = panel.conversation.handle
    say("remind me today 11 am gym", session="s")
    say("remind me tomorrow 9 am dawai", session="s")
    say("remind me in 20 days trainx", session="s")


def test_list_today_exact(tmp_path):
    panel = _panel(tmp_path)
    _seed_three(panel)
    out = panel.conversation.handle(
        "show reminders today", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out
    assert "trainx" not in out["answer"], out


def test_list_tomorrow_exact(tmp_path):
    panel = _panel(tmp_path)
    _seed_three(panel)
    out = panel.conversation.handle(
        "show reminders tomorrow", session="s")
    assert "dawai" in out["answer"], out
    assert "gym" not in out["answer"], out
    assert "trainx" not in out["answer"], out


def test_list_next_exact_one(tmp_path):
    panel = _panel(tmp_path)
    _seed_three(panel)
    out = panel.conversation.handle(
        "pudhcha reminder dakhva", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out
    assert "trainx" not in out["answer"], out


def test_count_tomorrow_exact(tmp_path):
    panel = _panel(tmp_path)
    _seed_three(panel)
    out = panel.conversation.handle(
        "how many reminders tomorrow", session="s")
    assert "1" in out["answer"], out
    assert "3 reminder" not in out["answer"], out


def test_cancel_all_sagale_panel(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("sagale reminder radda kar", session="s")
    if out["status"] == "confirm":
        say("haan", session="s")
    assert panel.scheduler.list() == []


def test_compound_cancel_aani_panel(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("remind me tomorrow 11 am trainx", session="s")
    out = say("gym aani dawai reminder radda kar",
              session="s")
    if out["status"] == "confirm":
        say("haan", session="s")
    assert [j.goal for j in panel.scheduler.list()] == \
        ["trainx"]


def test_snooze_duration_order_panel_identity(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("gym reminder 15 minit pudhe dhakal", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].goal == "gym", jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 9, 15), jobs


# ---------- E. conditional suffix / negation inert ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym if it rains",
    "remind me tomorrow 9 am gym if i forget",
    "udya sakali 9 vajta gym athavan kar jar paus padla tar",
    "kal subah 9 baje gym remind karo agar baarish hui to",
    "kal gym yaad mat dilana",
    "kal gym yaad mat dilao",
    "कल जिम याद मत दिलाना",
])
def test_conditional_suffix_negation_inert(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


def test_conditional_suffix_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me tomorrow 9 am gym if it rains",
        session="s")
    assert panel.scheduler.list() == []


@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym if possible",
    "udya sakali 9 vajta gym athavan kar jar shakya asel tar",
])
def test_if_possible_still_schedules_clean_goal(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["goal"] == "gym", (text, p.slots)
    assert p.slots["when"]["run_at"] == _at(2026, 12, 26), \
        p.slots


# ---------- F. compound creates ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym and tomorrow 10 am dawai",
    "udya sakali 9 vajta gym aani sakali 10 vajta dawai "
    "athavan kar",
    "kal subah 9 baje gym aur subah 10 baje dawai remind "
    "karo",
])
def test_compound_two_creates_both_bound(tmp_path, text):
    panel = _panel(tmp_path)
    panel.conversation.handle(text, session="s")
    jobs = panel.scheduler.list()
    assert sorted(j.goal for j in jobs) == ["dawai", "gym"], \
        jobs
    assert sorted(j.next_run for j in jobs) == [
        _at(2026, 12, 26), _at(2026, 12, 26, 10)], jobs


def test_compound_snooze_cancel_both_or_clarify(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("snooze gym reminder 15 minutes and cancel "
              "dawai reminder", session="s")
    if out["status"] == "confirm":
        say("haan", session="s")
        out = {"status": "done"}
    jobs = {j.goal: j for j in panel.scheduler.list()}
    if out["status"] == "clarify":
        assert sorted(jobs) == ["dawai", "gym"], jobs
        assert jobs["gym"].next_run == _at(2026, 12, 26)
    else:
        assert sorted(jobs) == ["gym"], jobs
        assert jobs["gym"].next_run == _at(2026, 12, 26, 9, 15)


# ---------- G. DST / tz / clamp engine ----------
def test_dst_weekly_gap_then_normal_wall(tmp_path):
    from friday.brain.scheduler import Job
    ny = ZoneInfo("America/New_York")
    s = _sched(tmp_path, now=_at(2027, 3, 13, 12, tz=ny))
    j = s.create(Job(goal="dawai", kind="weekly", weekday=6,
                     daily_time="02:30",
                     toggle="proactive_scheduled",
                     tz_name="America/New_York"))
    got = datetime.datetime.fromtimestamp(j.next_run, ny)
    assert (got.day, got.hour, got.minute) == (14, 3, 0), got
    s.skip_next(j.id)
    got = datetime.datetime.fromtimestamp(
        s.get(j.id).next_run, ny)
    assert (got.day, got.hour, got.minute) == (21, 2, 30), got


def test_dst_monthly_gap_then_normal_wall(tmp_path):
    from friday.brain.scheduler import Job
    ny = ZoneInfo("America/New_York")
    s = _sched(tmp_path, now=_at(2027, 3, 1, 12, tz=ny))
    j = s.create(Job(goal="bill", kind="monthly",
                     month_day=14, daily_time="02:30",
                     toggle="proactive_scheduled",
                     tz_name="America/New_York"))
    got = datetime.datetime.fromtimestamp(j.next_run, ny)
    assert (got.month, got.day, got.hour) == (3, 14, 3), got
    s.skip_next(j.id)
    got = datetime.datetime.fromtimestamp(
        s.get(j.id).next_run, ny)
    assert (got.month, got.day, got.hour, got.minute) == \
        (4, 14, 2, 30), got


def test_dst_london_daily_gap(tmp_path):
    from friday.brain.scheduler import Job
    lon = ZoneInfo("Europe/London")
    s = _sched(tmp_path, now=_at(2027, 3, 27, 12, tz=lon))
    j = s.create(Job(goal="gym", kind="daily",
                     daily_time="01:30",
                     toggle="proactive_scheduled",
                     tz_name="Europe/London"))
    got = datetime.datetime.fromtimestamp(j.next_run, lon)
    assert (got.day, got.hour, got.minute) == (28, 2, 0), got


def test_dst_sydney_daily_ambiguous_first(tmp_path):
    from friday.brain.scheduler import Job
    syd = ZoneInfo("Australia/Sydney")
    s = _sched(tmp_path, now=_at(2027, 4, 3, 12, tz=syd))
    j = s.create(Job(goal="gym", kind="daily",
                     daily_time="02:30",
                     toggle="proactive_scheduled",
                     tz_name="Australia/Sydney"))
    got = datetime.datetime.fromtimestamp(j.next_run, syd)
    assert (got.day, got.hour, got.minute) == (4, 2, 30), got
    assert got.utcoffset() == datetime.timedelta(hours=11), got


@pytest.mark.parametrize("text,tz_name", [
    ("remind me tomorrow 9 am London time gym",
     "Europe/London"),
    ("remind me tomorrow 9 am Dubai time gym", "Asia/Dubai"),
    ("remind me tomorrow 9 am Tokyo time gym", "Asia/Tokyo"),
])
def test_tz_city_wall_time(text, tz_name):
    p = _parse(text)
    assert p.slots["when"]["tz_name"] == tz_name, p.slots
    assert p.slots["when"]["run_at"] == _at(
        2026, 12, 26, 9, tz=ZoneInfo(tz_name)), p.slots


def test_yearly_feb29_clamp_and_return(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path, now=_at(2027, 1, 1, 10))
    j = s.create(Job(goal="birthday", kind="yearly", month=2,
                     month_day=29, daily_time="09:00",
                     toggle="proactive_scheduled"))
    assert j.next_run == _at(2027, 2, 28)
    s.skip_next(j.id)
    assert s.get(j.id).next_run == _at(2028, 2, 29)
    s.skip_next(j.id)
    assert s.get(j.id).next_run == _at(2029, 2, 28)


def test_monthly30_feb_clamp_and_return(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path, now=_at(2027, 1, 15, 10))
    j = s.create(Job(goal="bill", kind="monthly",
                     month_day=30, daily_time="09:00",
                     toggle="proactive_scheduled"))
    assert j.next_run == _at(2027, 1, 30)
    s.skip_next(j.id)
    assert s.get(j.id).next_run == _at(2027, 2, 28)
    s.skip_next(j.id)
    assert s.get(j.id).next_run == _at(2027, 3, 30)


# ---------- H. dedupe identity ----------
def test_dedupe_daily_different_tz_not_duplicate(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    s.create(Job(goal="gym", kind="daily", daily_time="09:00",
                 toggle="proactive_scheduled",
                 tz_name="Asia/Kolkata"))
    s.create(Job(goal="gym", kind="daily", daily_time="09:00",
                 toggle="proactive_scheduled",
                 tz_name="Europe/London"))
    assert len(s.list()) == 2


def test_dedupe_weekly_different_weekday(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    for wd in (0, 2):
        s.create(Job(goal="gym", kind="weekly", weekday=wd,
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    assert len(s.list()) == 2


def test_dedupe_monthly_different_month_day(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    for md in (5, 6):
        s.create(Job(goal="bill", kind="monthly",
                     month_day=md, daily_time="09:00",
                     toggle="proactive_scheduled"))
    assert len(s.list()) == 2


def test_dedupe_bounded_vs_unbounded(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    s.create(Job(goal="gym", kind="daily", daily_time="09:00",
                 toggle="proactive_scheduled"))
    s.create(Job(goal="gym", kind="daily", daily_time="09:00",
                 toggle="proactive_scheduled", max_runs=5))
    assert len(s.list()) == 2


def test_dedupe_same_daily_exact_one(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    a = s.create(Job(goal="gym", kind="daily",
                     daily_time="9:00",
                     toggle="proactive_scheduled"))
    b = s.create(Job(goal=" Gym. ", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    assert a.id == b.id
    assert len(s.list()) == 1


# ---------- I. missed / pause / gates / corrupt ----------
def test_missed_weekly_late_one_run(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="gym", kind="weekly", weekday=0,
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    out = s.run_due(NOW + 30 * 86400)
    assert runs == ["gym"]
    blob = str(out) + str(s.notifications())
    assert "missed" in blob or "late" in blob, blob
    assert s.get(j.id).next_run > NOW + 30 * 86400


def test_missed_interval_late_label(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    s.create(Job(goal="dawai", kind="interval",
                 interval_seconds=900,
                 toggle="proactive_scheduled"))
    out = s.run_due(NOW + 86400)
    assert runs == ["dawai"]
    blob = str(out) + str(s.notifications())
    assert "missed" in blob or "late" in blob, blob


def test_paused_recurring_never_runs_resume_future(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="gym", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    s.pause(j.id)
    assert s.run_due(NOW + 10 * 86400) == []
    assert runs == []
    s.resume(j.id)
    assert s.get(j.id).next_run > NOW
    assert s.get(j.id).status == "active"


def test_cancel_paused_identity(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    a = s.create(Job(goal="gym", kind="once",
                     run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    b = s.create(Job(goal="dawai", kind="once",
                     run_at=NOW + 7200,
                     toggle="proactive_scheduled"))
    s.pause(a.id)
    assert s.cancel(a.id) is True
    assert [j.id for j in s.list()] == [b.id]


def test_snooze_recurring_keeps_cadence_identity(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="gym", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    before = j.next_run
    s.snooze(j.id, 900)
    got = s.get(j.id)
    assert got.kind == "daily" and got.daily_time == "09:00"
    assert got.next_run == before + 900


@pytest.mark.parametrize("col,val", [
    ("weekday", 9), ("month", 13), ("month_day", 32),
    ("tz_name", "Bogus/Zone"), ("interval_seconds", 0),
])
def test_corrupt_row_variants_quarantined(tmp_path, col, val):
    import sqlite3
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    kind = {"weekday": "weekly", "month": "yearly",
            "month_day": "monthly", "tz_name": "daily",
            "interval_seconds": "interval"}[col]
    j = s.create(Job(goal="gym", kind=kind, weekday=0,
                     month=2, month_day=29,
                     daily_time="09:00",
                     interval_seconds=3600,
                     toggle="proactive_scheduled"))
    conn = sqlite3.connect(str(Path(tmp_path) / "brain.db"))
    conn.execute(f"UPDATE jobs SET {col}=? WHERE id=?",
                 (val, j.id))
    conn.commit()
    conn.close()
    out = s.run_due(NOW + 400 * 86400)
    assert runs == []
    assert out and out[0]["status"] != "done", out

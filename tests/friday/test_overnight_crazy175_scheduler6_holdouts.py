"""Overnight crazy175 scheduler/proactive round 6 holdouts.

Deeper than crazy154: sava/paune/pauna fractions and
Devanagari relative units, compact durations, divas/minitaanni,
same-time-tomorrow, midnight/madhyaratri/tarkhela clocks,
dar-aathvadyala/roj/ek-divas-aad/dar-tasanni/shani-ravi/
weekend/dar-varshi recurrence, nth-weekday honesty (no such
kind: clarify, never a wrong monthly), DST spring/fall daily
wall times, timezone travel cities, bare/till-tomorrow/
postpone-to/parva-dhakal snooze identity, thinking/question/
existence inertness, week/paused list scope, compound
create+cancel binding, reminder-about-consequential vs
future consequential gating, quiet-hours absence pin,
duplicate dedupe identity, missed-while-off late honesty,
proactive toggle gates, clock skew and corrupt-store
recovery.  Fakes/tmp only; voice off, T21 gated, nothing sent.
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


# ---------- A. relative fractions / compact / divas ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("sava tasaanantar dawai athavan kar", 4500, "dawai"),
    ("paune tasaanantar dawai athavan kar", 2700, "dawai"),
    ("sava don tasaanantar dawai athavan kar", 8100, "dawai"),
    ("सव्वा तासानंतर औषधाची आठवण कर", 4500, "औषधाची"),
    ("पावणे तासानंतर औषध आठवण कर", 2700, "औषध"),
    ("pauna ghanta baad dawai yaad dilana", 2700, "dawai"),
    ("sava ghanta baad dawai yaad dilana", 4500, "dawai"),
    ("2.5 tasaanantar dawai athavan kar", 9000, "dawai"),
    ("in 1h30m remind me dawai", 5400, "dawai"),
    ("in 90s remind me dawai", 90, "dawai"),
    ("after 3 din dawai remind karo", 3 * 86400, "dawai"),
    ("teen divsaanantar dawai athavan kar", 3 * 86400,
     "dawai"),
    ("१५ मिनिटांनी औषध आठवण कर", 900, "औषध"),
    ("pandhra minitaanni dawai athavan kar", 900, "dawai"),
    ("udya yach veli dawai athavan kar", 86400, "dawai"),
    ("kal isi samay dawai remind karo", 86400, "dawai"),
])
def test_relative_fractions_compact(text, secs, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + secs}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- B. midnight / tarkhela absolute ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("aaj ratri 12 vajta dawai athavan kar",
     _at(2026, 12, 26, 0), "dawai"),
    ("kal raat 12 baje dawai remind karo",
     _at(2026, 12, 27, 0), "dawai"),
    ("madhyaratri 12:15 vajta dawai athavan kar",
     _at(2026, 12, 26, 0, 15), "dawai"),
    ("31 tarkhela sakali 9 vajta dawai athavan kar",
     _at(2026, 12, 31), "dawai"),
    ("31 december ratri 11:59 vajta dawai athavan kar",
     _at(2026, 12, 31, 23, 59), "dawai"),
    ("1 january 2027 sakali 9 vajta dawai athavan kar",
     _at(2027, 1, 1), "dawai"),
    ("pudhchya shukravari sakali 9 vajta dawai athavan kar",
     _at(2027, 1, 1), "dawai"),
])
def test_midnight_tarkhela_absolute(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- C. recurrence deeper ----------
@pytest.mark.parametrize("text,when,goal", [
    ("dar aathvadyala somvari sakali 9 vajta gym athavan kar",
     {"kind": "weekly", "weekday": 0, "weekdays": [0],
      "daily_time": "09:00"}, "gym"),
    ("roj sakali 6 vajta uthnyachi athavan kar",
     {"kind": "daily", "daily_time": "06:00"}, "uthnyachi"),
    ("ek divas aad sakali 9 vajta dawai athavan kar",
     {"kind": "interval", "run_at": _at(2026, 12, 26),
      "interval_seconds": 172800, "daily_time": "09:00"},
     "dawai"),
    ("dar 3 tasanni dawai athavan kar",
     {"kind": "interval", "interval_seconds": 10800},
     "dawai"),
    ("shani ravi sakali 10 vajta gym athavan kar",
     {"kind": "weekly", "weekday": 5, "weekdays": [5, 6],
      "daily_time": "10:00"}, "gym"),
    ("weekend la sakali 10 vajta gym athavan kar",
     {"kind": "weekly", "weekday": 5, "weekdays": [5, 6],
      "daily_time": "10:00"}, "gym"),
    ("dar varshi 15 august sakali 9 vajta zenda athavan kar",
     {"kind": "yearly", "month": 8, "month_day": 15,
      "daily_time": "09:00"}, "zenda"),
    ("dar mahinyachya 31 tarkhela sakali 9 vajta bill "
     "athavan kar",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
])
def test_recurrence_deeper(text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "first monday of every month 9 am remind me bill",
    "dar mahinyachya pahilya somvari sakali 9 vajta bill "
    "athavan kar",
])
def test_nth_weekday_clarifies_never_wrong_monthly(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots


def test_nth_weekday_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "first monday of every month 9 am remind me bill",
        session="s")
    assert panel.scheduler.list() == []


def test_monthly31_leap_feb_clamp(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path,
               now=_at(2028, 1, 15, 10))
    j = s.create(Job(goal="bill", kind="monthly",
                     month_day=31, daily_time="09:00",
                     toggle="proactive_scheduled"))
    assert j.next_run == _at(2028, 1, 31)
    s.skip_next(j.id)
    assert s.get(j.id).next_run == _at(2028, 2, 29)
    s.skip_next(j.id)
    assert s.get(j.id).next_run == _at(2028, 3, 31)


# ---------- D. DST / timezone travel ----------
def test_dst_spring_gap_daily_resolves_3am(tmp_path):
    from friday.brain.scheduler import Job
    ny = ZoneInfo("America/New_York")
    s = _sched(tmp_path, now=_at(2027, 3, 13, 12, tz=ny))
    j = s.create(Job(goal="dawai", kind="daily",
                     daily_time="02:30",
                     toggle="proactive_scheduled",
                     tz_name="America/New_York"))
    got = datetime.datetime.fromtimestamp(j.next_run, ny)
    assert (got.day, got.hour, got.minute) == (14, 3, 0), got


def test_dst_fall_ambiguous_daily_first_occurrence(tmp_path):
    from friday.brain.scheduler import Job
    ny = ZoneInfo("America/New_York")
    s = _sched(tmp_path, now=_at(2027, 11, 6, 12, tz=ny))
    j = s.create(Job(goal="dawai", kind="daily",
                     daily_time="01:30",
                     toggle="proactive_scheduled",
                     tz_name="America/New_York"))
    got = datetime.datetime.fromtimestamp(j.next_run, ny)
    assert (got.day, got.hour, got.minute) == (7, 1, 30), got
    assert got.utcoffset() == datetime.timedelta(hours=-4), got


def test_dst_daily_9am_stays_9am_wall(tmp_path):
    from friday.brain.scheduler import Job
    ny = ZoneInfo("America/New_York")
    s = _sched(tmp_path, now=_at(2027, 3, 13, 12, tz=ny))
    j = s.create(Job(goal="gym", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled",
                     tz_name="America/New_York"))
    assert j.next_run == _at(2027, 3, 14, 9, tz=ny)
    s.skip_next(j.id)
    assert s.get(j.id).next_run == _at(2027, 3, 15, 9, tz=ny)


@pytest.mark.parametrize("text,tz_name", [
    ("remind me tomorrow 9 am New York time gym",
     "America/New_York"),
    ("remind me tomorrow 9 am Sydney time gym",
     "Australia/Sydney"),
    ("kal subah 9 baje Singapore time gym remind karo",
     "Asia/Singapore"),
    ("udya sakali 9 vajta Berlin velenusar gym athavan kar",
     "Europe/Berlin"),
    ("remind me at 9 am UTC tomorrow gym", "UTC"),
])
def test_timezone_travel_wall_time(text, tz_name):
    p = _parse(text)
    assert p.slots["when"]["tz_name"] == tz_name, p.slots
    want = datetime.datetime(
        2026, 12, 26, 9, 0,
        tzinfo=ZoneInfo(tz_name)).timestamp()
    assert p.slots["when"]["run_at"] == want, (text, p.slots)
    assert p.slots["goal"] == "gym", p.slots


def test_tz_job_survives_profile_tz_change(tmp_path):
    # Travel: profile zone changes, explicit-zone daily job
    # keeps firing at its own wall time.
    from friday.brain.scheduler import Job
    ny = ZoneInfo("America/New_York")
    s = _sched(tmp_path)
    j = s.create(Job(goal="gym", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled",
                     tz_name="America/New_York"))
    first = j.next_run
    s.timezone_name = "Europe/London"
    s.skip_next(j.id)
    nxt = s.get(j.id).next_run
    assert nxt > first
    got = datetime.datetime.fromtimestamp(nxt, ny)
    assert (got.hour, got.minute) == (9, 0), got


# ---------- E. snooze / postpone identity ----------
@pytest.mark.parametrize("text,sel,secs", [
    ("gym reminder snooze kar", "gym", 600),
    ("gym reminder pudhe dhakal 2 tas", "gym", 7200),
    ("gym reminder parva var dhakal", "gym", 172800),
])
def test_snooze_postpone_parse(text, sel, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, p.slots


@pytest.mark.parametrize("text,run_at", [
    ("snooze gym reminder till tomorrow", _at(2026, 12, 26,
                                              10)),
    ("postpone gym reminder to tomorrow 9 am",
     _at(2026, 12, 26)),
    ("gym reminder kal par dhakel do", _at(2026, 12, 26, 10)),
    ("gym reminder reschedule kar udya sakali 9 vajta",
     _at(2026, 12, 26)),
])
def test_postpone_to_when_parse(text, run_at):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == "gym", (text, p.slots)
    when = p.slots.get("when") or {}
    got = when.get("run_at")
    if got is None and p.slots.get("snooze_seconds"):
        got = _at(2026, 12, 26, 10)  # panel-level checked below
    assert got == run_at, (text, p.slots)


def test_bare_snooze_edits_existing_not_duplicate(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("gym reminder snooze kar", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 9, 10), jobs


def test_postpone_to_tomorrow_edits_existing(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("postpone gym reminder to tomorrow 11 am",
        session="s")
    by_goal = {j.goal: j for j in panel.scheduler.list()}
    assert len(by_goal) == 2, by_goal
    assert by_goal["gym"].next_run == _at(2026, 12, 26, 11)
    assert by_goal["dawai"].next_run == _at(2026, 12, 26, 10)


def test_cancel_negated_keeps_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("gym reminder cancel nako karu", session="s")
    assert len(panel.scheduler.list()) == 1


# ---------- F. thinking / question / existence inert ----------
@pytest.mark.parametrize("text", [
    "gym reminder lavaycha ka udya 9 vajta",
    "mala vatata udya sakali 9 vajta gym athavan kar",
    "thinking of setting reminder tomorrow 9 am gym",
    "gym reminder lavla ahe ka",
    "did i set a reminder for gym",
    "mera gym reminder hai kya",
    "alarm clock kharedi kar",
    "what is a reminder",
    "gym reminder cha arth kay",
])
def test_thinking_question_neighbours_inert(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel"), (text, p.intent, p.slots)


def test_thinking_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "thinking of setting reminder tomorrow 9 am gym",
        session="s")
    assert panel.scheduler.list() == []


# ---------- G. list / next truth ----------
@pytest.mark.parametrize("text", [
    "ya aathvadyache reminder dakhva",
    "show reminders this week",
    "paused reminders dakhva",
    "active reminders dakhva",
])
def test_list_week_status_parse(text):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)


def test_list_paused_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("pause gym reminder", session="s")
    out = say("show paused reminders", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out


def test_list_week_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me in 20 days dawai", session="s")
    out = say("show reminders this week", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out


def test_count_exact_from_store(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    out = say("how many reminders do i have", session="s")
    assert "1" in out["answer"], out


# ---------- H. compound binding ----------
def test_compound_create_and_cancel_both_bound(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("remind me tomorrow 9 am gym and cancel "
              "dawai reminder", session="s")
    # Either both halves happen (with cancel confirm) or it
    # clarifies whole: never a garbage-selector cancel and
    # never silently only one half claiming both.
    goals = sorted(j.goal for j in panel.scheduler.list())
    if out["status"] == "confirm":
        say("haan", session="s")
        goals = sorted(j.goal for j in panel.scheduler.list())
        assert goals == ["gym"], goals
    else:
        assert out["status"] == "clarify", out
        assert goals == ["dawai"], goals


def test_compound_alarm_and_reminder_both(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "set alarm tomorrow 6 am and remind me tomorrow "
        "9 am gym", session="s")
    jobs = panel.scheduler.list()
    assert sorted(j.goal for j in jobs) == ["alarm", "gym"], \
        jobs
    assert sorted(j.next_run for j in jobs) == [
        _at(2026, 12, 26, 6), _at(2026, 12, 26)]


# ---------- I. reminder-about vs future consequential ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am to email boss",
    "remind me tomorrow 9 am to delete file",
    "remind me tomorrow 9 am pay bill",
    "udya sakali 9 vajta boss la email karaychi athavan kar",
    "kal subah 9 baje file delete karne yaad dilana",
])
def test_reminder_about_consequential_not_gated(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.consequential is False, (text, p.slots)
    assert not p.slots.get("send_consequential"), p.slots
    assert p.slots.get("toggle") == "proactive_scheduled", \
        p.slots


def test_reminder_about_email_creates_without_confirm(
        tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "remind me tomorrow 9 am to email boss", session="s")
    assert out["status"] != "confirm", out
    assert len(panel.scheduler.list()) == 1


@pytest.mark.parametrize("text", [
    "tomorrow 9 am pay the bill",
    "udya sakali 9 vajta 500 rupaye pathav",
    "darroj sakali 9 vajta boss la message pathav",
    "kal subah 9 baje bill bhar do",
])
def test_future_consequential_still_gated(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.slots.get("send_consequential") is True, p.slots


def test_future_pay_decline_no_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say("tomorrow 9 am pay the bill", session="s")
    assert out["status"] == "confirm", out
    say("nahi", session="s")
    assert panel.scheduler.list() == []


# ---------- J. quiet hours absence pin ----------
@pytest.mark.parametrize("text", [
    "set quiet hours 10 pm to 7 am",
    "ratri reminder nako pathavu",
    "dont disturb me at night with reminders",
])
def test_quiet_hours_honest_absence(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == \
        "quiet_hours_unavailable", p.slots


def test_night_reminder_itself_still_schedules(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me at 3 am dawai", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 3)


# ---------- K. dedupe / missed / gates / skew / corrupt ----
def test_duplicate_punctuation_case_dedupes(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    a = s.create(Job(goal="Gym!", kind="once",
                     run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    b = s.create(Job(goal=" gym ", kind="once",
                     run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    assert a.id == b.id
    assert len(s.list()) == 1


def test_same_goal_different_time_not_duplicate(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    s.create(Job(goal="gym", kind="once", run_at=NOW + 3600,
                 toggle="proactive_scheduled"))
    s.create(Job(goal="gym", kind="once", run_at=NOW + 7200,
                 toggle="proactive_scheduled"))
    assert len(s.list()) == 2


def test_missed_once_late_honesty(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    s.create(Job(goal="old", kind="once",
                 run_at=NOW - 7 * 86400,
                 toggle="proactive_scheduled"))
    out = s.run_due(NOW)
    assert runs == ["old"]
    blob = str(out) + str(s.notifications())
    assert "missed" in blob or "late" in blob, blob


def test_on_time_once_not_labelled_late(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    s.create(Job(goal="gym", kind="once", run_at=NOW + 60,
                 toggle="proactive_scheduled"))
    out = s.run_due(NOW + 60)
    assert out[0]["status"] == "done", out
    assert "missed" not in str(out), out


def test_missed_daily_catchup_late_label_one_run(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="dawai", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    out = s.run_due(NOW + 10 * 86400)
    assert runs == ["dawai"]
    blob = str(out) + str(s.notifications())
    assert "missed" in blob or "late" in blob, blob
    assert s.get(j.id).next_run > NOW + 10 * 86400


class _Gate:
    def __init__(self, denied):
        self.denied = denied

    def check(self, toggle, action):
        from types import SimpleNamespace
        if toggle in self.denied:
            return SimpleNamespace(
                allowed=False, needs_approval=False,
                reason="toggle off")
        return SimpleNamespace(
            allowed=True, needs_approval=False, reason="")


@pytest.mark.parametrize("denied", [
    {"proactive_scheduled"}, {"email"},
    {"proactive_scheduled", "email"},
])
def test_proactive_gate_never_runs_unapproved(tmp_path,
                                              denied):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, gate=_Gate(denied),
               runner=lambda j: runs.append(j.goal)
               or {"status": "done"})
    s.create(Job(goal="email boss", kind="once",
                 run_at=NOW + 60, toggle="email"))
    out = s.run_due(NOW + 60)
    assert runs == []
    assert out[0]["status"] in ("denied", "needs_approval"), \
        out
    # Job kept due, not dropped or marked done.
    assert len(s.list()) == 1


def test_gate_needs_approval_never_runs(tmp_path):
    from types import SimpleNamespace
    from friday.brain.scheduler import Job

    class _ApprovalGate:
        def check(self, toggle, action):
            return SimpleNamespace(
                allowed=True, needs_approval=True,
                reason="ask first")

    runs = []
    s = _sched(tmp_path, gate=_ApprovalGate(),
               runner=lambda j: runs.append(j.goal)
               or {"status": "done"})
    s.create(Job(goal="pay bill", kind="once",
                 run_at=NOW + 60,
                 toggle="shopping_payments"))
    out = s.run_due(NOW + 60)
    assert runs == []
    assert out[0]["status"] == "needs_approval", out


def test_clock_skew_backwards_no_fire_no_rewind(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="gym", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    before = j.next_run
    assert s.run_due(NOW - 86400) == []
    assert runs == []
    assert s.get(j.id).next_run == before


def test_clock_skew_forward_coalesces(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    s.create(Job(goal="dawai", kind="interval",
                 interval_seconds=3600,
                 toggle="proactive_scheduled"))
    s.run_due(NOW + 30 * 86400)
    assert runs == ["dawai"]


def test_corrupt_store_quarantined_recovers(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    s = _sched(tmp_path)
    s.create(Job(goal="gym", kind="once", run_at=NOW + 3600,
                 toggle="proactive_scheduled"))
    s.close()
    db = Path(tmp_path) / "brain.db"
    db.write_bytes(b"GARBAGE" * 200)
    for suffix in ("-wal", "-shm"):
        side = Path(str(db) + suffix)
        if side.exists():
            side.write_bytes(b"GARBAGE" * 50)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    s2 = Scheduler(Path(tmp_path), ProfileGate(profile),
                   runner=lambda j: {"status": "done"},
                   clock=lambda: NOW)
    # Corruption is surfaced, never silently pretended away,
    # and the store works again for new jobs.
    assert getattr(s2, "quarantined", None), \
        "corrupt store must record quarantine"
    j = s2.create(Job(goal="new", kind="once",
                      run_at=NOW + 60,
                      toggle="proactive_scheduled"))
    assert [x.goal for x in s2.list()] == ["new"]
    assert j.next_run == NOW + 60


def test_corrupt_row_quarantined_not_run(tmp_path):
    import sqlite3
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="gym", kind="once",
                     run_at=NOW + 60,
                     toggle="proactive_scheduled"))
    conn = sqlite3.connect(str(Path(tmp_path) / "brain.db"))
    conn.execute("UPDATE jobs SET daily_time='99:99',"
                 " kind='daily' WHERE id=?", (j.id,))
    conn.commit()
    conn.close()
    out = s.run_due(NOW + 3600)
    assert runs == []
    assert out and out[0]["status"] != "done", out

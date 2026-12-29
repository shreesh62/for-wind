"""Overnight crazy110 scheduler/proactive round 3 holdouts.

Unseen shapes beyond crazy78/45/96/schededit24/paneljobs22:
named timers (identity), snooze/skip/pause selector scope,
ordinal cancel, pause/resume-all, next-fire and paused-count
answers from the store, zero bounds never widening to
unbounded, conditional and schedule-then-cancel inertness,
twice-daily explicit times, two timers in one command,
scheduled message gating, Marathi/Devanagari pause/timer/
alarm, DST weekly/monthly/yearly, Feb29/month-end advance,
resume past end, corrupt/duplicate/secret rows, concurrent
create dedupe.  Fakes/tmp only; voice off, T21 gated.
"""
from __future__ import annotations

import datetime
import os
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, now=NOW):
    from friday.conversation.parser import parse
    return parse(text, now=now, tz="Asia/Kolkata")


def _at(y, m, d, h=9, mi=0):
    return datetime.datetime(y, m, d, h, mi, tzinfo=IST).timestamp()


def _panel(tmp_path, now=NOW):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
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


# ---------- A. named timers keep identity ----------
@pytest.mark.parametrize("text,goal", [
    ("set a pasta timer for 10 minutes", "pasta timer"),
    ("set a chai timer for 10 minutes", "chai timer"),
    ("10 minute ka pasta timer lagao", "pasta timer"),
    ("pasta timer 10 minute ka lagao", "pasta timer"),
])
def test_named_timer_goal_kept(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + 600}, p.slots


def test_two_named_timers_same_duration_both_exist(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("set a pasta timer for 10 minutes", session="s")
    say("set a chai timer for 10 minutes", session="s")
    assert sorted(j.goal for j in panel.scheduler.list()) == \
        ["chai timer", "pasta timer"]
    out = say("cancel the pasta timer", session="s")
    assert out["status"] == "confirm" and "pasta" in out["answer"]
    say("haan", session="s")
    assert [j.goal for j in panel.scheduler.list()] == ["chai timer"]


def test_named_timer_remaining_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("set a pasta timer for 10 minutes", session="s")
    say("set a chai timer for 30 minutes", session="s")
    p = _parse("pasta timer kitna bacha hai")
    assert p.intent == "schedule_list", (p.intent, p.slots)
    assert p.slots.get("speech_act") == "timer_remaining"
    assert p.slots.get("selector") == "pasta"
    out = say("pasta timer kitna bacha hai", session="s")
    assert "pasta" in out["answer"] and "10 minute" in out["answer"], out


# ---------- B. snooze/skip selector scope ----------
@pytest.mark.parametrize("text,sel,secs", [
    ("gym reminder ko 10 minute snooze karo", "gym", 600),
    ("snooze the gym reminder by 10 minutes", "gym", 600),
    ("alarm snooze karo 5 minute", "alarm", 300),
    ("dawai reminder 15 minute postpone karo", "dawai", 900),
])
def test_snooze_selector_kept(text, sel, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, (text, p.slots)


def test_snooze_named_not_earliest_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("set an alarm for tomorrow 6 am", session="s")
    say("remind me tomorrow 9 am gym", session="s")
    say("gym reminder ko 10 minute snooze karo", session="s")
    by_goal = {j.goal: j for j in panel.scheduler.list()}
    assert by_goal["alarm"].next_run == _at(2026, 12, 26, 6)
    assert by_goal["gym"].next_run == _at(2026, 12, 26, 9, 10)


@pytest.mark.parametrize("text,count", [
    ("skip next two gym reminders", 2),
    ("agle do gym reminder skip karo", 2),
    ("skip next 3 gym reminders", 3),
])
def test_skip_n_parse(text, count):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("action") == "skip_next", p.slots
    assert p.slots.get("skip_count") == count, p.slots
    assert "gym" in (p.slots.get("selector") or ""), p.slots


def test_skip_two_occurrences_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am gym", session="s")
    before = panel.scheduler.list()[0]
    say("skip next two gym reminders", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].id == before.id
    assert jobs[0].next_run == _at(2026, 12, 28), jobs
    assert jobs[0].kind == "daily"


# ---------- C. ordinal + all-scope control ----------
def _seed_three(panel):
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("remind me tomorrow 11 am rent", session="s")


@pytest.mark.parametrize("text,gone", [
    ("pehla reminder cancel karo", "gym"),
    ("dusra wala reminder cancel karo", "dawai"),
    ("second reminder cancel karo", "dawai"),
    ("teesra reminder cancel karo", "rent"),
    ("last wala reminder cancel karo", "rent"),
])
def test_ordinal_cancel_exact(tmp_path, text, gone):
    panel = _panel(tmp_path)
    _seed_three(panel)
    out = panel.conversation.handle(text, session="s")
    assert out["status"] == "confirm", out
    assert gone in out["answer"], out
    panel.conversation.handle("haan", session="s")
    left = sorted(j.goal for j in panel.scheduler.list())
    assert gone not in left and len(left) == 2, left


def test_ordinal_out_of_range_inert(tmp_path):
    panel = _panel(tmp_path)
    _seed_three(panel)
    out = panel.conversation.handle(
        "paanchva reminder cancel karo", session="s")
    assert out["status"] == "clarify", out
    assert len(panel.scheduler.list()) == 3


@pytest.mark.parametrize("text", [
    "pause all reminders", "saare reminders pause karo",
    "sab reminders pause karo",
])
def test_pause_all_parse(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("action") == "pause", p.slots
    assert p.slots.get("all") is True, p.slots


def test_pause_resume_all_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    _seed_three(panel)
    say("set an alarm for tomorrow 6 am", session="s")
    out = say("pause all reminders", session="s")
    states = {j.goal: j.status for j in panel.scheduler.list()}
    assert states == {"gym": "paused", "dawai": "paused",
                      "rent": "paused", "alarm": "active"}, (out, states)
    say("resume all reminders", session="s")
    states = {j.goal: j.status for j in panel.scheduler.list()}
    assert set(states.values()) == {"active"}, states
    # Same fake clock: resume shifts by a zero span.
    assert sorted(j.next_run for j in panel.scheduler.list()
                  if j.goal != "alarm") == [
        _at(2026, 12, 26, 9), _at(2026, 12, 26, 10),
        _at(2026, 12, 26, 11)]


# ---------- D. next-fire / paused count from store ----------
@pytest.mark.parametrize("text,scope", [
    ("mera agla reminder kab hai", "reminder"),
    ("next reminder kab hai", "reminder"),
    ("when is my next reminder", "reminder"),
    ("अगला रिमाइंडर कब है", "reminder"),
    ("pudhcha reminder kadhi aahe", "reminder"),
    ("alarm kitne baje ka hai", "alarm"),
    ("mera agla alarm kab hai", "alarm"),
])
def test_next_fire_parse(text, scope):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent, p.slots)
    assert p.slots.get("speech_act") == "next_job", (text, p.slots)
    assert p.slots.get("scope") == scope, (text, p.slots)


def test_next_fire_exact_and_paused_excluded(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 10 am dawai", session="s")
    say("remind me tomorrow 9 am gym", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    out = say("mera agla reminder kab hai", session="s")
    assert "gym" in out["answer"] and "09:00" in out["answer"], out
    assert "dawai" not in out["answer"], out
    say("gym reminder pause kar do", session="s")
    out = say("mera agla reminder kab hai", session="s")
    assert "dawai" in out["answer"], out
    out = say("alarm kitne baje ka hai", session="s")
    assert "alarm" in out["answer"] and "06:00" in out["answer"], out


def test_next_fire_empty_honest(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "mera agla reminder kab hai", session="s")
    assert "koi" in out["answer"].lower() or \
        "no " in out["answer"].lower(), out
    assert panel.scheduler.list() == []


def test_paused_count_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    _seed_three(panel)
    say("gym reminder pause kar do", session="s")
    p = _parse("kitne paused jobs hain")
    assert p.slots.get("speech_act") == "count_jobs", p.slots
    assert p.slots.get("status") == "paused", p.slots
    out = say("kitne paused jobs hain", session="s")
    assert out["answer"].startswith("1 "), out
    assert "gym" in out["answer"] and "dawai" not in out["answer"], out
    out = say("paused reminders dikhao", session="s")
    assert "gym" in out["answer"] and "dawai" not in out["answer"], out


# ---------- E. zero bounds / inert compounds ----------
@pytest.mark.parametrize("text", [
    "remind me daily 9 am medicine only 0 times",
    "remind me roz 9 am dawai sirf 0 baar",
    "remind me daily 9 am medicine for 0 days",
    "remind me roz 9 am dawai 0 din tak",
])
def test_zero_bound_never_unbounded(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)


def test_zero_bound_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me daily 9 am medicine only 0 times", session="s")
    assert panel.scheduler.list() == []


@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym and cancel it",
    "remind me kal subah 9 baje gym aur cancel bhi kar dena",
    "if it rains remind me tomorrow 9 am umbrella",
    "agar barish ho to kal 9 am remind karna umbrella",
])
def test_inert_compounds_create_nothing(tmp_path, text):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(text, session="s")
    assert panel.scheduler.list() == [], (text, out)
    assert out["status"] in ("clarify", "done"), (text, out)


def test_conditional_parse_clarifies():
    p = _parse("if it rains remind me tomorrow 9 am umbrella")
    assert p.intent == "answer", (p.intent, p.slots)
    assert p.slots.get("answer_intent") == "conditional_schedule"


# ---------- F. explicit multi-time / multi-timer ----------
@pytest.mark.parametrize("text", [
    "remind me twice a day 9 am and 9 pm dawai",
    "din me do baar 9 am aur 9 pm dawai remind karo",
])
def test_twice_daily_explicit_times(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "daily", (text, p.slots)
    assert p.slots["when"].get("daily_times") == \
        ["09:00", "21:00"], (text, p.slots)


def test_twice_daily_creates_two_jobs(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me twice a day 9 am and 9 pm dawai", session="s")
    jobs = panel.scheduler.list()
    assert sorted(j.daily_time for j in jobs) == ["09:00", "21:00"]
    assert all(j.goal == "dawai" and j.kind == "daily" for j in jobs)


def test_two_timers_one_command(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "5 aur 10 minute ke do timer lagao", session="s")
    assert sorted(j.next_run for j in panel.scheduler.list()) == \
        [NOW + 300, NOW + 600]


# ---------- G. scheduled message + taal edit ----------
def test_scheduled_message_gated_not_queued_now(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "kal subah 9 baje unnati ko message karna hi",
        session="s")
    # Consequential send confirms before any job exists.
    assert out["status"] == "confirm", out
    assert panel.scheduler.list() == [], out
    panel.conversation.handle("haan", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].toggle == "messaging", jobs
    assert jobs[0].next_run == _at(2026, 12, 26), jobs


@pytest.mark.parametrize("text,shift", [
    ("gym reminder ko kal tak taal do", 86400),
    ("gym reminder next week kar do", 7 * 86400),
])
def test_taal_shift_edit_parse(text, shift):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("selector") == "gym", p.slots
    assert p.slots.get("snooze_seconds") == shift, p.slots


def test_taal_preserves_time_and_recurrence(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am gym", session="s")
    say("gym reminder ko kal tak taal do", session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "daily"
    assert job.next_run == _at(2026, 12, 27), job


# ---------- H. Marathi / Devanagari control ----------
@pytest.mark.parametrize("text,action", [
    ("gym reminder thambav", "pause"),
    ("जिम रिमाइंडर रोक दो", "pause"),
    ("timer thambav", "pause"),
    ("टाइमर रोक दो", "pause"),
    ("gym reminder punha chalu kar", "resume"),
    ("टाइमर फिर चालू करो", "resume"),
])
def test_marathi_devanagari_pause_resume(text, action):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("action") == action, (text, p.slots)


def test_devanagari_timer_and_alarm_create(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("10 मिनट का टाइमर लगाओ", session="s")
    say("कल सुबह 6 बजे का अलार्म लगाओ", session="s")
    jobs = panel.scheduler.list()
    assert sorted(j.next_run for j in jobs) == \
        [NOW + 600, _at(2026, 12, 26, 6)], jobs
    assert any("timer" in j.goal for j in jobs), jobs
    assert any("alarm" in j.goal for j in jobs), jobs


def test_marathi_cancel_radd(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("gym cha reminder radd kar", session="s")
    assert out["status"] == "confirm", out
    say("haan", session="s")
    assert panel.scheduler.list() == []


# ---------- I. recurrence advance edges (core) ----------
def test_monthly_31_clamp_then_return(tmp_path):
    from friday.brain.scheduler import Job, _next_monthly
    jan31 = _at(2027, 1, 31, 10)
    assert _next_monthly(31, "09:00", jan31, "Asia/Kolkata") == \
        _at(2027, 2, 28)
    feb28 = _at(2027, 2, 28, 10)
    assert _next_monthly(31, "09:00", feb28, "Asia/Kolkata") == \
        _at(2027, 3, 31)
    s = _sched(tmp_path, now=jan31)
    j = s.create(Job(goal="rent", kind="monthly", month_day=31,
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    assert j.next_run == _at(2027, 2, 28)
    s.run_due(_at(2027, 2, 28, 9, 1))
    assert s.get(j.id).next_run == _at(2027, 3, 31)


def test_yearly_feb29_clamp_then_return(tmp_path):
    from friday.brain.scheduler import Job
    now = _at(2027, 6, 1, 10)
    s = _sched(tmp_path, now=now)
    j = s.create(Job(goal="leap", kind="yearly", month=2,
                     month_day=29, daily_time="09:00",
                     toggle="proactive_scheduled"))
    assert j.next_run == _at(2028, 2, 29)
    s.run_due(_at(2028, 2, 29, 9, 1))
    assert s.get(j.id).next_run == _at(2029, 2, 28)
    s.run_due(_at(2029, 2, 28, 9, 1))
    assert s.get(j.id).next_run == _at(2030, 2, 28)


@pytest.mark.parametrize("fn,args,now_dt,expected", [
    ("weekly", (6, "02:30"),
     datetime.datetime(2027, 3, 13, 12,
                       tzinfo=ZoneInfo("America/New_York")),
     "2027-03-14 03:00"),
    ("monthly", (14, "02:30"),
     datetime.datetime(2027, 3, 1, 12,
                       tzinfo=ZoneInfo("America/New_York")),
     "2027-03-14 03:00"),
    ("yearly", (3, 14, "02:30"),
     datetime.datetime(2027, 1, 1, 12,
                       tzinfo=ZoneInfo("America/New_York")),
     "2027-03-14 03:00"),
    ("weekly", (6, "01:30"),
     datetime.datetime(2027, 11, 6, 12,
                       tzinfo=ZoneInfo("America/New_York")),
     "2027-11-07 01:30"),
])
def test_dst_gap_fold_all_kinds(fn, args, now_dt, expected):
    import friday.brain.scheduler as sch
    func = {"weekly": sch._next_weekly,
            "monthly": sch._next_monthly,
            "yearly": sch._next_yearly}[fn]
    ts = func(*args, now_dt.timestamp(), "America/New_York")
    got = datetime.datetime.fromtimestamp(
        ts, ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M")
    assert got == expected


def test_resume_past_ends_at_ends_not_fires(tmp_path):
    from friday.brain.scheduler import Job
    clock = {"now": NOW}
    runs = []
    s = _sched(tmp_path, runner=lambda j: runs.append(j.goal) or
               {"status": "done"})
    s.clock = lambda: clock["now"]
    j = s.create(Job(goal="dawai", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled",
                     ends_at=_at(2026, 12, 27, 23, 59)))
    s.pause(j.id)
    clock["now"] = _at(2027, 1, 5, 10)
    resumed = s.resume(j.id)
    assert resumed is not None and resumed.status == "done", resumed
    s.run_due(clock["now"] + 60)
    assert runs == []
    assert s.list() == []


def test_max_runs_skip_does_not_consume(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j: runs.append(j.goal) or
               {"status": "done"})
    j = s.create(Job(goal="dawai", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled", max_runs=1))
    s.skip_next(j.id)
    s.run_due(_at(2026, 12, 27, 9, 1))
    s.run_due(_at(2026, 12, 28, 9, 1))
    assert runs == ["dawai"]
    assert s.list() == []


# ---------- J. corrupt / duplicate / secret store ----------
def _insert_raw(sched, **cols):
    base = dict(id="rawjob000001", goal="raw", toggle="browser",
                kind="once", run_at=NOW + 3600, interval_seconds=None,
                daily_time="", watch_path="",
                missed_policy="run_once", next_run=NOW + 3600,
                last_run=None, last_status="", status="active",
                watch_state="", created_at=NOW)
    base.update(cols)
    keys = ",".join(base)
    marks = ",".join("?" * len(base))
    with sched._lock:
        sched._conn.execute(
            f"INSERT INTO jobs ({keys}) VALUES ({marks})",
            tuple(base.values()))
        sched._conn.commit()
    return base["id"]


def test_corrupt_recurrence_quarantined_not_run(tmp_path):
    runs = []
    s = _sched(tmp_path, runner=lambda j: runs.append(j.goal) or
               {"status": "done"})
    _insert_raw(s, kind="daily", daily_time="99:99",
                next_run=NOW - 60)
    _insert_raw(s, id="rawjob000002", kind="weekly", weekday=9,
                daily_time="09:00", next_run=NOW - 60)
    _insert_raw(s, id="rawjob000003", kind="daily",
                daily_time="09:00", tz_name="Mars/Olympus",
                next_run=NOW - 60)
    results = s.run_due(NOW)
    assert runs == [], results
    assert s.list() == []
    assert {r["status"] for r in results} == {"invalid"}, results


def test_duplicate_rows_fire_once(tmp_path):
    runs = []
    s = _sched(tmp_path, runner=lambda j: runs.append(j.goal) or
               {"status": "done"})
    for i in range(3):
        _insert_raw(s, id=f"dupjob00000{i}", goal="dawai",
                    kind="daily", daily_time="09:00",
                    toggle="proactive_scheduled",
                    next_run=_at(2026, 12, 26))
    results = s.run_due(_at(2026, 12, 26, 9, 1))
    assert runs == ["dawai"], results
    assert sorted(r["status"] for r in results) == \
        ["done", "duplicate_skipped", "duplicate_skipped"]


def test_secret_goal_never_echoed_in_list(tmp_path):
    panel = _panel(tmp_path)
    secret = "sk-" + "a1b2c3d4" * 4
    _insert_raw(panel.scheduler, goal=f"check {secret}",
                next_run=NOW + 3600)
    for text in ("show my reminders", "how many reminders do i have",
                 "mera agla reminder kab hai"):
        out = panel.conversation.handle(text, session="s")
        assert secret not in out["answer"], (text, out)
    assert all(secret not in str(j.to_dict())
               for j in panel.scheduler.list())


def test_concurrent_create_same_job_single_row(tmp_path):
    from friday.brain.scheduler import Job
    s1 = _sched(tmp_path)
    s2 = _sched(tmp_path)
    barrier = threading.Barrier(2)
    errors = []

    def make(sched):
        try:
            barrier.wait(timeout=5)
            sched.create(Job(goal="dawai", kind="daily",
                             daily_time="09:00",
                             toggle="proactive_scheduled"))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=make, args=(s,))
               for s in (s1, s2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors, errors
    assert len(s1.list()) == 1, s1.list()


def test_cancel_then_create_race_single_outcome(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="dawai", kind="once", run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    assert s.cancel(j.id) is True
    assert s.cancel(j.id) is False
    again = s.create(Job(goal="dawai", kind="once",
                         run_at=NOW + 3600,
                         toggle="proactive_scheduled"))
    assert again.id != j.id
    assert [x.id for x in s.list()] == [again.id]


# ---------- K. proactive gating pins ----------
def test_waiting_approval_held_not_fired(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j: {
        "status": "waiting_approval", "detail": "needs ok"})
    j = s.create(Job(goal="send report", kind="once",
                     run_at=NOW + 60, toggle="messaging"))
    results = s.run_due(NOW + 120)
    # Send floor: approval needed at fire time, held --
    # never fired, never dropped, user notified.
    assert results[0]["status"] == "needs_approval", results
    job = s.get(j.id)
    assert job.status == "active" and job.next_run == NOW + 60
    assert runs == []
    assert s.notifications()


def test_global_pause_blocks_firing(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("proactive band karo", session="s")
    runs = []
    panel.scheduler.runner = lambda j: runs.append(j.goal) or {
        "status": "done"}
    results = panel.scheduler.run_due(_at(2026, 12, 26, 9, 1))
    assert runs == [], results
    assert len(panel.scheduler.list()) == 1


def test_missed_daily_catchup_once_no_burst(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, now=_at(2026, 12, 20, 10),
               runner=lambda j: runs.append(j.goal) or
               {"status": "done"})
    s.create(Job(goal="dawai", kind="daily", daily_time="09:00",
                 missed_policy="run_once",
                 toggle="proactive_scheduled"))
    s.run_due(_at(2026, 12, 25, 10))
    assert runs == ["dawai"]
    job = s.list()[0]
    assert job.next_run == _at(2026, 12, 26)


def test_past_once_skip_policy_notified_ended(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, now=_at(2026, 12, 24, 10),
               runner=lambda j: runs.append(j.goal) or
               {"status": "done"})
    s.create(Job(goal="old", kind="once",
                 run_at=_at(2026, 12, 25, 9),
                 missed_policy="skip",
                 toggle="proactive_scheduled"))
    results = s.run_due(_at(2026, 12, 26, 10))
    assert runs == [] and results[0]["status"] == "skipped_missed"
    assert s.list() == []


# ---------- L. neighbours stay in their lanes ----------
@pytest.mark.parametrize("text", [
    "pause the song",
    "timer kitna bacha hai song ka",
    "agla song kab hai",
    "if it rains tell me",
    "cancel the meeting tomorrow",
    "gym reminder band karna chahiye kya",
])
def test_neighbours_not_hijacked(text):
    p = _parse(text)
    assert p.slots.get("answer_intent") != "conditional_schedule", \
        (text, p.intent, p.slots)
    if text in ("pause the song", "agla song kab hai",
                "cancel the meeting tomorrow"):
        assert p.intent not in ("schedule_edit", "schedule_list",
                                "schedule_cancel"), \
            (text, p.intent, p.slots)

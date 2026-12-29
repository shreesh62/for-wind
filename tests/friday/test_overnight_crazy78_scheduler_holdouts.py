"""Overnight crazy78 scheduler round 2 holdouts (2026-12-25).

Fresh unseen shapes beyond crazy45/sched53/24: relative
months/years, next-weekday on the day itself, recurring
bounds (end date / count / for-N-days) and exceptions
(skip one occurrence, except-weekday), skip/postpone/
change edits, snooze chains resuming cadence, alarm vs
timer vs reminder count/list scope, exact-time cancel
among similar jobs, quiet-hours absence honesty, timezone
pinning vs profile travel, DST gap/fold, missed-while-off
exact policy, dedupe identity incl. bounds, edit identity/
history, proactive fire-time re-approval, secret payload
refusal, Hinglish/Marathi shapes.  Mechanisms, not phrases.
Fakes/tmp only; voice off, T21 gated, no sends.
"""
from __future__ import annotations

import datetime
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = ZoneInfo("Asia/Kolkata")
# Friday 2026-12-25 10:00 IST.
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, now=NOW):
    from friday.conversation.parser import parse
    return parse(text, now=now, tz="Asia/Kolkata")


def _at(year, month, day, hour=9, minute=0):
    return datetime.datetime(
        year, month, day, hour, minute, tzinfo=IST).timestamp()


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


# ---------- A. relative months/years, next-weekday ----------
@pytest.mark.parametrize("text,run_at", [
    ("remind me ek mahine baad 9 am rent", _at(2027, 1, 25)),
    ("remind me 2 mahine baad 9 am rent", _at(2027, 2, 25)),
    ("remind me 1 month later 9 am rent", _at(2027, 1, 25)),
    ("remind me in 3 months 9 am rent", _at(2027, 3, 25)),
    ("remind me ek saal baad 9 am rent", _at(2027, 12, 25)),
    ("remind me 1 year later 9 am rent", _at(2027, 12, 25)),
    ("remind me next month 9 am rent", _at(2027, 1, 25)),
    ("remind me agle mahine 9 am rent", _at(2027, 1, 25)),
    ("remind me agle saal 9 am rent", _at(2027, 12, 25)),
    ("remind me 2 din baad subah 9 baje dawai", _at(2026, 12, 27)),
    ("remind me do din baad 9 am dawai", _at(2026, 12, 27)),
])
def test_relative_month_year_exact(text, run_at):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)
    assert p.slots["goal"] in ("rent", "dawai"), (text, p.slots)


def test_relative_month_clamps_month_end():
    jan31 = _at(2027, 1, 31, 10)
    p = _parse("remind me ek mahine baad 9 am rent", now=jan31)
    assert p.slots["when"]["run_at"] == _at(2027, 2, 28), p.slots


@pytest.mark.parametrize("now,text,run_at", [
    # Friday: bare/next Monday is the coming Monday.
    (NOW, "remind me monday 9 am gym", _at(2026, 12, 28)),
    (NOW, "remind me next monday 9 am gym", _at(2026, 12, 28)),
    (NOW, "remind me agle somvaar 9 am gym", _at(2026, 12, 28)),
    # Monday itself: bare weekday later today is today,
    # past time rolls a week, "next" always means +7.
    (_at(2026, 12, 28, 10), "remind me monday 11 am gym",
     _at(2026, 12, 28, 11)),
    (_at(2026, 12, 28, 10), "remind me monday 9 am gym",
     _at(2027, 1, 4)),
    (_at(2026, 12, 28, 10), "remind me next monday 11 am gym",
     _at(2027, 1, 4, 11)),
    (_at(2026, 12, 28, 10), "remind me iss monday 11 am gym",
     _at(2026, 12, 28, 11)),
])
def test_next_weekday_semantics(now, text, run_at):
    p = _parse(text, now=now)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)


# ---------- B. recurring bounds + exceptions (parser) ----------
@pytest.mark.parametrize("text", [
    "remind me roz 9 am dawai 31 december tak",
    "remind me daily 9 am medicine until 31 december",
])
def test_recurring_end_date_carried(text):
    p = _parse(text)
    w = p.slots["when"]
    assert w["kind"] == "daily" and w["daily_time"] == "09:00", p.slots
    # Inclusive: the 31 Dec 09:00 occurrence still fires.
    assert w["ends_at"] >= _at(2026, 12, 31), p.slots
    assert w["ends_at"] < _at(2027, 1, 1, 9), p.slots
    assert "tak" not in p.slots["goal"] \
        and "until" not in p.slots["goal"], p.slots


@pytest.mark.parametrize("text,count", [
    ("remind me roz 9 am dawai sirf 5 baar", 5),
    ("remind me daily 9 am medicine only 5 times", 5),
    ("remind me har hafte somvaar 9 am gym 4 baar", 4),
])
def test_recurring_count_carried(text, count):
    p = _parse(text)
    assert p.slots["when"].get("max_runs") == count, p.slots
    assert "baar" not in p.slots["goal"] \
        and "times" not in p.slots["goal"], p.slots


@pytest.mark.parametrize("text", [
    "remind me daily 9 am medicine for 5 days",
    "remind me roz 9 am dawai 5 din tak",
])
def test_recurring_for_n_days_bounded(text):
    p = _parse(text)
    w = p.slots["when"]
    assert w["kind"] == "daily", p.slots
    # Occurrences Dec 26..30 (5) fire, Dec 31 does not.
    assert _at(2026, 12, 30) <= w["ends_at"] < _at(2026, 12, 31), \
        p.slots


def test_recurring_for_a_week_bounded():
    p = _parse("remind me roz 9 am dawai ek hafte ke liye")
    w = p.slots["when"]
    assert _at(2027, 1, 1) <= w["ends_at"] < _at(2027, 1, 2), p.slots
    assert "hafte" not in p.slots["goal"], p.slots


@pytest.mark.parametrize("text", [
    "remind me daily 9 am medicine except sunday",
    "remind me roz 9 am dawai sunday chhod ke",
])
def test_daily_except_weekday_is_weekly_set(text):
    p = _parse(text)
    assert p.slots["when"] == {
        "kind": "weekly", "weekday": 0,
        "weekdays": [0, 1, 2, 3, 4, 5],
        "daily_time": "09:00"}, p.slots
    assert "except" not in p.slots["goal"] \
        and "chhod" not in p.slots["goal"], p.slots


def test_create_with_skip_tomorrow_exception(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "remind me roz 9 am dawai lekin kal skip karna",
        session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, out
    assert jobs[0].kind == "daily", jobs
    assert jobs[0].goal == "dawai", jobs
    # Tomorrow (first occurrence) skipped, cadence intact.
    assert jobs[0].next_run == _at(2026, 12, 27), jobs


def test_engine_bounded_daily_stops(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me roz 9 am dawai sirf 2 baar", session="s")
    job = panel.scheduler.list()[0]
    assert job.max_runs == 2, job.to_dict()
    runs = []
    panel.scheduler.runner = lambda j: runs.append(j.goal) or {
        "status": "done"}
    panel.scheduler.run_due(_at(2026, 12, 26, 9, 1))
    panel.scheduler.run_due(_at(2026, 12, 27, 9, 1))
    panel.scheduler.run_due(_at(2026, 12, 28, 9, 1))
    assert runs == ["dawai", "dawai"], runs
    assert panel.scheduler.list() == []


# ---------- C. skip / postpone / change edits ----------
@pytest.mark.parametrize("text,selector", [
    ("skip tomorrow's gym reminder", "gym"),
    ("skip the next gym reminder", "gym"),
    ("kal wala gym reminder skip karo", "gym"),
    ("agle gym reminder ko skip karo", "gym"),
    ("ek baar gym reminder skip karo", "gym"),
])
def test_skip_one_is_edit_not_create(text, selector):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("action") == "skip_next", (text, p.slots)
    assert selector in (p.slots.get("selector") or ""), (text, p.slots)


@pytest.mark.parametrize("text", [
    "postpone gym reminder by a day",
    "gym reminder ek din aage kar do",
])
def test_postpone_a_day_is_snooze_edit(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("snooze_seconds") == 86400, (text, p.slots)
    assert "gym" in (p.slots.get("selector") or ""), (text, p.slots)


@pytest.mark.parametrize("text", [
    "change the gym reminder to 10 am",
    "move gym reminder to tomorrow 10 am",
    "change gym reminder to 10 am",
])
def test_change_move_is_edit_not_create(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert "gym" in (p.slots.get("selector") or ""), (text, p.slots)


def test_engine_skip_next_preserves_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am gym", session="s")
    before = panel.scheduler.list()[0]
    out = say("skip tomorrow's gym reminder", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, out
    assert jobs[0].id == before.id, jobs
    assert jobs[0].kind == "daily", jobs
    assert jobs[0].next_run == _at(2026, 12, 27), jobs


def test_engine_change_edits_same_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    before = panel.scheduler.list()[0]
    say("change the gym reminder to 10 am", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].id == before.id, jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 10), jobs


def test_snooze_chain_then_cadence_resumes(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am dawai", session="s")
    for _ in range(3):
        say("snooze karo 10 minute", session="s")
    job = panel.scheduler.list()[0]
    assert job.next_run == _at(2026, 12, 26, 9, 30), job
    runs = []
    panel.scheduler.runner = lambda j: runs.append(j.goal) or {
        "status": "done"}
    panel.scheduler.run_due(_at(2026, 12, 26, 9, 31))
    job = panel.scheduler.list()[0]
    assert runs == ["dawai"], runs
    # Snoozing shifted one occurrence only: back to 09:00.
    assert job.next_run == _at(2026, 12, 27, 9), job


# ---------- D. count/list scope, exact cancel ----------
def _seed_mixed(panel):
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    say("set a timer for 10 minutes", session="s")


@pytest.mark.parametrize("text,scope,count", [
    ("how many reminders do i have", "reminder", 2),
    ("mere kitne reminders hain", "reminder", 2),
    ("how many alarms do i have", "alarm", 1),
    ("kitne alarm lage hain", "alarm", 1),
    ("kitne timer chal rahe hain", "timer", 1),
    ("how many timers are running", "timer", 1),
    ("mere total kitne jobs hain", "all", 4),
])
def test_count_questions_exact_scope(tmp_path, text, scope, count):
    panel = _panel(tmp_path)
    _seed_mixed(panel)
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent, p.slots)
    assert p.slots.get("speech_act") == "count_jobs", (text, p.slots)
    assert p.slots.get("scope") == scope, (text, p.slots)
    out = panel.conversation.handle(text, session="s")
    assert out["answer"].startswith(f"{count} "), (text, out)


def test_list_alarms_scoped(tmp_path):
    panel = _panel(tmp_path)
    _seed_mixed(panel)
    out = panel.conversation.handle("show my alarms", session="s")
    assert "alarm" in out["answer"], out
    assert "gym" not in out["answer"], out
    assert "timer" not in out["answer"], out


def test_cancel_exact_time_among_similar(tmp_path):
    panel = _panel(tmp_path)
    _seed_mixed(panel)
    say = panel.conversation.handle
    out = say("cancel the 10 am gym reminder", session="s")
    assert out["status"] == "confirm", out
    assert "10" in out["answer"], out
    say("haan", session="s")
    left = sorted(j.next_run for j in panel.scheduler.list()
                  if j.goal == "gym")
    assert left == [_at(2026, 12, 26, 9)], left


# ---------- E. quiet-hours absence honesty ----------
@pytest.mark.parametrize("text", [
    "quiet hours on karo raat 10 se subah 7",
    "quiet hours set karo",
    "dnd on karo",
    "do not disturb mode on karo",
    "raat ko reminder mat bhejo",
    "don't send reminders at night",
    "raat 10 baje ke baad reminder mat bhejna",
])
def test_quiet_hours_honest_absence(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == \
        "quiet_hours_unavailable", (text, p.slots)
    assert p.consequential is False, (text, p.slots)


def test_engine_quiet_hours_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "quiet hours on karo raat 10 se subah 7", session="s")
    assert panel.scheduler.list() == [], out
    low = out["answer"].lower()
    assert "quiet" in low and ("nahi" in low or "not" in low
                               or "no " in low), out


# ---------- F. scheduler core: bounds/skip/dedupe/edit ----------
def test_scheduler_ends_at_and_max_runs(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j: runs.append(j.id) or {
        "status": "done"})
    j = s.create(Job(goal="dawai", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled",
                     ends_at=_at(2026, 12, 27, 23, 59)))
    s.run_due(_at(2026, 12, 26, 9, 1))
    s.run_due(_at(2026, 12, 27, 9, 1))
    s.run_due(_at(2026, 12, 28, 9, 1))
    assert len(runs) == 2, runs
    assert s.get(j.id).status == "done"
    assert s.list() == []


def test_scheduler_bound_before_first_occurrence_refused(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    with pytest.raises(ValueError):
        s.create(Job(goal="dawai", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled",
                     ends_at=_at(2026, 12, 25, 12)))
    with pytest.raises(ValueError):
        s.create(Job(goal="dawai", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled", max_runs=0))


def test_scheduler_skip_next_respects_end(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="dawai", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled",
                     ends_at=_at(2026, 12, 26, 23, 59)))
    skipped = s.skip_next(j.id)
    # Only occurrence was Dec 26; skipping it ends the job.
    assert skipped is not None
    assert s.get(j.id).status == "done"
    assert s.list() == []


def test_dedupe_identity_includes_bounds(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    a = s.create(Job(goal="Gym!", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled"))
    b = s.create(Job(goal=" gym ", kind="daily", daily_time="9:00",
                     toggle="proactive_scheduled"))
    assert b.id == a.id and getattr(b, "duplicate", False)
    c = s.create(Job(goal="gym", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled", max_runs=3))
    assert c.id != a.id, "different bound is a different job"
    d = s.create(Job(goal="gym", kind="daily", daily_time="10:00",
                     toggle="proactive_scheduled"))
    assert d.id != a.id
    assert len(s.list()) == 3


def test_edit_preserves_id_created_and_history(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="dawai", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled"))
    s.run_due(_at(2026, 12, 26, 9, 1))
    before = s.get(j.id)
    assert before.last_run is not None
    updated = s.update(j.id, goal="dawai renamed",
                       daily_time="10:00")
    assert updated.id == j.id
    after = s.get(j.id)
    assert after.created_at == before.created_at
    assert after.last_run == before.last_run
    assert after.goal == "dawai renamed"
    assert after.next_run == _at(2026, 12, 26, 10)


# ---------- G. timezone travel + DST ----------
def test_pinned_tz_job_survives_profile_travel(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    s.timezone_name = "Asia/Kolkata"
    pinned = s.create(Job(
        goal="call", kind="daily", daily_time="09:00",
        toggle="proactive_scheduled", tz_name="Asia/Kolkata"))
    s.timezone_name = "Europe/London"  # user travelled
    s.run_due(pinned.next_run + 60)
    nxt = s.get(pinned.id).next_run
    assert datetime.datetime.fromtimestamp(nxt, IST).hour == 9
    assert datetime.datetime.fromtimestamp(
        nxt, ZoneInfo("Europe/London")).hour == 3  # 03:30 GMT


def test_unpinned_daily_follows_profile_tz(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    s.timezone_name = "Asia/Kolkata"
    j = s.create(Job(goal="dawai", kind="daily", daily_time="09:00",
                     toggle="proactive_scheduled"))
    s.timezone_name = "Europe/London"
    s.run_due(j.next_run + 60)
    nxt = s.get(j.id).next_run
    # 09:00 wherever the user now is (documented semantics).
    assert datetime.datetime.fromtimestamp(
        nxt, ZoneInfo("Europe/London")).strftime("%H:%M") == "09:00"


@pytest.mark.parametrize("now_dt,daily,expected", [
    # Spring-forward gap: 02:30 does not exist -> 03:00.
    (datetime.datetime(2027, 3, 13, 12,
                       tzinfo=ZoneInfo("America/New_York")),
     "02:30", "2027-03-14 03:00"),
    # Fall-back fold: first 01:30 (EDT).
    (datetime.datetime(2027, 11, 6, 12,
                       tzinfo=ZoneInfo("America/New_York")),
     "01:30", "2027-11-07 01:30"),
    # Day after the gap the asked time returns.
    (datetime.datetime(2027, 3, 14, 4,
                       tzinfo=ZoneInfo("America/New_York")),
     "02:30", "2027-03-15 02:30"),
])
def test_dst_daily_resolution(now_dt, daily, expected):
    from friday.brain.scheduler import _next_daily
    ts = _next_daily(daily, now_dt.timestamp(), "America/New_York")
    got = datetime.datetime.fromtimestamp(
        ts, ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M")
    assert got == expected


# ---------- H. missed-while-off exact policy ----------
def test_missed_grace_boundary_and_catchup_once(tmp_path):
    from friday.brain.scheduler import Job
    t0 = _at(2026, 12, 25, 9)
    runs = []
    s = _sched(tmp_path, now=_at(2026, 12, 24, 10),
               runner=lambda j: runs.append(j.goal) or {
                   "status": "done"})
    s.create(Job(goal="skipme", kind="once", run_at=t0,
                 missed_policy="skip",
                 toggle="proactive_scheduled"))
    s.create(Job(goal="daily", kind="daily", daily_time="09:00",
                 missed_policy="run_once",
                 toggle="proactive_scheduled"))
    # Exactly at grace: not missed yet, both would run --
    # use a fresh scheduler state check via due() instead.
    assert {j.goal for j in s.due(t0 + 900)} == {"skipme", "daily"}
    # Five days later: skip-policy once is skipped, daily
    # catch-up runs exactly once (never a burst of five).
    results = s.run_due(t0 + 5 * 86400)
    assert runs == ["daily"], (results, runs)
    daily = [j for j in s.list() if j.goal == "daily"][0]
    assert daily.next_run > t0 + 5 * 86400


# ---------- I. proactive gating + secret payload ----------
def test_fire_time_reapproval_blocks_runner(tmp_path):
    from friday.brain.scheduler import Job

    class _Decision:
        allowed = True
        needs_approval = True
        reason = "consequential at fire time"

    class _Gate:
        def check(self, toggle, action):
            return _Decision()

    runs = []
    s = _sched(tmp_path, gate=_Gate(),
               runner=lambda j: runs.append(j.goal) or {
                   "status": "done"})
    s.create(Job(goal="send report", kind="once",
                 run_at=NOW + 60, toggle="messaging"))
    results = s.run_due(NOW + 120)
    assert runs == [], results
    assert results[0]["status"] == "needs_approval", results
    assert len(s.list()) == 1  # kept, not dropped/done
    assert s.notifications(), "approval need must be notified"


def test_secret_payload_refused_create_and_update(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    secret = "sk-" + "a1b2c3d4" * 4
    with pytest.raises(ValueError):
        s.create(Job(goal=f"check {secret}", kind="once",
                     run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    j = s.create(Job(goal="dawai", kind="once", run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    with pytest.raises(ValueError):
        s.update(j.id, goal=f"check {secret}")
    assert secret not in s.get(j.id).goal
    assert all(secret not in n["body"] + n["title"]
               for n in s.notifications())


def test_engine_secret_reminder_not_stored(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "remind me kal 9 am password is hunter2secretvalue",
        session="s")
    assert panel.scheduler.list() == [], out
    assert "hunter2secretvalue" not in out["answer"], out


# ---------- J. Marathi / Hinglish neighbours ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("remind me udya sakali 9 vajta aushadh",
     _at(2026, 12, 26), "aushadh"),
    ("aaj sandhyakali 7 vajta aathvan kar call",
     _at(2026, 12, 25, 19), "call"),
    ("remind me aaj ratri 9 vajta jevan",
     _at(2026, 12, 25, 21), "jevan"),
])
def test_marathi_shapes(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["run_at"] == run_at, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


def test_marathi_daily_bare_imperative():
    p = _parse("roz sakali 9 vajta aushadh ghe")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["when"] == {"kind": "daily",
                               "daily_time": "09:00"}, p.slots
    assert "aushadh" in p.slots["goal"], p.slots


def test_marathi_reminder_lav_goal_not_framing():
    p = _parse("udya sakali 9 vajta reminder lav aushadh")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["when"]["run_at"] == _at(2026, 12, 26), p.slots
    assert "aushadh" in p.slots["goal"], p.slots
    assert "lagao" not in p.slots["goal"], p.slots


@pytest.mark.parametrize("text", [
    "pause the song",
    "skip the song",
    "change the song to next",
    "delete all files",
    "quiet please",
    "remind me kal 9 am quiet room book karna",
])
def test_neighbours_not_schedule_edit_or_quiet(text):
    p = _parse(text)
    assert p.slots.get("answer_intent") != \
        "quiet_hours_unavailable", (text, p.slots)
    if "remind me" not in text:
        assert p.intent != "schedule_edit", (text, p.intent, p.slots)

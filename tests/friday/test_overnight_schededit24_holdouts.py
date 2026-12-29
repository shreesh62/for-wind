"""Overnight schededit24 holdouts (2026-12-25).

Conversation schedule-edit completeness for the yearly kind:
edit TO yearly clarified instead of applying, reschedule to a
recurrence created a duplicate job, bare-hour correction and
snooze/postpone collapsed yearly (and monthly/daily) recurrence
to a one-shot, kind changes left stale schedule fields behind,
edit clarifies were dead ends, and a fired yearly job never
advanced (refire every tick).
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

NOW = datetime(2026, 12, 25, 10, 0,
               tzinfo=ZoneInfo("Asia/Kolkata")).timestamp()


@pytest.fixture()
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def _parse(text):
    from friday.conversation.parser import parse
    return parse(text, now=NOW, tz="Asia/Kolkata")


def _only(panel):
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, [(j.goal, j.kind) for j in jobs]
    return jobs[0]


# -- parser shapes ----------------------------------------------

@pytest.mark.parametrize("text,kind", [
    ("reschedule reminder to every year on 15 august at 9am",
     "yearly"),
    ("reschedule reminder to daily 8am", "daily"),
    ("reschedule reminder to every monday 8am", "weekly"),
    ("reschedule reminder to har mahine ki 5 tarikh subah "
     "8 baje", "monthly"),
    ("reschedule reminder to every 2 hours", "interval"),
    ("reschedule reminder to tomorrow 9am", "once"),
])
def test_reschedule_to_any_kind_is_edit(text, kind):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == kind, (text, p.slots)


def test_reschedule_meeting_stays_operator():
    p = _parse("reschedule the meeting to every year on "
               "15 august at 9am")
    assert p.intent == "operator_task", (p.intent, p.slots)


def test_yearly_bare_hour_keeps_date_context():
    from friday.conversation.parser import parse_when
    when = parse_when("har saal 15 august 9 baje", now=NOW,
                      tz="Asia/Kolkata")
    assert when["kind"] == "ambiguous", when
    assert when.get("month") == 8, when
    assert when.get("month_day") == 15, when


def test_edit_selector_not_polluted_by_recurrence():
    p = _parse("gym reminder ko har saal 15 august 9am kar do")
    assert p.intent == "schedule_edit", (p.intent, p.slots)
    assert p.slots["selector"] == "gym", p.slots
    assert p.slots["when"]["kind"] == "yearly", p.slots


# -- engine: edit to / from yearly ------------------------------

def test_edit_daily_to_yearly(panel):
    panel.conversation.handle("remind me daily 7am to gym")
    out = panel.conversation.handle(
        "change it to every year on 15 august at 9am")
    assert out["intent"] == "schedule_edit", out
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "yearly"
    assert (job.month, job.month_day, job.daily_time) == \
        (8, 15, "09:00")


def test_edit_yearly_date_time_and_tz(panel):
    panel.conversation.handle(
        "remind me every year on 15 august at 9am to celebrate")
    out = panel.conversation.handle(
        "change it to every year on 29 february at 10am "
        "america/new_york")
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "yearly"
    assert (job.month, job.month_day, job.daily_time) == \
        (2, 29, "10:00")
    assert job.tz_name == "America/New_York"


def test_yearly_bare_hour_correction_keeps_yearly(panel):
    panel.conversation.handle(
        "remind me every year on 15 august at 7pm to celebrate")
    out = panel.conversation.handle("nahi 10 baje")
    assert out["status"] == "done", out
    job = _only(panel)
    # Meridiem inherited from the job, recurrence preserved.
    assert job.kind == "yearly"
    assert (job.month, job.month_day, job.daily_time) == \
        (8, 15, "22:00")


def test_monthly_bare_hour_correction_keeps_monthly(panel):
    panel.conversation.handle(
        "remind me har mahine ki 5 tarikh subah 8 baje "
        "to pay rent")
    out = panel.conversation.handle("nahi 10 baje")
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "monthly"
    assert (job.month_day, job.daily_time) == (5, "10:00")


def test_yearly_date_only_edit_inherits_time(panel):
    panel.conversation.handle(
        "remind me every year on 15 august at 9am to celebrate")
    out = panel.conversation.handle("change it to 20 august")
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "yearly"
    assert (job.month, job.month_day, job.daily_time) == \
        (8, 20, "09:00")


@pytest.mark.parametrize("text,kind", [
    ("change it to daily 8am", "daily"),
    ("change it to every monday 8am", "weekly"),
    ("change it to har mahine ki 5 tarikh subah 8 baje",
     "monthly"),
    ("change it to every 2 hours", "interval"),
])
def test_edit_from_yearly_clears_stale_fields(panel, text, kind):
    panel.conversation.handle(
        "remind me every year on 15 august at 9am to celebrate")
    out = panel.conversation.handle(text)
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == kind
    assert job.month is None, job
    if kind != "monthly":
        assert job.month_day is None, job


def test_reschedule_yearly_to_absolute_date(panel):
    panel.conversation.handle(
        "remind me every year on 15 august at 9am to celebrate")
    out = panel.conversation.handle(
        "reschedule reminder to tomorrow 9am")
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "once"
    assert job.month is None and job.month_day is None
    assert not job.daily_time


def test_edit_to_yearly_clarify_then_answer(panel):
    panel.conversation.handle("remind me daily 7am to gym")
    out = panel.conversation.handle(
        "change it to every year at 9am")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle("29 february 9am")
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "yearly"
    assert (job.month, job.month_day) == (2, 29)


def test_duplicate_edit_is_truthful_not_crash(panel):
    panel.conversation.handle("remind me daily 7am to gym")
    panel.conversation.handle("remind me daily 8am to gym")
    assert len(panel.scheduler.list()) == 2
    out = panel.conversation.handle("change it to daily 7am")
    assert out["status"] in ("clarify", "error"), out
    assert "duplicate" in out["answer"].lower() or \
        "already" in out["answer"].lower(), out
    assert len(panel.scheduler.list()) == 2


# -- snooze / postpone preserves recurrence ---------------------

@pytest.mark.parametrize("text,delay", [
    ("snooze reminder 10 minute", 600),
    ("postpone reminder by 1 hour", 3600),
])
def test_snooze_yearly_keeps_yearly(panel, text, delay):
    panel.conversation.handle(
        "remind me every year on 15 august at 9am to celebrate")
    before = _only(panel).next_run
    out = panel.conversation.handle(text)
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "yearly"
    assert (job.month, job.month_day, job.daily_time) == \
        (8, 15, "09:00")
    assert job.next_run == before + delay


def test_snooze_daily_keeps_daily(panel):
    panel.conversation.handle("remind me daily 7am to gym")
    before = _only(panel).next_run
    out = panel.conversation.handle("snooze reminder 10 minute")
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "daily"
    assert job.daily_time == "07:00"
    assert job.next_run == before + 600


# -- scheduler direct -------------------------------------------

class _Gate:
    def check(self, toggle, action):
        return SimpleNamespace(
            allowed=True, needs_approval=False, reason="")


def _scheduler(tmp_path, ran=None):
    from friday.brain.scheduler import Scheduler
    return Scheduler(
        Path(tmp_path), _Gate(),
        runner=lambda j: (ran.append(j.goal)
                          if ran is not None else None)
        or {"status": "done"},
        clock=lambda: NOW)


def test_yearly_job_advances_after_firing(tmp_path):
    from friday.brain.scheduler import Job
    ran = []
    sched = _scheduler(tmp_path, ran=ran)
    job = sched.create(Job(
        goal="celebrate", kind="yearly", month=12, month_day=26,
        daily_time="09:00", tz_name="Asia/Kolkata"))
    due = job.next_run
    out = sched.run_due(due)
    assert [r["status"] for r in out] == ["done"], out
    after = sched.get(job.id)
    assert after.status == "active"
    assert after.next_run > due
    nxt = datetime.fromtimestamp(
        after.next_run, ZoneInfo("Asia/Kolkata"))
    assert (nxt.month, nxt.day, nxt.hour) == (12, 26, 9)
    assert nxt.year == datetime.fromtimestamp(
        due, ZoneInfo("Asia/Kolkata")).year + 1
    # Same tick again: never refires the same occurrence.
    sched.run_due(due)
    assert ran == ["celebrate"]
    sched.close()


def test_update_kind_change_clears_stale_fields(tmp_path):
    from friday.brain.scheduler import Job
    sched = _scheduler(tmp_path)
    job = sched.create(Job(
        goal="celebrate", kind="yearly", month=8, month_day=15,
        daily_time="09:00", tz_name="Asia/Kolkata"))
    updated = sched.update(job.id, kind="daily",
                           daily_time="08:00")
    assert updated.kind == "daily"
    assert updated.month is None
    assert updated.month_day is None
    # Explicitly passed fields are kept even if unusual.
    updated = sched.update(job.id, kind="once",
                           run_at=NOW + 86400)
    assert updated.kind == "once"
    assert not updated.daily_time
    sched.close()


def test_scheduler_snooze_preserves_kind(tmp_path):
    from friday.brain.scheduler import Job
    sched = _scheduler(tmp_path)
    job = sched.create(Job(
        goal="celebrate", kind="yearly", month=8, month_day=15,
        daily_time="09:00", tz_name="Asia/Kolkata"))
    snoozed = sched.snooze(job.id, 600)
    assert snoozed.kind == "yearly"
    assert snoozed.next_run == job.next_run + 600
    assert sched.snooze("missing", 600) is None
    sched.close()


def test_edit_to_weekday_set_expands(panel):
    panel.conversation.handle("remind me daily 7am to gym")
    out = panel.conversation.handle("change it to weekdays 8am")
    assert out["status"] == "done", out
    jobs = panel.scheduler.list()
    assert sorted(j.weekday for j in jobs) == [0, 1, 2, 3, 4]
    assert all(j.kind == "weekly" and j.daily_time == "08:00"
               for j in jobs)


def test_yearly_bare_time_edit_keeps_yearly(panel):
    panel.conversation.handle(
        "remind me every year on 15 august at 9am to celebrate")
    out = panel.conversation.handle("change it to 10am")
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "yearly"
    assert (job.month, job.month_day, job.daily_time) == \
        (8, 15, "10:00")


def test_edit_to_yearly_bare_hour_hinglish(panel):
    panel.conversation.handle("remind me daily 7pm to gym")
    out = panel.conversation.handle(
        "change it to har saal 15 august 9 baje")
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "yearly"
    assert (job.month, job.month_day) == (8, 15)
    # Meridiem inherited from the edited job (19:00 -> PM).
    assert job.daily_time == "21:00"


def test_edit_to_invalid_yearly_date_clarify_resume(panel):
    panel.conversation.handle("remind me daily 7am to gym")
    out = panel.conversation.handle(
        "change it to every year on 31 april at 9am")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle("30 april 9am")
    assert out["status"] == "done", out
    job = _only(panel)
    assert job.kind == "yearly"
    assert (job.month, job.month_day) == (4, 30)

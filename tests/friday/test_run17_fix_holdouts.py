"""Run17 holdouts.

- Day-scoped schedule lists match recurrence occurrences on
  that date, not only next_run's date (daily 22:00 asked
  after 22:00 vanished from "aaj ka schedule").
- Health/kill reads are single-read and health does not
  re-read daemon.state(); blocking handlers do their
  governance reads in the threadpool, never on the loop.
"""
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.brain.scheduler import Job
from friday.conversation.engine import ConversationEngine
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)

IST = ZoneInfo("Asia/Kolkata")
WANT = date(2026, 12, 27)  # Sunday


def _engine():
    engine = object.__new__(ConversationEngine)
    engine.panel = SimpleNamespace(profile=SimpleNamespace(
        timezone="Asia/Kolkata", settings={}))
    return engine


def _ts(day, hour=22, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute,
                    tzinfo=IST).timestamp()


def test_daily_job_occurs_today_and_tomorrow():
    engine = _engine()
    job = Job(goal="sone", kind="daily", daily_time="22:00",
              next_run=_ts(date(2026, 12, 28)),
              created_at=_ts(WANT, 22, 30))
    assert engine._job_occurs_on(job, WANT)
    assert engine._job_occurs_on(job, date(2026, 12, 28))
    # Before the job existed, it was not that day's schedule.
    assert not engine._job_occurs_on(job, date(2026, 12, 26))


def test_recurrence_kinds_occur_on_pattern_date_only():
    engine = _engine()
    weekly = Job(goal="gym", kind="weekly", weekday=6,
                 daily_time="07:00",
                 next_run=_ts(date(2027, 1, 3), 7),
                 created_at=_ts(date(2026, 12, 1), 7))
    monthly = Job(goal="rent", kind="monthly", month_day=27,
                  daily_time="09:00",
                  next_run=_ts(date(2027, 1, 27), 9),
                  created_at=_ts(date(2026, 12, 1), 9))
    yearly = Job(goal="birthday", kind="yearly", month=12,
                 month_day=27, daily_time="09:00",
                 next_run=_ts(date(2027, 12, 27), 9),
                 created_at=_ts(date(2026, 12, 1), 9))
    for job in (weekly, monthly, yearly):
        assert engine._job_occurs_on(job, WANT), job.kind
        assert not engine._job_occurs_on(
            job, date(2026, 12, 28)), job.kind


def test_once_interval_and_bounds():
    engine = _engine()
    once = Job(goal="doctor", kind="once",
               run_at=_ts(date(2026, 12, 28), 10),
               next_run=_ts(date(2026, 12, 28), 10),
               created_at=_ts(WANT, 10))
    assert not engine._job_occurs_on(once, WANT)
    assert engine._job_occurs_on(once, date(2026, 12, 28))

    interval = Job(goal="paani", kind="interval",
                   interval_seconds=3600,
                   next_run=_ts(date(2026, 12, 28), 0, 30),
                   created_at=_ts(WANT, 8))
    assert engine._job_occurs_on(interval, WANT)

    ended = Job(goal="sone", kind="daily", daily_time="22:00",
                next_run=_ts(WANT),
                ends_at=_ts(WANT, 21),
                created_at=_ts(date(2026, 12, 1)))
    assert not engine._job_occurs_on(ended, WANT)

    capped = Job(goal="sone", kind="daily", daily_time="22:00",
                 next_run=_ts(WANT), max_runs=1, runs_done=0,
                 created_at=_ts(date(2026, 12, 1)))
    assert engine._job_occurs_on(capped, WANT)
    assert not engine._job_occurs_on(
        capped, date(2026, 12, 28))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    profile = Profile(user_name="AW", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        yield c


def _cmd(client, text):
    resp = client.post("/api/panel/command", json={"text": text})
    assert resp.status_code == 200, text
    return resp.json()["answer"]


def test_schedule_clarify_superseded_today_and_tomorrow(client):
    _cmd(client, "kal doctor ke paas jana hai yaad dilana")
    out = _cmd(client, "har roz raat 10 baje sone ka reminder lagao")
    assert "sone" in out and "doctor" not in out
    # Any wall-clock time: the daily job is in today's and
    # tomorrow's schedule pattern.
    assert "sone" in _cmd(client, "mera schedule aaj ka batao")
    assert "sone" in _cmd(client, "mera schedule kal ka batao")


def test_kill_state_reads_switch_once():
    from friday.kill_control import execution_block_reason, kill_state

    class CountingSwitch:
        def __init__(self):
            self.reads = 0

        @property
        def tripped(self):
            self.reads += 1
            return False

    panel = SimpleNamespace(kill=CountingSwitch(), paused=False)
    assert kill_state(panel) is False
    assert panel.kill.reads == 1
    assert execution_block_reason(panel) == ""
    assert panel.kill.reads == 2


def test_health_does_not_reread_daemon_state():
    from friday.api.routes.status import _health

    calls = []

    def state():
        calls.append(1)
        return "unknown"

    panel = SimpleNamespace(
        kill=SimpleNamespace(tripped=False), paused=False,
        degraded_notices=[], daemon_lock_error="",
        _pause_persist_error="",
        daemon=SimpleNamespace(
            _tick_errors=[], _log_error="",
            _stop_failed=False, running=True,
            paused=False, state=state))
    ctx = SimpleNamespace(panel=panel, memory=None)
    assert _health(ctx) == ("ok", False)
    assert calls == []
    # Pause divergence is still unknown, read directly.
    panel.daemon.paused = True
    assert _health(ctx) == ("unknown", True)
    assert calls == []

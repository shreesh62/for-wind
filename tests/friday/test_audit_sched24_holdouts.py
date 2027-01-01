"""Sched24 holdouts: scheduler defects found by whole-code audit.

Each test pins a general mechanism (DST gap resolution, claim
ownership, corrupt-row quarantine, bounded ticks, honest unknown
statuses, kernel loop lifecycle), not a specific job/app.
"""
from __future__ import annotations

import math
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from friday.brain.scheduler import (
    Job, Scheduler, _next_daily, _next_monthly, _next_weekly)
from friday.kernel.scheduler import CognitiveScheduler
from friday.profile import Profile, ProfileGate

NOW = 1_700_000_000.0
NY = "America/New_York"


def make(tmp_path, runner=None, clock=None, **kw):
    profile = Profile(user_name="T", autonomy_preset="limitless")
    return Scheduler(tmp_path, ProfileGate(profile), runner=runner,
                     clock=clock or (lambda: NOW), **kw)


def raw_insert(sched, **cols):
    base = dict(id="raw1", goal="raw goal", toggle="browser",
                kind="once", run_at=NOW - 10, interval_seconds=None,
                daily_time="", watch_path="", missed_policy="run_once",
                next_run=NOW - 10, last_run=None, last_status="",
                status="active", watch_state="", created_at=NOW,
                weekday=None, month_day=None, retry_count=0,
                retry_after=None)
    base.update(cols)
    keys = ",".join(base)
    sched._conn.execute(
        f"INSERT INTO jobs ({keys}) VALUES "
        f"({','.join('?' * len(base))})", tuple(base.values()))
    sched._conn.commit()
    return base["id"]


# -- recurrence / DST -------------------------------------------------------

def test_dst_gap_daily_fires_at_gap_end_not_an_hour_late():
    tz = ZoneInfo(NY)
    now = datetime(2026, 3, 7, 12, tzinfo=tz).timestamp()
    nxt = _next_daily("02:30", now, NY)  # 2026-03-08 02:30 never exists
    local = datetime.fromtimestamp(nxt, tz)
    assert (local.day, local.hour, local.minute) == (8, 3, 0)


def test_dst_gap_weekly_and_monthly_resolve():
    tz = ZoneInfo(NY)
    now = datetime(2026, 3, 2, 12, tzinfo=tz).timestamp()  # Monday
    nxt = _next_weekly(6, "02:30", now, NY)  # Sunday = gap day
    local = datetime.fromtimestamp(nxt, tz)
    assert (local.day, local.hour, local.minute) == (8, 3, 0)
    nxt = _next_monthly(8, "02:30", now, NY)
    local = datetime.fromtimestamp(nxt, tz)
    assert (local.month, local.day, local.hour) == (3, 8, 3)


def test_dst_fold_daily_fires_once_first_occurrence():
    tz = ZoneInfo(NY)
    now = datetime(2026, 10, 31, 12, tzinfo=tz).timestamp()
    nxt = _next_daily("01:30", now, NY)
    assert datetime.fromtimestamp(nxt, tz).utcoffset().total_seconds() \
        == -4 * 3600  # first (EDT) occurrence
    following = _next_daily("01:30", nxt + 1, NY)
    local = datetime.fromtimestamp(following, tz)
    assert (local.day, local.hour) == (2, 1)  # not the repeated hour


def test_daily_time_strict_shape():
    for bad in ("+9:05", " 9:05", "9:5x", "24:00", "9:60", "٩:05",
                "9:05:00", ""):
        with pytest.raises(ValueError):
            _next_daily(bad, NOW, NY)


# -- validation -------------------------------------------------------------

def test_create_rejects_wrong_types_and_implausible_values(tmp_path):
    s = make(tmp_path)
    bad_jobs = [
        Job(goal=123, kind="once", run_at=NOW + 60),
        Job(goal="x", kind="once", run_at=NOW + 60, status="done"),
        Job(goal="x", kind="once", run_at=4_200_000_000),  # past 2100
        Job(goal="x", kind="interval", interval_seconds=10 ** 12),
        Job(goal="x", kind="watch_file", watch_path="a\x00b"),
        Job(goal="x", kind="watch_file", watch_path="p" * 5000),
        Job(goal="x", kind="once", run_at=NOW + 60, id=""),
        Job(goal="x", kind="once", run_at=NOW + 60, id="i" * 100),
        Job(goal="x", kind=["once"], run_at=NOW + 60),
        Job(goal="x", kind="daily", daily_time=930),
    ]
    for job in bad_jobs:
        with pytest.raises(ValueError):
            s.create(job)
    assert s.list() == []


def test_create_duplicate_id_is_typed_value_error(tmp_path):
    s = make(tmp_path)
    s.create(Job(goal="first", kind="once", run_at=NOW + 60, id="fixed"))
    with pytest.raises(ValueError):
        s.create(Job(goal="second", kind="once", run_at=NOW + 120,
                     id="fixed"))


def test_create_resets_caller_supplied_run_state(tmp_path):
    s = make(tmp_path)
    job = s.create(Job(goal="x", kind="once", run_at=NOW + 60,
                       retry_count=99, retry_after=NOW + 9999,
                       last_status="done", last_run=NOW))
    stored = s.get(job.id)
    assert (job.retry_count, job.retry_after, job.last_status) == \
        (stored.retry_count, stored.retry_after, stored.last_status) \
        == (0, None, "")


def test_constructor_and_clock_validation(tmp_path):
    profile = Profile(user_name="T", autonomy_preset="limitless")
    gate = ProfileGate(profile)
    for grace in (math.nan, math.inf, -1, "soon"):
        with pytest.raises(ValueError):
            Scheduler(tmp_path / "a", gate, missed_grace_seconds=grace)
    s = make(tmp_path / "b", clock=lambda: math.nan)
    with pytest.raises(ValueError):
        s.run_due()
    with pytest.raises(ValueError):
        s.due(now=math.inf)
    with pytest.raises(ValueError):
        s.create(Job(goal="x", kind="daily", daily_time="09:00"))


def test_update_unknown_field_and_duplicate_rejected(tmp_path):
    s = make(tmp_path)
    a = s.create(Job(goal="alpha", kind="daily", daily_time="09:00"))
    b = s.create(Job(goal="beta", kind="daily", daily_time="10:00"))
    with pytest.raises(ValueError):
        s.update(a.id, gaol="typo")
    with pytest.raises(ValueError):
        s.update(b.id, goal="alpha", daily_time="09:00")
    # Editing a job without changing identity still works.
    assert s.update(a.id, goal="alpha renamed").goal == "alpha renamed"


def test_active_job_cap_but_duplicate_still_returned(tmp_path):
    s = make(tmp_path)
    s._conn.executemany(
        "INSERT INTO jobs (id,goal,toggle,kind,run_at,daily_time,"
        "watch_path,missed_policy,next_run,last_status,status,"
        "watch_state,created_at,retry_count) VALUES "
        "(?,?,'browser','once',?,'','','run_once',?,'','active',"
        "'',?,0)",
        [(f"seed{i}", f"seed {i}", NOW + 3600 + i,
          NOW + 3600 + i, NOW) for i in range(1000)])
    s._conn.commit()
    with pytest.raises(ValueError):
        s.create(Job(goal="one too many", kind="once",
                     run_at=NOW + 7200))
    dup = s.create(Job(goal="seed 0", kind="once", run_at=NOW + 3600))
    assert dup.id == "seed0" and getattr(dup, "duplicate", False)


# -- corrupt rows: quarantine, never execute, never loop --------------------

def test_corrupt_kind_row_quarantined_not_refired(tmp_path):
    ran = []
    s = make(tmp_path, runner=lambda j: ran.append(j.id) or
             {"status": "done"})
    raw_insert(s, kind="bogus_kind")
    results = s.run_due(NOW)
    assert [r["status"] for r in results] == ["invalid"]
    assert ran == []
    assert s.get("raw1").status == "cancelled"
    assert s.run_due(NOW) == []


def test_corrupt_negative_interval_never_storms(tmp_path):
    ran = []
    s = make(tmp_path, runner=lambda j: ran.append(j.id) or
             {"status": "done"})
    raw_insert(s, kind="interval", interval_seconds=-60)
    assert s.run_due(NOW)[0]["status"] == "invalid"
    assert ran == [] and s.run_due(NOW) == []


def test_corrupt_text_next_run_and_missing_next_run_quarantined(tmp_path):
    s = make(tmp_path, runner=lambda j: {"status": "done"})
    raw_insert(s, id="texty", goal="texty", next_run="tomorrow-ish")
    raw_insert(s, id="nullish", goal="nullish", next_run=None)
    results = {r["job"]: r["status"] for r in s.run_due(NOW)}
    assert results == {"texty": "invalid", "nullish": "invalid"}
    assert s.list() == []


def test_corrupt_retry_after_type_does_not_crash_tick(tmp_path):
    s = make(tmp_path, runner=lambda j: {"status": "done"})
    raw_insert(s, retry_after="later")
    raw_insert(s, id="good", goal="good job")
    statuses = {r["job"]: r["status"] for r in s.run_due(NOW)}
    # prod22-a: corrupt transient backoff resets visibly
    # and the job runs, like absurd finite retry_after
    # (prod21-a); it no longer cancels the whole job.
    assert statuses == {"raw1": "done", "good": "done"}


def test_legacy_secret_goal_quarantined_and_never_echoed(tmp_path):
    secret = "sk-live-1234567890abcdefghij"
    s = make(tmp_path, runner=lambda j: {"status": "done"})
    raw_insert(s, goal=f"use key {secret} please")
    results = s.run_due(NOW)
    assert results[0]["status"] == "invalid"
    blob = repr(results) + repr(s.notifications())
    assert secret not in blob


def test_invalid_timezone_quarantines_before_execution(tmp_path):
    ran = []
    s = make(tmp_path, runner=lambda j: ran.append(j.id) or
             {"status": "done"})
    s.timezone_name = "Not/AZone"
    raw_insert(s, kind="daily", daily_time="09:00")
    results = s.run_due(NOW)
    assert results[0]["status"] == "invalid" and ran == []


# -- runner outcome honesty ---------------------------------------------------

@pytest.mark.parametrize("outcome", [
    {"status": "failed", "detail": "nope"},
    {"status": "banana"},
    {},
    {"status": ""},
    {"status": None},
    "done",
    ["done"],
    None,
])
def test_unknown_or_failed_outcome_never_advances_as_done(
        tmp_path, outcome):
    s = make(tmp_path, runner=lambda j: outcome)
    job = s.create(Job(goal="x", kind="once", run_at=NOW - 1))
    result = s.run_due(NOW)[0]
    assert result["status"] == "error"
    stored = s.get(job.id)
    assert stored.status == "active"  # retry/backoff, not done
    assert stored.retry_after and stored.retry_after > NOW


def test_human_lane_and_waiting_approval_back_off(tmp_path):
    for status in ("human_lane", "waiting_approval", "blocked"):
        s = make(tmp_path / status,
                 runner=lambda j, st=status: {"status": st})
        job = s.create(Job(goal="x", kind="once", run_at=NOW - 1))
        assert s.run_due(NOW)[0]["status"] == status
        assert s.get(job.id).status == "active"


def test_error_gives_up_after_exactly_five_attempts(tmp_path):
    calls = []
    now = [NOW]

    def runner(job):
        calls.append(1)
        return {"status": "error", "detail": "boom"}

    s = make(tmp_path, runner=runner, clock=lambda: now[0])
    job = s.create(Job(goal="x", kind="once", run_at=NOW - 1))
    for _ in range(10):
        out = s.run_due(now[0])
        if out and out[0].get("gave_up"):
            break
        now[0] += 7200
    assert len(calls) == 5
    assert s.get(job.id).status == "done"


def test_runner_detail_capped_and_redacted_in_notification(tmp_path):
    secret = "sk-live-1234567890abcdefghij"
    s = make(tmp_path, runner=lambda j: {
        "status": "done", "detail": f"key {secret} " + "y" * 100000})
    s.create(Job(goal="x", kind="once", run_at=NOW - 1))
    result = s.run_due(NOW)[0]
    assert secret not in result["detail"]
    assert len(result["detail"]) <= 4100
    notes = s.notifications()
    assert secret not in repr(notes)
    assert all(len(n["body"]) <= 4100 for n in notes)


def test_gate_exception_fails_closed_not_crash(tmp_path):
    class BoomGate:
        def check(self, toggle, action):
            raise RuntimeError("gate down")

    s = Scheduler(tmp_path, BoomGate(),
                  runner=lambda j: {"status": "done"},
                  clock=lambda: NOW)
    job = s.create(Job(goal="x", kind="once", run_at=NOW - 1))
    result = s.run_due(NOW)[0]
    assert result["status"] == "error"
    assert s.get(job.id).status == "active"


# -- claim ownership / concurrency -------------------------------------------

def test_cancel_during_run_does_not_resurrect(tmp_path):
    holder = {}

    def runner(job):
        holder["s"].cancel(job.id)
        return {"status": "done"}

    s = make(tmp_path, runner=runner)
    holder["s"] = s
    job = s.create(Job(goal="daily thing", kind="daily",
                       daily_time="09:00"))
    s._conn.execute(
        "UPDATE jobs SET next_run=? WHERE id=?", (NOW - 1, job.id))
    s._conn.commit()
    result = s.run_due(NOW)[0]
    assert result["status"] == "superseded"
    assert s.get(job.id).status == "cancelled"


def test_update_during_run_is_not_overwritten(tmp_path):
    holder = {}

    def runner(job):
        holder["s"].update(job.id, goal="renamed mid-run",
                           kind="once", run_at=NOW + 86400)
        return {"status": "done"}

    s = make(tmp_path, runner=runner)
    holder["s"] = s
    job = s.create(Job(goal="original", kind="once", run_at=NOW - 1))
    result = s.run_due(NOW)[0]
    assert result["status"] == "superseded"
    stored = s.get(job.id)
    assert stored.goal == "renamed mid-run"
    assert stored.status == "active"
    assert stored.next_run == NOW + 86400


def test_long_run_claim_heartbeat_prevents_double_fire(tmp_path):
    calls = []
    started = threading.Event()

    def runner(job):
        calls.append(job.id)
        started.set()
        time.sleep(1.6)
        return {"status": "done"}

    profile = Profile(user_name="T", autonomy_preset="limitless")
    gate = ProfileGate(profile)
    a = Scheduler(tmp_path, gate, runner=runner,
                  claim_lease_seconds=1.0)
    b = Scheduler(tmp_path, gate, runner=runner,
                  claim_lease_seconds=1.0)
    a.create(Job(goal="slow", kind="once", run_at=time.time() - 1))
    thread = threading.Thread(target=a.run_due)
    thread.start()
    assert started.wait(5)
    time.sleep(1.2)  # past the original lease, run still going
    out = b.run_due()
    thread.join(5)
    assert len(calls) == 1
    assert out and out[0]["status"] == "claimed_elsewhere"


def test_busy_tick_is_typed_not_empty(tmp_path):
    started = threading.Event()
    release = threading.Event()

    def runner(job):
        started.set()
        release.wait(5)
        return {"status": "done"}

    s = make(tmp_path, runner=runner)
    s.create(Job(goal="x", kind="once", run_at=NOW - 1))
    thread = threading.Thread(target=lambda: s.run_due(NOW))
    thread.start()
    assert started.wait(5)
    out = s.run_due(NOW)
    release.set()
    thread.join(5)
    assert out and out[0]["status"] == "tick_in_progress"


def test_missed_skip_claimed_once_across_instances(tmp_path):
    profile = Profile(user_name="T", autonomy_preset="limitless")
    gate = ProfileGate(profile)
    a = Scheduler(tmp_path, gate, clock=lambda: NOW)
    b = Scheduler(tmp_path, gate, clock=lambda: NOW)
    a.create(Job(goal="old", kind="once", run_at=NOW - 7200,
                 missed_policy="skip"))
    # Simulate the other instance holding the claim.
    a._conn.execute(
        "UPDATE jobs SET claim_token='other', claim_until=?",
        (NOW + 600,))
    a._conn.commit()
    out = b.run_due(NOW)
    assert out[0]["status"] == "claimed_elsewhere"
    assert b.list()[0].status == "active"


# -- bounded tick / catch-up storm --------------------------------------------

def test_catchup_storm_bounded_per_tick_with_deferred_marker(tmp_path):
    ran = []
    s = make(tmp_path, runner=lambda j: ran.append(j.id) or
             {"status": "done"})
    s._conn.executemany(
        "INSERT INTO jobs (id,goal,toggle,kind,run_at,daily_time,"
        "watch_path,missed_policy,next_run,last_status,status,"
        "watch_state,created_at,retry_count) VALUES "
        "(?,?,'browser','once',?,'','','run_once',?,'','active',"
        "'',?,0)",
        [(f"due{i}", f"due {i}", NOW - 100 - i, NOW - 100 - i,
          NOW) for i in range(120)])
    s._conn.commit()
    first = s.run_due(NOW)
    assert len(ran) == 50
    assert any(r["status"] == "deferred" for r in first)
    s.run_due(NOW)
    assert len(ran) == 100
    third = s.run_due(NOW)
    assert len(ran) == 120
    assert not any(r["status"] == "deferred" for r in third)


def test_timed_jobs_not_starved_by_watchers(tmp_path):
    watched = tmp_path / "w.txt"
    watched.write_text("v1", encoding="utf-8")
    order = []
    s = make(tmp_path, runner=lambda j: order.append(j.goal) or
             {"status": "done"})
    s.create(Job(goal="watcher", kind="watch_file",
                 watch_path=str(watched)))
    s.create(Job(goal="timed", kind="once", run_at=NOW - 1))
    watched.write_text("v2 changed", encoding="utf-8")
    s.run_due(NOW)
    assert order == ["timed", "watcher"]


# -- watcher state consumption -------------------------------------------------

def test_watcher_error_giveup_consumes_change(tmp_path):
    watched = tmp_path / "w.txt"
    watched.write_text("v1", encoding="utf-8")
    now = [NOW]
    calls = []

    def runner(job):
        calls.append(1)
        return {"status": "error", "detail": "boom"}

    s = make(tmp_path / "s", runner=runner, clock=lambda: now[0])
    s.create(Job(goal="watch", kind="watch_file",
                 watch_path=str(watched)))
    watched.write_text("v2 changed", encoding="utf-8")
    for _ in range(10):
        out = s.run_due(now[0])
        if out and out[0].get("gave_up"):
            break
        now[0] += 7200
    assert len(calls) == 5
    # The same change must not re-trigger forever after give-up.
    assert s.run_due(now[0] + 7200) == []
    watched.write_text("v3 changed again", encoding="utf-8")
    assert s.run_due(now[0] + 7200)[0]["status"] == "error"


def test_duplicate_watcher_does_not_fire_next_tick(tmp_path):
    watched = tmp_path / "w.txt"
    watched.write_text("v1", encoding="utf-8")
    ran = []
    s = make(tmp_path / "s", runner=lambda j: ran.append(j.id) or
             {"status": "done"})
    first = s.create(Job(goal="watch", kind="watch_file",
                         watch_path=str(watched)))
    raw_insert(s, id="dupwatch", goal="watch", kind="watch_file",
               watch_path=str(watched), next_run=None, run_at=None,
               watch_state=first.watch_state)
    watched.write_text("v2 changed", encoding="utf-8")
    s.run_due(NOW)
    s.run_due(NOW)
    assert len(ran) == 1


def test_fingerprint_missing_vs_unreadable_distinct(tmp_path):
    from friday.brain.scheduler import _fingerprint
    assert _fingerprint(str(tmp_path / "nope.txt")) == "missing"
    assert _fingerprint("bad\x00path") != "missing"


# -- notifications bounded ------------------------------------------------------

def test_notifications_capped_redacted_and_notify_failure_safe(tmp_path):
    def boom(title, body):
        raise RuntimeError("orb down")

    s = make(tmp_path, notify=boom)
    ref = s.add_notification("t" * 5000, "b" * 100000)
    assert ref  # persisted despite notify callback failure
    notes = s.notifications()
    assert len(notes[0]["title"]) <= 600
    assert len(notes[0]["body"]) <= 4100
    s._conn.executemany(
        "INSERT INTO notifications VALUES(?,?,?,?,0)",
        [(f"seed{i}", NOW - 10000 + i, "t", "b")
         for i in range(1100)])
    s._conn.commit()
    s.add_notification("newest", "body")
    page = s.notifications_page(limit=5)
    assert page["unread_total"] <= 1000
    assert page["notifications"][0]["title"] == "newest"


def test_limit_type_validation(tmp_path):
    s = make(tmp_path)
    for bad in (math.nan, "50", True, None):
        with pytest.raises(ValueError):
            s.notifications_page(limit=bad)
        with pytest.raises(ValueError):
            s.list_bounded(terminal_limit=bad)


def test_id_type_guards(tmp_path):
    s = make(tmp_path)
    assert s.get(["x"]) is None
    assert s.cancel(["x"]) is False
    assert s.mark_read(["x"]) is False
    assert s.update(["x"], goal="y") is None


# -- kernel scheduler -----------------------------------------------------------

def test_kernel_tiny_intervals_floored_no_busy_spin():
    s = CognitiveScheduler(lambda: False, min_interval=1e-9,
                           max_interval=1e-9)
    assert s._min_interval >= 0.001
    assert s._max_interval >= s._min_interval


def test_kernel_stop_timeout_validation_and_honesty():
    release = threading.Event()
    s = CognitiveScheduler(lambda: release.wait(5) or False,
                           min_interval=0.01, max_interval=0.01)
    s.start()
    time.sleep(0.1)
    with pytest.raises(ValueError):
        s.stop(timeout=math.nan)
    assert s.stop(timeout=0.05) is False  # tick still running
    assert s.running  # not pretending it stopped
    # A second start must not spawn a parallel loop.
    s.start()
    release.set()
    assert s.stop(timeout=5) is True
    assert not s.running


def test_kernel_concurrent_start_single_loop():
    ticks = []
    lock = threading.Lock()

    def tick():
        with lock:
            ticks.append(threading.current_thread().name)
        time.sleep(0.02)
        return True

    s = CognitiveScheduler(tick, min_interval=0.01, max_interval=0.01)
    threads = [threading.Thread(target=s.start) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    time.sleep(0.15)
    assert s.stop(timeout=5) is True
    assert len(set(ticks)) == 1


def test_kernel_stop_from_tick_does_not_self_join():
    holder = {}
    done = threading.Event()

    def tick():
        holder["result"] = holder["s"].stop(timeout=1)
        done.set()
        return False

    s = CognitiveScheduler(tick, min_interval=0.01, max_interval=0.01)
    holder["s"] = s
    s.start()
    assert done.wait(5)
    assert holder["result"] is False
    deadline = time.time() + 5
    while s.running and time.time() < deadline:
        time.sleep(0.02)
    assert not s.running
    # Restart after self-stop works.
    s2_ticks = []
    s._on_tick = lambda: s2_ticks.append(1) or False
    s.start()
    time.sleep(0.1)
    assert s.stop(timeout=5) is True
    assert s2_ticks


def test_kernel_non_callable_tick_rejected():
    with pytest.raises((TypeError, ValueError)):
        CognitiveScheduler("not callable")


def test_goal_only_edit_does_not_reschedule_or_consume(tmp_path):
    watched = tmp_path / "w.txt"
    watched.write_text("v1", encoding="utf-8")
    ran = []
    s = make(tmp_path / "s", runner=lambda j: ran.append(j.goal) or
             {"status": "done"})
    daily = s.create(Job(goal="daily thing", kind="daily",
                         daily_time="09:00"))
    s._conn.execute("UPDATE jobs SET next_run=? WHERE id=?",
                    (NOW - 60, daily.id))
    s._conn.commit()
    updated = s.update(daily.id, goal="daily renamed")
    assert updated.next_run == NOW - 60  # today's run not skipped
    watch = s.create(Job(goal="watch thing", kind="watch_file",
                         watch_path=str(watched)))
    watched.write_text("v2 changed", encoding="utf-8")
    s.update(watch.id, goal="watch renamed")
    results = s.run_due(NOW)
    assert sorted(ran) == ["daily renamed", "watch renamed"]
    assert {r["status"] for r in results} == {"done"}

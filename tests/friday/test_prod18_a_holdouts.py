"""prod18-a holdouts: boot/state beyond prod17-a.

Unseen shapes, reproduced first on 07efe7d7, final end
states only:

(1) A started attempt discarded while its lease was
    still live (cancel / skip / explicit reschedule /
    resume past the end bound during the run) erased
    the attempt evidence silently: if the process then
    died before the outcome recorded, no outcome-
    unknown notice ever surfaced, and an explicit
    reschedule simply ran again. Completion after such
    a mutation must stay exactly one outcome notice.
(2) Corrupt/orphaned attempt journal rows (non-numeric
    claim, non-text attempt key, attempt key for a
    superseded occurrence) refired silently instead of
    resolving visibly.
(3) Toast overflow dedupe stopped at the 512-key cap:
    repeats of a beyond-cap notice inflated the summary
    count without bound, and a queue file with excess
    entries counted thousands past the cap.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _scheduler(root, now, ran=None, lease=10):
    from friday.brain.scheduler import Scheduler
    from friday.profile.model import Profile
    from friday.profile import ProfileGate
    profile = Profile(
        user_name="T", autonomy_preset="limitless")
    return Scheduler(
        root, ProfileGate(profile),
        runner=lambda job: (ran.append(job.goal)
                            if ran is not None else None)
        or {"status": "done"},
        clock=lambda: now[0], claim_lease_seconds=lease)


def _unknown_notices(sched):
    return [n for n in sched.notifications()
            if "outcome unknown" in n["title"]]


def _live_discard_then_death(tmp_path, mutate, **job_kwargs):
    """Start an attempt, discard it via mutate while the
    lease is live, hard-kill, restart past lease expiry,
    tick. Returns (scheduler, job, ran)."""
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)

    def dying(job):
        ran.append(job.goal)
        mutate(sched, job, now)
        raise SystemExit("hard kill mid-run")

    sched.runner = dying
    job = sched.create(Job(**job_kwargs))
    due = sched.get(job.id).next_run
    tick = (due + 1) if due is not None else now[0]
    now[0] = tick
    with pytest.raises(SystemExit):
        sched.run_due(tick)
    sched.close()
    now[0] = tick + 100000
    sched = _scheduler(tmp_path, now, ran)
    sched.run_due(now[0])
    return sched, job, ran, now


# ------- live-lease discard of a started attempt, then death
def test_cancel_during_live_attempt_then_death_notifies(tmp_path):
    sched, job, ran, now = _live_discard_then_death(
        tmp_path, lambda s, j, n: s.cancel(j.id),
        goal="once job", kind="once",
        run_at=1_700_000_060.0)
    assert ran == ["once job"]
    assert _unknown_notices(sched)
    # Exactly once: later ticks do not repeat the notice.
    sched.run_due(now[0] + 1000)
    assert len(_unknown_notices(sched)) == 1
    sched.close()


def test_skip_during_live_attempt_then_death_notifies(tmp_path):
    sched, job, ran, now = _live_discard_then_death(
        tmp_path, lambda s, j, n: s.skip_next(j.id),
        goal="daily job", kind="daily", daily_time="09:00")
    # The skipped-to occurrence may run (explicit skip),
    # but the discarded attempt's unknown outcome shows.
    assert _unknown_notices(sched)
    sched.close()


def test_reschedule_during_live_attempt_then_death(tmp_path):
    def mutate(s, j, n):
        assert s.update(
            j.id, run_at=n[0] + 3600) is not None

    sched, job, ran, now = _live_discard_then_death(
        tmp_path, mutate,
        goal="once job", kind="once",
        run_at=1_700_000_060.0)
    # Explicit new occurrence runs, unknown prior outcome
    # is surfaced, not erased.
    assert ran == ["once job", "once job"]
    assert _unknown_notices(sched)
    sched.close()


def test_resume_past_end_during_live_attempt(tmp_path):
    def mutate(s, j, n):
        assert s.pause(j.id) is not None
        n[0] += 5  # past ends_at, lease (10s) still live
        assert s.resume(j.id) is not None

    sched, job, ran, now = _live_discard_then_death(
        tmp_path, mutate,
        goal="once job", kind="once",
        run_at=1_700_000_060.0,
        ends_at=1_700_000_064.0)
    assert ran == ["once job"]
    assert _unknown_notices(sched)
    sched.close()


def test_cancel_during_live_attempt_completion_one_notice(
        tmp_path):
    """Guard: outcome records after the discard, so no
    outcome-unknown notice joins the completion notice."""
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)

    def runner(job):
        ran.append(job.goal)
        assert sched.cancel(job.id) is True
        return {"status": "done"}

    sched.runner = runner
    job = sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    results = sched.run_due(now[0] + 61)
    assert [r["status"] for r in results] == ["superseded"]
    now[0] += 100000
    assert sched.run_due(now[0]) == []
    assert not _unknown_notices(sched)
    assert ran == ["once job"]
    sched.close()


def test_reschedule_during_live_attempt_completion(tmp_path):
    """Guard: completion records, new occurrence runs
    once, no unknown notice."""
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)
    calls = [0]

    def runner(job):
        ran.append(job.goal)
        calls[0] += 1
        if calls[0] == 1:
            assert sched.update(
                job.id, run_at=now[0] + 3600) is not None
        return {"status": "done"}

    sched.runner = runner
    job = sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    now[0] += 61
    assert sched.run_due(now[0])[0]["status"] == "superseded"
    now[0] += 3600
    assert sched.run_due(now[0])[0]["status"] == "done"
    assert ran == ["once job", "once job"]
    assert not _unknown_notices(sched)
    sched.close()


def test_discarded_attempt_waits_for_renewed_lease(tmp_path):
    """Heartbeat renews the standing lease past the
    discard-time snapshot: the unknown notice waits
    until the renewed lease also expires."""
    import sqlite3
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)

    def dying(job):
        ran.append(job.goal)
        assert sched.update(
            job.id, run_at=now[0] + 100000) is not None
        raise SystemExit("hard kill mid-run")

    sched.runner = dying
    job = sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    now[0] += 61
    with pytest.raises(SystemExit):
        sched.run_due(now[0])
    sched.close()
    # Simulate heartbeat renewal of the standing lease.
    conn = sqlite3.connect(tmp_path / "brain.db")
    conn.execute(
        "UPDATE jobs SET claim_until=? WHERE id=?",
        (now[0] + 3600, job.id))
    conn.commit()
    conn.close()
    now[0] += 100  # past discard snapshot, lease live
    sched = _scheduler(tmp_path, now, ran)
    sched.run_due(now[0])
    assert not _unknown_notices(sched)
    now[0] += 3600  # renewed lease expired too
    sched.run_due(now[0])
    assert len(_unknown_notices(sched)) == 1
    sched.close()


# ---------------- corrupt / orphaned attempt journal
def _row_with_evidence(tmp_path, claim, attempt):
    import sqlite3
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)
    job = sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    sched.close()
    conn = sqlite3.connect(tmp_path / "brain.db")
    conn.execute(
        "UPDATE jobs SET claim_until=?, attempt_key=? "
        "WHERE id=?", (claim, attempt, job.id))
    conn.commit()
    conn.close()
    now[0] += 3600
    return _scheduler(tmp_path, now, ran), job, ran, now


def test_corrupt_claim_with_started_attempt_no_refire(tmp_path):
    sched, job, ran, now = _row_with_evidence(
        tmp_path, "soon", "1700000060.0|")
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == []
    assert _unknown_notices(sched)
    sched.close()


def test_corrupt_attempt_key_expired_lease_no_refire(tmp_path):
    sched, job, ran, now = _row_with_evidence(
        tmp_path, 1_699_999_900.0, b"\x00\xff")
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == []
    assert _unknown_notices(sched)
    sched.close()


def test_orphan_attempt_key_notifies_and_runs_new(tmp_path):
    # Attempt journal for a superseded occurrence (legacy
    # reschedule): new occurrence runs, prior unknown
    # outcome is surfaced instead of erased.
    sched, job, ran, now = _row_with_evidence(
        tmp_path, 1_699_999_900.0, "1699990000.0|")
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["done"]
    assert ran == ["once job"]
    assert _unknown_notices(sched)
    sched.close()


# --------------------------- toast overflow cap
def _toast_lane(path, sent, paused, max_deferred=2):
    from friday.toast import ToastLane
    return ToastLane(
        enabled_fn=lambda: True,
        paused_fn=lambda: paused[0],
        backend=lambda t, b, a: sent.append((t, b))
        or (True, "submitted ok"),
        queue_path=path, max_deferred=max_deferred)


def test_toast_overflow_beyond_cap_repeat_not_inflated(tmp_path):
    sent = []
    paused = [True]
    path = tmp_path / "toast.json"
    lane = _toast_lane(path, sent, paused)
    lane.send("First", "a")
    lane.send("Second", "b")
    for i in range(520):
        lane.send(f"Notice {i}", "body")
    held = lane.deferred_count
    assert held <= 2 + 512
    for _ in range(50):
        lane.send("Notice 519", "body")
    assert lane.deferred_count == held
    # Restart keeps the bounded count and the summary is
    # honest that the true distinct count is at least it.
    lane = _toast_lane(path, sent, paused)
    assert lane.deferred_count == held
    paused[0] = False
    lane.flush_deferred()
    assert sent[-1][0] == "More JARVIS notices"
    assert sent[-1][1].startswith("at least 512 more notice(s)")
    assert lane.deferred_count == 0


def test_toast_queue_excess_entries_capped_on_load(tmp_path):
    import json
    sent = []
    paused = [True]
    path = tmp_path / "toast.json"
    path.write_text(json.dumps({
        "version": 1,
        "entries": [[f"T{i}", "b"] for i in range(3000)],
        "overflow": 0}), encoding="utf-8")
    lane = _toast_lane(path, sent, paused)
    assert lane.deferred_count <= 2 + 512
    assert not lane.persistence_error
    paused[0] = False
    lane.flush_deferred()
    assert sent[-1][1].startswith("at least 512 more notice(s)")


# ----------------- boot / restart / backup guards
def test_panel_boot_corrupt_state_recovers_and_survives(
        tmp_path):
    import time
    from friday.api.routes.panel import PanelState
    from friday.brain.scheduler import Job
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(
        user_name="T", autonomy_preset="limitless"))
    folder = store.profile_dir("T")
    (folder / "brain.db").write_bytes(b"garbage" * 500)
    (folder / "deferred-toasts.json").write_text(
        '{"version":1,"entries":[["Held"', encoding="utf-8")
    panel = PanelState(store=ProfileStore(root))
    # Originals preserved aside, degradation visible.
    assert list(folder.glob("brain.corrupt-*.db"))
    assert list(folder.glob(
        "deferred-toasts.json.corrupt-*"))
    assert panel.degraded_notices
    panel.scheduler.create(Job(
        goal="survive restart", kind="once",
        run_at=time.time() + 3600))
    panel.scheduler.add_notification("hello", "body")
    panel2 = PanelState(store=ProfileStore(root))
    assert [j.goal for j in panel2.scheduler.list()] == [
        "survive restart"]
    assert "hello" in [
        n["title"] for n in panel2.scheduler.notifications()]


def test_backup_restore_dead_attempt_no_refire(tmp_path):
    from friday.brain.scheduler import Job
    from friday.hardening.core import (
        backup_profile, restore_profile)
    prof = tmp_path / "prof1"
    prof.mkdir()
    (prof / "profile.toml").write_text(
        '[identity]\nuser_name="T"\n', encoding="utf-8")
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(prof, now, ran)

    def dying(job):
        ran.append(job.goal)
        raise SystemExit("hard kill mid-run")

    sched.runner = dying
    job = sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    with pytest.raises(SystemExit):
        sched.run_due(now[0] + 61)
    sched.close()
    now[0] += 100000
    dest = tmp_path / "backup.zip"
    backup_profile(prof, dest)
    root = tmp_path / "root"
    root.mkdir()
    restore_profile(dest, root, on_collision="rename")
    restored = [p for p in root.iterdir() if p.is_dir()][0]
    sched = _scheduler(restored, now, ran)
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["once job"]
    sched.close()


def test_concurrent_instances_exactly_once(tmp_path):
    import threading
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    first = _scheduler(tmp_path, now, ran)
    second = _scheduler(tmp_path, now, ran)
    first.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    now[0] += 61
    threads = [
        threading.Thread(
            target=lambda s=s: s.run_due(now[0]))
        for s in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert ran == ["once job"]
    first.close()
    second.close()

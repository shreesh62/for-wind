"""prod17-a holdouts: boot/state beyond prod16-a.

Unseen shapes, reproduced first on 3abcef7c, final end
states only:

(1) Scheduler attempt evidence did not survive ordinary
    mutations: pause/resume, snooze, or a goal-only edit
    after a started attempt died (hard kill) cleared the
    standing lease or orphaned the attempt journal by
    shifting the occurrence, so the next tick refired a
    side effect that may already have landed. Mutations
    that discard the occurrence (cancel, skip,
    reschedule) erased the unknown outcome silently.
(2) Toast overflow was not deduplicated: the same held
    notice deferred repeatedly past a full queue inflated
    the coalesced summary count, across restarts too.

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


def _dead_attempt(root, now, ran, job_kwargs):
    """Create a job, start its attempt, hard-kill mid-run,
    restart past lease expiry. Returns (scheduler, job)."""
    from friday.brain.scheduler import Job
    sched = _scheduler(root, now, ran)

    def dying(job):
        ran.append(job.goal)
        raise SystemExit("hard kill mid-run")

    sched.runner = dying
    job = sched.create(Job(**job_kwargs))
    due = sched.get(job.id).next_run
    tick = (due + 1) if due is not None else now[0]
    with pytest.raises(SystemExit):
        sched.run_due(tick)
    sched.close()
    now[0] = tick + 100  # lease (10s) long expired
    return _scheduler(root, now, ran), job


def _unknown_notices(sched):
    return [n for n in sched.notifications()
            if "outcome unknown" in n["title"]]


# ----------------- scheduler mutations over a dead attempt
def test_pause_resume_after_dead_attempt_no_refire(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    sched, job = _dead_attempt(
        tmp_path, now, ran,
        dict(goal="once job", kind="once",
             run_at=now[0] + 60))
    assert sched.pause(job.id) is not None
    now[0] += 50
    assert sched.resume(job.id) is not None
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["once job"]
    assert _unknown_notices(sched)
    sched.close()


def test_snooze_after_dead_attempt_no_refire(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    sched, job = _dead_attempt(
        tmp_path, now, ran,
        dict(goal="once job", kind="once",
             run_at=now[0] + 60))
    assert sched.snooze(job.id, 3600) is not None
    now[0] += 3601
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["once job"]
    sched.close()


def test_goal_edit_after_dead_attempt_no_refire(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    sched, job = _dead_attempt(
        tmp_path, now, ran,
        dict(goal="old goal", kind="once",
             run_at=now[0] + 60))
    assert sched.update(job.id, goal="edited goal") is not None
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["old goal"]
    assert _unknown_notices(sched)
    sched.close()


def test_watcher_goal_edit_after_dead_attempt(tmp_path):
    watched = tmp_path / "watched.txt"
    watched.write_text("v1", encoding="utf-8")
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)

    def dying(job):
        ran.append(job.goal)
        raise SystemExit("hard kill mid-run")

    from friday.brain.scheduler import Job
    sched.runner = dying
    job = sched.create(Job(
        goal="watch job", kind="watch_file",
        watch_path=str(watched)))
    watched.write_text("v2 changed", encoding="utf-8")
    with pytest.raises(SystemExit):
        sched.run_due(now[0])
    sched.close()
    now[0] += 100
    sched = _scheduler(tmp_path, now, ran)
    assert sched.update(
        job.id, goal="edited watch") is not None
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["watch job"]
    assert sched.run_due(now[0] + 1) == []
    sched.close()


def test_pause_resume_inside_dying_run_no_refire(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)
    holder = {}

    def dying(job):
        ran.append(job.goal)
        # User pauses and resumes while the run executes,
        # then the process dies before any outcome lands.
        assert sched.pause(job.id) is not None
        now[0] += 50
        assert sched.resume(job.id) is not None
        raise SystemExit("hard kill mid-run")

    sched.runner = dying
    job = sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    with pytest.raises(SystemExit):
        sched.run_due(now[0] + 61)
    sched.close()
    now[0] += 200
    sched = _scheduler(tmp_path, now, ran)
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["once job"]
    sched.close()


def test_reschedule_after_dead_attempt_runs_visibly(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    sched, job = _dead_attempt(
        tmp_path, now, ran,
        dict(goal="once job", kind="once",
             run_at=now[0] + 60))
    # An explicit new schedule is a new occurrence: it runs,
    # but the unknown prior outcome is surfaced, not erased.
    assert sched.update(
        job.id, run_at=now[0] + 60) is not None
    assert _unknown_notices(sched)
    now[0] += 61
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["done"]
    assert ran == ["once job", "once job"]
    sched.close()


def test_cancel_after_dead_attempt_notifies(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    sched, job = _dead_attempt(
        tmp_path, now, ran,
        dict(goal="once job", kind="once",
             run_at=now[0] + 60))
    assert sched.cancel(job.id) is True
    assert _unknown_notices(sched)
    assert sched.run_due(now[0]) == []
    assert ran == ["once job"]
    sched.close()


def test_skip_after_dead_attempt_notifies_next_runs(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    sched, job = _dead_attempt(
        tmp_path, now, ran,
        dict(goal="daily job", kind="daily",
             daily_time="09:00"))
    assert sched.skip_next(job.id) is not None
    assert _unknown_notices(sched)
    nxt = sched.get(job.id).next_run
    assert nxt > now[0]
    results = sched.run_due(nxt + 1)
    assert [r["status"] for r in results] == ["done"]
    assert ran == ["daily job", "daily job"]
    sched.close()


def test_mutations_before_any_attempt_still_run(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)
    job = sched.create(Job(
        goal="old goal", kind="once", run_at=now[0] + 60))
    assert sched.update(job.id, goal="edited goal") is not None
    assert sched.snooze(job.id, 3600) is not None
    assert sched.pause(job.id) is not None
    now[0] += 50
    assert sched.resume(job.id) is not None
    assert not _unknown_notices(sched)
    due = sched.get(job.id).next_run
    results = sched.run_due(due + 1)
    assert [r["status"] for r in results] == ["done"]
    assert ran == ["edited goal"]
    sched.close()


# --------------------------- toast overflow dedupe
def _toast_lane(path, sent, paused):
    from friday.toast import ToastLane
    return ToastLane(
        enabled_fn=lambda: True,
        paused_fn=lambda: paused[0],
        backend=lambda t, b, a: sent.append((t, b))
        or (True, "submitted ok"),
        queue_path=path, max_deferred=2)


def test_toast_overflow_duplicate_counted_once(tmp_path):
    sent = []
    paused = [True]
    path = tmp_path / "toast.json"
    lane = _toast_lane(path, sent, paused)
    lane.send("First", "a")
    lane.send("Second", "b")
    for _ in range(5):
        lane.send("Same notice", "body")
    assert lane.deferred_count == 3
    # Distinct overflow notices still count.
    lane.send("Other notice", "body")
    assert lane.deferred_count == 4
    # Restart: dedupe survives, summary counts distinct.
    lane = _toast_lane(path, sent, paused)
    lane.send("Same notice", "body")
    assert lane.deferred_count == 4
    paused[0] = False
    results = lane.flush_deferred()
    assert [r.status for r in results] == ["submitted"] * 3
    assert sent[-1][0] == "More JARVIS notices"
    assert sent[-1][1].startswith("2 more notice(s)")
    assert lane.deferred_count == 0


def test_toast_overflow_duplicate_across_instances(tmp_path):
    sent = []
    paused = [True]
    path = tmp_path / "toast.json"
    first = _toast_lane(path, sent, paused)
    second = _toast_lane(path, sent, paused)
    first.send("First", "a")
    first.send("Second", "b")
    first.send("Same notice", "body")
    second.send("Same notice", "body")
    assert second.deferred_count == 3
    assert first.deferred_count == 3

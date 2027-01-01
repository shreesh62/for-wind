"""Overnight crazy73 holdouts: restart/crash recovery.

Unseen neighbours around daemon/panel restart state, scheduler
missed-fire/claim recovery, corrupt-state handling, clock jumps,
duplicate-instance lock, atomic writes and old-shape migration.
Fakes/tmp only; voice off, no network/Windows/PC, no sends.

Adjudication pinned here: a task that was waiting_approval must
never auto-run after a restart and never vanish or wedge. If its
approval record is missing, decided, or not bidirectionally linked
to it, the task is held queued for review with wording that says
what happened to the approval -- it does not stay
waiting_approval on an approval nobody can decide for it.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from friday.api.routes.panel import Approval, PanelState, PanelTask
from friday.brain.scheduler import Job, Scheduler
from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
from friday.profile import Profile, ProfileStore


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _panel(tmp_path):
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(profile=profile, store=store)


def _restart(tmp_path):
    store = ProfileStore(tmp_path)
    return PanelState(profile=store.load("Test User"),
                      store=store)


def _restart_with(tmp_path, tasks=(), approvals=()):
    panel = _panel(tmp_path)
    for task in tasks:
        panel._add_task(task)
    for approval in approvals:
        panel._add_approval(approval)
    assert panel.persist_inbox() is True
    return _restart(tmp_path)


def _approval(task_id="t1", status="pending", **kw):
    now = time.time()
    return Approval(
        "a1", "browser", "task:pay the bill", "pay the bill",
        None, status, task_id, "binding-x",
        kw.get("created_at", now - 60),
        kw.get("expires_at", now + 3600))


def _waiting(task_id="t1", approval_id="a1"):
    return PanelTask(task_id, "pay the bill",
                     status="waiting_approval",
                     result="waiting for approval",
                     approval_id=approval_id)


# ------------------------------------------------ panel restart

def test_waiting_linked_pending_restored_exactly(tmp_path):
    panel = _restart_with(tmp_path, [_waiting()],
                          [_approval()])
    task = panel.tasks["t1"]
    assert task.status == "waiting_approval"
    assert task.result == "waiting for approval"
    assert task.goal == "pay the bill"
    assert panel.approvals["a1"].status == "pending"
    assert panel.resume_paused_tasks() == 0


def test_waiting_missing_approval_held_not_wedged(tmp_path):
    # The paneljobs22 red: no approval record at all. Staying
    # waiting_approval wedges it active forever (nothing can
    # be decided); auto-running would spend an approval that
    # was never given. Held queued + honest wording is the
    # only safe state.
    panel = _restart_with(tmp_path, [_waiting(approval_id="")])
    task = panel.tasks["t1"]
    assert task.status == "queued"
    text = task.result.lower()
    assert "approval" in text
    assert "missing" in text or "no longer" in text
    assert "not run automatically" in text
    assert "re-issue" in text
    assert panel.resume_paused_tasks() == 0


@pytest.mark.parametrize("approval_task_id", ["", "someone-else"])
def test_waiting_unlinked_approval_held(tmp_path,
                                        approval_task_id):
    # Approval exists and is pending, but does not point back
    # at this task: deciding it executes/denies a different
    # (or no) task and leaves this one waiting forever.
    panel = _restart_with(
        tmp_path, [_waiting()],
        [_approval(task_id=approval_task_id)])
    task = panel.tasks["t1"]
    assert task.status == "queued"
    assert "approval" in task.result.lower()
    assert "not run automatically" in task.result.lower()
    assert panel.resume_paused_tasks() == 0


def test_waiting_shared_approval_only_owner_waits(tmp_path):
    panel = _restart_with(
        tmp_path,
        [_waiting("t1"), _waiting("t2")],
        [_approval(task_id="t1")])
    assert panel.tasks["t1"].status == "waiting_approval"
    other = panel.tasks["t2"]
    assert other.status == "queued"
    assert "not run automatically" in other.result.lower()


@pytest.mark.parametrize("status", ["approved", "always"])
def test_waiting_approved_while_down_held_honestly(
        tmp_path, status):
    # Approval was granted while JARVIS was down: the grant is
    # stale, so never auto-execute -- but the wording must not
    # pretend the approval is still outstanding either.
    panel = _restart_with(tmp_path, [_waiting()],
                          [_approval(status=status)])
    task = panel.tasks["t1"]
    assert task.status == "queued"
    text = task.result.lower()
    assert "approved" in text
    assert "not run automatically" in text
    assert "re-issue" in text
    assert panel.resume_paused_tasks() == 0


@pytest.mark.parametrize("status", ["denied", "expired"])
def test_waiting_decided_while_down_is_denied(tmp_path, status):
    panel = _restart_with(tmp_path, [_waiting()],
                          [_approval(status=status)])
    task = panel.tasks["t1"]
    assert task.status == "denied"
    assert "not run" in task.result.lower()


def test_waiting_approval_expired_during_downtime(tmp_path):
    panel = _restart_with(
        tmp_path, [_waiting()],
        [_approval(expires_at=time.time() - 5)])
    assert panel.approvals["a1"].status == "expired"
    assert panel.tasks["t1"].status == "denied"


def test_orphan_pending_task_approval_expires(tmp_path):
    # Reverse link: a pending approval naming a task that is
    # not waiting on it must not stay decidable after restart
    # (deciding it would execute a merely-queued task).
    panel = _restart_with(
        tmp_path,
        [PanelTask("t1", "pay the bill", status="queued",
                   result="held")],
        [_approval(task_id="t1")])
    assert panel.approvals["a1"].status == "expired"
    assert panel.tasks["t1"].status == "queued"


def test_terminal_statuses_restored_exactly(tmp_path):
    tasks = [PanelTask(f"t-{s}", f"goal {s}", status=s,
                       result=f"result {s}")
             for s in ("done", "error", "denied", "killed",
                       "unverified")]
    panel = _restart_with(tmp_path, tasks)
    for task in tasks:
        loaded = panel.tasks[task.id]
        assert loaded.status == task.status
        assert loaded.result == task.result
    assert panel.resume_paused_tasks() == 0


def test_running_never_claimed_done_after_restart(tmp_path):
    panel = _restart_with(tmp_path, [PanelTask(
        "t-run", "open the thing", status="running",
        result="halfway there")])
    task = panel.tasks["t-run"]
    assert task.status == "queued"
    assert "interrupted" in task.result.lower()
    assert panel.resume_paused_tasks() == 0


# ------------------------------------------- corrupt inbox state

def _write_inbox(tmp_path, text):
    panel = _panel(tmp_path)
    path = panel._inbox_path()
    path.write_text(text, encoding="utf-8")
    return path


def _quarantined(path):
    return sorted(p for p in path.parent.iterdir()
                  if p.name.startswith(path.name + ".corrupt-"))


def test_truncated_inbox_quarantined_not_wiped(tmp_path):
    raw = '{"tasks": [{"id": "x", "goal": "pay the'
    path = _write_inbox(tmp_path, raw)
    panel = _restart(tmp_path)
    assert panel.tasks == {} and panel.approvals == {}
    assert any("inbox unreadable" in n
               for n in panel.degraded_notices)
    saved = _quarantined(path)
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == raw
    # The next persist must not destroy the only copy of the
    # corrupt state (recovery evidence), and a further restart
    # boots clean instead of re-quarantining forever.
    assert panel.persist_inbox() is True
    assert saved[0].read_text(encoding="utf-8") == raw
    again = _restart(tmp_path)
    assert not any("inbox unreadable" in n
                   for n in again.degraded_notices)
    assert len(_quarantined(path)) == 1


@pytest.mark.parametrize("data", [
    {"tasks": {"x": 1}, "approvals": []},
    {"tasks": [], "approvals": {"x": 1}},
    {"tasks": None, "approvals": None},
    {"something_else": True},
])
def test_wrong_shape_inbox_is_corrupt_not_empty(tmp_path, data):
    # A shape the writer never produces is corruption, not an
    # empty inbox: silently loading empty lets the next persist
    # wipe whatever was there with no notice at all.
    path = _write_inbox(tmp_path, json.dumps(data))
    panel = _restart(tmp_path)
    assert panel.tasks == {} and panel.approvals == {}
    assert any("inbox unreadable" in n
               for n in panel.degraded_notices)
    assert len(_quarantined(path)) == 1


def test_duplicate_json_keys_inbox_rejected(tmp_path):
    # Last-key-wins would silently hide the first task list.
    raw = ('{"tasks": [{"id": "x", "goal": "g", '
           '"status": "done"}], "tasks": [], "approvals": []}')
    path = _write_inbox(tmp_path, raw)
    panel = _restart(tmp_path)
    assert panel.tasks == {}
    assert any("inbox unreadable" in n
               for n in panel.degraded_notices)
    assert len(_quarantined(path)) == 1


def test_old_shape_tasks_only_inbox_still_loads(tmp_path):
    # Migration neighbour: an inbox from before approvals were
    # persisted (one key missing) is old, not corrupt.
    _write_inbox(tmp_path, json.dumps({"tasks": [
        {"id": "x", "goal": "old goal", "status": "done",
         "result": "finished"}]}))
    panel = _restart(tmp_path)
    assert panel.tasks["x"].status == "done"
    assert panel.tasks["x"].result == "finished"
    assert not any("inbox unreadable" in n
                   for n in panel.degraded_notices)


def test_symlinked_inbox_not_imported(tmp_path):
    panel = _panel(tmp_path)
    path = panel._inbox_path()
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({
        "approvals": [],
        "tasks": [{"id": "x", "goal": "foreign",
                   "status": "done", "result": "r"}]}),
        encoding="utf-8")
    if path.exists():
        path.unlink()
    try:
        path.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    panel = _restart(tmp_path)
    assert "x" not in panel.tasks
    # Visible notice (suite57-a): the linked inbox is
    # quarantined preserved, never imported/followed.
    assert any("inbox was not a regular file" in n
               and "quarantined" in n
               for n in panel.degraded_notices), \
        panel.degraded_notices
    kept = list(path.parent.glob(
        "approvals-tasks.json.corrupt-*"))
    assert len(kept) == 1 and kept[0].is_symlink()
    assert os.path.normcase(os.path.realpath(kept[0])) == os.path.normcase(os.path.realpath(outside))  # win \?\ spelling
    # Outside file untouched by load or the next persist,
    # and recovery happens exactly once.
    assert panel.persist_inbox() is True
    assert "foreign" in outside.read_text(encoding="utf-8")
    assert path.is_file() and not path.is_symlink()
    assert len(list(path.parent.glob(
        "approvals-tasks.json.corrupt-*"))) == 1


# ---------------------------------------------------- scheduler

_GATE = SimpleNamespace(check=lambda toggle, action:
                        SimpleNamespace(allowed=True,
                                        needs_approval=False,
                                        reason=""))
_T0 = 1_700_000_000.0


def _scheduler(tmp_path, clock, ran):
    def runner(job):
        ran.append(job.id)
        return {"status": "done", "detail": "ok"}
    return Scheduler(Path(tmp_path), _GATE, runner=runner,
                     clock=lambda: clock[0])


def test_missed_skip_once_never_fires_after_restart(tmp_path):
    clock, ran = [_T0], []
    sched = _scheduler(tmp_path, clock, ran)
    sched.create(Job(goal="once thing", kind="once",
                     run_at=_T0 + 60, missed_policy="skip"))
    sched.close()
    clock[0] += 86400  # down for a day
    sched = _scheduler(tmp_path, clock, ran)
    results = sched.run_due()
    assert [r["status"] for r in results] == ["skipped_missed"]
    assert ran == []
    assert sched.run_due() == []
    sched.close()


def test_missed_run_once_fires_exactly_once(tmp_path):
    clock, ran = [_T0], []
    sched = _scheduler(tmp_path, clock, ran)
    job = sched.create(Job(goal="once thing", kind="once",
                           run_at=_T0 + 60,
                           missed_policy="run_once"))
    sched.close()
    clock[0] += 86400
    for _ in range(2):  # two restarts, one firing total
        sched = _scheduler(tmp_path, clock, ran)
        sched.run_due()
        sched.close()
    assert ran == [job.id]


def test_daily_missed_skip_advances_without_burst(tmp_path):
    clock, ran = [_T0], []
    sched = _scheduler(tmp_path, clock, ran)
    sched.create(Job(goal="daily thing", kind="daily",
                     daily_time="09:00", missed_policy="skip",
                     tz_name="UTC"))
    sched.close()
    clock[0] += 10 * 86400
    sched = _scheduler(tmp_path, clock, ran)
    assert [r["status"] for r in sched.run_due()] == [
        "skipped_missed"]
    assert ran == []
    job = sched.list()[0]
    assert job.next_run > clock[0]
    assert sched.run_due() == []
    sched.close()


def test_interval_missed_periods_fire_once(tmp_path):
    clock, ran = [_T0], []
    sched = _scheduler(tmp_path, clock, ran)
    sched.create(Job(goal="interval thing", kind="interval",
                     interval_seconds=3600, run_at=_T0 + 60))
    sched.close()
    clock[0] += 30 * 86400
    sched = _scheduler(tmp_path, clock, ran)
    sched.run_due()
    assert len(ran) == 1
    assert sched.list()[0].next_run > clock[0]
    assert sched.run_due() == []
    assert len(ran) == 1
    sched.close()


def test_claim_crash_lease_blocks_then_recovers(tmp_path):
    clock, ran = [_T0], []
    sched = _scheduler(tmp_path, clock, ran)
    job = sched.create(Job(goal="claim thing", kind="once",
                           run_at=_T0 + 10))
    clock[0] += 20
    assert sched._claim(sched.get(job.id), clock[0]) is True
    sched.close()  # crash mid-run, lease still live
    sched = _scheduler(tmp_path, clock, ran)
    assert [r["status"] for r in sched.run_due()] == [
        "claimed_elsewhere"]
    assert ran == []
    clock[0] += 1801  # lease expires: recover, fire once
    sched.run_due()
    assert ran == [job.id]
    assert sched.run_due() == []
    sched.close()


def test_clock_jump_back_does_not_fire_early(tmp_path):
    clock, ran = [_T0], []
    sched = _scheduler(tmp_path, clock, ran)
    sched.create(Job(goal="future thing", kind="once",
                     run_at=_T0 + 3600))
    sched.close()
    clock[0] -= 7200  # clock set back while down
    sched = _scheduler(tmp_path, clock, ran)
    assert sched.run_due() == []
    assert ran == []
    sched.close()


def test_paused_job_survives_restart_and_resume(tmp_path):
    clock, ran = [_T0], []
    sched = _scheduler(tmp_path, clock, ran)
    job = sched.create(Job(goal="paused thing", kind="once",
                           run_at=_T0 + 600))
    clock[0] += 100
    assert sched.pause(job.id) is not None
    sched.close()
    clock[0] += 86400  # long downtime while paused
    sched = _scheduler(tmp_path, clock, ran)
    assert sched.run_due() == []
    resumed = sched.resume(job.id)
    # Remaining ~500s preserved, not fired immediately and
    # not pushed a day out.
    assert resumed is not None
    assert 400 < resumed.next_run - clock[0] <= 500
    sched.close()


def test_legacy_scheduler_schema_migrates(tmp_path):
    db = Path(tmp_path) / "brain.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE jobs (id TEXT PRIMARY KEY, goal TEXT,"
        " toggle TEXT, kind TEXT, run_at REAL,"
        " interval_seconds INTEGER, daily_time TEXT,"
        " watch_path TEXT, missed_policy TEXT, next_run REAL,"
        " last_run REAL, last_status TEXT, status TEXT,"
        " watch_state TEXT, created_at REAL)")
    conn.execute(
        "INSERT INTO jobs VALUES ('old1', 'legacy goal',"
        " 'browser', 'once', ?, NULL, '', '', 'run_once', ?,"
        " NULL, '', 'active', '', ?)",
        (_T0 + 60, _T0 + 60, _T0))
    conn.commit()
    conn.close()
    clock, ran = [_T0 + 120], []
    sched = _scheduler(tmp_path, clock, ran)
    sched.run_due()
    assert ran == ["old1"]
    sched.close()


def test_corrupt_scheduler_db_quarantined(tmp_path):
    Path(tmp_path, "brain.db").write_bytes(b"not sqlite" * 200)
    clock, ran = [_T0], []
    sched = _scheduler(tmp_path, clock, ran)
    assert sched.quarantined
    assert Path(sched.quarantined).is_file()
    # Fresh DB is usable, not bricked.
    sched.create(Job(goal="after corruption", kind="once",
                     run_at=_T0 + 60))
    assert len(sched.list()) == 1
    sched.close()


def test_wal_job_visible_to_second_instance(tmp_path):
    clock, ran = [_T0], []
    first = _scheduler(tmp_path, clock, ran)
    job = first.create(Job(goal="wal thing", kind="once",
                           run_at=_T0 + 60))
    # No close/checkpoint: a second opener (restart racing a
    # dying process) must still see the committed job.
    second = _scheduler(tmp_path, clock, ran)
    assert [j.id for j in second.list()] == [job.id]
    second.close()
    first.close()


# --------------------------------------- lock / profile / atomic

def test_duplicate_instance_lock_refused_then_released(tmp_path):
    path = tmp_path / "daemon.lock"
    first = SingleInstanceLock(path)
    first.acquire()
    second = SingleInstanceLock(path)
    with pytest.raises(AlreadyRunning):
        second.acquire()
    assert first.release() is True
    second.acquire()
    assert second.held
    assert second.release() is True


def test_lock_corrupt_record_no_holder_acquires(tmp_path):
    path = tmp_path / "daemon.lock"
    path.write_text("{corrupt", encoding="utf-8")
    lock = SingleInstanceLock(path)
    lock.acquire()  # flock arbitrates; record is only evidence
    assert lock.held
    assert lock.release() is True


def test_lock_live_looking_record_fails_closed(tmp_path):
    # Fresh heartbeat + live pid but no flock (holder died
    # between write and lock, or pid was reused): unknown
    # liveness must not be stolen from.
    path = tmp_path / "daemon.lock"
    import socket
    path.write_text(json.dumps({
        "pid": os.getpid(), "host": socket.gethostname(),
        "token": "someone-else", "heartbeat": time.time(),
        "started_epoch": time.time()}).ljust(4096),
        encoding="utf-8")
    lock = SingleInstanceLock(path)
    with pytest.raises(AlreadyRunning):
        lock.acquire()


def test_profile_settings_round_trip_and_active(tmp_path):
    store = ProfileStore(tmp_path)
    profile = Profile(
        user_name="Round Trip",
        settings={"nested": {"flags": [1, 2.5, "x", True]},
                  "count": 3})
    store.create(profile)
    reopened = ProfileStore(tmp_path)
    assert reopened.active_profile() is not None
    loaded = reopened.load("Round Trip")
    assert loaded.settings == profile.settings


def test_corrupt_profile_quarantine_preserves_bytes(tmp_path):
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="Broken One"))
    target = store.profile_dir("Broken One") / "profile.toml"
    target.write_text("identity = [broken", encoding="utf-8")
    with pytest.raises(Exception):
        store.load("Broken One")
    dest = store.quarantine("Broken One")
    assert dest is not None and dest.is_file()
    assert dest.read_text(encoding="utf-8") == \
        "identity = [broken"
    assert not target.exists()


def test_atomic_write_failure_preserves_old_file(
        tmp_path, monkeypatch):
    from friday import atomic_io
    target = tmp_path / "state.json"
    atomic_io.write_text_atomic(target, '{"v": 1}')

    def boom(src, dst):
        raise OSError("simulated crash at replace")

    monkeypatch.setattr(atomic_io, "_os_replace", boom)
    with pytest.raises(OSError):
        atomic_io.write_text_atomic(target, '{"v": 2}')
    monkeypatch.undo()
    assert target.read_text(encoding="utf-8") == '{"v": 1}'
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_memory_store_corrupt_quarantined(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    path.write_text('{"entries": [{"content": "x"}, BROKEN',
                    encoding="utf-8")
    store = JSONFileStore(str(path))
    assert store.quarantined
    assert Path(store.quarantined).is_file()
    store.store(MemoryEntry(content="fresh fact",
                            tier=MemoryTier.SEMANTIC))
    reopened = JSONFileStore(str(path))
    assert any("fresh fact" in e.content
               for e in reopened.list_recent(limit=10))

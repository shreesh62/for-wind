"""prod9-a holdouts: boot/state/concurrency, base fc7d0f02.

New unseen variations beyond prod8-a / run51-fix-a,
reproduced first on the base, final end states only:

(1) Guard-sidecar lock: a dead owner's fresh record whose
    pid was reused by an unrelated live process blocked
    promotion for the whole stale window even though the
    guard flock was free; an oversized foreign record file
    kept its trailing junk past acquire/release, so the
    record was never whole-file parseable again.
(2) Deferred/state stores via an aliased profile path
    (symlinked dir): the interprocess lock keyed on the
    unresolved path, so the same process nested/threaded
    through the alias hit a false "held by another
    process" TimeoutError on its own lock.
(3) Hash chains: truncating either ledger to a valid
    prefix verified True and the next append forked
    silently from the truncated head; the repair audit
    trail appended onto a torn/corrupt tail with
    prev="corrupt", bricking verify() forever.
(4) Clock skew: a checkpoint written after the wall
    clock jumped backwards lost latest_checkpoint to the
    older same-logical checkpoint; a scheduler claim
    lease stamped far in the future (skewed claimer
    clock) blocked the job effectively forever, far
    beyond any lease the scheduler can mint.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------- lock
def _write_record(path, **overrides):
    record = {
        "pid": os.getpid(), "host": socket.gethostname(),
        "token": "foreign-token", "heartbeat": time.time(),
        "started_epoch": time.time(),
        "started": "2026-12-30T00:00:00"}
    record.update(overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record).ljust(4096),
                    encoding="utf-8")
    return record


def test_pid_reuse_fresh_record_promotes(tmp_path):
    """Dead owner, pid reused by a live unrelated process
    that started long after the holder record: the guard
    flock is free and the pid is provably not the holder,
    so promotion must not wait out the stale window."""
    from friday.daemon.lock import SingleInstanceLock
    sleeper = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        path = tmp_path / "daemon.lock"
        _write_record(
            path, pid=sleeper.pid,
            started_epoch=time.time() - 10000)
        lock = SingleInstanceLock(path)
        holder = lock.acquire()
        assert holder["pid"] == os.getpid()
        assert lock.release() is True
    finally:
        sleeper.kill()
        sleeper.wait(timeout=30)


def test_live_holder_started_before_record_still_refused(
        tmp_path):
    """Negative control: a live pid that started before
    the record was written is a plausible holder; a fresh
    record still refuses even with the guard free (an
    older build holds no guard)."""
    from friday.daemon.lock import (
        AlreadyRunning, SingleInstanceLock)
    sleeper = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        path = tmp_path / "daemon.lock"
        _write_record(path, pid=sleeper.pid)
        with pytest.raises(AlreadyRunning):
            SingleInstanceLock(path).acquire()
    finally:
        sleeper.kill()
        sleeper.wait(timeout=30)


def test_oversized_foreign_record_normalised(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "daemon.lock"
    path.write_bytes(b"X" * 100000)
    lock = SingleInstanceLock(path)
    lock.acquire()
    try:
        assert path.stat().st_size == 4096
        assert json.loads(path.read_text(encoding="utf-8"))["pid"] \
            == os.getpid()
        assert lock.heartbeat() is True
        assert path.stat().st_size == 4096
    finally:
        assert lock.release() is True
    assert path.stat().st_size == 4096
    assert path.read_text(encoding="utf-8").strip() == ""


# ------------------------------------------------- aliased state lock
def test_ipc_lock_aliased_profile_path(tmp_path):
    from friday.atomic_io import (
        close_cached_locks, interprocess_lock)
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    try:
        os.symlink(real, alias, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    first = real / "state.json"
    second = alias / "state.json"
    try:
        # Nested through the alias is the same lock:
        # reentrant for the holding thread, not a
        # self-deadlock ending in TimeoutError.
        with interprocess_lock(first, timeout_s=5):
            with interprocess_lock(second, timeout_s=5):
                pass
        # Another thread through the alias serialises
        # behind the holder and then succeeds.
        result = {}

        def contender():
            try:
                with interprocess_lock(second, timeout_s=10):
                    result["ok"] = True
            except Exception as exc:  # noqa: BLE001
                result["err"] = type(exc).__name__

        with interprocess_lock(first, timeout_s=5):
            thread = threading.Thread(target=contender)
            thread.start()
            time.sleep(0.3)
            assert result == {}  # still serialised
        thread.join(timeout=15)
        assert result == {"ok": True}
    finally:
        close_cached_locks()


# -------------------------------------------------------- hash chains
def test_task_ledger_truncation_detected(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "task-ledger.jsonl"
    ledger = TaskLedger(path)
    for i in range(3):
        ledger.record(f"t{i}", "done")
    assert ledger.verify() is True
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
    # A valid prefix is still a truncated ledger: verify
    # must not read it as the whole history, and the next
    # append must refuse to fork from the truncated head.
    assert ledger.verify() is False
    with pytest.raises(ValueError):
        ledger.record("t-new", "done")
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


def test_task_ledger_fork_replacement_detected(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "task-ledger.jsonl"
    ledger = TaskLedger(path)
    for i in range(2):
        ledger.record(f"real-{i}", "done")
    # A different, internally valid chain swapped in
    # (stale backup restore / fork) is not this history.
    other = tmp_path / "other.jsonl"
    fork = TaskLedger(other)
    for i in range(2):
        fork.record(f"fork-{i}", "done")
    path.write_text(other.read_text(encoding="utf-8"),
                    encoding="utf-8")
    assert ledger.verify() is False
    with pytest.raises(ValueError):
        ledger.record("t-new", "done")


def test_task_ledger_crash_before_anchor_update_ok(tmp_path):
    """Crash between the append fsync and the head-anchor
    update leaves the anchor one entry behind: that is a
    prefix of the real chain, not truncation, so verify
    passes and appending continues the real chain."""
    from friday.mechanisms import TaskLedger
    path = tmp_path / "task-ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t0", "done")
    anchor = tmp_path / "task-ledger.jsonl.head.json"
    behind = anchor.read_text(encoding="utf-8")
    ledger.record("t1", "done")
    anchor.write_text(behind, encoding="utf-8")  # crash lost the update
    assert ledger.verify() is True
    ledger.record("t2", "done")
    assert ledger.verify() is True
    assert [e["task"] for e in ledger.entries()] == [
        "t0", "t1", "t2"]


def test_audit_trail_torn_tail_recovers(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "repair-audit.jsonl"
    trail = AuditTrail(path)
    trail.record("a")
    trail.record("b")
    # Crash mid-append: torn final line, no newline. The
    # uncommitted tail is truncated and the chain
    # continues from the last committed entry.
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"ts": 1, "event": "c", "prev": "x')
    trail.record("d")
    assert trail.verify() is True
    assert [e["event"] for e in trail.entries()] == [
        "a", "b", "d"]


def test_audit_trail_corrupt_tail_refuses(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "repair-audit.jsonl"
    trail = AuditTrail(path)
    trail.record("a")
    with path.open("a", encoding="utf-8") as fh:
        fh.write("{corrupt\n")
    # Committed corruption: appending prev="corrupt" onto
    # it bricked verify() forever while reporting success.
    with pytest.raises(ValueError):
        trail.record("b")
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


def test_audit_trail_truncation_detected(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "repair-audit.jsonl"
    trail = AuditTrail(path)
    for i in range(3):
        trail.record(f"e{i}")
    assert trail.verify() is True
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines[:1]) + "\n", encoding="utf-8")
    assert trail.verify() is False
    with pytest.raises(ValueError):
        trail.record("e-new")


# --------------------------------------------------------- clock skew
def test_checkpoint_latest_survives_clock_back(
        tmp_path, monkeypatch):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "events.jsonl"))
    monkeypatch.setattr(time, "time", lambda: 2000000000.0)
    store.checkpoint({"v": 1}, 5)
    # Wall clock jumps backwards before the next
    # checkpoint at the same logical time: the newer
    # state is still the latest.
    monkeypatch.setattr(time, "time", lambda: 1000000000.0)
    newer = store.checkpoint({"v": 2}, 5)
    monkeypatch.undo()
    assert store.latest_checkpoint() == newer
    state, logical = store.load_checkpoint(newer)
    assert (state, logical) == ({"v": 2}, 5)


def test_scheduler_far_future_lease_not_forever(tmp_path):
    """A claim lease stamped years ahead (claimer clock
    skew / corrupt row) exceeds every lease this
    scheduler can mint (max 86400s): the due job must
    fire instead of staying claimed effectively forever.
    A plausible live lease still blocks (control)."""
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    now = 2000000000.0
    ran = []
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    sched = Scheduler(
        tmp_path, ProfileGate(profile),
        runner=lambda job: ran.append(job.id)
        or {"status": "done"},
        clock=lambda: now)
    job = sched.create(Job(
        goal="skewed lease job", kind="once",
        run_at=now - 60))
    with sched._lock:
        sched._conn.execute(
            "UPDATE jobs SET claim_until=? WHERE id=?",
            (now + 10 * 365 * 86400, job.id))
        sched._conn.commit()
    results = sched.run_due(now=now)
    assert ran == [job.id]
    assert any(r["status"] == "done" for r in results)

    job2 = sched.create(Job(
        goal="live lease job", kind="once",
        run_at=now - 60))
    with sched._lock:
        sched._conn.execute(
            "UPDATE jobs SET claim_until=? WHERE id=?",
            (now + 600, job2.id))
        sched._conn.commit()
    sched.run_due(now=now)
    assert ran == [job.id]  # live lease still blocks

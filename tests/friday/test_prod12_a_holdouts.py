"""prod12-a holdouts: boot/state beyond prod11-a.

Unseen shapes, reproduced first on cee82b0a, final end
states only:

(1) Re-entering the SAME interprocess_lock object nested
    leaked the flock forever: the outer exit took the
    nested branch and never unlocked, so every other
    thread/process timed out on a lock nobody held. A
    forked child exiting the parent's inherited lock
    context likewise unlocked the parent's flock.
(2) A forked child inherited the daemon SingleInstanceLock
    as if it owned it: release() cleared the parent's
    holder record and unlocked its guard, so a second
    instance acquired while the parent still held it.
    heartbeat()/acquire() in the child claimed ownership
    the same way (same inherited token).
(3) Toast flush checked pause/kill before each entry but
    not before the coalesced overflow summary, and never
    re-checked the toggle: pausing (or toggling off)
    during the last entry still surfaced the summary /
    remaining toasts behind the fresh pause.
(4) DST fall-back: daily/monthly/yearly resolved an
    ambiguous wall time to its SECOND occurrence when
    "now" was already in the repeated hour, while weekly
    skipped to next week. The pinned semantics (prod11)
    are first occurrence only, never the second.
(5) SQLite main file absent/empty with a non-empty
    -wal/-journal sidecar (crash/partial restore) read
    as "no store": the caller opened a fresh DB and
    SQLite discarded the orphan sidecar, destroying the
    only recovery copy instead of quarantining it.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest


def _other_process_acquires(path, timeout_s=0.4):
    """True/False from a forked peer trying the lock."""
    from friday.atomic_io import interprocess_lock
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read_fd)
        try:
            with interprocess_lock(path, timeout_s=timeout_s):
                os.write(write_fd, b"acquired")
        except TimeoutError:
            os.write(write_fd, b"refused")
        except BaseException as exc:  # noqa: BLE001
            os.write(write_fd, type(exc).__name__.encode())
        os._exit(0)
    os.close(write_fd)
    outcome = os.read(read_fd, 64)
    os.close(read_fd)
    os.waitpid(pid, 0)
    return outcome


# --------------------------------------- interprocess lock reuse/fork
def test_same_lock_object_nested_reuse_releases(tmp_path):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    lock = interprocess_lock(state, timeout_s=0.5)
    with lock:
        with lock:
            with lock:
                pass
    # Nobody holds it now: another thread and another
    # process must both get in, and the object stays
    # reusable for a fresh sequential hold.
    results = []

    def peer_thread():
        try:
            with interprocess_lock(state, timeout_s=0.5):
                results.append("acquired")
        except TimeoutError:
            results.append("refused")

    thread = threading.Thread(target=peer_thread)
    thread.start()
    thread.join()
    assert results == ["acquired"]
    if hasattr(os, "fork"):
        assert _other_process_acquires(state) == b"acquired"
    with lock:
        pass
    with interprocess_lock(state, timeout_s=0.5):
        pass


@pytest.mark.skipif(not hasattr(os, "fork"),
                    reason="fork unavailable")
def test_forked_child_exit_context_keeps_parent_lock(tmp_path):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    lock = interprocess_lock(state)
    lock.__enter__()
    try:
        pid = os.fork()
        if pid == 0:  # child exits the inherited context
            lock.__exit__(None, None, None)
            os._exit(0)
        os.waitpid(pid, 0)
        # Parent still holds: a peer process is refused.
        assert _other_process_acquires(state) == b"refused"
    finally:
        lock.__exit__(None, None, None)
    assert _other_process_acquires(state) == b"acquired"


# ------------------------------------------ daemon lock fork ownership
@pytest.mark.skipif(not hasattr(os, "fork"),
                    reason="fork unavailable")
def test_forked_child_cannot_release_or_claim_daemon_lock(
        tmp_path):
    from friday.daemon.lock import (
        AlreadyRunning, SingleInstanceLock)
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    lock.acquire()
    try:
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(read_fd)
            # Inherited object must not read as held, its
            # release/heartbeat must not touch the parent's
            # record or guard, and its own acquire must be
            # refused as a second instance.
            verdicts = [str(lock.held), str(lock.release()),
                        str(lock.heartbeat())]
            try:
                lock.acquire()
                verdicts.append("acquired")
            except AlreadyRunning:
                verdicts.append("refused")
            except BaseException as exc:  # noqa: BLE001
                verdicts.append(type(exc).__name__)
            os.write(write_fd, ",".join(verdicts).encode())
            os._exit(0)
        os.close(write_fd)
        outcome = os.read(read_fd, 128).decode()
        os.close(read_fd)
        os.waitpid(pid, 0)
        assert outcome == "False,False,False,refused"
        # Parent record and guard untouched.
        assert lock.held
        assert lock.heartbeat()
        second = SingleInstanceLock(tmp_path / "daemon.lock")
        with pytest.raises(AlreadyRunning):
            second.acquire()
    finally:
        lock.release()
    # After a real release the next instance promotes.
    second = SingleInstanceLock(tmp_path / "daemon.lock")
    second.acquire()
    assert second.release()


# ------------------------------------------------ toast pause re-trip
def _queue(tmp_path, entries, overflow=0):
    queue = tmp_path / "toast.json"
    queue.write_text(json.dumps({
        "version": 1, "entries": entries,
        "overflow": overflow}), encoding="utf-8")
    return queue


def test_toast_overflow_not_sent_after_pause_retrip(tmp_path):
    from friday.toast import ToastLane
    queue = _queue(tmp_path, [["A", "x"]], overflow=3)
    paused = [False]
    sent = []

    def backend(title, body, app_id):
        sent.append(title)
        paused[0] = True  # pause lands during the flush
        return True, "submitted ok"

    lane = ToastLane(enabled_fn=lambda: True,
                     paused_fn=lambda: paused[0],
                     backend=backend, queue_path=queue)
    results = lane.flush_deferred()
    assert sent == ["A"]  # summary stays held behind pause
    assert [r.status for r in results] == [
        "submitted", "deferred"]
    # Restart: overflow still held exactly once, then the
    # summary surfaces once when clear.
    lane2 = ToastLane(
        enabled_fn=lambda: True, paused_fn=lambda: False,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"), queue_path=queue)
    assert lane2.deferred_count == 3
    assert [r.status for r in lane2.flush_deferred()] == [
        "submitted"]
    assert sent == ["A", "More JARVIS notices"]
    assert lane2.flush_deferred() == []


def test_toast_remaining_not_sent_after_toggle_off(tmp_path):
    from friday.toast import ToastLane
    queue = _queue(tmp_path, [["A", "x"], ["B", "y"]],
                   overflow=2)
    enabled = [True]
    sent = []

    def backend(title, body, app_id):
        sent.append(title)
        enabled[0] = False  # user refuses toasts mid-flush
        return True, "submitted ok"

    lane = ToastLane(enabled_fn=lambda: enabled[0],
                     paused_fn=lambda: False,
                     backend=backend, queue_path=queue)
    results = lane.flush_deferred()
    assert sent == ["A"]
    assert results[-1].status == "disabled"
    # Remaining + overflow stay held for the durable drop
    # on the next flush; a restart must not resurrect
    # them once that drop lands.
    assert [r.status for r in lane.flush_deferred()] == [
        "disabled"]
    lane2 = ToastLane(
        enabled_fn=lambda: True, paused_fn=lambda: False,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"), queue_path=queue)
    assert lane2.deferred_count == 0
    assert lane2.flush_deferred() == []
    assert sent == ["A"]


# ------------------------------------------------------- DST fold rule
def test_ambiguous_wall_time_first_occurrence_only():
    from friday.brain.scheduler import (
        _next_daily, _next_monthly, _next_weekly,
        _next_yearly)
    tz = ZoneInfo("America/New_York")
    # 2026-11-01 fall-back: 01:30 happens twice. Standing
    # in the second 01:15, today's 01:30 occurrence (the
    # first) is already past for every recurrence kind:
    # none may fire at the second 01:30 today.
    now = datetime(2026, 11, 1, 1, 15, tzinfo=tz,
                   fold=1).timestamp()
    daily = datetime.fromtimestamp(
        _next_daily("01:30", now, "America/New_York"), tz)
    assert (daily.day, daily.hour, daily.minute) == (2, 1, 30)
    weekly = datetime.fromtimestamp(
        _next_weekly(6, "01:30", now, "America/New_York"), tz)
    assert (weekly.day, weekly.hour,
            weekly.minute) == (8, 1, 30)
    monthly = datetime.fromtimestamp(
        _next_monthly(1, "01:30", now, "America/New_York"), tz)
    assert (monthly.month, monthly.day,
            monthly.hour) == (12, 1, 1)
    yearly = datetime.fromtimestamp(
        _next_yearly(11, 1, "01:30", now,
                     "America/New_York"), tz)
    assert (yearly.year, yearly.month,
            yearly.day) == (2027, 11, 1)
    # Before the transition the first 01:30 still fires.
    before = datetime(2026, 11, 1, 0, 15,
                      tzinfo=tz).timestamp()
    first = datetime.fromtimestamp(
        _next_daily("01:30", before, "America/New_York"), tz)
    assert (first.day, first.hour, first.fold) == (1, 1, 0)


# --------------------------------------------- sqlite orphan sidecars
def _orphan_wal(tmp_path):
    """A real WAL whose main DB file is gone."""
    db = tmp_path / "store.db"
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("create table t (v text)")
    conn.execute("insert into t values ('held-row')")
    conn.commit()
    wal = Path(str(db) + "-wal")
    saved = tmp_path / "saved-wal"
    shutil.copy(wal, saved)
    conn.close()
    for suffix in ("", "-wal", "-shm"):
        side = Path(str(db) + suffix)
        if side.exists():
            side.unlink()
    shutil.copy(saved, wal)
    return db, wal, saved.read_bytes()


def test_orphan_wal_quarantined_not_discarded(tmp_path):
    from friday.sqlite_guard import quarantine_if_corrupt
    db, wal, wal_bytes = _orphan_wal(tmp_path)
    result = quarantine_if_corrupt(db)
    assert result not in (None, "unmovable")
    assert not wal.exists()
    kept = list(tmp_path.glob("store.corrupt-*-wal"))
    assert len(kept) == 1
    assert kept[0].read_bytes() == wal_bytes
    # Fresh store can now open clean at the path.
    conn = sqlite3.connect(str(db))
    conn.execute("create table t (v text)")
    conn.close()


def test_empty_main_with_orphan_journal_quarantined(tmp_path):
    from friday.sqlite_guard import quarantine_if_corrupt
    db = tmp_path / "store.db"
    db.write_bytes(b"")  # torn/partial restore
    journal = Path(str(db) + "-journal")
    journal.write_bytes(b"hot-journal-bytes" * 64)
    result = quarantine_if_corrupt(db)
    assert result not in (None, "unmovable")
    kept = list(tmp_path.glob("store.corrupt-*-journal"))
    assert len(kept) == 1
    assert kept[0].read_bytes() == b"hot-journal-bytes" * 64


def test_absent_main_empty_sidecar_is_clean(tmp_path):
    # A zero-byte -wal is the normal checkpointed state,
    # not orphaned recovery data: no quarantine churn.
    from friday.sqlite_guard import quarantine_if_corrupt
    db = tmp_path / "store.db"
    Path(str(db) + "-wal").write_bytes(b"")
    assert quarantine_if_corrupt(db) is None
    assert not list(tmp_path.glob("*.corrupt-*"))

"""Suite45 fix lane B holdouts: lock semantics.

Two suite45 failures, two different roots:

- close_cached_locks() inside a held interprocess_lock
  returned 1, not 0: an idle cached fd from an earlier
  test in the same process was correctly closed by the
  global release while the held lock stayed untouched.
  Global/scoped release closing *idle* locks beside a
  held one is the documented semantics, pinned here so
  no exact-count assertion depends on test order again.
- SingleInstanceLock.held stayed True after the holder
  record handle (_fh) was closed externally, because
  held only checked the guard handle (_guard_fh) after
  the guard/record split. Held requires both handles;
  release after an external close must still clean up
  so the next instance can acquire the same path.
"""
import os
import threading

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")


def _key(path):
    return os.path.normcase(os.path.abspath(str(path)))


def _assert_excluded(target):
    """Another thread cannot take the held lock."""
    from friday.atomic_io import interprocess_lock

    outcome = []

    def contender():
        try:
            with interprocess_lock(target, timeout_s=0.3):
                outcome.append("acquired")
        except TimeoutError:
            outcome.append("timeout")

    thread = threading.Thread(target=contender)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert outcome == ["timeout"]


# --------------------------------------- cached interprocess locks
def test_global_release_closes_idle_while_other_held(
        tmp_path, monkeypatch):
    from friday import atomic_io
    from friday.atomic_io import interprocess_lock

    monkeypatch.setattr(atomic_io, "_WINDOWS", False)
    idle = tmp_path / "idle.json"
    held = tmp_path / "held.json"
    try:
        with interprocess_lock(idle, timeout_s=2):
            pass
        assert _key(idle) in atomic_io._IPC_FDS
        with interprocess_lock(held, timeout_s=2):
            held_fd = atomic_io._IPC_FDS[_key(held)][1]
            # Global release: at least the idle sibling
            # closes (other tests' idle fds may too, so no
            # exact count); the held lock is never touched.
            assert atomic_io.close_cached_locks() >= 1
            assert _key(idle) not in atomic_io._IPC_FDS
            assert atomic_io._IPC_FDS[_key(held)][1] \
                == held_fd
            os.fstat(held_fd)  # held fd still valid
            _assert_excluded(held)  # still excludes
            # Nested re-acquire by the holding thread.
            with interprocess_lock(held, timeout_s=2):
                os.fstat(held_fd)
        # Reacquires cleanly after release, and the idle
        # sibling simply reopens on next use.
        with interprocess_lock(held, timeout_s=2):
            pass
        with interprocess_lock(idle, timeout_s=2):
            pass
    finally:
        atomic_io.close_cached_locks(tmp_path)


def test_scoped_release_closes_idle_sibling_not_held(
        tmp_path, monkeypatch):
    from friday import atomic_io
    from friday.atomic_io import interprocess_lock

    monkeypatch.setattr(atomic_io, "_WINDOWS", False)
    tree = tmp_path / "tree"
    tree.mkdir()
    idle = tree / "idle.json"
    held = tree / "held.json"
    outside = tmp_path / "outside.json"
    try:
        for target in (idle, outside):
            with interprocess_lock(target, timeout_s=2):
                pass
        with interprocess_lock(held, timeout_s=2):
            held_fd = atomic_io._IPC_FDS[_key(held)][1]
            # Scoped to the tree: exactly the idle sibling
            # closes; held and out-of-tree idle stay.
            assert atomic_io.close_cached_locks(tree) == 1
            assert _key(idle) not in atomic_io._IPC_FDS
            assert _key(outside) in atomic_io._IPC_FDS
            assert atomic_io._IPC_FDS[_key(held)][1] \
                == held_fd
            os.fstat(held_fd)
            _assert_excluded(held)
        with interprocess_lock(held, timeout_s=2):
            pass
    finally:
        atomic_io.close_cached_locks(tmp_path)


# ------------------------------------------ single-instance lock
def test_daemon_lock_held_requires_both_handles(tmp_path):
    from friday.daemon.lock import SingleInstanceLock

    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    assert lock.held is False
    lock.acquire()
    assert lock.held is True
    assert lock.release() is True
    assert lock.held is False

    lock.acquire()
    assert lock.held is True
    lock._guard_fh.close()  # arbitration handle lost
    assert lock.held is False
    # Cleanup still runs and frees the path, but the
    # verdict is honest: the flock was already gone.
    assert lock.release() is False
    assert lock.held is False
    fresh = SingleInstanceLock(tmp_path / "daemon.lock")
    fresh.acquire()
    assert fresh.held is True
    assert fresh.release() is True


def test_daemon_lock_release_after_record_close_frees_path(
        tmp_path):
    from friday.daemon.lock import SingleInstanceLock

    path = tmp_path / "daemon.lock"
    lock = SingleInstanceLock(path)
    lock.acquire()
    lock._fh.close()  # holder-record handle lost
    assert lock.held is False
    # Release must clear our record and free the guard,
    # not raise and not leave a fresh-heartbeat record
    # that makes the next instance refuse an unheld lock.
    assert lock.release() is True
    assert lock.held is False
    assert path.read_text(encoding="utf-8").strip() == ""
    fresh = SingleInstanceLock(path)
    fresh.acquire()
    assert fresh.held is True
    assert fresh.release() is True


def test_daemon_lock_reacquire_same_object_after_close(
        tmp_path):
    from friday.daemon.lock import SingleInstanceLock

    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    lock.acquire()
    lock._fh.close()
    assert lock.held is False
    # Re-acquiring the same object must clean the
    # residual guard flock instead of colliding with
    # itself as if another instance held the lock.
    lock.acquire()
    assert lock.held is True
    assert lock.heartbeat() is True
    assert lock.release() is True
    assert lock.held is False

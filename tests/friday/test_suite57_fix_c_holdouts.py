"""suite57 fix lane C holdouts: flaky/order mechanisms.

Six tests failed in the full suite57 run and passed on
exact rerun. Unseen variants of each mechanism fixed:

(1) Hypothesis wall-clock guards (m17 deadline, m23/m25
    too_slow) measured shard CPU contention, not
    correctness; every property test in those files now
    runs deadline=None + too_slow suppressed with
    max_examples/assertions unchanged (m20/m22 pattern).
(2) Fork-record helper used select(), which raises
    ValueError once the pipe fd reaches FD_SETSIZE after
    thousands of shard tests; poll() has no fd ceiling.
(3) Wrong-type recovery judged a link/dir/FIFO blocker
    by its target's content signature; a transient
    digest failure made the same blocker compare
    different, recovery returned None, and credentials
    parsed through the link (JSONDecodeError instead of
    "not a regular file"). Recovery now judges the
    directory entry's own lstat identity and re-judges
    after a swap; credentials never parse through a
    wrong-type entry still standing.
(4) interprocess_lock waiters timed out on a queue of
    holds that kept completing (240 serialised profile
    saves under shard load). The timeout now bounds one
    wedged hold: each final release re-arms waiters,
    a holder that never releases still times out.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets (fake credential value only).
"""
from __future__ import annotations

import os
import threading
import time

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


# -- (1) hypothesis wall-clock guards -----------------------

def test_property_wall_clock_guards_off_coverage_kept():
    from hypothesis import HealthCheck
    import tests.friday.test_m17_long_horizon_synthesis as m17
    import tests.friday.test_m23_universal_perception as m23
    import tests.friday.test_m25_learned_choice as m25
    checked = 0
    for module in (m17, m23, m25):
        for name in dir(module):
            fn = getattr(module, name)
            if not getattr(fn, "is_hypothesis_test", False):
                continue
            checked += 1
            settings = fn._hypothesis_internal_use_settings
            assert settings.deadline is None, name
            assert HealthCheck.too_slow in \
                settings.suppress_health_check, name
            assert settings.max_examples == 100, name
    # Every property test in the three files, not only the
    # three that happened to trip in suite57.
    assert checked >= 20


# -- (2) fork record above the select fd ceiling ------------

def test_fork_record_with_fd_above_select_ceiling(tmp_path):
    if not hasattr(os, "fork"):
        pytest.skip("fork unavailable")
    try:
        import resource
        soft, _hard = resource.getrlimit(
            resource.RLIMIT_NOFILE)
    except Exception:  # noqa: BLE001
        soft = 0
    if soft <= 1150:
        pytest.skip("fd limit too low to cross FD_SETSIZE")
    from friday.mechanisms import TaskLedger
    from tests.friday.test_prod15_a_holdouts import (
        _fork_record)
    fds = []
    try:
        # Push the next pipe fd past select()'s 1024 ceiling,
        # as thousands of earlier shard tests did in suite57.
        while len(fds) < 1100:
            fds.append(os.open(os.devnull, os.O_RDONLY))
        assert fds[-1] >= 1024
        ledger = TaskLedger(tmp_path / "ledger.jsonl")
        ledger.record("parent-c", "done")
        ledger._lock.acquire()
        try:
            _fork_record(
                lambda: ledger.record("child-c", "done"),
                lambda: ledger.verify() and [
                    entry.get("task")
                    for entry in ledger.entries()]
                == ["parent-c", "child-c"])
        finally:
            ledger._lock.release()
    finally:
        for fd in fds:
            os.close(fd)


# -- (3) wrong-type recovery identity -----------------------

def _plant_linkfile(folder, name="credentials-index.json"):
    target = folder / "foreign"
    target.write_text("foreign", encoding="utf-8")
    path = folder / name
    try:
        path.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    return path


def test_recover_linkfile_ignores_unstable_signature(
        tmp_path, monkeypatch):
    import friday.atomic_io as atomic_io
    path = _plant_linkfile(tmp_path, "state.json")
    calls = {"n": 0}

    def unstable_signature(_path):
        # The suite57 transient: digest present on one
        # capture, absent (with a moved change field) on
        # the next, so the same blocker compared different.
        calls["n"] += 1
        if calls["n"] % 2:
            return (1, 2, 7, 3, 4, b"digest")
        return (1, 2, 7, 3, 999, None)

    monkeypatch.setattr(
        atomic_io, "file_signature", unstable_signature)
    dest = atomic_io.recover_wrong_type_state_file(
        path, recover_symlink_to_file=True)
    assert dest is not None and dest.is_symlink()
    assert not path.is_symlink()
    assert (tmp_path / "foreign").read_text(
        encoding="utf-8") == "foreign"


def test_quarantine_identity_mismatch_never_moves_fresh(
        tmp_path):
    from friday.atomic_io import (
        _lstat_identity, quarantine_move)
    path = _plant_linkfile(tmp_path, "state.json")
    identity = _lstat_identity(path)
    # Non-cooperating swap: a fresh regular file now
    # stands where the judged blocker stood.
    path.unlink()
    path.write_text("fresh", encoding="utf-8")
    assert quarantine_move(
        path, allow_symlink=True,
        expected_identity=identity) is None
    assert path.read_text(encoding="utf-8") == "fresh"
    assert (tmp_path / "foreign").read_text(
        encoding="utf-8") == "foreign"


class _Backend:
    def __init__(self):
        self.values = {}

    def get(self, key, username):
        return self.values.get((key, username))

    def set(self, key, username, value):
        self.values[(key, username)] = value

    def delete(self, key, username):
        self.values.pop((key, username), None)


def _broker(backend):
    from friday.profile.credentials import CredentialBroker
    from friday.profile.model import Profile
    return CredentialBroker(
        Profile(user_name="T"), backend=backend)


def test_credentials_linkfile_unstable_signature(
        tmp_path, monkeypatch):
    import friday.atomic_io as atomic_io
    index = _plant_linkfile(tmp_path)
    calls = {"n": 0}

    def unstable_signature(_path):
        calls["n"] += 1
        if calls["n"] % 2:
            return (1, 2, 7, 3, 4, b"digest")
        return (1, 2, 7, 3, 999, None)

    monkeypatch.setattr(
        atomic_io, "file_signature", unstable_signature)
    backend = _Backend()
    broker = _broker(backend)
    broker.attach_index(index)
    assert "not a regular file" in broker.last_error
    broker.store("svc.example", "user1", "fake-value-123")
    broker = _broker(backend)
    broker.attach_index(index)
    assert len(broker.handles()) == 1
    assert (tmp_path / "foreign").read_text(
        encoding="utf-8") == "foreign"


def test_credentials_midrun_link_swap_preserves_handles(
        tmp_path):
    backend = _Backend()
    index = tmp_path / "credentials-index.json"
    broker = _broker(backend)
    broker.attach_index(index)
    broker.store("svc.example", "user1", "fake-value-123")
    index.unlink()
    _plant_linkfile(tmp_path)
    # Refresh on read recovers the link and re-persists
    # memory; the foreign file is never imported.
    assert len(broker.handles()) == 1
    assert "not a regular file" in broker.last_error
    broker = _broker(backend)
    broker.attach_index(index)
    assert len(broker.handles()) == 1
    assert (tmp_path / "foreign").read_text(
        encoding="utf-8") == "foreign"


# -- (4) lock queue progress vs wedged holder ---------------

def test_lock_waiters_survive_completing_queue(tmp_path):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    errors = []
    waits = []
    barrier = threading.Barrier(12)

    def worker():
        try:
            barrier.wait(timeout=10)
            start = time.monotonic()
            with interprocess_lock(state, timeout_s=0.3):
                waits.append(time.monotonic() - start)
                time.sleep(0.04)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker)
               for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    assert len(waits) == 12
    # Serialised holds total ~0.48s, so the last waiter
    # necessarily waited past one 0.3s timeout window --
    # on progress, not on a wedged holder.
    assert max(waits) > 0.3


def test_lock_wedged_holder_still_times_out(tmp_path):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    outcome = {}

    def waiter():
        start = time.monotonic()
        try:
            with interprocess_lock(state, timeout_s=0.25):
                outcome["acquired"] = True
        except TimeoutError:
            outcome["elapsed"] = time.monotonic() - start

    with interprocess_lock(state, timeout_s=5):
        thread = threading.Thread(target=waiter)
        thread.start()
        thread.join(timeout=10)
    assert "acquired" not in outcome
    assert 0.2 <= outcome["elapsed"] < 5


def test_profile_save_concurrent_distinct_instances(
        tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    profile = Profile(user_name="ConcurrentC")
    ProfileStore(tmp_path).create(profile)
    errors = []

    def saver():
        try:
            store = ProfileStore(tmp_path)
            for _ in range(15):
                store.save(profile)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=saver)
               for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert errors == []
    assert ProfileStore(tmp_path).load(
        "ConcurrentC").user_name == "ConcurrentC"

"""Overlay70 holdouts: atomic writes under Windows locking.

Overlay69 PC failure: stream_c concurrent atomic_write /
profile_save raised PermissionError(13, 'Access is denied')
under 8-thread concurrent saves on the real Windows host.
MoveFileEx REPLACE_EXISTING fails when the destination is
momentarily held without delete sharing (another writer's
replace in flight, reader, AV scan, indexer); POSIX rename
never does, so Linux stayed green.

These holdouts simulate that Windows host on any platform via
the atomic_io seams (_WINDOWS / _os_replace / _sleep): transient
sharing violations must be retried, same-destination replaces
serialised, real permission errors must still surface, and no
temp litter or torn content may remain.
"""
from __future__ import annotations

import errno
import os
import threading
import time

import pytest

from friday import atomic_io
from friday.atomic_io import replace_atomic, write_text_atomic

_REAL_REPLACE = os.replace


def _winerror(code: int) -> PermissionError:
    exc = PermissionError(errno.EACCES, "Access is denied")
    exc.winerror = code
    return exc


def _simulate_windows(monkeypatch, fake_replace):
    monkeypatch.setattr(atomic_io, "_WINDOWS", True)
    monkeypatch.setattr(atomic_io, "_os_replace", fake_replace)


def test_transient_sharing_violation_retried(monkeypatch, tmp_path):
    attempts = {"n": 0}
    sleeps = []

    def flaky(src, dst):
        attempts["n"] += 1
        if attempts["n"] <= 3:
            raise _winerror(32)  # sharing violation
        return _REAL_REPLACE(src, dst)

    _simulate_windows(monkeypatch, flaky)
    monkeypatch.setattr(atomic_io, "_sleep", sleeps.append)
    target = tmp_path / "state.txt"
    write_text_atomic(target, "survived the AV scan")
    assert target.read_text(encoding="utf-8") == \
        "survived the AV scan"
    assert attempts["n"] == 4
    assert len(sleeps) == 3
    # Backoff 5ms -> 10ms -> 20ms, each plus jitter in
    # [0, delay]: ranges are disjoint and increasing (the old
    # sorted-or-last>=first disjunction passed any order).
    assert 0.005 <= sleeps[0] <= 0.010
    assert 0.010 <= sleeps[1] <= 0.020
    assert 0.020 <= sleeps[2] <= 0.040


def test_persistent_violation_raises_bounded(monkeypatch, tmp_path):
    attempts = {"n": 0}

    def locked(src, dst):
        attempts["n"] += 1
        raise _winerror(5)

    _simulate_windows(monkeypatch, locked)
    monkeypatch.setattr(atomic_io, "_sleep", lambda s: None)
    src = tmp_path / "new.txt"
    src.write_text("new", encoding="utf-8")
    dst = tmp_path / "state.txt"
    dst.write_text("old", encoding="utf-8")
    start = time.monotonic()
    with pytest.raises(PermissionError):
        replace_atomic(src, dst, timeout_s=0.05)
    assert time.monotonic() - start < 2.0
    assert attempts["n"] > 1  # retried, but bounded
    assert dst.read_text(encoding="utf-8") == "old"


def test_posix_permission_error_not_retried(monkeypatch, tmp_path):
    attempts = {"n": 0}

    def denied(src, dst):
        attempts["n"] += 1
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(atomic_io, "_WINDOWS", False)
    monkeypatch.setattr(atomic_io, "_os_replace", denied)
    src = tmp_path / "new.txt"
    src.write_text("new", encoding="utf-8")
    with pytest.raises(PermissionError):
        replace_atomic(src, tmp_path / "state.txt")
    assert attempts["n"] == 1


def test_nontransient_winerror_not_retried(monkeypatch, tmp_path):
    attempts = {"n": 0}

    def bad_name(src, dst):
        attempts["n"] += 1
        raise _winerror(123)  # ERROR_INVALID_NAME: never clears

    _simulate_windows(monkeypatch, bad_name)
    monkeypatch.setattr(atomic_io, "_sleep", lambda s: None)
    src = tmp_path / "new.txt"
    src.write_text("new", encoding="utf-8")
    with pytest.raises(PermissionError):
        replace_atomic(src, tmp_path / "state.txt")
    assert attempts["n"] == 1


def test_concurrent_writers_serialised_windows(monkeypatch, tmp_path):
    # Simulated Windows: a replace colliding with another
    # in-flight replace to the same destination fails with a
    # sharing violation. Serialisation must prevent collisions
    # entirely, so no writer ever sees the error.
    inflight = set()
    guard = threading.Lock()
    collisions = []

    def windows_replace(src, dst):
        with guard:
            if str(dst) in inflight:
                collisions.append(str(dst))
                raise _winerror(32)
            inflight.add(str(dst))
        try:
            time.sleep(0.001)  # replace takes real time on disk
            return _REAL_REPLACE(src, dst)
        finally:
            with guard:
                inflight.discard(str(dst))

    _simulate_windows(monkeypatch, windows_replace)
    target = tmp_path / "state.txt"
    errors = []

    def writer(n):
        try:
            for i in range(50):
                write_text_atomic(target, f"writer {n} round {i}")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,))
               for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert collisions == []
    final = target.read_text(encoding="utf-8")
    assert final in {f"writer {n} round 49" for n in range(8)}
    assert list(tmp_path.glob("*.tmp")) == []


def test_profile_save_concurrent_under_transient_holds(
        monkeypatch, tmp_path):
    # External holds (AV/indexer) fail the first replaces
    # outright; concurrent profile saves must still all land.
    budget = {"fails": 0}
    guard = threading.Lock()

    def held(src, dst):
        with guard:
            if budget["fails"] > 0:
                budget["fails"] -= 1
                raise _winerror(32)
        return _REAL_REPLACE(src, dst)

    _simulate_windows(monkeypatch, held)
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Concurrent")
    store.create(profile)
    # Arm the transient holds only for the concurrent phase:
    # a burst an AV scan would cause, inside the retry window.
    budget["fails"] = 10
    errors = []

    def saver():
        try:
            for _ in range(15):
                store.save(profile)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=saver) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert store.load("Concurrent").user_name == "Concurrent"


def test_failed_write_leaves_original_and_no_litter(
        monkeypatch, tmp_path):
    def locked(src, dst):
        raise _winerror(33)  # lock violation

    _simulate_windows(monkeypatch, locked)
    monkeypatch.setattr(atomic_io, "_sleep", lambda s: None)
    monkeypatch.setattr(atomic_io, "_REPLACE_TIMEOUT_S", 0.05)
    target = tmp_path / "state.txt"
    target.write_text("original", encoding="utf-8")
    with pytest.raises(PermissionError):
        write_text_atomic(target, "replacement")
    assert target.read_text(encoding="utf-8") == "original"
    assert list(tmp_path.glob("*.tmp")) == []


def test_replace_atomic_directory_target(tmp_path):
    staging = tmp_path / "model.staging"
    staging.mkdir()
    (staging / "weights.bin").write_bytes(b"\x00\x01")
    dest = tmp_path / "model"
    replace_atomic(staging, dest)
    assert (dest / "weights.bin").read_bytes() == b"\x00\x01"

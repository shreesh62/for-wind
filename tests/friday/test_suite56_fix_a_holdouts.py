"""Suite56 fix lane A holdouts (unseen variations).

Suite56 failures: two toast tests expected parent-as-file
at boot to be in-memory only, and the prod5 boot test
expected profiles-root-as-file to refuse rc2. prod19-a
recovery superseded both: the blocker is quarantined
with bytes preserved and state is durable / the panel
boots degraded. Those tests now assert the recovery end
state. The genuine defects underneath, reproduced on
604be0d9:

(1) Queue-lock setup failure (lock sidecar as a folder)
    set persistence_error inside _queue_lock, but the
    unlocked queue write then succeeded and cleared it:
    detail claimed a normal durable defer while the
    cycle raced any peer, breaking exactly-once. Lock
    failure now gates the persist: the update stays in
    memory only, honestly reported; never-persisted
    entries flush exactly once, durable entries stay
    held until the lock works again.
(2) No durable queue configured deferred silently;
    the detail now says in memory only.
(3) Server boot: the early instance-lock ProfileStore
    quarantined a profiles-root file and its recovery
    notice died with that throwaway store, so the panel
    booted with no degraded notice. Notices now carry
    into the panel.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import os
import shutil


def _lane(state, calls, queue_path):
    from friday.toast import ToastLane
    return ToastLane(
        enabled_fn=lambda: state.get("enabled", True),
        paused_fn=lambda: state.get("paused", False),
        backend=lambda t, b, a: calls.append(t)
        or (True, "handed to Windows notification manager"),
        platform="win32", queue_path=queue_path)


def test_lock_sidecar_folder_never_persisted_exactly_once(
        tmp_path):
    queue = tmp_path / "q.json"
    (tmp_path / "q.json.lock").mkdir()
    (tmp_path / "q.json.lock" / "marker").write_text(
        "keep", encoding="utf-8")
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, queue)
    result = lane.send("held")
    assert result.status == "deferred"
    # prod20 supersedes the in-memory-only expectation:
    # the wrong-type lock sidecar is quarantined with its
    # contents preserved, the lock then works, and the
    # defer is genuinely durable (not an unlocked write).
    assert "in memory only" not in result.detail
    assert lane.persistence_error == ""
    assert queue.exists()
    kept = sorted(tmp_path.glob("q.json.lock.corrupt-*"))
    assert len(kept) == 1
    assert (kept[0] / "marker").read_text(
        encoding="utf-8") == "keep"
    state["paused"] = False
    assert [r.status for r in lane.flush_deferred()] == [
        "submitted"]
    assert calls == ["held"]
    assert lane.flush_deferred() == []
    assert calls == ["held"]  # exactly once
    lane2 = _lane(state, calls, queue)
    assert lane2.deferred_count == 0  # no resurrection
    assert calls == ["held"]


def test_lock_failure_after_durable_entry_stays_held(
        tmp_path):
    queue = tmp_path / "q.json"
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, queue)
    assert lane.send("first").status == "deferred"
    assert "in memory only" not in lane.last_result.detail
    assert lane.persistence_error == ""
    # Lock sidecar becomes a folder after a durable defer.
    lock_sidecar = tmp_path / "q.json.lock"
    if lock_sidecar.is_file():
        lock_sidecar.unlink()
    lock_sidecar.mkdir()
    result = lane.send("second")
    assert result.status == "deferred"
    # prod20: the folder lock sidecar is quarantined and
    # the lock recovers, so the second defer is durable
    # too and both flush exactly once, in order.
    assert "in memory only" not in result.detail
    assert lane.persistence_error == ""
    state["paused"] = False
    assert [r.status for r in lane.flush_deferred()] == [
        "submitted", "submitted"]
    assert calls == ["first", "second"]
    assert lane.persistence_error == ""
    lane2 = _lane(state, calls, queue)
    assert lane2.deferred_count == 0
    assert lane2.flush_deferred() == []
    assert calls == ["first", "second"]


def test_parent_swapped_to_file_after_boot_in_memory(
        tmp_path):
    parent = tmp_path / "profile"
    parent.mkdir()
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, parent / "q.json")
    shutil.rmtree(parent)
    parent.write_text("x", encoding="utf-8")
    result = lane.send("held")
    assert result.status == "deferred"
    assert "in memory only" in result.detail
    assert lane.persistence_error
    state["paused"] = False
    assert [r.status for r in lane.flush_deferred()] == [
        "submitted"]
    assert calls == ["held"]
    assert lane.flush_deferred() == []
    assert calls == ["held"]  # exactly once


def test_no_queue_path_defer_says_in_memory_only():
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, None)
    result = lane.send("held")
    assert result.status == "deferred"
    assert "in memory only" in result.detail
    state["paused"] = False
    assert [r.status for r in lane.flush_deferred()] == [
        "submitted"]
    assert calls == ["held"]
    assert lane.flush_deferred() == []


def test_benign_persisted_defer_unchanged(tmp_path):
    queue = tmp_path / "q.json"
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, queue)
    result = lane.send("held")
    assert result.status == "deferred"
    assert "in memory only" not in result.detail
    assert lane.persistence_error == ""
    lane2 = _lane(state, calls, queue)
    assert lane2.deferred_count == 1
    state["paused"] = False
    assert [r.status for r in lane2.flush_deferred()] == [
        "submitted"]
    assert calls == ["held"]


def test_early_lock_store_recovery_notice_carries(
        tmp_path, monkeypatch):
    root = tmp_path / "profiles"
    root.write_bytes(b"orig-root")
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(root))
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    from friday.api.server import _acquire_instance_lock
    lock, error, notices = _acquire_instance_lock()
    try:
        assert error == ""
        assert lock is not None and lock.held
        assert root.is_dir()
        kept = sorted(tmp_path.glob("profiles.corrupt-*"))
        assert len(kept) == 1
        assert kept[0].read_bytes() == b"orig-root"
        joined = " ".join(notices)
        assert "profiles was not a folder" in joined
        assert kept[0].name in joined
        assert "bytes preserved" in joined
    finally:
        if lock is not None:
            lock.release()


def test_early_lock_hardlinked_root_notice_carries(
        tmp_path, monkeypatch):
    other = tmp_path / "other-name"
    other.write_bytes(b"linked-data")
    root = tmp_path / "profiles"
    os.link(other, root)
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(root))
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    from friday.api.server import _acquire_instance_lock
    lock, error, notices = _acquire_instance_lock()
    try:
        assert error == ""
        assert root.is_dir()
        assert other.read_bytes() == b"linked-data"
        assert any("other hardlink" in n for n in notices)
    finally:
        if lock is not None:
            lock.release()

"""prod13-a holdouts: boot/state beyond prod12-a.

Unseen shapes, reproduced first on 353aa780, final end
states only:

(1) interprocess_lock nested holds exited out of order
    (outer object first) unlocked the flock while the
    nested holder was still inside its critical section,
    and a different thread exiting the owner's lock
    object released the owner's hold outright. A peer
    then merged/wrote concurrently with the holder.
(2) The daemon SingleInstanceLock used as a nested
    context manager on the same object released on the
    inner exit, so a second instance acquired while the
    outer context still believed it held the lock.
(3) Toast send() checked the toggle once, flushed held
    toasts, and then sent the current toast even when
    the user toggled toasts off during that flush
    (pause re-trip was honoured, toggle was not).
(4) ProfileStore.create raced across instances: every
    concurrent creator of the same name "created" it
    (silent overwrite), and slug-colliding names minted
    duplicate hashed folders, splitting one person's
    profile across two homes. Folder references (active
    pointer, profile list, switch) were also resolved
    as display names, so booting/switching to the slug
    folder loaded its display-name twin instead.
(5) A head anchor whose count disagreed with the chain
    (head still matching) made verify() fail while
    record() happily appended and minted count+1, so
    the ledger/audit chain stayed unverifiable forever
    despite every append reporting success.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json
import os
import threading

import pytest


def _peer_thread_result(path):
    from friday.atomic_io import interprocess_lock
    results = []

    def peer():
        try:
            with interprocess_lock(path, timeout_s=0.4):
                results.append("acquired")
        except TimeoutError:
            results.append("refused")

    thread = threading.Thread(target=peer)
    thread.start()
    thread.join()
    return results


# --------------------------------- interprocess lock exit order
def test_nested_lock_outer_exit_first_keeps_hold(tmp_path):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    outer = interprocess_lock(state)
    inner = interprocess_lock(state)
    outer.__enter__()
    inner.__enter__()
    outer.__exit__(None, None, None)
    # Inner holder is still in its critical section: no
    # peer thread (and no peer process) may enter yet.
    assert _peer_thread_result(state) == ["refused"]
    if hasattr(os, "fork"):
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(read_fd)
            try:
                with interprocess_lock(state, timeout_s=0.4):
                    os.write(write_fd, b"acquired")
            except TimeoutError:
                os.write(write_fd, b"refused")
            os._exit(0)
        os.close(write_fd)
        assert os.read(read_fd, 64) == b"refused"
        os.close(read_fd)
        os.waitpid(pid, 0)
    inner.__exit__(None, None, None)
    # Last exit really releases, and the lock stays usable.
    assert _peer_thread_result(state) == ["acquired"]
    with interprocess_lock(state, timeout_s=0.4):
        pass


def test_lock_exit_from_other_thread_keeps_hold(tmp_path):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    lock = interprocess_lock(state)
    lock.__enter__()
    try:
        # A thread that never entered cannot release the
        # owner's hold by exiting its object.
        thread = threading.Thread(
            target=lambda: lock.__exit__(None, None, None))
        thread.start()
        thread.join()
        assert _peer_thread_result(state) == ["refused"]
    finally:
        lock.__exit__(None, None, None)
    assert _peer_thread_result(state) == ["acquired"]


# -------------------------------- daemon lock nested context
def test_daemon_lock_nested_context_holds(tmp_path):
    from friday.daemon.lock import (
        AlreadyRunning, SingleInstanceLock)
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    with lock:
        with lock:
            pass
        # Inner exit must not release the outer context.
        assert lock.held
        second = SingleInstanceLock(tmp_path / "daemon.lock")
        with pytest.raises(AlreadyRunning):
            second.acquire()
    assert not lock.held
    # After the outer exit the next instance promotes.
    second = SingleInstanceLock(tmp_path / "daemon.lock")
    second.acquire()
    assert second.release()


def test_daemon_lock_context_over_manual_hold(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    lock.acquire()
    try:
        with lock:
            pass
        # The context did not acquire it, so its exit
        # must not release the manual hold.
        assert lock.held
    finally:
        assert lock.release()


# --------------------------------------- toast toggle re-trip
def test_toast_send_not_sent_after_toggle_off_in_flush(
        tmp_path):
    from friday.toast import ToastLane
    queue = tmp_path / "toast.json"
    queue.write_text(json.dumps({
        "version": 1, "entries": [["A", "x"]],
        "overflow": 0}), encoding="utf-8")
    enabled = [True]
    sent = []

    def backend(title, body, app_id):
        sent.append(title)
        enabled[0] = False  # user refuses toasts mid-flush
        return True, "submitted ok"

    lane = ToastLane(enabled_fn=lambda: enabled[0],
                     paused_fn=lambda: False,
                     backend=backend, queue_path=queue)
    result = lane.send("B", "y")
    assert sent == ["A"]  # B never surfaces behind refusal
    assert result.status == "disabled"
    # Restart with the toggle back on: B was reported
    # disabled (inbox keeps it), not silently queued to
    # surprise-show later, and A does not re-show.
    lane2 = ToastLane(
        enabled_fn=lambda: True, paused_fn=lambda: False,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"), queue_path=queue)
    assert lane2.flush_deferred() == []
    assert sent == ["A"]


# --------------------------------------- profile create race
def test_profile_create_race_single_winner(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    results = []
    barrier = threading.Barrier(8)

    def create():
        barrier.wait()
        try:
            ProfileStore(root).create(
                Profile(user_name="Alice"))
            results.append("created")
        except FileExistsError:
            results.append("exists")
        except BaseException as exc:  # noqa: BLE001
            results.append(type(exc).__name__)

    threads = [threading.Thread(target=create)
               for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("created") == 1
    assert results.count("exists") == 7
    assert ProfileStore(root).load("Alice").user_name \
        == "Alice"


def test_profile_slug_collision_race_two_homes(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    results = []
    barrier = threading.Barrier(8)

    def create(name):
        barrier.wait()
        try:
            ProfileStore(root).create(
                Profile(user_name=name))
            results.append((name, "created"))
        except FileExistsError:
            results.append((name, "exists"))
        except BaseException as exc:  # noqa: BLE001
            results.append((name, type(exc).__name__))

    threads = [threading.Thread(target=create, args=(name,))
               for name in ["A B", "a-b"] * 4]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # Exactly one winner per person, exactly two homes,
    # and each name loads its own profile afterwards.
    assert sorted(r for r in results
                  if r[1] == "created") == [
        ("A B", "created"), ("a-b", "created")]
    assert all(r[1] in ("created", "exists")
               for r in results)
    store = ProfileStore(root)
    assert len(store.list_profiles()) == 2
    assert store.load("A B").user_name == "A B"
    assert store.load("a-b").user_name == "a-b"


def test_profile_folder_reference_boots_folder_owner(
        tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    # "A B" owns the slug folder; "a-b" is hashed. The
    # active pointer/list name folders, so booting or
    # switching to folder "a-b" must load "A B", never
    # the display-name twin in the hashed folder.
    store.create(Profile(user_name="A B"))
    store.create(Profile(user_name="a-b"))
    assert store.active_profile() == "a-b"
    assert store.load_boot_reference(
        store.active_profile()).user_name == "A B"
    assert store.load_folder("a-b").user_name == "A B"
    # Display-name load still resolves each person.
    assert store.load("A B").user_name == "A B"
    assert store.load("a-b").user_name == "a-b"
    # Switching by folder (the panel switch contract:
    # names come from list_profiles) round-trips both.
    hashed = [name for name in store.list_profiles()
              if name != "a-b"][0]
    store.set_active_folder(hashed)
    assert store.load_boot_reference(
        store.active_profile()).user_name == "a-b"
    store.set_active_folder("a-b")
    assert store.load_boot_reference(
        store.active_profile()).user_name == "A B"


# --------------------------------- anchor count/head mismatch
def test_ledger_anchor_count_mismatch_refuses_append(
        tmp_path):
    from friday.atomic_io import write_chain_anchor
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done")
    last = ledger.record("t2", "done")
    assert ledger.verify() is True
    # Count alone transplanted/corrupted (checksum
    # recomputed by the writer): head still matches, so
    # record() used to mint 1000 and verify() failed
    # forever on a chain every append claimed to extend.
    write_chain_anchor(path, 999, last["hash"])
    assert ledger.verify() is False
    with pytest.raises(ValueError):
        ledger.record("t3", "done")
    # Nothing was appended behind the refusal.
    lines = [ln for ln in path.read_text(
        encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2


def test_audit_anchor_count_mismatch_refuses_append(
        tmp_path):
    from friday.atomic_io import write_chain_anchor
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    trail.record("boot")
    last = trail.record("check")
    assert trail.verify() is True
    write_chain_anchor(path, 1, last["hash"])
    assert trail.verify() is False
    with pytest.raises(ValueError):
        trail.record("more")
    lines = [ln for ln in path.read_text(
        encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2

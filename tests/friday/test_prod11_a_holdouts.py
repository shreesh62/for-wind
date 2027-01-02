"""prod11-a holdouts: boot/state/concurrency, base f6784b5b.

Unseen variations beyond prod10-a, reproduced first on the
base, final end states only:

(1) Corrupt state that is not UTF-8 (torn/binary/wrong-
    encoding overwrite) could never be quarantine-copied:
    decode(surrogateescape) re-encoded strict UTF-8 and
    failed, so breaker/key-status/memory/unknown-ui/
    cleanup stores wedged refusing to overwrite forever.
(2) Two instances cold-booting on one corrupt file: the
    loser of the quarantine move moved whatever stood
    there by then -- the winner's fresh valid store,
    erasing its first writes -- or wedged quarantine-
    failed forever over the now-absent file. Same shape
    for toast queue, memory, routines, pending clarify,
    panel inbox and SQLite DB quarantine. Moving a
    symlinked corrupt file likewise stranded its target
    and diverged the alias on the next save.
(3) Toast flush claimed entries in memory, ignored the
    claim persist failing (disk full/permission/linked
    queue), sent anyway, and a restart re-showed every
    toast. Toggle-off drop had the same resurrection.
(4) A forked child inherited the interprocess-lock
    registry keyed by thread ident and entered a lock
    its parent held, with no flock at all.
(5) A directory where the state file belongs read as
    "hardlinked" (POSIX st_nlink >= 2), masking the real
    persist error.

Plus clean probes pinned: DST fall-back/spring-forward
daily occurrences fire once, disk-full during atomic
write leaves the old file and no temp.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import errno
import json
import os
import sqlite3
from pathlib import Path

import pytest


def _peer_before_quarantine(monkeypatch, peer):
    """Run ``peer(path)`` between the caller's corrupt
    parse and its quarantine move: the peer instance
    quarantined the corrupt file and wrote fresh state
    (or nothing) in that window."""
    import friday.atomic_io as atomic_io
    real = atomic_io.quarantine_move

    def wrap(path, expected=atomic_io._QUARANTINE_UNSET):
        peer(Path(path))
        return real(path, expected)

    monkeypatch.setattr(atomic_io, "quarantine_move", wrap)


# ------------------------------------------- non-UTF-8 quarantine
def test_quarantine_copy_preserves_non_utf8_bytes(tmp_path):
    from friday.atomic_io import quarantine_copy
    state = tmp_path / "state.json"
    raw = b'{"rows": "\xff\xfe\x80 torn'
    state.write_bytes(raw)
    kept = quarantine_copy(state)
    assert kept is not None
    assert kept.read_bytes() == raw
    assert state.read_bytes() == raw  # copy, not move


def test_write_bytes_atomic_exact_and_linked_refusal(tmp_path):
    from friday.atomic_io import write_bytes_atomic
    target = tmp_path / "blob.bin"
    write_bytes_atomic(target, b"\x00\xff\xfe", mode=0o600)
    assert target.read_bytes() == b"\x00\xff\xfe"
    alias = tmp_path / "alias.bin"
    os.link(target, alias)
    with pytest.raises(OSError):
        write_bytes_atomic(target, b"new")
    assert target.read_bytes() == b"\x00\xff\xfe"
    assert alias.read_bytes() == b"\x00\xff\xfe"


# ------------------------------------- quarantine-move peer race
def test_toast_peer_fresh_queue_not_quarantined(
        tmp_path, monkeypatch):
    from friday.toast import ToastLane
    queue = tmp_path / "toast.json"
    queue.write_text("{corrupt", encoding="utf-8")
    _peer_before_quarantine(monkeypatch, lambda p: p.write_text(
        json.dumps({"version": 1,
                    "entries": [["Peer", "held"]],
                    "overflow": 0}), encoding="utf-8"))
    lane = ToastLane(enabled_fn=lambda: True, queue_path=queue)
    assert lane._deferred == [("Peer", "held")]
    assert lane.persistence_error == ""
    assert not list(tmp_path.glob("*.corrupt-*"))


def test_toast_peer_quarantined_absent_not_wedged(
        tmp_path, monkeypatch):
    from friday.toast import ToastLane
    queue = tmp_path / "toast.json"
    queue.write_text("{corrupt", encoding="utf-8")
    _peer_before_quarantine(monkeypatch, lambda p: p.unlink())
    lane = ToastLane(enabled_fn=lambda: True,
                     paused_fn=lambda: True, queue_path=queue)
    assert lane._queue_quarantine_failed is False
    assert lane.send("Hi", "x").status == "deferred"
    assert json.loads(queue.read_text(
        encoding="utf-8"))["entries"] == [["Hi", "x"]]


def test_memory_peer_fresh_store_not_quarantined(
        tmp_path, monkeypatch):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    path.write_text("{corrupt", encoding="utf-8")
    _peer_before_quarantine(monkeypatch, lambda p: p.write_text(
        json.dumps([{"content": "peer memory",
                     "tier": "working", "entry_id": "p1"}]),
        encoding="utf-8"))
    store = JSONFileStore(str(path))
    assert [e.content for e in store.list_recent()] == [
        "peer memory"]
    assert store.quarantined is None
    assert not list(tmp_path.glob("*.corrupt-*"))


def test_routines_peer_quarantined_absent_not_wedged(
        tmp_path, monkeypatch):
    from friday.human.routines import RoutineStep, RoutineStore
    (tmp_path / "routines.json").write_text(
        "{corrupt", encoding="utf-8")
    _peer_before_quarantine(monkeypatch, lambda p: p.unlink())
    store = RoutineStore(tmp_path)
    assert store._quarantine_failed is False
    store.record("open alpha panel", "browser", [RoutineStep(
        action="click", target="ok", text="", expect="done")])
    assert store.get("open alpha panel") is not None
    assert json.loads((tmp_path / "routines.json").read_text(
        encoding="utf-8"))


def test_sqlite_peer_fresh_db_not_quarantined(
        tmp_path, monkeypatch):
    import friday.sqlite_guard as guard
    path = tmp_path / "brain.db"
    path.write_bytes(b"not sqlite at all........")
    real = guard.quarantine_db_files

    def peer(p, expected=None):
        os.unlink(p)  # peer quarantined the corrupt DB
        conn = sqlite3.connect(str(p))
        conn.execute("create table jobs (id text)")
        conn.execute("insert into jobs values ('peer')")
        conn.commit()
        conn.close()
        return real(p, expected)

    monkeypatch.setattr(guard, "quarantine_db_files", peer)
    assert guard.quarantine_if_corrupt(path) is None
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            "select id from jobs").fetchall() == [("peer",)]
    finally:
        conn.close()
    assert not list(tmp_path.glob("*.corrupt-*"))


def test_quarantine_move_changed_and_hardlink(tmp_path):
    from friday.atomic_io import (
        file_signature, quarantine_move)
    path = tmp_path / "state.json"
    path.write_text("{corrupt", encoding="utf-8")
    sig = file_signature(path)
    path.write_text('{"fresh": true}', encoding="utf-8")
    assert quarantine_move(path, sig) is None
    assert path.read_text(encoding="utf-8") == '{"fresh": true}'
    alias = tmp_path / "alias.json"
    os.link(path, alias)
    with pytest.raises(OSError):
        quarantine_move(path, file_signature(path))
    assert path.exists() and alias.exists()


def test_symlinked_corrupt_state_not_moved_or_diverged(tmp_path):
    from friday.memory.stores import JSONFileStore
    from friday.toast import ToastLane
    target = tmp_path / "real-toast.json"
    target.write_text("{corrupt", encoding="utf-8")
    queue = tmp_path / "toast.json"
    try:
        os.symlink(target, queue)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    lane = ToastLane(enabled_fn=lambda: True,
                     paused_fn=lambda: True, queue_path=queue)
    # prod29-a: the link heals aside (target untouched,
    # never imported) instead of wedging the lane and
    # losing held toasts on restart.
    assert not queue.is_symlink()
    assert target.read_text(encoding="utf-8") == "{corrupt"
    assert lane._queue_quarantine_failed is False
    assert "was a link" in lane.persistence_error
    assert len(list(tmp_path.glob(
        "toast.json.corrupt-*"))) == 1
    lane.send("Hi", "x")
    assert json.loads(queue.read_text(
        encoding="utf-8"))["entries"] == [["Hi", "x"]]
    assert target.read_text(encoding="utf-8") == "{corrupt"

    mem_target = tmp_path / "real-mem.json"
    mem_target.write_text("{corrupt", encoding="utf-8")
    mem = tmp_path / "mem.json"
    os.symlink(mem_target, mem)
    store = JSONFileStore(str(mem))
    # Merge prod29+suite65: toast heals aside above, but
    # corrupt memory behind a link stands unmovable
    # (suite65): moving the link would strand the
    # corrupt target and diverge this profile from it;
    # link and target untouched, saves refuse. A
    # readable foreign store behind a link is still
    # recovered (suite65 holdouts).
    assert mem.is_symlink()
    assert mem_target.read_text(encoding="utf-8") == "{corrupt"
    assert store.quarantined == "unmovable"


# ------------------------------------ toast claim/drop durability
def _held_lane(tmp_path, sent, **kw):
    from friday.toast import ToastLane
    queue = tmp_path / "toast.json"
    lane = ToastLane(
        enabled_fn=lambda: True, paused_fn=lambda: True,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"), queue_path=queue)
    assert lane.send("Hello", "body").status == "deferred"
    return queue


def test_toast_flush_claim_persist_failure_no_duplicate(
        tmp_path, monkeypatch):
    from friday.toast import ToastLane
    sent = []
    queue = _held_lane(tmp_path, sent)
    # Persist now fails (disk-full/permission stand-in;
    # a hardlinked queue heals since prod29-a): the
    # claim cannot land.
    import friday.atomic_io as _atomic_io
    def _refuse(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(
        _atomic_io, "write_text_atomic", _refuse)
    lane = ToastLane(
        enabled_fn=lambda: True, paused_fn=lambda: False,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"), queue_path=queue)
    results = lane.flush_deferred()
    assert [r.status for r in results] == ["deferred"]
    assert sent == []  # nothing shown without a durable claim
    monkeypatch.undo()
    # Restart: still held exactly once, then shown once.
    lane2 = ToastLane(
        enabled_fn=lambda: True, paused_fn=lambda: False,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"), queue_path=queue)
    assert lane2.deferred_count == 1
    assert [r.status for r in lane2.flush_deferred()] == [
        "submitted"]
    assert sent == ["Hello"]
    assert lane2.flush_deferred() == []


def test_toast_toggle_off_drop_persist_failure_stays_held(
        tmp_path, monkeypatch):
    from friday.toast import ToastLane
    sent = []
    queue = _held_lane(tmp_path, sent)
    import friday.atomic_io as _atomic_io
    def _refuse(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(
        _atomic_io, "write_text_atomic", _refuse)
    lane = ToastLane(
        enabled_fn=lambda: False,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"), queue_path=queue)
    results = lane.flush_deferred()
    assert [r.status for r in results] == ["disabled"]
    assert "could not be dropped durably" in results[0].detail
    assert lane.deferred_count == 1
    assert sent == []
    monkeypatch.undo()
    # Toggle still off and writable now: drop lands and a
    # restart does not resurrect the refused toasts.
    assert [r.status for r in lane.flush_deferred()] == [
        "disabled"]
    lane2 = ToastLane(
        enabled_fn=lambda: True, paused_fn=lambda: False,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"), queue_path=queue)
    assert lane2.deferred_count == 0
    assert lane2.flush_deferred() == []
    assert sent == []


# ------------------------------------------------ fork lock split
@pytest.mark.skipif(not hasattr(os, "fork"),
                    reason="fork unavailable")
def test_forked_child_cannot_enter_parent_held_lock(tmp_path):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    read_fd, write_fd = os.pipe()
    with interprocess_lock(state):
        pid = os.fork()
        if pid == 0:  # child: parent holds the flock
            os.close(read_fd)
            try:
                with interprocess_lock(state, timeout_s=0.3):
                    os.write(write_fd, b"acquired")
            except TimeoutError:
                os.write(write_fd, b"refused")
            except BaseException as exc:  # noqa: BLE001
                os.write(write_fd,
                         type(exc).__name__.encode())
            os._exit(0)
        os.close(write_fd)
        outcome = os.read(read_fd, 64)
        os.close(read_fd)
        os.waitpid(pid, 0)
    assert outcome == b"refused"


# ------------------------------------------ clean probes pinned
def test_daily_dst_fall_back_and_spring_gap_once():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from friday.brain.scheduler import _next_daily
    tz = ZoneInfo("America/New_York")
    # Fall back 2026-11-01: 01:30 happens twice. A job
    # that fired at the first 01:30 next fires tomorrow,
    # never at the second 01:30.
    first = datetime(2026, 11, 1, 1, 30, tzinfo=tz,
                     fold=0).timestamp()
    nxt = _next_daily("01:30", first, "America/New_York")
    assert datetime.fromtimestamp(nxt, tz).day == 2
    # Before the transition it resolves to the first 01:30.
    before = datetime(2026, 11, 1, 0, 30, tzinfo=tz).timestamp()
    assert _next_daily("01:30", before,
                       "America/New_York") == first
    # Spring forward 2026-03-08: 02:30 does not exist;
    # resolves to 03:00 EDT, and the next day is 02:30.
    before_gap = datetime(
        2026, 3, 8, 1, 0, tzinfo=tz).timestamp()
    gap = _next_daily("02:30", before_gap, "America/New_York")
    resolved = datetime.fromtimestamp(gap, tz)
    assert (resolved.hour, resolved.minute) == (3, 0)
    nxt = _next_daily("02:30", gap, "America/New_York")
    resolved = datetime.fromtimestamp(nxt, tz)
    assert (resolved.day, resolved.hour,
            resolved.minute) == (9, 2, 30)


def test_atomic_write_disk_full_keeps_old_no_temp(
        tmp_path, monkeypatch):
    from friday.atomic_io import write_text_atomic
    state = tmp_path / "state.json"
    state.write_text('{"old": true}', encoding="utf-8")

    def full(fd):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        write_text_atomic(state, '{"new": true}')
    monkeypatch.undo()
    assert state.read_text(encoding="utf-8") == '{"old": true}'
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_directory_state_path_not_read_as_hardlinked(tmp_path):
    # A directory where the state file belongs has
    # st_nlink >= 2 on POSIX; the lock's hardlink refusal
    # masked the real persist error behind "hardlinked".
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    state.mkdir()
    with interprocess_lock(state, timeout_s=1.0):
        pass

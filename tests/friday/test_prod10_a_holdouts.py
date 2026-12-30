"""prod10-a holdouts: boot/state/concurrency, base f419e2fe.

Unseen variations beyond prod9-a, reproduced first on the
base, final end states only:

(1) Same-size in-place rewrite with mtime restored was
    invisible to every (ino, mtime_ns, size) signature:
    sig-gated stores kept the stale snapshot and the next
    whole-file save erased the rewrite.
(2) A symlinked state file flocked a different sidecar
    than its target (lock split across processes); a
    hardlinked state file likewise, and atomic replace
    through either link silently diverged the alias.
    Daemon lock hardlink alias derived a second guard.
(3) Corrupt breaker / key-status state was overwritten
    by the next persist with no quarantine copy.
(4) Head-anchor count corrupted alone (head intact):
    record appended count+1 and verify failed forever.
(5) Checkpoint namespace was the file stem: ev.jsonl
    and ev.json shared checkpoints and could restore
    each other's state.
(6) Scheduler claim heartbeat after a backwards wall
    jump shortened the lease into the past, letting a
    second instance fire the same occurrence.
(7) File-operator undo journal: stale instance persist
    erased the other instance's entries; stale undo
    undid the wrong (older) operation.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _rewrite_same_sig(path: Path, text: str) -> None:
    st = path.stat()
    assert len(text.encode("utf-8")) == st.st_size
    # Exact bytes: write_text translates \n to \r\n on
    # Windows, growing the file by one byte per line and
    # breaking the same-size premise (run54: 474 vs 450).
    path.write_bytes(text.encode("utf-8"))  # same inode
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    st2 = path.stat()
    assert (st2.st_ino, st2.st_mtime_ns, st2.st_size) == \
        (st.st_ino, st.st_mtime_ns, st.st_size)


# ------------------------------------------------- signature collision
def test_routines_mtime_restored_rewrite_seen(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    step = [RoutineStep(action="click", target="ok",
                        text="", expect="done")]
    store.record("open alpha panel", "browser", step)
    path = tmp_path / "routines.json"
    _rewrite_same_sig(
        path, path.read_text(encoding="utf-8").replace(
            "open alpha panel", "open omega panel"))
    assert store.get("open omega panel") is not None
    assert store.get("open alpha panel") is None
    store.record("third goal here", "browser", step)
    assert sorted(json.loads(
        path.read_text(encoding="utf-8"))) == [
            "open omega panel", "third goal here"]


def test_toast_mtime_restored_rewrite_seen_and_flush_once(
        tmp_path):
    from friday.toast import ToastLane
    queue = tmp_path / "toast-queue.json"
    sent = []
    lane = ToastLane(
        paused_fn=lambda: True, queue_path=queue,
        backend=lambda t, b, a: sent.append((t, b))
        or (True, "submitted"))
    assert lane.send("alpha notice", "body").status == "deferred"
    _rewrite_same_sig(
        queue, queue.read_text(encoding="utf-8").replace(
            "alpha notice", "omega notice"))
    # Restart: held toast survives, with the rewritten text.
    lane2 = ToastLane(
        paused_fn=lambda: False, queue_path=queue,
        backend=lambda t, b, a: sent.append((t, b))
        or (True, "submitted"))
    results = lane2.flush_deferred()
    assert [r.status for r in results] == ["submitted"]
    assert sent == [("omega notice", "body")]
    assert lane2.flush_deferred() == []  # exactly once
    assert sent == [("omega notice", "body")]


# ------------------------------------------------------- lock aliases
def test_ipc_lock_symlink_file_alias_cross_process(tmp_path):
    real = tmp_path / "real.json"
    real.write_text("{}", encoding="utf-8")
    link = tmp_path / "link.json"
    try:
        os.symlink(real, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    code = (
        "import sys,time; sys.path.insert(0, %r);"
        "from friday.atomic_io import interprocess_lock;"
        "lock = interprocess_lock(%r); lock.__enter__();"
        "print('held', flush=True); time.sleep(30)"
        % (str(ROOT), str(real)))
    holder = subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace")
    try:
        assert holder.stdout.readline().strip() == "held"
        from friday.atomic_io import (
            close_cached_locks, interprocess_lock)
        try:
            with pytest.raises(TimeoutError):
                with interprocess_lock(link, timeout_s=0.5):
                    pass
            # Relative spelling of the same file blocks too.
            cwd = os.getcwd()
            os.chdir(tmp_path)
            try:
                with pytest.raises(TimeoutError):
                    with interprocess_lock(
                            "real.json", timeout_s=0.5):
                        pass
            finally:
                os.chdir(cwd)
        finally:
            close_cached_locks()
    finally:
        holder.kill()
        holder.wait(timeout=30)


def test_hardlinked_state_lock_and_write_refused(tmp_path):
    from friday.atomic_io import (
        close_cached_locks, interprocess_lock,
        write_text_atomic)
    one = tmp_path / "one.json"
    one.write_text('{"v": 1}', encoding="utf-8")
    two = tmp_path / "two.json"
    try:
        os.link(one, two)
    except (OSError, NotImplementedError):
        pytest.skip("hardlinks unavailable")
    try:
        with pytest.raises(OSError):
            with interprocess_lock(two, timeout_s=0.5):
                pass
        with pytest.raises(OSError):
            write_text_atomic(one, '{"v": 2}')
        # Neither alias diverged or was overwritten.
        assert one.read_text(encoding="utf-8") == '{"v": 1}'
        assert two.read_text(encoding="utf-8") == '{"v": 1}'
        assert one.stat().st_ino == two.stat().st_ino
    finally:
        close_cached_locks()


def test_symlinked_state_write_refused_target_kept(tmp_path):
    from friday.atomic_io import write_text_atomic
    target = tmp_path / "target.json"
    target.write_text('{"v": 1}', encoding="utf-8")
    link = tmp_path / "link.json"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(OSError):
        write_text_atomic(link, '{"v": 2}')
    assert link.is_symlink()
    assert target.read_text(encoding="utf-8") == '{"v": 1}'


def test_daemon_lock_hardlink_alias_refused(tmp_path):
    from friday.daemon.lock import (
        LockUnavailable, SingleInstanceLock)
    one = tmp_path / "daemon.lock"
    one.write_text(" " * 4096, encoding="utf-8")
    two = tmp_path / "daemon-alias.lock"
    try:
        os.link(one, two)
    except (OSError, NotImplementedError):
        pytest.skip("hardlinks unavailable")
    with pytest.raises(LockUnavailable):
        SingleInstanceLock(two).acquire()
    # A clean lock still acquires, refuses a second
    # instance, and promotes after release.
    clean = tmp_path / "clean" / "daemon.lock"
    first = SingleInstanceLock(clean)
    first.acquire()
    try:
        from friday.daemon.lock import AlreadyRunning
        with pytest.raises(AlreadyRunning):
            SingleInstanceLock(clean).acquire()
    finally:
        assert first.release() is True
    second = SingleInstanceLock(clean)
    second.acquire()
    assert second.release() is True


def test_daemon_second_instance_after_hard_kill(tmp_path):
    """Real holder process, hard-killed: promotion must
    not wait out the stale window."""
    path = tmp_path / "daemon.lock"
    code = (
        "import sys,time; sys.path.insert(0, %r);"
        "from friday.daemon.lock import SingleInstanceLock;"
        "lock = SingleInstanceLock(%r); lock.acquire();"
        "print('held', flush=True); time.sleep(60)"
        % (str(ROOT), str(path)))
    # SingleInstanceLock takes a Path; pass via argv-free repr
    code = code.replace(repr(str(path)),
                        "__import__('pathlib').Path(%r)"
                        % str(path))
    holder = subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace")
    try:
        assert holder.stdout.readline().strip() == "held"
        from friday.daemon.lock import (
            AlreadyRunning, SingleInstanceLock)
        with pytest.raises(AlreadyRunning):
            SingleInstanceLock(path).acquire()
    finally:
        holder.kill()
        holder.wait(timeout=30)
    promoted = SingleInstanceLock(path)
    promoted.acquire()
    assert promoted.release() is True


# ---------------------------------------------- corrupt state quarantine
def test_corrupt_breaker_state_quarantined_before_overwrite(
        tmp_path):
    from friday.router.quota import HealthStore
    path = tmp_path / "breaker.json"
    path.write_text("{corrupt-original", encoding="utf-8")
    store = HealthStore(path)
    store.observe("prov", "model", ok=False, latency_s=1,
                  error_kind="key_invalid", now=time.time())
    copies = [p for p in tmp_path.glob("breaker.json.corrupt-*")]
    assert len(copies) == 1
    assert copies[0].read_text(
        encoding="utf-8") == "{corrupt-original"
    assert json.loads(path.read_text(encoding="utf-8"))


def test_corrupt_key_status_quarantined_before_overwrite(
        tmp_path):
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    path = tmp_path / "provider-status.json"
    path.write_text("{corrupt-original", encoding="utf-8")
    broker = CredentialBroker(
        Profile(user_name="t"), backend=InMemoryBackend())
    vault = KeyVault(ProviderRegistry(), broker,
                     lambda *a: None, state_path=path)
    vault._persist()
    copies = [p for p in tmp_path.glob(
        "provider-status.json.corrupt-*")]
    assert len(copies) == 1
    assert copies[0].read_text(
        encoding="utf-8") == "{corrupt-original"
    assert json.loads(path.read_text(encoding="utf-8")) == {}


# ------------------------------------------------------ anchor binding
def test_anchor_count_tamper_refuses_append(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t0", "done")
    ledger.record("t1", "done")
    anchor = tmp_path / "ledger.jsonl.head.json"
    data = json.loads(anchor.read_text(encoding="utf-8"))
    data["count"] = 100  # head intact, count corrupted
    anchor.write_text(json.dumps(data), encoding="utf-8")
    assert ledger.verify() is False
    with pytest.raises(ValueError):
        ledger.record("t2", "done")
    assert len(path.read_text(
        encoding="utf-8").splitlines()) == 2


def test_audit_anchor_count_tamper_refuses_append(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    trail.record("a")
    anchor = tmp_path / "audit.jsonl.head.json"
    data = json.loads(anchor.read_text(encoding="utf-8"))
    data["count"] = 0
    anchor.write_text(json.dumps(data), encoding="utf-8")
    assert trail.verify() is False
    with pytest.raises(ValueError):
        trail.record("b")


def test_legacy_anchor_without_check_still_appends(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t0", "done")
    anchor = tmp_path / "ledger.jsonl.head.json"
    data = json.loads(anchor.read_text(encoding="utf-8"))
    del data["check"]  # pre-prod10 anchor shape
    anchor.write_text(json.dumps(data), encoding="utf-8")
    ledger.record("t1", "done")
    assert ledger.verify() is True
    assert "check" in json.loads(
        anchor.read_text(encoding="utf-8"))


# --------------------------------------------------- checkpoint naming
def test_checkpoint_same_stem_stores_isolated(tmp_path):
    from friday.events.store import EventStore
    one = EventStore(str(tmp_path / "ev.jsonl"))
    two = EventStore(str(tmp_path / "ev.json"))
    cp = one.checkpoint({"who": "one"}, 5)
    assert two.latest_checkpoint() is None
    assert one.latest_checkpoint() == cp
    state, logical = one.load_checkpoint(cp)
    assert (state, logical) == ({"who": "one"}, 5)
    cp2 = two.checkpoint({"who": "two"}, 9)
    assert one.latest_checkpoint() == cp
    assert two.latest_checkpoint() == cp2


def test_legacy_stem_checkpoint_still_latest(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "ev.jsonl"))
    legacy = tmp_path / "ev.checkpoint.5.1000.abcd1234.json"
    legacy.write_text(json.dumps(
        {"logical_time": 5, "state": {"who": "legacy"}}),
        encoding="utf-8")
    assert store.latest_checkpoint() == str(legacy)


# ----------------------------------------------------- scheduler lease
def test_scheduler_heartbeat_clock_back_never_shortens(
        tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    now = [2000000000.0]
    sched = Scheduler(
        tmp_path, ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless")),
        runner=lambda job: {"status": "done"},
        clock=lambda: now[0], claim_lease_seconds=3)
    job = sched.create(Job(
        goal="lease job", kind="once", run_at=now[0] - 60))
    assert sched._claim(job, now[0]) is True
    stop = sched._claim_heartbeat(job)
    now[0] -= 100000  # wall jumps backwards mid-run
    time.sleep(1.3)  # heartbeat interval is lease/3 = 1s
    stop()
    claim_until = sched._conn.execute(
        "SELECT claim_until FROM jobs WHERE id=?",
        (job.id,)).fetchone()[0]
    assert claim_until >= 2000000003.0


def test_scheduler_two_instances_fire_once(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    now = 2000000000.0
    ran = []

    def make():
        return Scheduler(
            tmp_path, ProfileGate(Profile(
                user_name="T", autonomy_preset="limitless")),
            runner=lambda job: ran.append(job.id)
            or {"status": "done"},
            clock=lambda: now)

    first, second = make(), make()
    job = first.create(Job(
        goal="once job", kind="once", run_at=now - 60))
    first.run_due(now=now)
    second.run_due(now=now)
    assert ran == [job.id]


# --------------------------------------------------------- undo journal
def test_journal_stale_persist_keeps_other_entries(tmp_path):
    from friday.windows.shell import FileOperator, JournalEntry
    path = tmp_path / "journal.jsonl"
    one = FileOperator(journal_path=path)
    two = FileOperator(journal_path=path)
    one._record(JournalEntry(
        op="copy", source="/a", destination="/b", at=1000.0))
    two._record(JournalEntry(
        op="move", source="/c", destination="/d", at=1001.0))
    one.journal[0].undone = True
    one._persist_journal()
    rows = [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines()]
    assert [(r["op"], r["undone"]) for r in rows] == [
        ("copy", True), ("move", False)]


def test_journal_stale_undo_undoes_newest(tmp_path):
    from friday.windows.shell import (
        FileOperator, JournalEntry, tree_fingerprint)
    path = tmp_path / "journal.jsonl"
    src1, dst1 = tmp_path / "a.txt", tmp_path / "b.txt"
    src2, dst2 = tmp_path / "c.txt", tmp_path / "d.txt"
    for f in (src1, dst1, src2, dst2):
        f.write_text(f.name, encoding="utf-8")
    one = FileOperator(journal_path=path)
    two = FileOperator(journal_path=path)
    one._record(JournalEntry(
        op="copy", source=str(src1), destination=str(dst1),
        fingerprint=tree_fingerprint(dst1), at=1000.0))
    two._record(JournalEntry(
        op="copy", source=str(src2), destination=str(dst2),
        fingerprint=tree_fingerprint(dst2), at=1001.0))
    # Stale instance undoes: the newest operation (two's)
    # is the one undone, not one's older copy.
    assert one.undo_last() == f"undid copy: {src2}"
    assert not dst2.exists()
    assert dst1.exists()
    rows = [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines()]
    assert [r["undone"] for r in rows] == [False, True]

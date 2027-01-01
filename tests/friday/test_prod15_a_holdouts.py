"""prod15-a holdouts: boot/state beyond prod14-a.

Unseen shapes, reproduced first on f21fb67f, final end
states only:

(1) Scheduler edit/pause read-modify-write was only
    in-process locked: a claim landing between the
    read and the whole-row write had its lease cleared
    by the edit's preserved-lease snapshot, so
    resume+tick fired a concurrent duplicate of the
    in-flight run; two cross-process edits to
    different fields overwrote each other.
(2) Toast final governor verdict was one pass: a
    toggle/pause landing during the final presence
    probe itself surfaced behind the refusal.
(3) Daemon lock contexts carried no thread identity:
    the owner thread's exit consumed another thread's
    unowned entry, leaking the hold past the owner
    context, and that thread's exit then released a
    successor manual hold.
(4) Corrupt/non-UTF8 active-profile pointer read as
    "no pointer": boot silently chose the first
    profile and the next pointer write erased the
    corrupt bytes. A symlinked profile folder counted
    as existing, so boot recovery quarantined and
    overwrote the outside profile, then crashed.
(5) Panel corrupt-boot recovery saved its fresh
    identity over a healthy profile a peer instance
    had already restored (quarantine returning None
    read as success).
(6) Ledger/audit locks inherited across fork stayed
    locked by threads that do not exist in the child:
    record() hung instead of arbitrating as a second
    instance.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import os
import threading

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _scheduler(root, now, ran=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile.model import Profile
    from friday.profile import ProfileGate
    profile = Profile(
        user_name="T", autonomy_preset="limitless")
    return Scheduler(
        root, ProfileGate(profile),
        runner=lambda job: (ran.append(job.goal)
                            if ran is not None else None)
        or {"status": "done"},
        clock=lambda: now[0])


# --------------------------------- scheduler cross-process edits
def test_pause_claim_interleave_no_duplicate(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    first = _scheduler(tmp_path, now)
    second = _scheduler(tmp_path, now)
    job = first.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    claims = []

    def claim_elsewhere():
        claims.append(second._claim(
            second.get(job.id), now[0] + 61))

    original = first._live_lease

    def interleave(job_id):
        value = original(job_id)
        thread = threading.Thread(target=claim_elsewhere)
        thread.start()
        thread.join(0.3)  # claim lands / waits mid-pause
        interleave.thread = thread
        return value

    first._live_lease = interleave
    assert first.pause(job.id).status == "paused"
    interleave.thread.join(10)
    # The claim either waited out the pause (and then
    # found a paused job) or was refused: it never held
    # a lease the pause then cleared.
    assert claims == [False]
    assert first.resume(job.id).status == "active"
    assert second._claim(second.get(job.id), now[0] + 62)
    third = _scheduler(tmp_path, now)
    assert not third._claim(third.get(job.id), now[0] + 62)
    first.close()
    second.close()
    third.close()


def test_update_cross_process_no_lost_edit(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    first = _scheduler(tmp_path, now)
    second = _scheduler(tmp_path, now)
    job = first.create(Job(
        goal="daily job", kind="daily", daily_time="09:00"))
    original = first._find_duplicate

    def interleave(candidate, exclude_id=None):
        def edit_elsewhere():
            second.update(job.id, toggle="files")
        thread = threading.Thread(target=edit_elsewhere)
        thread.start()
        thread.join(0.3)  # peer edit lands / waits mid-edit
        interleave.thread = thread
        return original(candidate, exclude_id=exclude_id)

    first._find_duplicate = interleave
    first.update(job.id, goal="daily job edited")
    interleave.thread.join(10)
    after = first.get(job.id)
    # Both edits survive; neither whole-row write erased
    # the other instance's field.
    assert after.goal == "daily job edited"
    assert after.toggle == "files"
    first.close()
    second.close()


def test_scheduler_dst_fallback_no_refire(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from friday.brain.scheduler import Job
    tz = ZoneInfo("America/New_York")
    # 2026-11-01 01:30 occurs twice; the job fires at
    # the first and must not refire at the second.
    first_ambiguous = datetime(
        2026, 11, 1, 0, 30, tzinfo=tz).timestamp()
    now = [first_ambiguous]
    ran = []
    sched = _scheduler(tmp_path, now, ran)
    sched.create(Job(
        goal="ambiguous daily", kind="daily",
        daily_time="01:30", tz_name="America/New_York"))
    sched.close()
    sched = _scheduler(tmp_path, now, ran)
    due_at = datetime(
        2026, 11, 1, 1, 30, tzinfo=tz).timestamp()
    assert [r["status"] for r in sched.run_due(due_at)] \
        == ["done"]
    # Second 01:30 (EST) and a restart: no refire.
    assert sched.run_due(due_at + 3600) == []
    sched.close()
    sched = _scheduler(tmp_path, now, ran)
    assert sched.run_due(due_at + 3600) == []
    assert ran == ["ambiguous daily"]
    sched.close()


# --------------------------------------- toast final governor pass
@pytest.mark.parametrize("mode", ["toggle", "pause"])
def test_toast_flip_in_final_presence_probe(tmp_path, mode):
    from friday.toast import ToastLane
    enabled = [True]
    paused = [False]
    sent = []
    calls = [0]

    class Snap:
        quiet = False

    def presence():
        calls[0] += 1
        if calls[0] == 3:
            # The user refuses during the final verdict's
            # own presence probe, after its toggle check.
            if mode == "toggle":
                enabled[0] = False
            else:
                paused[0] = True
        return Snap()

    lane = ToastLane(
        enabled_fn=lambda: enabled[0],
        paused_fn=lambda: paused[0],
        presence_fn=presence,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"),
        queue_path=tmp_path / "toast.json")
    result = lane.send("Hi", "body")
    assert sent == []
    assert result.status == (
        "disabled" if mode == "toggle" else "deferred")


def test_toast_corrupt_queue_quarantine_restart_once(tmp_path):
    from friday.toast import ToastLane
    queue = tmp_path / "toast.json"
    queue.write_bytes(b"\xff\xfe not json at all")
    paused = [True]
    sent = []

    def make():
        return ToastLane(
            enabled_fn=lambda: True,
            paused_fn=lambda: paused[0],
            backend=lambda t, b, a: sent.append(t)
            or (True, "submitted ok"),
            queue_path=queue)

    lane = make()
    assert lane.persistence_error
    assert list(tmp_path.glob("toast.json.corrupt-*"))
    assert lane.send("Held", "body").status == "deferred"
    # Restart while still paused: held, not lost/doubled.
    lane = make()
    assert lane.deferred_count == 1
    paused[0] = False
    lane.flush_deferred()
    lane = make()
    lane.flush_deferred()
    assert sent == ["Held"]


# ------------------------------------- daemon cross-thread context
def test_daemon_contexts_exit_in_thread_order(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    a_in = threading.Event()
    b_in = threading.Event()
    a_exit = threading.Event()
    out = {}

    def thread_a():
        with lock:
            a_in.set()
            b_in.wait(10)
        out["held_after_a_exit"] = lock.held
        a_exit.set()

    def thread_b():
        a_in.wait(10)
        with lock:  # nested over A's hold: not an owner
            b_in.set()
            a_exit.wait(10)
            lock.acquire()  # successor manual hold
            out["held_successor"] = lock.held
        out["held_after_b_exit"] = lock.held

    threads = [threading.Thread(target=thread_a),
               threading.Thread(target=thread_b)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
    # Owner exit released (no leak); B's exit did not
    # release the successor hold acquired inside it.
    assert out == {"held_after_a_exit": False,
                   "held_successor": True,
                   "held_after_b_exit": True}
    assert lock.release()


# ------------------------------ active pointer / symlinked folder
def test_corrupt_active_pointer_quarantined_not_erased(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="Alice"))
    store.create(Profile(user_name="Bob"))
    store.set_active("Bob")
    corrupt = b"\xff\xfe\x00bob-corrupt"
    (root / "active-profile.txt").write_bytes(corrupt)
    assert store.active_profile() is None
    assert "corrupt" in store.active_pointer_error
    assert store.claim_active("alice")
    kept = list(root.glob("active-profile.txt.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_bytes() == corrupt
    assert store.active_profile() == "alice"
    assert store.active_pointer_error == ""


def test_panel_corrupt_pointer_boots_visibly(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="Alice"))
    store.create(Profile(user_name="Bob"))
    store.set_active("Bob")
    corrupt = b"\x80\x81 not utf-8"
    (root / "active-profile.txt").write_bytes(corrupt)
    panel = PanelState(store=ProfileStore(root))
    assert any("active profile pointer" in notice
               for notice in panel.degraded_notices)
    kept = list(root.glob("active-profile.txt.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_bytes() == corrupt


def test_panel_symlinked_profile_folder_untouched(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore, dumps_toml
    root = tmp_path / "profiles"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    healthy = Profile(
        user_name="Alice",
        settings={"onboarded": True, "marker": "outside"})
    (outside / "profile.toml").write_text(
        dumps_toml(healthy.to_dict()), encoding="utf-8")
    os.symlink(outside, root / "alice",
               target_is_directory=True)
    (root / "active-profile.txt").write_text(
        "alice", encoding="utf-8")
    panel = PanelState(store=ProfileStore(root))
    # Outside profile neither quarantined nor
    # overwritten; boot degraded visibly instead.
    assert sorted(p.name for p in outside.iterdir()) == [
        "profile.toml"]
    assert 'marker = "outside"' in (
        outside / "profile.toml").read_text(encoding="utf-8")
    assert any("active profile pointer" in notice
               for notice in panel.degraded_notices)
    # Creating Alice now lands in her hashed home inside
    # the root, still without touching the outside one.
    store = ProfileStore(root)
    created = store.create(Profile(user_name="Alice"))
    assert created.parent == root
    assert created.name != "alice"
    assert store.load("Alice").user_name == "Alice"
    assert 'marker = "outside"' in (
        outside / "profile.toml").read_text(encoding="utf-8")


def test_panel_peer_recovery_adopted_not_overwritten(
        tmp_path, monkeypatch):
    from friday.api.routes.panel import PanelState
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore, dumps_toml
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="Alice"))
    store.set_active("Alice")
    (root / "alice" / "profile.toml").write_text(
        "not [valid", encoding="utf-8")

    def peer_recovery(self, folder_name):
        # A peer instance already quarantined the corrupt
        # file and restored a healthy profile; this
        # instance's quarantine finds nothing to move.
        healthy = Profile(
            user_name="Alice",
            settings={"onboarded": True, "marker": "peer"})
        (root / "alice" / "profile.toml").write_text(
            dumps_toml(healthy.to_dict()), encoding="utf-8")
        return None

    monkeypatch.setattr(
        ProfileStore, "quarantine_folder", peer_recovery)
    panel = PanelState(store=ProfileStore(root))
    assert panel.profile.settings.get("marker") == "peer"
    after = ProfileStore(root).load_folder("alice")
    assert after.settings.get("marker") == "peer"
    assert after.settings.get("onboarded") is True


# ------------------------------------------ ledger/audit fork locks
def _fork_record(record, verify_tasks):
    """Fork with the parent's lock held; child records."""
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read_fd)
        try:
            record()
            os.write(write_fd, b"recorded")
        except Exception as exc:  # noqa: BLE001
            os.write(
                write_fd,
                ("err:" + type(exc).__name__).encode(
                    encoding="utf-8"))
        os._exit(0)
    os.close(write_fd)
    import select
    # poll, not select (suite57): after thousands of shard
    # tests the pipe fd can sit at/above FD_SETSIZE (1024),
    # where select() raises ValueError before the child is
    # even judged. poll has no fd ceiling; the 10s bound and
    # the exact outcome assertion are unchanged.
    if hasattr(select, "poll"):
        poller = select.poll()
        poller.register(read_fd, select.POLLIN)
        ready = poller.poll(10000)
    else:
        ready, _, _ = select.select([read_fd], [], [], 10)
    outcome = os.read(read_fd, 64) if ready else b"hung"
    if not ready:
        os.kill(pid, 9)
    os.waitpid(pid, 0)
    os.close(read_fd)
    assert outcome == b"recorded"
    assert verify_tasks()


def test_ledger_forked_child_records(tmp_path):
    if not hasattr(os, "fork"):
        pytest.skip("fork unavailable")
    from friday.mechanisms import TaskLedger
    ledger = TaskLedger(tmp_path / "ledger.jsonl")
    ledger.record("parent", "done")
    ledger._lock.acquire()
    try:
        _fork_record(
            lambda: ledger.record("child", "done"),
            lambda: ledger.verify() and [
                entry.get("task")
                for entry in ledger.entries()]
            == ["parent", "child"])
    finally:
        ledger._lock.release()


def test_audit_forked_child_records(tmp_path):
    if not hasattr(os, "fork"):
        pytest.skip("fork unavailable")
    from friday.repair.core import AuditTrail
    trail = AuditTrail(tmp_path / "audit.jsonl")
    trail.record("parent-event")
    # Held by another thread at fork time: the child
    # inherits the RLock owned by a thread that does
    # not exist there (same-thread holding would
    # re-enter by ident and prove nothing).
    held = threading.Event()
    release = threading.Event()

    def hold():
        trail._lock.acquire()
        held.set()
        release.wait(15)
        trail._lock.release()

    holder = threading.Thread(target=hold)
    holder.start()
    held.wait(10)
    try:
        _fork_record(
            lambda: trail.record("child-event"),
            lambda: True)
    finally:
        release.set()
        holder.join(15)
    assert trail.verify()
    assert [entry.get("event")
            for entry in trail.entries()] == [
                "parent-event", "child-event"]


def test_audit_anchor_count_transplant_refused(tmp_path):
    from friday.atomic_io import write_chain_anchor
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    for index in range(4):
        last = trail.record(f"event-{index}")
    write_chain_anchor(path, 999, last["hash"])
    with pytest.raises(ValueError):
        trail.record("more")
    assert trail.verify() is False
    # Non-UTF8 committed tail refuses, never resets.
    write_chain_anchor(path, 4, last["hash"])
    with path.open("ab") as handle:
        handle.write(b"\xff\xfe\n")
    with pytest.raises(ValueError):
        trail.record("more")
    assert trail.verify() is False

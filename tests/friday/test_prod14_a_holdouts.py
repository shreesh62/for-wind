"""prod14-a holdouts: boot/state beyond prod13-a.

Unseen shapes, reproduced first on b0143362, final end
states only:

(1) Panel export resolved the booted FOLDER name as a
    display name, exporting the slug twin; claim_active
    and the profile pin likewise resolved a deleted
    folder through its twin. Corrupt-folder boot recovery
    saved the fresh identity by display name and
    overwrote the twin's healthy profile; a legacy
    bare-slug boot pointed profile_dir (memory/jobs/kill)
    at a nonexistent folder instead of the hashed home.
    Concurrent first saves of slug-colliding names each
    resolved the shared slug folder and overwrote each
    other (create was serialised in prod13-a, save not).
(2) Daemon lock: a direct release() inside a context
    erased the context, so the context exit read as a
    bare legacy exit and released a successor hold
    acquired manually in between.
(3) Toast: toggle/pause flipping while _send_now read
    its presence/app-id governors still surfaced the
    toast behind the refusal (checks ran before those
    reads, never after).
(4) Ledger/audit record() re-parsed the whole chain on
    every append to prove the anchor count (prod13
    residual): O(n^2) over the chain's life. The scan is
    now signature-cached; peer changes still rescan and
    corrupt rows / anchor mismatches still refuse.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json
import os
import shutil
import threading

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _twins(root):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(root)
    # "A B" owns slug folder a-b; "a-b" lives hashed.
    store.create(Profile(user_name="A B"))
    store.create(Profile(user_name="a-b"))
    return store


# -------------------------------------- profile folder/display twin
def test_export_folder_exports_folder_owner(tmp_path):
    store = _twins(tmp_path / "profiles")
    dest = tmp_path / "out.toml"
    store.export_profile_folder("a-b", dest)
    text = dest.read_text(encoding="utf-8")
    assert 'user_name = "A B"' in text
    # Display-name export still exports that person.
    dest2 = tmp_path / "out2.toml"
    store.export_profile("a-b", dest2)
    assert 'user_name = "a-b"' in dest2.read_text(
        encoding="utf-8")


def test_claim_active_deleted_folder_refused(tmp_path):
    root = tmp_path / "profiles"
    store = _twins(root)
    store.set_active_folder(
        [n for n in store.list_profiles() if n != "a-b"][0])
    shutil.rmtree(root / "a-b")
    # Folder a-b is gone; its twin must not make the
    # claim succeed and point boot at the twin.
    assert store.claim_active("a-b") is False
    assert store.active_profile() != "a-b"


def test_pin_deleted_after_init_not_twin(tmp_path, monkeypatch):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = _twins(root)
    store.create(Profile(user_name="Carol"))
    store.set_active("Carol")
    monkeypatch.setenv(
        "JARVIS_PROFILE_DIR", str(root / "a-b"))
    pinned = ProfileStore()
    assert pinned.active_profile() == "a-b"
    shutil.rmtree(root / "a-b")
    # Gone pin falls through to the active pointer,
    # never resolves through the twin.
    assert pinned.active_profile() == "carol"


def test_concurrent_first_saves_slug_twins(tmp_path, monkeypatch):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    import friday.atomic_io as atomic_io
    root = tmp_path / "profiles"
    real_write = atomic_io.write_text_atomic
    arrived = []
    lock = threading.Lock()

    def slow_write(path, text, **kwargs):
        # Hold the first profile write open so a peer
        # save resolving its folder concurrently would
        # land in the same slug folder (pre-fix both
        # writes targeted it). Post-fix the peer is
        # serialised before resolving, so the wait
        # simply times out and the save proceeds.
        if str(path).endswith("profile.toml"):
            with lock:
                arrived.append(str(path))
                first = len(arrived) == 1
            if first:
                deadline = threading.Event()
                deadline.wait(0.6)
        return real_write(path, text, **kwargs)

    monkeypatch.setattr(
        atomic_io, "write_text_atomic", slow_write)
    threads = [
        threading.Thread(
            target=lambda name=name: ProfileStore(root).save(
                Profile(user_name=name), set_active=False))
        for name in ("A B", "a-b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    store = ProfileStore(root)
    assert len(store.list_profiles()) == 2
    assert store.load("A B").user_name == "A B"
    assert store.load("a-b").user_name == "a-b"


def test_panel_corrupt_boot_preserves_twin(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = _twins(root)
    store.set_active_folder("a-b")
    (root / "a-b" / "profile.toml").write_text(
        "not [valid", encoding="utf-8")
    panel = PanelState(store=ProfileStore(root))
    after = ProfileStore(root)
    # Twin untouched, fresh identity back in a-b folder.
    assert after.load("a-b").settings.get("onboarded") \
        is not False
    assert panel.profile_dir == root / "a-b"
    assert after.load_folder("a-b").settings.get(
        "onboarded") is False
    assert len(after.list_profiles()) == 2


def test_panel_legacy_boot_profile_dir_is_hashed_home(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = _twins(root)
    hashed = [n for n in store.list_profiles()
              if n != "a-b"][0]
    shutil.rmtree(root / "a-b")
    (root / "active-profile.txt").write_text(
        "a-b", encoding="utf-8")
    panel = PanelState(store=ProfileStore(root))
    assert panel.profile.user_name == "a-b"
    assert panel.profile_dir == root / hashed


def test_panel_export_route_exports_booted_folder(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = _twins(root)
    store.set_active_folder("a-b")
    panel = PanelState(store=ProfileStore(root))
    assert panel.profile.user_name == "A B"
    client = TestClient(
        create_jarvis_api(api_key="", panel=panel),
        raise_server_exceptions=False)
    resp = client.get("/api/panel/profiles/export")
    assert resp.status_code == 200, resp.text
    assert 'user_name = "A B"' in resp.json()["content"]


# ------------------------------------------- daemon context successor
def test_daemon_context_exit_keeps_successor_hold(tmp_path):
    from friday.daemon.lock import (
        AlreadyRunning, SingleInstanceLock)
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    with lock:
        lock.release()
        lock.acquire()  # successor manual hold
    # The old context exit must not release it.
    assert lock.held
    second = SingleInstanceLock(tmp_path / "daemon.lock")
    with pytest.raises(AlreadyRunning):
        second.acquire()
    assert lock.release()


def test_daemon_reenter_after_release_acquires(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    with lock:
        lock.release()
        with lock:
            assert lock.held
        assert not lock.held
    assert not lock.held
    # And the plain nested/manual contracts still hold.
    lock.acquire()
    try:
        with lock:
            with lock:
                pass
            assert lock.held
        assert lock.held
    finally:
        assert lock.release()


# --------------------------------------- toast governor re-trip window
def test_toast_toggle_flip_in_app_id_governor(tmp_path):
    from friday.toast import ToastLane
    enabled = [True]
    sent = []

    def app_id():
        enabled[0] = False  # user refuses mid-send prep
        return "Some.App"

    lane = ToastLane(
        enabled_fn=lambda: enabled[0],
        paused_fn=lambda: False, app_id_fn=app_id,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"),
        queue_path=tmp_path / "toast.json")
    result = lane.send("Hello", "body")
    assert sent == []
    assert result.status == "disabled"


def test_toast_pause_flip_in_presence_governor_defers(tmp_path):
    from friday.toast import ToastLane
    paused = [False]
    sent = []

    class Snap:
        quiet = False

    def presence():
        paused[0] = True
        return Snap()

    lane = ToastLane(
        enabled_fn=lambda: True,
        paused_fn=lambda: paused[0],
        presence_fn=presence,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"),
        queue_path=tmp_path / "toast.json")
    result = lane.send("Hi", "body")
    assert sent == []
    assert result.status == "deferred"
    assert lane.deferred_count == 1
    # Resume: the held toast surfaces exactly once.
    paused[0] = False
    lane.presence_fn = lambda: Snap()
    lane.flush_deferred()
    lane.flush_deferred()
    assert sent == ["Hi"]


def test_toast_flush_governor_flip_requeues_once(tmp_path):
    from friday.toast import ToastLane
    queue = tmp_path / "toast.json"
    queue.write_text(json.dumps({
        "version": 1,
        "entries": [["A", "x"], ["B", "y"]],
        "overflow": 0}), encoding="utf-8")
    enabled = [True]
    sent = []
    flips = [0]

    def app_id():
        flips[0] += 1
        if flips[0] == 2:
            enabled[0] = False
        return "Some.App"

    lane = ToastLane(
        enabled_fn=lambda: enabled[0],
        paused_fn=lambda: False, app_id_fn=app_id,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"),
        queue_path=queue)
    lane.flush_deferred()
    assert sent == ["A"]  # B never surfaced behind refusal
    assert lane.deferred_count == 1
    # Toggle back on: B surfaces exactly once, A not again.
    enabled[0] = True
    lane.app_id_fn = lambda: "Some.App"
    lane.flush_deferred()
    lane.flush_deferred()
    assert sent == ["A", "B"]


# --------------------------------------------- chain scan cost / cache
def _count_scans(monkeypatch):
    import friday.bounded_io as bounded_io
    real = bounded_io.iter_lines_capped
    calls = [0]

    def counting(path, *args, **kwargs):
        calls[0] += 1
        return real(path, *args, **kwargs)

    monkeypatch.setattr(
        bounded_io, "iter_lines_capped", counting)
    return calls


def test_ledger_append_does_not_rescan_chain(tmp_path, monkeypatch):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    for i in range(30):
        ledger.record(f"t{i}", "done")
    calls = _count_scans(monkeypatch)
    for i in range(30, 60):
        ledger.record(f"t{i}", "done")
    assert calls[0] == 0  # cached, signature-validated
    assert ledger.verify() is True
    # A peer append moves the signature: rescan happens
    # and the anchor count stays exact across instances.
    TaskLedger(path).record("peer", "done")
    before = calls[0]
    ledger.record("after-peer", "done")
    assert calls[0] > before
    assert ledger.verify() is True


def test_audit_append_does_not_rescan_chain(tmp_path, monkeypatch):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    for i in range(30):
        trail.record(f"event-{i}")
    calls = _count_scans(monkeypatch)
    for i in range(30, 60):
        trail.record(f"event-{i}")
    assert calls[0] == 0
    assert trail.verify() is True
    AuditTrail(path).record("peer")
    before = calls[0]
    trail.record("after-peer")
    assert calls[0] > before
    assert trail.verify() is True


def test_chain_cache_never_blesses_corruption(tmp_path):
    from friday.atomic_io import write_chain_anchor
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    for i in range(5):
        last = ledger.record(f"t{i}", "done")
    # Anchor count transplant with a warm cache: the
    # cached hashes still prove the mismatch.
    write_chain_anchor(path, 999, last["hash"])
    with pytest.raises(ValueError):
        ledger.record("more", "done")
    # Corrupt row appended behind the cache: signature
    # moves, rescan sees it, append refuses.
    write_chain_anchor(path, 5, last["hash"])
    with path.open("a", encoding="utf-8") as fh:
        fh.write("{corrupt\n")
    with pytest.raises(ValueError):
        ledger.record("more", "done")
    assert ledger.verify() is False


# ------------------------------------------ locks: fork / exit order
def test_forked_child_close_cached_locks_keeps_parent(tmp_path):
    if not hasattr(os, "fork"):
        pytest.skip("fork unavailable")
    from friday.atomic_io import (
        close_cached_locks, interprocess_lock)
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    with interprocess_lock(state):
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(read_fd)
            close_cached_locks()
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


def test_lock_reenter_after_outer_exit_first(tmp_path):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    state.write_text("{}", encoding="utf-8")
    outer = interprocess_lock(state)
    inner = interprocess_lock(state)
    outer.__enter__()
    inner.__enter__()
    outer.__exit__(None, None, None)
    outer.__enter__()  # rejoin while inner still holds
    inner.__exit__(None, None, None)
    # Outer's second hold still stands against a peer.
    results = []

    def peer():
        try:
            with interprocess_lock(state, timeout_s=0.4):
                results.append("acquired")
        except TimeoutError:
            results.append("refused")

    thread = threading.Thread(target=peer)
    thread.start()
    thread.join()
    assert results == ["refused"]
    outer.__exit__(None, None, None)
    thread = threading.Thread(target=peer)
    thread.start()
    thread.join()
    assert results == ["refused", "acquired"]


# ------------------------------- scheduler/memory/sqlite restart
def test_scheduler_restart_no_refire_and_corrupt_quarantine(
        tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile.model import Profile
    from friday.profile import ProfileGate
    now = [1_700_000_000.0]
    ran = []

    def make():
        profile = Profile(
            user_name="T", autonomy_preset="limitless")
        return Scheduler(
            tmp_path, ProfileGate(profile),
            runner=lambda job: ran.append(job.goal)
            or {"status": "done"},
            clock=lambda: now[0])

    sched = make()
    sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    assert [r["status"] for r in sched.run_due(now[0] + 61)] \
        == ["done"]
    sched.close()
    # Restart: the fired once-job never refires.
    sched = make()
    assert sched.run_due(now[0] + 3600) == []
    assert ran == ["once job"]
    sched.close()
    # Corrupt DB: quarantined aside (bytes preserved),
    # fresh store boots and schedules again.
    db = tmp_path / "brain.db"
    db.write_bytes(b"not a sqlite database at all........")
    sched = make()
    assert sched.quarantined
    assert list(tmp_path.glob("brain.corrupt-*"))
    sched.create(Job(
        goal="after corrupt", kind="once",
        run_at=now[0] + 60))
    assert [r["status"] for r in sched.run_due(now[0] + 61)] \
        == ["done"]
    sched.close()

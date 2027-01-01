"""prod20-a holdouts: boot/state beyond prod19-a.

Prod19 residuals, reproduced first on 604be0d9, final
end states only:

(1) Standalone routines/credentials/inbox/ledger/quota
    wrong-type relied on the panel boot sweep: a
    directory/FIFO/link where the state file belongs
    read as absent standalone (silent empty, every
    persist failing raw, a FIFO ledger hanging the
    append), a link imported foreign routines/index
    then refused every save, and a DB-as-folder
    degraded to a fresh recovered sibling on every
    boot, losing quota/scheduler state each restart.
(2) Symlink-to-dir/broken-link state files and lock
    sidecars wedged quarantine-failed/manual-removal
    forever; kill/pause wrong-type markers could never
    be cleared by the explicit reset/resume.
(3) Mid-run wrong-type swaps silently erased learned
    routines, credential handles and held toasts in
    memory on refresh.
(4) Concurrent cold boot / backup / restore must land
    exactly once: one quarantine, one no-overwrite
    archive winner, distinct restored folders.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets (fake credential value only).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _quarantined(folder, name):
    return sorted(folder.glob(name + ".corrupt-*"))


def _plant(folder, name, shape):
    path = folder / name
    if shape == "dir":
        path.mkdir()
        (path / "keep").write_text("keep", encoding="utf-8")
    elif shape == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("fifo unavailable")
        os.mkfifo(path)
    elif shape == "linkdir":
        target = folder / "elsewhere"
        target.mkdir(exist_ok=True)
        try:
            path.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks unavailable")
    elif shape == "broken":
        try:
            path.symlink_to(folder / "missing-target")
        except (OSError, NotImplementedError):
            pytest.skip("symlinks unavailable")
    elif shape == "linkfile":
        target = folder / "foreign"
        target.write_text("foreign", encoding="utf-8")
        try:
            path.symlink_to(target)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks unavailable")
    return path


SHAPES = ("dir", "fifo", "linkdir", "broken", "linkfile")


# -- shared recovery helper + lock leaf ---------------------

def test_recover_wrong_type_file_concurrent_exactly_once(
        tmp_path):
    from friday.atomic_io import recover_wrong_type_state_file
    path = _plant(tmp_path, "state.json", "dir")
    results, errors = [], []

    def run():
        try:
            results.append(
                recover_wrong_type_state_file(path))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run)
               for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors
    assert sum(r is not None for r in results) == 1
    kept = _quarantined(tmp_path, "state.json")
    assert len(kept) == 1
    assert (kept[0] / "keep").read_text(
        encoding="utf-8") == "keep"
    assert recover_wrong_type_state_file(path) is None


def test_recover_link_to_file_opt_in_only(tmp_path):
    from friday.atomic_io import recover_wrong_type_state_file
    path = _plant(tmp_path, "state.json", "linkfile")
    # Default: a link to a regular file is the caller's
    # contract (relocation or refusal), never moved.
    assert recover_wrong_type_state_file(path) is None
    assert path.is_symlink()
    dest = recover_wrong_type_state_file(
        path, recover_symlink_to_file=True)
    assert dest is not None and dest.is_symlink()
    assert (tmp_path / "foreign").read_text(
        encoding="utf-8") == "foreign"


@pytest.mark.parametrize("shape", ("dir", "fifo", "broken",
                                   "linkdir"))
def test_lock_leaf_wrong_type_recovers(tmp_path, shape):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    _plant(tmp_path, "state.json.lock", shape)
    with interprocess_lock(state, timeout_s=5):
        pass
    assert (tmp_path / "state.json.lock").is_file()
    assert _quarantined(tmp_path, "state.json.lock")
    # And locking still arbitrates afterwards.
    with interprocess_lock(state, timeout_s=5):
        pass


def test_lock_leaf_link_to_file_and_hardlink_refuse(tmp_path):
    from friday.atomic_io import interprocess_lock
    state = tmp_path / "state.json"
    _plant(tmp_path, "state.json.lock", "linkfile")
    with pytest.raises(OSError):
        with interprocess_lock(state, timeout_s=2):
            pass
    assert (tmp_path / "foreign").read_text(
        encoding="utf-8") == "foreign"
    (tmp_path / "state.json.lock").unlink()
    victim = tmp_path / "victim"
    victim.write_text("keep", encoding="utf-8")
    os.link(victim, tmp_path / "state.json.lock")
    with pytest.raises(OSError):
        with interprocess_lock(state, timeout_s=2):
            pass
    assert victim.read_text(encoding="utf-8") == "keep"


def _run_concurrent_scripts(tmp_path, code, count=4):
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root)
    env["JARVIS_DRY_RUN"] = "1"
    procs = [subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path)],
        cwd=root, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace")
        for _ in range(count)]
    for proc in procs:
        _out, err = proc.communicate(timeout=60)
        assert proc.returncode == 0, err


def test_concurrent_process_cold_boot_exactly_once(tmp_path):
    _plant(tmp_path, "routines.json", "dir")
    _plant(tmp_path, "router.db", "dir")
    _plant(tmp_path, "state.json.lock", "dir")
    _run_concurrent_scripts(tmp_path, (
        "import sys\n"
        "from pathlib import Path\n"
        "folder = Path(sys.argv[1])\n"
        "from friday.human.routines import RoutineStore\n"
        "store = RoutineStore(folder)\n"
        "from friday.router.quota import QuotaLedger\n"
        "quota = QuotaLedger(path=folder / 'router.db')\n"
        "quota.close()\n"
        "from friday.atomic_io import interprocess_lock\n"
        "with interprocess_lock(folder / 'state.json',"
        " timeout_s=20):\n"
        "    pass\n"))
    assert len(_quarantined(tmp_path, "routines.json")) == 1
    assert len(_quarantined(tmp_path, "router.db")) == 1
    assert len(_quarantined(tmp_path, "state.json.lock")) == 1
    assert (tmp_path / "router.db").is_file()
    assert not list(tmp_path.glob("router.recovered-*.db"))


# -- routines ------------------------------------------------

@pytest.mark.parametrize("shape", SHAPES)
def test_routines_standalone_wrong_type(tmp_path, shape):
    from friday.human.routines import RoutineStep, RoutineStore
    _plant(tmp_path, "routines.json", shape)
    store = RoutineStore(tmp_path)
    assert "not a regular file" in store.load_error
    assert store.quarantined
    store.record("open thing", "browser",
                 [RoutineStep(action="click", target="x")])
    store = RoutineStore(tmp_path)
    assert store.get("open thing") is not None
    if shape == "linkfile":
        assert (tmp_path / "foreign").read_text(
            encoding="utf-8") == "foreign"


def test_routines_parent_as_file_and_midrun_swap(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    parent = tmp_path / "profile"
    parent.write_bytes(b"orig")
    store = RoutineStore(parent)
    assert store.state_dir_recovered
    store.record("open thing", "browser",
                 [RoutineStep(action="click", target="x")])
    # Mid-run swap to a folder: refresh must not erase
    # the learned routine in memory.
    (parent / "routines.json").unlink()
    (parent / "routines.json").mkdir()
    assert store.get("open thing") is not None
    assert "not a regular file" in store.load_error
    store = RoutineStore(parent)
    assert store.get("open thing") is not None


# -- credentials ---------------------------------------------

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


@pytest.mark.parametrize("shape", SHAPES)
def test_credentials_standalone_wrong_type(tmp_path, shape):
    backend = _Backend()
    index = _plant(tmp_path, "credentials-index.json", shape)
    broker = _broker(backend)
    broker.attach_index(index)
    assert "not a regular file" in broker.last_error
    broker.store("svc.example", "user1", "fake-value-123")
    broker = _broker(backend)
    broker.attach_index(index)
    assert len(broker.handles()) == 1
    if shape == "linkfile":
        assert (tmp_path / "foreign").read_text(
            encoding="utf-8") == "foreign"


def test_credentials_midrun_swap_preserves_handles(tmp_path):
    backend = _Backend()
    index = tmp_path / "credentials-index.json"
    broker = _broker(backend)
    broker.attach_index(index)
    broker.store("svc.example", "user1", "fake-value-123")
    index.unlink()
    index.mkdir()
    # Refresh on read recovers and re-persists memory.
    assert len(broker.handles()) == 1
    assert "not a regular file" in broker.last_error
    broker = _broker(backend)
    broker.attach_index(index)
    assert len(broker.handles()) == 1


# -- ledger / audit ------------------------------------------

@pytest.mark.parametrize("shape", ("dir", "fifo", "linkdir",
                                   "broken"))
def test_task_ledger_standalone_wrong_type(tmp_path, shape):
    from friday.mechanisms import TaskLedger
    path = _plant(tmp_path, "ledger.jsonl", shape)
    ledger = TaskLedger(path)
    assert "not a regular file" in ledger.recovered
    ledger.record("t1", "done")
    assert ledger.verify() is True
    assert TaskLedger(path).verify() is True


def test_task_ledger_anchor_wrong_type_and_pair(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done")
    # Anchor as FIFO: verify/record must not hang.
    anchor = tmp_path / "ledger.jsonl.head.json"
    anchor.unlink()
    if hasattr(os, "mkfifo"):
        os.mkfifo(anchor)
        assert TaskLedger(path).verify() is True
    ledger = TaskLedger(path)
    ledger.record("t2", "done")
    assert ledger.verify() is True
    # Ledger replaced by a folder beside its anchor:
    # the pair quarantines together, appends restart.
    path.unlink()
    path.mkdir()
    ledger = TaskLedger(path)
    assert "head anchor" in ledger.recovered
    ledger.record("t3", "done")
    assert ledger.verify() is True


def test_audit_trail_wrong_type(tmp_path):
    from friday.repair.core import AuditTrail
    path = _plant(tmp_path, "repair-audit.jsonl", "dir")
    trail = AuditTrail(path)
    assert "not a regular file" in trail.recovered
    trail.record("boot")
    assert trail.verify() is True


# -- quota / scheduler DBs -----------------------------------

@pytest.mark.parametrize("shape", ("dir", "fifo", "linkdir",
                                   "broken"))
def test_quota_db_wrong_type_persists(tmp_path, shape):
    from friday.brain.providers import QuotaLedger
    _plant(tmp_path, "brain.db", shape)
    ledger = QuotaLedger(tmp_path)
    assert ledger.quarantined
    ledger.record("local")
    ledger._conn.close()
    ledger = QuotaLedger(tmp_path)
    assert ledger.used_today("local") == 1
    ledger._conn.close()
    assert not list(tmp_path.glob("brain.recovered-*.db"))


def test_db_sidecar_wrong_type_recovers(tmp_path):
    from friday.brain.providers import QuotaLedger
    ledger = QuotaLedger(tmp_path)
    ledger.record("local")
    ledger._conn.close()
    wal = tmp_path / "brain.db-wal"
    if wal.exists():
        wal.unlink()
    wal.mkdir()
    ledger = QuotaLedger(tmp_path)
    assert ledger.used_today("local") == 1
    ledger.record("local")
    assert ledger.used_today("local") == 2
    ledger._conn.close()


def test_scheduler_db_as_dir_job_exactly_once(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    gate = ProfileGate(Profile(
        user_name="T", autonomy_preset="limitless"))
    _plant(tmp_path, "brain.db", "dir")
    now = [1_700_000_000.0]
    ran = []
    sched = Scheduler(
        tmp_path, gate,
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0])
    assert sched.quarantined
    sched.create(Job(goal="once job", kind="once",
                     run_at=now[0] + 60))
    sched.close()
    now[0] += 61
    sched = Scheduler(
        tmp_path, gate,
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0])
    sched.run_due(now[0])
    sched.run_due(now[0] + 1000)
    sched.close()
    sched = Scheduler(
        tmp_path, gate,
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0])
    sched.run_due(now[0] + 2000)
    sched.close()
    assert ran == ["once job"]


# -- toast ----------------------------------------------------

def _toast_lane(path, sent, paused):
    from friday.toast import ToastLane
    return ToastLane(
        enabled_fn=lambda: True,
        paused_fn=lambda: paused[0],
        backend=lambda t, b, a: sent.append((t, b))
        or (True, "submitted ok"),
        queue_path=path)


@pytest.mark.parametrize("shape", ("linkdir", "broken"))
def test_toast_queue_link_recovers(tmp_path, shape):
    queue = _plant(tmp_path, "deferred-toasts.json", shape)
    sent, paused = [], [True]
    lane = _toast_lane(queue, sent, paused)
    assert "quarantined" in lane.persistence_error
    lane.send("Held", "body")
    lane = _toast_lane(queue, sent, paused)
    assert lane.deferred_count == 1
    paused[0] = False
    lane.flush_deferred()
    lane.flush_deferred()
    assert sent == [("Held", "body")]


def test_toast_midrun_swap_preserves_held(tmp_path):
    queue = tmp_path / "deferred-toasts.json"
    sent, paused = [], [True]
    lane = _toast_lane(queue, sent, paused)
    lane.send("Held", "body")
    queue.unlink()
    queue.mkdir()
    lane.send("Held two", "body")
    assert lane.deferred_count == 2
    lane = _toast_lane(queue, sent, paused)
    assert lane.deferred_count == 2
    paused[0] = False
    lane.flush_deferred()
    lane.flush_deferred()
    assert sent == [("Held", "body"), ("Held two", "body")]


# -- kill / pause ---------------------------------------------

@pytest.mark.parametrize("shape", ("dir", "fifo", "linkdir",
                                   "broken"))
def test_kill_marker_wrong_type_explicit_reset(tmp_path, shape):
    from friday.human.executor import KillSwitch
    path = _plant(tmp_path, "kill-switch.state", shape)
    kill = KillSwitch(state_path=path)
    assert kill.tripped is True  # boot fails closed
    assert kill.reset() is True
    assert kill.tripped is False
    assert "quarantined" in kill.last_recovery
    assert KillSwitch(state_path=path).tripped is False
    assert kill.trip() is True
    assert KillSwitch(state_path=path).tripped is True


def test_kill_marker_link_to_file_still_refuses(tmp_path):
    from friday.human.executor import KillSwitch
    path = _plant(tmp_path, "kill-switch.state", "linkfile")
    kill = KillSwitch(state_path=path)
    assert kill.tripped is True
    assert kill.reset() is False
    assert kill.tripped is True
    assert (tmp_path / "foreign").read_text(
        encoding="utf-8") == "foreign"


def test_kill_marker_parent_as_file_fails_closed(tmp_path):
    from friday.human.executor import KillSwitch
    parent = tmp_path / "profile"
    parent.write_bytes(b"orig")
    kill = KillSwitch(state_path=parent / "kill-switch.state")
    assert kill.tripped is True  # inaccessible is not clear
    assert kill.trip() is True
    assert (parent / "kill-switch.state").is_file()
    assert KillSwitch(
        state_path=parent / "kill-switch.state").tripped


# -- panel: pause / inbox / broker / profile ------------------

def _panel(root, **kwargs):
    from friday.api.routes.panel import PanelState
    from friday.profile.store import ProfileStore
    return PanelState(store=ProfileStore(root), **kwargs)


def _saved_panel_root(tmp_path, name="Hal"):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(
        user_name=name, autonomy_preset="limitless"))
    return root, store.profile_dir(name)


def test_panel_kill_pause_dirs_explicit_clear(tmp_path):
    root, folder = _saved_panel_root(tmp_path)
    (folder / "kill-switch.state").mkdir()
    (folder / "pause.state").mkdir()
    panel = _panel(root)
    assert panel.kill.tripped and panel.paused is True
    assert panel.kill.reset() is True
    assert panel.kill.tripped is False
    panel.paused = False
    assert panel.paused is False
    panel.close()
    panel = _panel(root)
    assert panel.kill.tripped is False
    assert panel.paused is False
    panel.close()


def test_panel_inbox_midrun_swap_persists(tmp_path):
    from friday.api.routes.panel import PanelTask
    root, folder = _saved_panel_root(tmp_path)
    panel = _panel(root)
    panel._add_task(PanelTask("t1", "goal", "queued"))
    assert panel.persist_inbox() is True
    inbox = folder / "approvals-tasks.json"
    inbox.unlink()
    inbox.mkdir()
    panel._add_task(PanelTask("t2", "goal two", "queued"))
    assert panel.persist_inbox() is True
    assert any("inbox was not a regular file" in notice
               for notice in panel.degraded_notices)
    panel.close()
    panel = _panel(root)
    assert {"t1", "t2"} <= set(panel.tasks)
    panel.close()


def test_panel_broker_wrong_type_notice(tmp_path):
    root, folder = _saved_panel_root(tmp_path)
    _plant(folder, "credentials-index.json", "linkfile")
    panel = _panel(root)
    assert any("credential index was not a regular file"
               in notice for notice in panel.degraded_notices)
    assert (folder / "foreign").read_text(
        encoding="utf-8") == "foreign"
    panel.close()


def test_profile_toml_as_dir_save_and_pointer_dir(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    store.save(Profile(user_name="Alice"))
    folder = tmp_path / "alice"
    (folder / "profile.toml").unlink()
    (folder / "profile.toml").mkdir()
    store.save(Profile(user_name="Alice"))
    assert store.load("Alice").user_name == "Alice"
    assert _quarantined(folder, "profile.toml")
    pointer = tmp_path / "active-profile.txt"
    if pointer.exists():
        pointer.unlink()
    pointer.mkdir()
    _slug, error = store._read_active_pointer()
    assert "not a regular file" in error
    store.set_active("Alice")
    assert store.active_profile() == "alice"


def test_quarantine_copy_wrong_type_unwedges_stores(tmp_path):
    from friday.atomic_io import quarantine_copy
    path = _plant(tmp_path, "state.json", "dir")
    kept = quarantine_copy(path)
    assert kept is not None
    assert (kept / "keep").read_text(encoding="utf-8") == "keep"
    assert not path.exists()
    # Link to a regular file keeps the linked refusal.
    linked = _plant(tmp_path, "linked.json", "linkfile")
    assert quarantine_copy(linked) is None
    assert linked.is_symlink()


def test_health_and_vault_state_as_dir_persist(tmp_path):
    from friday.router.quota import HealthStore
    health_path = _plant(tmp_path, "router-health.json", "dir")
    health = HealthStore(state_path=health_path)
    health.observe("prov", "model", ok=False,
                   latency_s=0.1, error_kind="key_invalid")
    assert health_path.is_file()
    health = HealthStore(state_path=health_path)
    assert health.breaker("prov", "model").disabled_reason


def test_unknown_ui_cache_as_dir_recovers(tmp_path):
    from friday.human.unknown_ui import UnknownUiHook
    cache = _plant(tmp_path, "unknown-ui-cache.json", "dir")
    hook = UnknownUiHook(cache_path=cache)
    assert hook._quarantine_failed is False
    hook._save()
    assert cache.is_file()


def test_daemon_heartbeat_as_dir_recovers(tmp_path):
    from friday.daemon.core import (
        JarvisDaemon, _atomic_write_json)
    heartbeat = _plant(tmp_path, "heartbeat.json", "dir")
    _atomic_write_json(heartbeat, {"state": "running"})
    assert JarvisDaemon.read_heartbeat(tmp_path) == {
        "state": "running"}
    assert _quarantined(tmp_path, "heartbeat.json")


def test_lock_leaf_stale_claim_stolen(tmp_path):
    import time as _time
    from friday.atomic_io import interprocess_lock
    _plant(tmp_path, "state.json.lock", "dir")
    claim = tmp_path / "state.json.lock.recover-claim"
    claim.mkdir()
    old = _time.time() - 3600
    os.utime(claim, (old, old))
    with interprocess_lock(tmp_path / "state.json",
                           timeout_s=5):
        pass
    assert (tmp_path / "state.json.lock").is_file()


def test_kill_reset_concurrent_exactly_once(tmp_path):
    from friday.human.executor import KillSwitch
    path = _plant(tmp_path, "kill-switch.state", "dir")
    results = []

    def run():
        results.append(
            KillSwitch(state_path=path).reset())

    threads = [threading.Thread(target=run)
               for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert results == [True] * 6
    assert len(_quarantined(
        tmp_path, "kill-switch.state")) == 1
    assert KillSwitch(state_path=path).tripped is False


# -- backup / restore -----------------------------------------

def _profile_folder(tmp_path):
    folder = tmp_path / "prof"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        '[identity]\nuser_name = "T"\n', encoding="utf-8")
    (folder / "notes.txt").write_text("hello", encoding="utf-8")
    return folder


def test_backup_concurrent_no_overwrite_exactly_once(tmp_path):
    from friday.hardening.core import backup_profile
    folder = _profile_folder(tmp_path)
    dest = tmp_path / "backup.zip"
    barrier = threading.Barrier(4)
    outcomes = []

    def run():
        barrier.wait(timeout=10)
        try:
            backup_profile(folder, dest)
            outcomes.append("ok")
        except FileExistsError:
            outcomes.append("exists")

    threads = [threading.Thread(target=run)
               for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["exists"] * 3 + ["ok"]
    from friday.hardening.core import restore_profile
    result = restore_profile(dest, tmp_path / "root")
    assert result["folder"] == "t"


def test_backup_dest_parent_as_file_refuses(tmp_path):
    from friday.hardening.core import backup_profile
    folder = _profile_folder(tmp_path)
    blocker = tmp_path / "afile"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not usable"):
        backup_profile(folder, blocker / "backup.zip")
    assert blocker.read_text(encoding="utf-8") == "x"


def test_restore_concurrent_rename_both_land(tmp_path):
    from friday.hardening.core import (
        backup_profile, restore_profile)
    folder = _profile_folder(tmp_path)
    dest = tmp_path / "backup.zip"
    backup_profile(folder, dest)
    root = tmp_path / "root"
    restore_profile(dest, root)
    barrier = threading.Barrier(3)
    folders, errors = [], []

    def run():
        barrier.wait(timeout=10)
        try:
            folders.append(restore_profile(
                dest, root, on_collision="rename")["folder"])
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run)
               for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors
    assert len(set(folders)) == 3
    for name in folders:
        assert (root / name / "notes.txt").read_text(
            encoding="utf-8") == "hello"


def test_panel_boots_and_restarts_with_every_state_file_a_folder_link(tmp_path, monkeypatch):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name="Hal", autonomy_preset="limitless"))
    folder = store.profile_dir("Hal")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for name in ("routines.json", "credentials-index.json",
                 "approvals-tasks.json", "router.db", "task-ledger.jsonl",
                 "deferred-toasts.json", "router-health.json",
                 "provider-status.json", "unknown-ui-cache.json", "brain.db"):
        path = folder / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()
        path.symlink_to(elsewhere, target_is_directory=True)
    from friday.api.routes.panel import PanelState, PanelTask
    panel = PanelState(store=ProfileStore(root))
    assert any("quarantined" in note for note in panel.degraded_notices)
    panel._add_task(PanelTask("t1", "goal", "queued"))
    assert panel.persist_inbox() is True
    panel.task_ledger.record("t1", "done")
    panel.close()
    panel = PanelState(store=ProfileStore(root))
    assert sorted(panel.tasks) == ["t1"]
    assert panel.task_ledger.verify() is True
    assert list(elsewhere.iterdir()) == []  # link targets never touched
    panel.close()

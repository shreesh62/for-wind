"""prod19-a holdouts: boot/state beyond prod18-a.

Unseen shapes, reproduced first on dfae4a37, final end
states only:

(1) profile_dir-as-file raw error residual: an explicit
    profile folder, the profiles root, or a state
    subfolder (memory/models/repair) standing as a
    regular file/FIFO after a torn restore bricked
    panel boot / store construction with a raw
    FileExists/NotADirectory and no degraded notice.
(2) The mirror shape: a directory/FIFO where a state
    file belongs (deferred toast queue, routines,
    credentials index, approvals inbox, task ledger,
    quota DB, lock sidecars) read as "absent", so boot
    was silent and every persist failed against the
    wrong type forever. Safety markers are the
    exception: kill/pause wrong-type must fail closed,
    never be swept into a silent un-kill/un-pause.
(3) Recovery must preserve the blocker's bytes,
    happen exactly once under concurrent boot, and
    leave scheduler/toast/memory state durable across
    restart afterwards.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import os
import shutil

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _gate():
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    return ProfileGate(Profile(
        user_name="T", autonomy_preset="limitless"))


def _quarantined(folder, name):
    return sorted(folder.glob(name + ".corrupt-*"))


def test_ensure_state_dir_file_fifo_hardlink(tmp_path):
    from friday.atomic_io import ensure_state_dir
    target = tmp_path / "state"
    target.write_bytes(b"orig-bytes")
    recovered = ensure_state_dir(target)
    assert target.is_dir()
    assert recovered[0][1].read_bytes() == b"orig-bytes"
    assert ensure_state_dir(target) == []
    if hasattr(os, "mkfifo"):
        fifo = tmp_path / "fifo-state"
        os.mkfifo(fifo)
        recovered = ensure_state_dir(fifo)
        assert fifo.is_dir() and recovered
    other = tmp_path / "other-name"
    other.write_bytes(b"linked-data")
    linked = tmp_path / "linked-state"
    os.link(other, linked)
    recovered = ensure_state_dir(linked)
    assert linked.is_dir()
    assert recovered == [(linked, None)]
    assert other.read_bytes() == b"linked-data"


def test_ensure_state_dir_symlinks(tmp_path):
    from friday.atomic_io import ensure_state_dir
    probe = tmp_path / "probe-target"
    probe.write_bytes(b"x")
    try:
        (tmp_path / "probe-link").symlink_to(probe)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    victim = tmp_path / "victim"
    victim.write_bytes(b"do-not-touch")
    link = tmp_path / "link-state"
    link.symlink_to(victim)
    recovered = ensure_state_dir(link)
    assert link.is_dir() and not link.is_symlink()
    assert recovered and recovered[0][1].is_symlink()
    assert victim.read_bytes() == b"do-not-touch"
    real = tmp_path / "real"
    real.mkdir()
    dir_link = tmp_path / "dir-link"
    dir_link.symlink_to(real, target_is_directory=True)
    assert ensure_state_dir(dir_link) == []
    assert dir_link.is_symlink()


def test_ensure_state_dir_concurrent_exactly_once(tmp_path):
    import threading
    from friday.atomic_io import ensure_state_dir
    target = tmp_path / "state"
    target.write_bytes(b"orig")
    results, errors = [], []

    def run():
        try:
            results.append(ensure_state_dir(target))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run)
               for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors
    assert target.is_dir()
    assert sum(len(r) for r in results) == 1
    assert len(_quarantined(tmp_path, "state")) == 1


def test_scheduler_profile_dir_as_file_exactly_once(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    state = tmp_path / "state"
    state.write_bytes(b"orig")
    now = [1_700_000_000.0]
    ran = []
    sched = Scheduler(
        state, _gate(),
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0])
    assert sched.state_dir_recovered
    sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    sched.close()
    now[0] += 61
    sched = Scheduler(
        state, _gate(),
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0])
    sched.run_due(now[0])
    sched.run_due(now[0] + 1000)
    assert ran == ["once job"]
    sched.close()
    assert _quarantined(tmp_path, "state")[0] \
        .read_bytes() == b"orig"


def test_memory_subfolder_as_file_survives_restart(tmp_path):
    from friday.brain.memory import ProfileMemory
    (tmp_path / "memory").write_bytes(b"orig")
    memory = ProfileMemory(tmp_path)
    assert memory.state_dir_recovered
    memory.add_fact("favourite colour is teal")
    memory.close()
    memory = ProfileMemory(tmp_path)
    hits = memory.search("teal")
    assert hits and "teal" in str(hits)
    memory.close()
    assert _quarantined(tmp_path, "memory")[0] \
        .read_bytes() == b"orig"


def test_other_stores_profile_dir_as_file(tmp_path):
    from friday.cloudqueue import LocalQueue
    from friday.memory_brain import MemoryBrain
    from friday.memory_import import (
        MemoryImportStore, PeopleKnowledge)
    for index, cls in enumerate((
            LocalQueue, MemoryBrain, MemoryImportStore,
            PeopleKnowledge)):
        state = tmp_path / f"state{index}"
        state.write_bytes(b"orig")
        store = cls(state)
        assert state.is_dir()
        assert store.state_dir_recovered
        close = getattr(store, "close", None)
        if callable(close):
            close()


def test_profile_store_save_folder_and_memory_as_file(
        tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    (tmp_path / "alice").write_bytes(b"orig-folder")
    store.save(Profile(user_name="Alice"))
    assert store.load("Alice").user_name == "Alice"
    assert store.state_dir_recovered
    folder = tmp_path / "alice"
    shutil.rmtree(folder / "memory")
    (folder / "memory").write_bytes(b"orig-memory")
    store.save(Profile(user_name="Alice"))
    assert (folder / "memory").is_dir()
    assert _quarantined(folder, "memory")[0] \
        .read_bytes() == b"orig-memory"


def _toast_lane(path, sent, paused):
    from friday.toast import ToastLane
    return ToastLane(
        enabled_fn=lambda: True,
        paused_fn=lambda: paused[0],
        backend=lambda t, b, a: sent.append((t, b))
        or (True, "submitted ok"),
        queue_path=path)


def test_toast_queue_as_dir_recovers_and_persists(tmp_path):
    queue = tmp_path / "deferred-toasts.json"
    queue.mkdir()
    (queue / "keep").write_text("k", encoding="utf-8")
    sent, paused = [], [True]
    lane = _toast_lane(queue, sent, paused)
    assert "quarantined" in lane.persistence_error
    kept = _quarantined(tmp_path, "deferred-toasts.json")
    assert (kept[0] / "keep").read_text(
        encoding="utf-8") == "k"
    lane.send("Held", "body")
    assert lane.deferred_count == 1
    assert queue.is_file()
    lane = _toast_lane(queue, sent, paused)
    assert lane.deferred_count == 1
    paused[0] = False
    lane.flush_deferred()
    lane.flush_deferred()
    assert sent == [("Held", "body")]


def test_toast_queue_parent_as_file_recovers(tmp_path):
    parent = tmp_path / "profile"
    parent.write_bytes(b"orig")
    sent, paused = [], [True]
    lane = _toast_lane(parent / "q.json", sent, paused)
    assert lane.state_dir_recovered
    lane.send("Held", "body")
    assert (parent / "q.json").is_file()
    lane = _toast_lane(parent / "q.json", sent, paused)
    assert lane.deferred_count == 1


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


def test_panel_explicit_profile_folder_as_file(tmp_path):
    from friday.profile.model import Profile
    root = tmp_path / "profiles"
    root.mkdir()
    (root / "alice").write_bytes(b"orig")
    panel = _panel(
        root, profile=Profile(user_name="Alice"))
    assert panel.profile_dir == root / "alice"
    assert panel.profile_dir.is_dir()
    assert any("alice was not a folder" in notice
               for notice in panel.degraded_notices)
    assert _quarantined(root, "alice")[0] \
        .read_bytes() == b"orig"
    panel.close()


def test_panel_profiles_root_as_file(tmp_path):
    root = tmp_path / "profiles"
    root.write_bytes(b"orig-root")
    panel = _panel(root)
    assert root.is_dir()
    assert panel.profile_dir.is_dir()
    assert any("was not a folder" in notice
               for notice in panel.degraded_notices)
    assert _quarantined(tmp_path, "profiles")[0] \
        .read_bytes() == b"orig-root"
    panel.close()
    panel = _panel(root)
    assert not any("was not a folder" in notice
                   for notice in panel.degraded_notices)
    panel.close()


def test_panel_wrong_type_state_sweep(tmp_path):
    root, folder = _saved_panel_root(tmp_path)
    shutil.rmtree(folder / "memory")
    (folder / "memory").write_bytes(b"orig-memory")
    (folder / "models").write_bytes(b"orig-models")
    for name in ("routines.json", "credentials-index.json",
                 "approvals-tasks.json", "task-ledger.jsonl",
                 "router.db", "deferred-toasts.json.lock"):
        (folder / name).mkdir()
        (folder / name / "keep").write_text(
            "k", encoding="utf-8")
    panel = _panel(root)
    notices = " ".join(panel.degraded_notices)
    for name in ("memory", "models", "routines.json",
                 "credentials-index.json",
                 "approvals-tasks.json",
                 "task-ledger.jsonl", "router.db"):
        assert name in notices
        assert _quarantined(folder, name)
    assert (folder / "memory").is_dir()
    assert (folder / "models").is_dir()
    panel.close()
    panel = _panel(root)
    assert not any("was not a" in notice
                   for notice in panel.degraded_notices)
    panel.close()


def test_panel_kill_pause_markers_as_dirs_fail_closed(
        tmp_path):
    root, folder = _saved_panel_root(tmp_path)
    (folder / "kill-switch.state").mkdir()
    (folder / "pause.state").mkdir()
    panel = _panel(root)
    assert (folder / "kill-switch.state").is_dir()
    assert (folder / "pause.state").is_dir()
    assert panel.kill.tripped
    assert panel.paused is True
    notices = " ".join(panel.degraded_notices)
    assert "staying killed" in notices
    assert "staying paused" in notices
    panel.close()


def test_panel_recovered_folder_as_file(tmp_path):
    root, folder = _saved_panel_root(tmp_path, name="Bob")
    shutil.rmtree(folder)
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        folder.symlink_to(
            outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    from friday.profile.store import ProfileStore
    hashed = ProfileStore(root)._collision_dir("Bob")
    hashed.symlink_to(outside, target_is_directory=True)
    (root / "recovered-profile").write_bytes(b"orig")
    from friday.profile.model import Profile
    panel = _panel(
        root, profile=Profile(user_name="Bob"))
    assert panel.profile_dir == root / "recovered-profile"
    assert panel.profile_dir.is_dir()
    assert not list(outside.iterdir())
    assert _quarantined(root, "recovered-profile")[0] \
        .read_bytes() == b"orig"
    panel.close()

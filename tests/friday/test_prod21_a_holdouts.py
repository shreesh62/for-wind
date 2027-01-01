"""prod21-a holdouts: boot/state beyond prod20-a.

Prod20 covered wrong-type state files. Unseen shapes
reproduced first on 3ffb0256, final end states only:

(1) Valid state saved by a Windows editor (UTF-8 BOM,
    UTF-16LE/BE, UTF-32, BOM-less UTF-16) read as corrupt
    everywhere: routines/toasts/credential handles/inbox
    tasks/memory quarantined and lost, breaker state
    silently reset, profile.toml/pointer rejected, and
    the task ledger/audit chain verify() False with every
    append refusing "tail is corrupt" and no boot notice.
(2) Exact duplicate rows (restore/merge artefacts) in
    the inbox / credential index failed the whole load
    closed, losing every task/handle; conflicting id
    reuse must still fail closed.
(3) Scheduler rows that never compare due stranded
    silently forever: inf/huge next_run, implausible
    retry_after (clock skew), recurring next_run years
    out, and unknown/legacy statuses invisible to list.
(4) A truncated ledger anchor / zeroed chain booted
    with no degraded notice while appends refused.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets (fake credential value only).
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _reencode(path, shape):
    text = path.read_text(encoding="utf-8")
    if shape == "bom":
        path.write_bytes(b"\xef\xbb\xbf" + text.encode())
    elif shape == "utf16":
        path.write_bytes(text.encode("utf-16"))
    elif shape == "utf16be":
        path.write_bytes(text.encode("utf-16-be"))
    elif shape == "utf16le-nobom":
        path.write_bytes(text.encode("utf-16-le"))
    elif shape == "utf32":
        path.write_bytes(text.encode("utf-32"))
    else:  # pragma: no cover
        raise AssertionError(shape)


SHAPES = ("bom", "utf16", "utf16be", "utf16le-nobom",
          "utf32")


def test_decode_state_text_shapes_and_corrupt():
    from friday.bounded_io import decode_state_text
    for shape in SHAPES:
        raw = {"bom": b"\xef\xbb\xbf{}",
               "utf16": "{}".encode("utf-16"),
               "utf16be": "{}".encode("utf-16-be"),
               "utf16le-nobom": "{}".encode("utf-16-le"),
               "utf32": "{}".encode("utf-32")}[shape]
        assert decode_state_text(raw) == "{}"
    assert decode_state_text(b"plain") == "plain"
    with pytest.raises(UnicodeDecodeError):
        decode_state_text(b"\xff\x00\xfe binary \x80\x81")


@pytest.mark.parametrize("shape", SHAPES)
def test_routines_editor_encoding_survives(tmp_path, shape):
    from friday.human.routines import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    store.record("open thing", "browser",
                 [RoutineStep(action="click", target="x")])
    _reencode(tmp_path / "routines.json", shape)
    store = RoutineStore(tmp_path)
    assert store.get("open thing") is not None
    assert not store.quarantined
    store.record("second", "browser",
                 [RoutineStep(action="click", target="y")])
    assert RoutineStore(tmp_path).get("second") is not None


@pytest.mark.parametrize("shape", SHAPES)
def test_toast_editor_encoding_exactly_once(tmp_path, shape):
    from friday.toast import ToastLane
    queue = tmp_path / "deferred-toasts.json"
    sent, paused = [], [True]

    def lane():
        return ToastLane(
            enabled_fn=lambda: True,
            paused_fn=lambda: paused[0],
            backend=lambda t, b, a: sent.append((t, b))
            or (True, "ok"), queue_path=queue)

    lane().send("Held", "body")
    _reencode(queue, shape)
    held = lane()
    assert held.deferred_count == 1
    assert "corrupt" not in held.persistence_error
    paused[0] = False
    held.flush_deferred()
    held.flush_deferred()
    assert sent == [("Held", "body")]


class _Backend:
    def __init__(self):
        self.values = {}

    def get(self, key, username):
        return self.values.get((key, username))

    def set(self, key, username, value):
        self.values[(key, username)] = value

    def delete(self, key, username):
        self.values.pop((key, username), None)


def _broker(backend, index):
    from friday.profile.credentials import CredentialBroker
    from friday.profile.model import Profile
    broker = CredentialBroker(
        Profile(user_name="T"), backend=backend)
    broker.attach_index(index)
    return broker


@pytest.mark.parametrize("shape", SHAPES)
def test_credentials_editor_encoding(tmp_path, shape):
    backend = _Backend()
    index = tmp_path / "credentials-index.json"
    _broker(backend, index).store(
        "svc.example", "user1", "fake-value-123")
    _reencode(index, shape)
    broker = _broker(backend, index)
    assert len(broker.handles()) == 1
    assert "unreadable" not in broker.last_error


def test_credentials_exact_duplicate_merges_conflict_refuses(
        tmp_path):
    backend = _Backend()
    index = tmp_path / "credentials-index.json"
    _broker(backend, index).store(
        "svc.example", "user1", "fake-value-123")
    data = json.loads(index.read_text(encoding="utf-8"))
    data["handles"] *= 3
    index.write_text(json.dumps(data), encoding="utf-8")
    broker = _broker(backend, index)
    assert len(broker.handles()) == 1
    assert "duplicate" in broker.last_error
    # Conflicting reuse of the same id still fails closed.
    data["handles"][1] = dict(
        data["handles"][1], service="other.example")
    index.write_text(json.dumps(data), encoding="utf-8")
    broker = _broker(backend, index)
    assert len(broker.handles()) == 0
    assert "unreadable" in broker.last_error


@pytest.mark.parametrize("shape", SHAPES)
def test_ledger_editor_encoding_chain_extends(tmp_path, shape):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done")
    _reencode(path, shape)
    ledger = TaskLedger(path)
    assert "non-UTF-8" in ledger.recovered
    assert ledger.verify() is True
    ledger.record("t2", "done")
    assert TaskLedger(path).verify() is True
    # Converted exactly once: no notice on the next boot.
    assert "non-UTF-8" not in TaskLedger(path).recovered


@pytest.mark.parametrize("shape", ("bom", "utf16"))
def test_audit_and_anchor_editor_encoding(tmp_path, shape):
    from friday.repair.core import AuditTrail
    path = tmp_path / "repair-audit.jsonl"
    trail = AuditTrail(path)
    trail.record("boot")
    _reencode(path, shape)
    _reencode(tmp_path / "repair-audit.jsonl.head.json",
              shape)
    trail = AuditTrail(path)
    assert trail.verify() is True
    trail.record("again")
    assert AuditTrail(path).verify() is True


def test_ledger_corrupt_anchor_and_zeroed_chain_notice(
        tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    TaskLedger(path).record("t1", "done")
    anchor = tmp_path / "ledger.jsonl.head.json"
    anchor.write_bytes(anchor.read_bytes()[:5])
    ledger = TaskLedger(path)
    assert "head anchor is corrupt" in ledger.recovered
    with pytest.raises(ValueError):
        ledger.record("t2", "done")
    # Zeroed chain beside a valid anchor: same honesty.
    path2 = tmp_path / "other.jsonl"
    TaskLedger(path2).record("t1", "done")
    path2.write_bytes(b"")
    ledger = TaskLedger(path2)
    assert "empty beside its head anchor" in ledger.recovered
    assert ledger.verify() is False


@pytest.mark.parametrize("shape", SHAPES)
def test_profile_and_pointer_editor_encoding(tmp_path, shape):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    store.save(Profile(user_name="Alice"))
    _reencode(tmp_path / "alice" / "profile.toml", shape)
    assert store.load("Alice").user_name == "Alice"
    pointer = tmp_path / "active-profile.txt"
    store.set_active("Alice")
    _reencode(pointer, shape)
    assert store.active_profile() == "alice"


@pytest.mark.parametrize("shape", ("bom", "utf16"))
def test_memory_and_health_editor_encoding(tmp_path, shape):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    store = JSONFileStore(str(path))
    store.store(MemoryEntry(
        content="hello memory", tier=MemoryTier.SEMANTIC))
    _reencode(path, shape)
    store = JSONFileStore(str(path))
    assert store.count() == 1
    assert [e.content for e in store.list_recent(5)] == [
        "hello memory"]

    from friday.router.quota import HealthStore
    health_path = tmp_path / "router-health.json"
    HealthStore(state_path=health_path).observe(
        "prov", "model", ok=False, latency_s=0.1,
        error_kind="key_invalid")
    _reencode(health_path, shape)
    health = HealthStore(state_path=health_path)
    assert health.breaker("prov", "model").disabled_reason


def _saved_panel_root(tmp_path, name="Hal"):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(
        user_name=name, autonomy_preset="limitless"))
    return root, store.profile_dir(name)


def _panel(root):
    from friday.api.routes.panel import PanelState
    from friday.profile.store import ProfileStore
    return PanelState(store=ProfileStore(root))


@pytest.mark.parametrize("shape", ("bom", "utf16"))
def test_panel_boots_editor_encoded_state(tmp_path, shape):
    from friday.api.routes.panel import PanelTask
    root, folder = _saved_panel_root(tmp_path)
    panel = _panel(root)
    panel._add_task(PanelTask("t1", "goal one", "queued"))
    assert panel.persist_inbox() is True
    panel.task_ledger.record("t1", "done")
    panel.close()
    for name in ("approvals-tasks.json", "task-ledger.jsonl",
                 "task-ledger.jsonl.head.json"):
        _reencode(folder / name, shape)
    panel = _panel(root)
    assert sorted(panel.tasks) == ["t1"]
    assert panel.task_ledger.verify() is True
    assert not any("unreadable" in note
                   for note in panel.degraded_notices)
    panel._add_task(PanelTask("t2", "goal two", "queued"))
    assert panel.persist_inbox() is True
    panel.task_ledger.record("t2", "done")
    panel.close()
    panel = _panel(root)
    assert sorted(panel.tasks) == ["t1", "t2"]
    assert panel.task_ledger.verify() is True
    panel.close()


def test_panel_inbox_exact_duplicates_merge(tmp_path):
    from friday.api.routes.panel import PanelTask
    root, folder = _saved_panel_root(tmp_path)
    panel = _panel(root)
    panel._add_task(PanelTask("t1", "goal one", "queued"))
    assert panel.persist_inbox() is True
    panel.close()
    inbox = folder / "approvals-tasks.json"
    data = json.loads(inbox.read_text(encoding="utf-8"))
    data["tasks"] *= 3
    inbox.write_text(json.dumps(data), encoding="utf-8")
    panel = _panel(root)
    assert sorted(panel.tasks) == ["t1"]
    assert any("duplicate rows" in note
               for note in panel.degraded_notices)
    panel.close()
    # Conflicting duplicate id still fails closed.
    data["tasks"][1] = dict(data["tasks"][1], goal="other")
    inbox.write_text(json.dumps(data), encoding="utf-8")
    panel = _panel(root)
    assert panel.tasks == {}
    assert any("unreadable" in note
               for note in panel.degraded_notices)
    panel.close()


def test_panel_corrupt_ledger_anchor_boot_notice(tmp_path):
    root, folder = _saved_panel_root(tmp_path)
    panel = _panel(root)
    panel.task_ledger.record("t1", "done")
    panel.close()
    anchor = folder / "task-ledger.jsonl.head.json"
    anchor.write_bytes(anchor.read_bytes()[:5])
    panel = _panel(root)
    assert any("head anchor is corrupt" in note
               for note in panel.degraded_notices)
    panel.close()


# -- scheduler stranded rows ---------------------------------

def _scheduler(tmp_path, now, ran):
    from friday.brain.scheduler import Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    gate = ProfileGate(Profile(
        user_name="T", autonomy_preset="limitless"))
    return Scheduler(
        tmp_path, gate,
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0])


def _edit_jobs(tmp_path, sql, params=()):
    con = sqlite3.connect(tmp_path / "brain.db")
    con.execute(sql, params)
    con.commit()
    con.close()


def _notifications(tmp_path):
    con = sqlite3.connect(tmp_path / "brain.db")
    rows = con.execute(
        "SELECT title FROM notifications").fetchall()
    con.close()
    return [row[0] for row in rows]


@pytest.mark.parametrize("sql", (
    "UPDATE jobs SET next_run=9e999",
    "UPDATE jobs SET next_run=1e18",
    "UPDATE jobs SET status='banana'",
    "UPDATE jobs SET status='running',"
    " claim_until=2015360000, claim_token='x'",
    "UPDATE jobs SET status=NULL",
))
def test_scheduler_stranded_row_quarantined_once(
        tmp_path, sql):
    from friday.brain.scheduler import Job
    now, ran = [1_700_000_000.0], []
    sched = _scheduler(tmp_path, now, ran)
    sched.create(Job(goal="once", kind="once",
                     run_at=now[0] + 60))
    sched.close()
    _edit_jobs(tmp_path, sql)
    now[0] += 61
    sched = _scheduler(tmp_path, now, ran)
    results = sched.run_due(now[0])
    assert ran == []
    assert [r["status"] for r in results] == ["invalid"]
    assert len(_notifications(tmp_path)) == 1
    # Exactly once: the next tick is quiet.
    assert sched.run_due(now[0] + 1000) == []
    assert len(_notifications(tmp_path)) == 1
    sched.close()


def test_scheduler_recurring_far_future_quarantined(
        tmp_path):
    from friday.brain.scheduler import Job
    now, ran = [1_700_000_000.0], []
    sched = _scheduler(tmp_path, now, ran)
    sched.create(Job(goal="iv", kind="interval",
                     interval_seconds=3600,
                     run_at=now[0] + 3600))
    sched.create(Job(goal="far once", kind="once",
                     run_at=now[0] + 10 * 365 * 86400))
    sched.close()
    _edit_jobs(
        tmp_path,
        "UPDATE jobs SET next_run=? WHERE goal='iv'",
        (now[0] + 10 * 365 * 86400,))
    sched = _scheduler(tmp_path, now, ran)
    results = sched.run_due(now[0])
    assert ran == []
    assert [r["status"] for r in results] == ["invalid"]
    # The legitimate far-future once job is untouched.
    assert [j.goal for j in sched.list()] == ["far once"]
    sched.close()


def test_scheduler_absurd_retry_after_runs_once(tmp_path):
    from friday.brain.scheduler import Job
    now, ran = [1_700_000_000.0], []
    sched = _scheduler(tmp_path, now, ran)
    sched.create(Job(goal="once", kind="once",
                     run_at=now[0] + 60))
    sched.close()
    _edit_jobs(
        tmp_path, "UPDATE jobs SET retry_after=?",
        (now[0] + 10 * 365 * 86400,))
    now[0] += 61
    sched = _scheduler(tmp_path, now, ran)
    results = sched.run_due(now[0])
    assert ran == ["once"]
    assert results[0]["status"] == "done"
    assert any("backoff reset" in title
               for title in _notifications(tmp_path))
    assert sched.run_due(now[0] + 1000) == []
    assert ran == ["once"]
    sched.close()


def test_scheduler_plausible_retry_after_still_waits(tmp_path):
    from friday.brain.scheduler import Job
    now, ran = [1_700_000_000.0], []
    sched = _scheduler(tmp_path, now, ran)
    sched.create(Job(goal="once", kind="once",
                     run_at=now[0] + 60))
    sched.close()
    _edit_jobs(
        tmp_path, "UPDATE jobs SET retry_after=?",
        (now[0] + 3600,))
    now[0] += 61
    sched = _scheduler(tmp_path, now, ran)
    assert sched.run_due(now[0]) == []
    assert ran == []
    now[0] += 3600
    sched.run_due(now[0])
    assert ran == ["once"]
    sched.close()


# -- concurrent writers / second instance --------------------

def test_concurrent_process_writers_exactly_once(tmp_path):
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ, PYTHONPATH=str(root),
               JARVIS_DRY_RUN="1")
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "d, i = Path(sys.argv[1]), sys.argv[2]\n"
        "from friday.toast import ToastLane\n"
        "ToastLane(enabled_fn=lambda: True,"
        " paused_fn=lambda: True,"
        " backend=lambda t, b, a: (True, 'ok'),"
        " queue_path=d / 'q.json').send(f'T{i}', 'body')\n"
        "from friday.human.routines import"
        " RoutineStep, RoutineStore\n"
        "RoutineStore(d).record(f'goal {i}', 'browser',"
        " [RoutineStep(action='click', target='x')])\n"
        "from friday.mechanisms import TaskLedger\n"
        "TaskLedger(d / 'ledger.jsonl').record(f't{i}',"
        " 'done')\n")
    procs = [subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path), str(i)],
        cwd=root, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace")
        for i in range(6)]
    for proc in procs:
        _out, err = proc.communicate(timeout=60)
        assert proc.returncode == 0, err
    from friday.human.routines import RoutineStore
    from friday.mechanisms import TaskLedger
    from friday.toast import ToastLane
    sent = []
    lane = ToastLane(
        enabled_fn=lambda: True, paused_fn=lambda: False,
        backend=lambda t, b, a: sent.append(t) or (True, "ok"),
        queue_path=tmp_path / "q.json")
    assert lane.deferred_count == 6
    lane.flush_deferred()
    assert sorted(sent) == [f"T{i}" for i in range(6)]
    store = RoutineStore(tmp_path)
    assert all(store.get(f"goal {i}") is not None
               for i in range(6))
    ledger = TaskLedger(tmp_path / "ledger.jsonl")
    assert ledger.verify() is True
    assert len((tmp_path / "ledger.jsonl")
               .read_text(encoding="utf-8")
               .splitlines()) == 6


def test_second_instance_lock_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.setenv(
        "JARVIS_PROFILES_ROOT", str(tmp_path / "profiles"))
    from friday.api.server import _acquire_instance_lock
    lock, error, _notices = _acquire_instance_lock()
    assert lock is not None and not error
    try:
        lock2, error2, _n = _acquire_instance_lock()
        assert lock2 is None and error2
    finally:
        lock.release()
    lock3, error3, _n = _acquire_instance_lock()
    assert lock3 is not None and not error3
    lock3.release()


def test_port_conflict_refusal_message_and_probe(tmp_path):
    import socket
    from friday.api.server import main
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("JARVIS_HOST", "127.0.0.1")
            mp.setenv("JARVIS_PORT", str(port))
            assert main([]) == 2
    finally:
        sock.close()


def test_backup_restore_editor_encoded_profile(tmp_path):
    from friday.hardening.core import (
        backup_profile, restore_profile)
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name="Hal"))
    folder = store.profile_dir("Hal")
    _reencode(folder / "profile.toml", "utf16")
    (folder / "notes.txt").write_text(
        "hello", encoding="utf-8")
    dest = tmp_path / "backup.zip"
    result = backup_profile(folder, dest)
    assert result["profile_name"] == "Hal"
    assert result["warnings"] == []
    restored = restore_profile(dest, tmp_path / "root2")
    store2 = ProfileStore(tmp_path / "root2")
    assert store2.load("Hal").user_name == "Hal"
    assert (tmp_path / "root2" / restored["folder"]
            / "notes.txt").read_text(
                encoding="utf-8") == "hello"

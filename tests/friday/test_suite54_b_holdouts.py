"""Suite54 lane B holdouts: dead-private hygiene x2.

PanelState._merge_disk_inbox_locked was orphaned by
run60-b, which split it into _read_disk_inbox (outside
_inbox_lock) + _merge_parsed_disk_inbox_locked (under
it) for persist_inbox; the read+merge wrapper kept "for
direct callers" had none. Scheduler._standing_lease was
orphaned by prod17-a, which replaced its callers with
_attempt_evidence (standing lease + attempt_key pair).
Both removed cleanly, no fake callers; these pin the
live end states that carried their behaviour.

Synthetic tmp data only; voice off, T21 gated, PC and
master untouched.
"""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)


# ------------------------------------------------ panel inbox merge

def _panel(tmp_path, disk):
    from friday.api.routes.panel import PanelState
    panel = object.__new__(PanelState)
    panel.profile_dir = tmp_path
    panel._inbox_lock = threading.RLock()
    panel.approvals = {}
    panel.tasks = {}
    panel._inbox_quarantine_failed = False
    panel._inbox_persist_error = ""
    (tmp_path / "approvals-tasks.json").write_text(
        disk if isinstance(disk, str) else json.dumps(disk),
        encoding="utf-8")
    return panel


def test_persist_merges_disk_decided_and_disk_only(tmp_path):
    panel = _panel(tmp_path, {
        "approvals": [{"id": "a-disk", "status": "approved",
                       "created_at": 1}],
        "tasks": [{"id": "t1", "status": "done",
                   "result": "peer finished",
                   "created_at": 1}]})
    task = SimpleNamespace(
        id="t1", status="running", result="",
        to_dict=lambda: {"id": "t1", "status": "running",
                         "created_at": 1})
    panel.tasks = {"t1": task}
    assert panel.persist_inbox() is True
    # Disk terminal outcome wins over stale live memory,
    # in memory and in the written payload; the disk-only
    # approval the stale instance never saw survives.
    assert task.status == "done"
    assert task.result == "peer finished"
    data = json.loads((tmp_path / "approvals-tasks.json")
                      .read_text(encoding="utf-8"))
    assert {a["id"]: a["status"]
            for a in data["approvals"]} == {"a-disk": "approved"}
    assert {t["id"]: t["status"]
            for t in data["tasks"]} == {"t1": "done"}


def test_persist_corrupt_disk_inbox_fails_closed(tmp_path):
    panel = _panel(tmp_path, "{not json")
    assert panel.persist_inbox() is False
    # The only copy of on-disk state is never overwritten.
    assert (tmp_path / "approvals-tasks.json").read_text(
        encoding="utf-8") == "{not json"


# ------------------------------------------------ scheduler lease

def _scheduler(root, now, ran):
    from friday.brain.scheduler import Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    profile = Profile(user_name="T",
                      autonomy_preset="limitless")
    return Scheduler(
        root, ProfileGate(profile),
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0], claim_lease_seconds=10)


def test_expired_lease_started_attempt_landed_unknown(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)

    def dying(job):
        ran.append(job.goal)
        raise SystemExit("hard kill mid-run")

    sched.runner = dying
    job = sched.create(Job(goal="once job", kind="once",
                           run_at=now[0] + 60))
    due = sched.get(job.id).next_run
    with pytest.raises(SystemExit):
        sched.run_due(due + 1)
    sched.close()
    # Restart long past lease expiry: the standing expired
    # lease + started attempt is landed-unknown evidence,
    # resolved without refiring the side effect.
    now[0] = due + 1000
    sched = _scheduler(tmp_path, now, ran)
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["once job"]
    sched.close()


def test_expired_lease_no_attempt_still_runs(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)
    job = sched.create(Job(goal="never ran", kind="once",
                           run_at=now[0] + 60))
    due = sched.get(job.id).next_run
    # Claimed by a peer that died before starting the
    # attempt: expired standing lease, no attempt journal.
    with sched._lock:
        sched._conn.execute(
            "UPDATE jobs SET claim_until=?, attempt_key=NULL "
            "WHERE id=?", (due - 5, job.id))
        sched._conn.commit()
    now[0] = due + 1
    results = sched.run_due(now[0])
    assert [r["status"] for r in results] == ["done"]
    assert ran == ["never ran"]
    sched.close()

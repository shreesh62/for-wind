"""Production E2E lane C holdouts: real end states, fresh processes.

Scheduler (create/fire/miss/cancel/recurrence across restart,
timezone/DST, proactive gate), memory (remember/recall/forget/
export/import/consolidate, secret refusal, restart persistence,
corrupt-store recovery), offline queue + the real
cloudflare-queue/worker.js under node with a mock D1 backed by a
real SQLite database (enqueue/ack/retry/idempotency, acked_at
migration on the old schema, auth negatives), profile toggles.
Failure/recovery: crash mid-write (hard kill), duplicate
delivery, clock skew.  Final states are verified independently
(fresh process / raw DB rows / files), not from return values
alone.  No network, no real secret, voice untouched.

Windows notes (run32): signal.SIGKILL does not exist there, so
the crash leg is proc.kill() (SIGKILL/TerminateProcess), and
paths spliced into the node harness are JSON-encoded JS string
literals -- a raw Windows path inside JS double quotes loses
its backslashes to escape parsing (C:\\Users -> C:Users).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from friday.brain.memory import ProfileMemory
from friday.brain.scheduler import Job, Scheduler
from friday.cloudqueue.core import (
    CloudQueueClient, LocalQueue, RequestSigner, payload_hash)
from friday.memory_brain.core import MemoryBrain
from friday.profile import Profile, ProfileGate, ProfileStore
from friday.profile.model import TOGGLES

ROOT = Path(__file__).resolve().parents[2]
# Test-only signing secret (never a real credential).
SECRET = "xK9$mQ2!vR7#zP4&nL8*wT5^yH3%jF6@"


def make_scheduler(profile_dir, profile=None, runner=None, clock=None):
    profile = profile or Profile(
        user_name="T", autonomy_preset="limitless")
    return Scheduler(Path(profile_dir), ProfileGate(profile),
                     runner=runner, clock=clock or time.time)


def _child_env() -> dict:
    """Fresh-process env with no inherited JARVIS_*/FRIDAY_*.

    Same leak class as prod_e2e_a (suite26): a
    JARVIS_PROFILE_DIR pin set directly in os.environ by an
    earlier full-suite test must not reach children here,
    where a rootless ProfileStore/PanelState would honour
    it over the explicit tmp paths these tests verify.
    Only the dry-run/hermetic knobs are re-added.
    """
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("JARVIS_", "FRIDAY_"))}
    env.update(
        JARVIS_DRY_RUN="1", FRIDAY_DRY_RUN="1",
        JARVIS_ENV_FILE="/nonexistent/jarvis-test.env",
        FRIDAY_REQUIRE_REAL_CHROME="0")
    return env


def run_child(code: str, timeout=60) -> dict:
    """Run code in a fresh interpreter; it prints one JSON line."""
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True,
        text=True, encoding="utf-8", timeout=timeout,
        cwd=str(ROOT), env=_child_env())
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_child_env_isolated_from_leaked_profile_pin(
        tmp_path, monkeypatch):
    # Suite26 leak class: pin/unauth config present in the
    # pytest process must not reach fresh-process children.
    monkeypatch.setenv("JARVIS_PROFILE_DIR",
                       str(tmp_path / "leaked"))
    monkeypatch.setenv(
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    out = run_child("""
import json, os
print(json.dumps({
    "pin": os.environ.get("JARVIS_PROFILE_DIR"),
    "unauth": os.environ.get(
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL"),
    "dry_run": os.environ.get("JARVIS_DRY_RUN")}))
""")
    assert out == {"pin": None, "unauth": None,
                   "dry_run": "1"}


# ------------------------------------------------------------------
# Scheduler E2E
# ------------------------------------------------------------------

def test_scheduler_recurrence_timezone_dst_and_restart(tmp_path):
    # Daily 09:00 America/New_York across spring-forward, then a
    # fresh process must see the same next_run and fire it once.
    start = datetime(2026, 3, 7, 12, 0,
                     tzinfo=ZoneInfo("America/New_York")).timestamp()
    now = [start]
    ran = []
    sched = make_scheduler(
        tmp_path, runner=lambda j: ran.append(j.goal)
        or {"status": "done"}, clock=lambda: now[0])
    job = sched.create(Job(
        goal="morning brief", kind="daily", daily_time="09:00",
        tz_name="America/New_York"))
    first = datetime.fromtimestamp(
        job.next_run, ZoneInfo("America/New_York"))
    assert (first.day, first.hour, first.utcoffset().total_seconds()) \
        == (8, 9, -4 * 3600)          # EDT, not EST
    now[0] = job.next_run + 1
    assert [r["status"] for r in sched.run_due(now[0])] == ["done"]
    assert ran == ["morning brief"]
    nxt = sched.get(job.id).next_run
    sched.close()

    out = run_child(f"""
import json, time
from pathlib import Path
from friday.brain.scheduler import Scheduler
from friday.profile import Profile, ProfileGate
ran = []
s = Scheduler(Path({str(tmp_path)!r}),
              ProfileGate(Profile(user_name="T",
                                  autonomy_preset="limitless")),
              runner=lambda j: ran.append(j.goal)
              or {{"status": "done"}},
              clock=lambda: {nxt + 1!r})
res = s.run_due({nxt + 1!r})
job = s.get({job.id!r})
print(json.dumps({{"ran": ran,
                   "statuses": [r["status"] for r in res],
                   "next_run": job.next_run,
                   "runs_done": job.runs_done}}))
""")
    assert out["ran"] == ["morning brief"]     # exactly once more
    assert out["statuses"] == ["done"]
    assert out["runs_done"] == 2
    nxt2 = datetime.fromtimestamp(
        out["next_run"], ZoneInfo("America/New_York"))
    assert (nxt2.day, nxt2.hour) == (10, 9)

    # Fall-back ambiguous 01:30 fires once that day, next is the
    # following day (25h later), never twice in the repeated hour.
    start = datetime(2026, 10, 31, 12, 0,
                     tzinfo=ZoneInfo("America/New_York")).timestamp()
    now = [start]
    sched = make_scheduler(
        tmp_path / "fall", runner=lambda j: {"status": "done"},
        clock=lambda: now[0])
    job = sched.create(Job(
        goal="ambig", kind="daily", daily_time="01:30",
        tz_name="America/New_York"))
    now[0] = job.next_run + 1
    assert [r["status"] for r in sched.run_due(now[0])] == ["done"]
    gap = sched.get(job.id).next_run - job.next_run
    assert gap == 25 * 3600
    # Clock skew backwards then forwards over the fired slot:
    # no refire of the same occurrence.
    now[0] = job.next_run - 3600
    assert sched.run_due(now[0]) == []
    now[0] = job.next_run + 3600   # second 01:30 (EST) same day
    assert sched.run_due(now[0]) == []
    sched.close()


def test_scheduler_miss_cancel_and_interval_no_burst(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    sched = make_scheduler(
        tmp_path, runner=lambda j: ran.append(j.goal)
        or {"status": "done"}, clock=lambda: now[0])
    skip = sched.create(Job(
        goal="old skip", kind="once", run_at=now[0] - 7200,
        missed_policy="skip"))
    catch = sched.create(Job(
        goal="old catchup", kind="once", run_at=now[0] - 7200,
        missed_policy="run_once"))
    tick = sched.create(Job(
        goal="tick", kind="interval", interval_seconds=3600,
        run_at=now[0] + 60))
    cancel_me = sched.create(Job(
        goal="cancel me", kind="once", run_at=now[0] + 60))
    assert sched.cancel(cancel_me.id)
    assert not sched.cancel(cancel_me.id)

    now[0] += 60 + 10 * 3600       # 10 interval periods missed
    results = {r["goal"]: r["status"]
               for r in sched.run_due(now[0])}
    assert results["old skip"] == "skipped_missed"
    assert results["old catchup"] == "done"
    assert results["tick"] == "done"
    assert "cancel me" not in results
    assert ran.count("tick") == 1          # catch up once, no burst
    assert ran.count("old catchup") == 1
    assert sched.get(tick.id).next_run == now[0] + 3600
    assert sched.get(skip.id).status == "done"
    assert sched.get(cancel_me.id).status == "cancelled"
    # Restart: terminal/cancelled state is durable, nothing refires.
    sched.close()
    sched = make_scheduler(
        tmp_path, runner=lambda j: ran.append(j.goal)
        or {"status": "done"}, clock=lambda: now[0])
    assert sched.run_due(now[0]) == []
    assert sched.get(cancel_me.id).status == "cancelled"
    sched.close()


def test_scheduler_proactive_gate_denied_then_allowed(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    profile = Profile(user_name="T", autonomy_preset="limitless")
    profile.set_enabled("proactive_scheduled", False)
    sched = make_scheduler(
        tmp_path, profile=profile,
        runner=lambda j: ran.append(j.goal) or {"status": "done"},
        clock=lambda: now[0])
    job = sched.create(Job(
        goal="recurring", kind="interval", interval_seconds=3600,
        run_at=now[0] + 60))
    for _ in range(3):
        now[0] += 3700
        assert [r["status"] for r in sched.run_due(now[0])] \
            == ["denied"]
    assert ran == []                       # gate held every time
    assert sched.notifications()           # user told, not forced
    assert sched.get(job.id).status == "active"   # not dropped
    profile.set_enabled("proactive_scheduled", True)
    now[0] += 3700
    assert [r["status"] for r in sched.run_due(now[0])] == ["done"]
    assert ran == ["recurring"]            # once, no burst of misses
    sched.close()


def test_scheduler_denied_retries_do_not_burn_error_budget(tmp_path):
    """Regression: gate-denied backoff shared retry_count with the
    runner-error give-up budget, so after proactive was off for a
    while the first transient runner error gave up immediately and
    a once-job was lost without its 5 attempts."""
    now = [1_700_000_000.0]
    calls = [0]
    profile = Profile(user_name="T", autonomy_preset="limitless")
    profile.set_enabled("proactive_scheduled", False)

    def runner(job):
        calls[0] += 1
        if calls[0] == 1:
            return {"status": "error", "detail": "transient"}
        return {"status": "done"}

    sched = make_scheduler(
        tmp_path, profile=profile, runner=runner,
        clock=lambda: now[0])
    job = sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    for _ in range(6):                     # denied, backoff grows
        now[0] += 3700
        assert [r["status"] for r in sched.run_due(now[0])] \
            == ["denied"]
    profile.set_enabled("proactive_scheduled", True)
    now[0] += 3700
    first = sched.run_due(now[0])
    assert [r["status"] for r in first] == ["error"]
    assert not first[0].get("gave_up")     # first attempt, not 7th
    assert sched.get(job.id).status == "active"
    now[0] += 3700
    assert [r["status"] for r in sched.run_due(now[0])] == ["done"]
    assert calls[0] == 2
    assert sched.get(job.id).status == "done"
    sched.close()


def test_scheduler_runner_error_gives_up_after_five_attempts(tmp_path):
    now = [1_700_000_000.0]
    calls = [0]

    def runner(job):
        calls[0] += 1
        raise RuntimeError("boom")

    sched = make_scheduler(
        tmp_path, runner=runner, clock=lambda: now[0])
    job = sched.create(Job(
        goal="flaky", kind="once", run_at=now[0] + 60))
    gave_up = False
    for _ in range(8):
        now[0] += 3700
        for r in sched.run_due(now[0]):
            gave_up = gave_up or bool(r.get("gave_up"))
    assert calls[0] == 5                   # bounded, then honest end
    assert gave_up
    assert sched.get(job.id).status == "done"
    assert "gave up" in sched.get(job.id).last_status
    sched.close()


# ------------------------------------------------------------------
# Memory E2E
# ------------------------------------------------------------------

def test_memory_remember_recall_forget_export_import_restart(tmp_path):
    brain = MemoryBrain(tmp_path / "a")
    assert brain.remember(
        "my favourite colour is teal")["status"] == "active"
    assert brain.remember(
        "User lives in Thane and works on robotics")["status"] \
        == "active"
    hits = [i["text"] for i in
            brain.recall("what is my favourite colour")["items"]]
    assert hits and "teal" in hits[0]
    exported = brain.export_items()
    assert exported["count"] == 2
    assert brain.forget(contains="teal")["deleted"] == 1
    assert not [i for i in brain.recall("teal")["items"]]
    # Importing the pre-forget snapshot back here must not
    # resurrect the forgotten fact (tombstone gate).
    assert brain.import_items(exported)["refused"] >= 1
    assert not [i for i in brain.recall("teal")["items"]]
    brain.close()

    # Fresh profile imports the snapshot; duplicate import is a
    # duplicate, and a fresh process recalls the same end state.
    other = MemoryBrain(tmp_path / "b")
    assert other.import_items(exported)["imported"] == 2
    assert other.import_items(exported)["duplicate"] == 2
    assert other.consolidate()["pruned"] == 0
    other.close()
    out = run_child(f"""
import json
from pathlib import Path
from friday.memory_brain.core import MemoryBrain
b = MemoryBrain(Path({str(tmp_path / "b")!r}))
print(json.dumps({{
    "colour": [i["text"] for i in
               b.recall("what is my favourite colour")["items"]],
    "thane": [i["text"] for i in b.recall("Thane")["items"]],
    "count": b.export_items()["count"]}}))
""")
    assert any("teal" in t for t in out["colour"])
    assert any("Thane" in t for t in out["thane"])
    assert out["count"] == 2


def test_memory_self_owner_phrasings_agree_across_stores(tmp_path):
    """Regression: a favourite stored in third person ("User
    favourite...", as consolidation/import produce) or Marathi
    self-possessive ("maza favourite rang...") was owner-mismatched
    against "my favourite..." queries in MemoryBrain, so recall
    returned nothing and a restatement did not supersede the old
    value.  Both stores must treat self phrasings as one owner,
    while another person's favourite stays separate."""
    brain = MemoryBrain(tmp_path / "brain")
    brain.remember("User favourite colour is teal")
    brain.remember("sister ka favourite colour is pink")
    hits = [i["text"] for i in
            brain.recall("what is my favourite colour")["items"]]
    assert hits == ["User favourite colour is teal"]
    sister = [i["text"] for i in
              brain.recall("sister ka favourite colour")["items"]]
    assert sister == ["sister ka favourite colour is pink"]
    # Restatement in first person supersedes the third-person copy.
    brain.remember("my favourite colour is maroon")
    hits = [i["text"] for i in
            brain.recall("what is my favourite colour")["items"]]
    assert hits == ["my favourite colour is maroon"]
    brain.close()

    marathi = MemoryBrain(tmp_path / "marathi")
    marathi.remember("maza favourite rang teal hai")
    hits = [i["text"] for i in
            marathi.recall("what is my favourite colour")["items"]]
    assert hits == ["maza favourite rang teal hai"]
    marathi.remember("my favourite colour is green")
    hits = [i["text"] for i in
            marathi.recall("my favourite colour")["items"]]
    assert hits == ["my favourite colour is green"]
    marathi.close()

    mem = ProfileMemory(tmp_path / "pmem")
    mem.add_fact("User favourite colour is teal")
    mem.add_fact("sister ka favourite colour is pink")
    hits = [i["text"] for i in mem.search("my favourite colour")]
    assert "User favourite colour is teal" in hits
    assert "sister ka favourite colour is pink" not in hits
    mem.add_fact("my favourite colour is maroon")
    hits = [i["text"] for i in mem.search("my favourite colour")]
    assert "my favourite colour is maroon" in hits
    assert "User favourite colour is teal" not in hits
    mem.close()


def test_memory_secret_refusal_and_consolidate_no_resurrect(tmp_path):
    brain = MemoryBrain(tmp_path / "brain")
    assert brain.remember(
        "my password is hunter2secret")["status"] == "rejected"
    assert brain.remember(
        "api_key: sk-1234567890abcdefghij")["status"] == "rejected"
    brain.remember("User favourite colour is teal", tier="episodic")
    brain.consolidate()
    brain.forget(contains="teal")
    brain.consolidate()
    brain.sleep_consolidate()
    assert not brain.recall("teal")["items"]
    exported = json.dumps(brain.export_items())
    assert "hunter2secret" not in exported
    brain.close()

    mem = ProfileMemory(tmp_path / "pmem")
    with pytest.raises(ValueError):
        mem.add_fact("my password is hunter2secret")
    mem.add_event("password is hunter2secret")   # redacted, not kept
    assert not mem.search("hunter2secret")
    mem.add_event("remember that the wifi router is in the hall")
    assert mem.consolidate()["facts"] == 1
    assert mem.search("wifi router")
    mem.close()
    # Secret never at rest in any store file (db or WAL).
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert b"hunter2secret" not in path.read_bytes(), path


def test_corrupt_stores_quarantine_and_recover(tmp_path):
    makers = [
        ("scheduler", "brain.db",
         lambda d: Scheduler(
             d, ProfileGate(Profile(
                 user_name="T", autonomy_preset="limitless")))),
        ("memory_brain", "memory_brain.db",
         lambda d: MemoryBrain(d)),
        ("profile_memory", "memory/memory.db",
         lambda d: ProfileMemory(d)),
        ("queue", "cloud-queue.db", lambda d: LocalQueue(d)),
    ]
    for name, fname, make in makers:
        folder = tmp_path / name
        target = folder / fname
        target.parent.mkdir(parents=True)
        target.write_bytes(b"not a database at all" * 100)
        store = make(folder)
        assert store.quarantined, name     # preserved, not deleted
        assert Path(store.quarantined).exists()
        if name == "scheduler":
            job = store.create(Job(
                goal="x", kind="once", run_at=time.time() + 3600))
            assert store.get(job.id) is not None
        elif name == "memory_brain":
            store.remember("test fact alpha")
            assert store.recall("alpha")["items"]
        elif name == "profile_memory":
            store.add_fact("test fact alpha")
            assert store.search("alpha")
        else:
            store.enqueue("task alpha", idempotency_key="k1")
            assert store.get("k1").status == "queued_local"
        store.close()


def test_crash_mid_write_recovers_committed_state(tmp_path):
    # Hard-kill a writer mid-stream (proc.kill() is SIGKILL
    # on POSIX, TerminateProcess on Windows, where naming
    # signal.SIGKILL raises AttributeError); reopened store
    # must be intact
    # and hold a prefix of the writes (no torn/corrupt rows).
    folder = tmp_path / "crash"
    code = f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
from friday.memory_brain.core import MemoryBrain
b = MemoryBrain(Path({str(folder)!r}))
for i in range(100000):
    b.remember(f"crash fact number {{i}} alpha")
    if i % 20 == 0:
        print(i, flush=True)
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, cwd=str(ROOT),
        encoding="utf-8", errors="replace",
        env=_child_env())
    time.sleep(1.0)
    proc.kill()
    proc.communicate(timeout=30)
    db = folder / "memory_brain.db"
    conn = sqlite3.connect(db)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] \
        == "ok"
    rows = conn.execute(
        "SELECT text FROM brain_items WHERE status='active'"
    ).fetchall()
    conn.close()
    assert len(rows) >= 20
    numbers = sorted(
        int(r[0].split()[3]) for r in rows)
    assert numbers == list(range(len(numbers)))   # clean prefix
    brain = MemoryBrain(folder)             # usable after crash
    assert brain.recall("alpha")["items"]
    brain.close()


# ------------------------------------------------------------------
# Offline queue (local) E2E
# ------------------------------------------------------------------

def test_offline_queue_duplicate_delivery_and_ack_retry(tmp_path):
    now = [1_800_000_000.0]
    queue = LocalQueue(tmp_path, clock=lambda: now[0])
    queue.enqueue("open gmail", kind="gui", idempotency_key="r1")
    remote = {
        "idempotency_key": "r1", "goal": "open gmail",
        "kind": "gui", "payload": {},
        "payload_hash": payload_hash("open gmail", "gui", {}),
        "status": "ready_gui", "expires_at": now[0] + 86400,
        "version": 1, "prepared_result": ""}
    state = {"online": False, "ack_ok": False}

    def transport(method, path, body, headers):
        if not state["online"]:
            raise OSError("network unreachable")
        if path == "/v1/tasks/ack":
            if not state["ack_ok"]:
                raise OSError("ack lost")
            return 200, {"acked": [
                a["idempotency_key"]
                for a in json.loads(body)["acks"]]}
        if method == "GET":
            # Duplicate delivery: same row twice in one page.
            return 200, {"tasks": [remote, dict(remote)],
                         "next_cursor": ""}
        return 201, {"task": {"status": "queued_cloud"}}

    signer = RequestSigner(
        "device-1", lambda: SECRET, clock=lambda: now[0])
    client = CloudQueueClient(queue, signer, transport)
    assert client.sync()["status"] == "offline"
    assert queue.get("r1").status == "queued_local"   # kept
    state["online"] = True
    assert client.sync()["status"] == "ok"
    assert queue.get("r1").status == "ready_gui"
    assert client.sync()["status"] == "ok"            # replay
    assert len(queue.list()) == 1                     # no duplicate
    claimed = queue.claim_ready_gui()
    assert [t.idempotency_key for t in claimed] == ["r1"]
    assert queue.claim_ready_gui() == []              # no double-exec
    assert client.complete(
        "r1", "done ok",
        claim_token=claimed[0].claim_token).status == "done"
    assert queue.pending_acks()                       # ack was lost
    assert client.sync()["status"] == "ok"            # remote replay
    assert queue.get("r1").status == "done"           # not resurrected
    state["ack_ok"] = True
    out = client.sync()
    assert out.get("acked") == 1 and not queue.pending_acks()
    queue.close()
    # Restart: terminal + acked state durable in a fresh process.
    out = run_child(f"""
import json
from pathlib import Path
from friday.cloudqueue.core import LocalQueue
q = LocalQueue(Path({str(tmp_path)!r}),
               clock=lambda: {now[0]!r})
print(json.dumps({{"status": q.get("r1").status,
                   "pending_acks": q.pending_acks()}}))
""")
    assert out == {"status": "done", "pending_acks": []}


def test_queue_expiry_skew_422_is_not_quarantined(tmp_path):
    """Regression: with the local clock a few minutes behind the
    Worker (inside the auth window), a short-TTL task's expires_at
    is already past for the Worker, which answers 422 'bad
    expiry'.  The client quarantined that as a permanent conflict,
    losing locally-live work.  A locally-live task refused only on
    expiry is clock skew/boundary, not poison: keep it queued and
    back off; a genuine bad-task 422 still quarantines."""
    now = [1_800_000_000.0]
    queue = LocalQueue(tmp_path, clock=lambda: now[0])
    queue.enqueue("short ttl task", kind="gui",
                  idempotency_key="skew1", ttl_seconds=60)
    queue.enqueue("poison task", kind="gui",
                  idempotency_key="poison1", ttl_seconds=3600)

    def transport(method, path, body, headers):
        if path == "/v1/tasks/ack":
            return 200, {"acked": []}
        if method == "GET":
            return 200, {"tasks": [], "next_cursor": ""}
        key = json.loads(body)["idempotency_key"]
        if key == "skew1":
            return 422, {"error": "bad expiry"}
        return 422, {"error": "bad task"}

    signer = RequestSigner(
        "device-1", lambda: SECRET, clock=lambda: now[0])
    client = CloudQueueClient(queue, signer, transport)
    out = client.sync()
    assert out["status"] == "backoff"
    assert queue.get("skew1").status == "queued_local"
    assert queue.get("skew1").attempts == 1
    # Next sync (clock corrected / worker reachable): the same
    # task pushes fine; poison still quarantines on its own 422.
    def transport2(method, path, body, headers):
        if path == "/v1/tasks/ack":
            return 200, {"acked": []}
        if method == "GET":
            return 200, {"tasks": [], "next_cursor": ""}
        key = json.loads(body)["idempotency_key"]
        if key == "skew1":
            return 201, {"task": {"status": "queued_cloud"}}
        return 422, {"error": "bad task"}

    client2 = CloudQueueClient(queue, signer, transport2)
    assert client2.sync()["status"] == "ok"
    assert queue.get("skew1").status == "queued_cloud"
    assert queue.get("poison1").status == "conflict"
    queue.close()


# ------------------------------------------------------------------
# Real worker.js under node, mock D1 = real SQLite
# ------------------------------------------------------------------

# Placeholders below are whole JS string literals, filled by
# _render_node_harness with json.dumps: a raw Windows path
# spliced inside JS double quotes loses backslashes to escape
# parsing (C:\Users\runner -> C:Users<CR>unner) and a quote or
# newline in a path/secret breaks the literal outright.
NODE_HARNESS = r"""
import worker from __WORKER__;
import { DatabaseSync } from "node:sqlite";
import { createHmac, createHash } from "node:crypto";
import fs from "node:fs";

const SECRET = __SECRET__;
const input = JSON.parse(fs.readFileSync(0, "utf8"));

function mockDB(oldSchema) {
  const db = new DatabaseSync(":memory:");
  if (oldSchema) {
    // Pre-ack deployment: no acked_at column.
    db.exec(`CREATE TABLE tasks (
      idempotency_key TEXT PRIMARY KEY, device_id TEXT NOT NULL,
      goal TEXT NOT NULL, kind TEXT NOT NULL,
      payload TEXT NOT NULL DEFAULT '{}',
      payload_hash TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'queued_cloud',
      created_at REAL NOT NULL, expires_at REAL NOT NULL,
      version INTEGER NOT NULL DEFAULT 1,
      prepared_result TEXT NOT NULL DEFAULT '');
      CREATE TABLE nonces (
        nonce TEXT PRIMARY KEY, seen_at REAL NOT NULL);`);
  } else {
    db.exec(fs.readFileSync(__SCHEMA__, "utf8"));
  }
  const prepare = (sql) => {
    let params = [];
    const stmt = {
      bind(...p) { params = p; return stmt; },
      async run() {
        const r = db.prepare(sql).run(...params);
        return { meta: { changes: Number(r.changes) } };
      },
      async first() {
        return db.prepare(sql).get(...params) ?? null;
      },
      async all() {
        return { results: db.prepare(sql).all(...params) };
      },
    };
    return stmt;
  };
  return { db, env: {
    DB: { prepare }, JARVIS_QUEUE_SECRET: SECRET,
    JARVIS_ALLOWED_DEVICES: "device-1,device-2" } };
}

let nonceN = 0;
function sign(device, method, path, body, opts = {}) {
  const ts = String(Math.floor(Date.now() / 1000)
                    + (opts.tsOffset || 0));
  const nonce = opts.nonce
    || ("nonce-" + (++nonceN) + "-abcdefghij");
  const bodyHash = createHash("sha256").update(body).digest("hex");
  const canonical = ["v2", device, method, path, ts, nonce,
                     bodyHash].join("\n");
  let sig = createHmac("sha256", opts.secret || SECRET)
    .update(canonical).digest("hex");
  if (opts.tamper) sig = "0".repeat(64);
  return { "x-jarvis-device": device,
           "x-jarvis-timestamp": ts,
           "x-jarvis-nonce": nonce,
           "x-jarvis-signature": sig,
           "content-type": "application/json" };
}
async function call(env, method, path, obj, opts = {}) {
  const body = method === "GET" ? "{}" : JSON.stringify(obj);
  const headers = sign(opts.device || "device-1",
                       method, path, body, opts);
  const req = new Request("https://queue.example" + path, {
    method, headers,
    body: method === "GET" ? undefined : body });
  const resp = await worker.fetch(req, env);
  return { status: resp.status, body: await resp.json() };
}
const now = () => Date.now() / 1000;
const out = {};

for (const oldSchema of [false, true]) {
  const tag = oldSchema ? "old" : "new";
  const { db, env } = mockDB(oldSchema);
  const task = { ...input.task, expires_at: now() + 3600 };
  out[tag + "_create"] = await call(env, "POST", "/v1/tasks", task);
  out[tag + "_dup"] = await call(env, "POST", "/v1/tasks", task);
  out[tag + "_dup_diff"] = await call(env, "POST", "/v1/tasks",
    { ...input.task_diff, expires_at: now() + 3600 });
  out[tag + "_other_device"] = await call(
    env, "POST", "/v1/tasks", task, { device: "device-2" });
  const listed = await call(
    env, "GET", "/v1/tasks?device=device-1");
  out[tag + "_list"] = { status: listed.status,
    keys: listed.body.tasks.map((t) => t.idempotency_key),
    payloads: listed.body.tasks.map((t) => t.payload) };
  out[tag + "_ack"] = await call(env, "POST", "/v1/tasks/ack",
    { acks: [{ idempotency_key: task.idempotency_key,
               outcome: "done" }] });
  // Ack retry with a different outcome: idempotent, first wins.
  out[tag + "_ack_retry"] = await call(
    env, "POST", "/v1/tasks/ack",
    { acks: [{ idempotency_key: task.idempotency_key,
               outcome: "failed" }] });
  const row = db.prepare(
    "SELECT status, acked_at FROM tasks WHERE idempotency_key = ?")
    .get(task.idempotency_key);
  out[tag + "_row"] = { status: row.status,
                        acked: row.acked_at != null };
  const after = await call(env, "GET", "/v1/tasks?device=device-1");
  out[tag + "_list_after_ack"] = after.body.tasks.length;
  out[tag + "_dup_after_ack"] = await call(
    env, "POST", "/v1/tasks", task);
  out[tag + "_cols"] = db.prepare("PRAGMA table_info(tasks)")
    .all().map((r) => r.name);
  // Cron prepares GUI -> ready_gui, research -> prepared.
  await call(env, "POST", "/v1/tasks",
    { ...input.gui, expires_at: now() + 3600 });
  await call(env, "POST", "/v1/tasks",
    { ...input.research, expires_at: now() + 3600 });
  await worker.scheduled({}, env, {});
  out[tag + "_cron"] = Object.fromEntries(db.prepare(
    "SELECT idempotency_key, status FROM tasks").all()
    .map((r) => [r.idempotency_key, r.status]));
  // Auth negatives.
  out[tag + "_tamper"] = (await call(
    env, "GET", "/v1/tasks?device=device-1", null,
    { tamper: true })).status;
  out[tag + "_skew_future"] = (await call(
    env, "GET", "/v1/tasks?device=device-1", null,
    { tsOffset: 301 })).status;
  out[tag + "_skew_inside"] = (await call(
    env, "GET", "/v1/tasks?device=device-1", null,
    { tsOffset: -299 })).status;
  out[tag + "_unknown_device"] = (await call(
    env, "GET", "/v1/tasks?device=device-9", null,
    { device: "device-9" })).status;
  const replay = "replay-nonce-123456";
  out[tag + "_nonce_first"] = (await call(
    env, "GET", "/v1/tasks?device=device-1", null,
    { nonce: replay })).status;
  out[tag + "_nonce_replay"] = (await call(
    env, "GET", "/v1/tasks?device=device-1", null,
    { nonce: replay })).status;
  out[tag + "_wrong_secret"] = (await call(
    env, "GET", "/v1/tasks?device=device-1", null,
    { secret: "aB3$dE6!gH9#jK2&mN5*pQ8^rS4%tV7@" })).status;
}

// Expiry bounds tolerate the same clock skew auth does (300s):
// a task expiring 120s "ago" by the worker clock (client 4 min
// behind, short TTL) is accepted and clamped, not 422-lost;
// far-past / far-future expiries still refuse.
{
  const { db, env } = mockDB(false);
  const mk = (key, exp) => ({ ...input.expiry_task,
    idempotency_key: key, expires_at: exp });
  out.expiry_past_skew = await call(
    env, "POST", "/v1/tasks", mk("exp-past-skew", now() - 120));
  out.expiry_future_skew = await call(
    env, "POST", "/v1/tasks",
    mk("exp-future-skew", now() + 30 * 86400 + 120));
  out.expiry_far_past = await call(
    env, "POST", "/v1/tasks", mk("exp-far-past", now() - 3600));
  out.expiry_far_future = await call(
    env, "POST", "/v1/tasks",
    mk("exp-far-future", now() + 31 * 86400));
  out.expiry_stored = Object.fromEntries(db.prepare(
    "SELECT idempotency_key, expires_at FROM tasks").all()
    .map((r) => [r.idempotency_key,
                 Math.round(r.expires_at - now())]));
}
console.log(JSON.stringify(out));
"""


def _render_node_harness(worker_uri: str, schema_path: str,
                         secret: str) -> str:
    """Fill NODE_HARNESS placeholders as JS string literals.

    json.dumps is a valid JS double-quoted literal for any
    path/secret (backslashes, quotes, spaces, unicode, UNC),
    and the single regex pass never rescans inserted text, so
    a path literally containing __SECRET__ cannot be rewritten
    by a later replacement.  The worker stays a file URI
    (as_uri percent-encodes spaces/#/unicode and renders UNC
    as file://server/share); the schema stays a plain path,
    which fs.readFileSync accepts on every platform once the
    backslashes survive.
    """
    values = {"WORKER": worker_uri, "SCHEMA": schema_path,
              "SECRET": secret}
    return re.sub(
        r"__(WORKER|SCHEMA|SECRET)__",
        lambda m: json.dumps(values[m.group(1)]),
        NODE_HARNESS)


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available")
def test_worker_js_enqueue_ack_idempotency_migration_auth(tmp_path):
    # Payloads/hashes computed by the Python client: the Worker
    # recomputing them is the cross-language contract (unicode,
    # astral keys, tricky numbers).
    payload = {"note": "हिंदी में लिखना", "n": 1.0,
               "small": 1.5e-7, "big": 1e21, "neg_zero": -0.0,
               "\U0001F600key": [1, 2.5]}
    task = {"idempotency_key": "k1", "goal": "Research colleges!",
            "kind": "research", "payload": payload,
            "payload_hash": payload_hash(
                "Research colleges!", "research", payload),
            "version": 1}
    task_diff = {**task, "payload": {"a": 2},
                 "payload_hash": payload_hash(
                     "Research colleges!", "research", {"a": 2})}
    gui = {"idempotency_key": "g1", "goal": "open gmail",
           "kind": "gui", "payload": {},
           "payload_hash": payload_hash("open gmail", "gui", {}),
           "version": 1}
    research = {"idempotency_key": "r1", "goal": "research x",
                "kind": "research", "payload": {},
                "payload_hash": payload_hash(
                    "research x", "research", {}),
                "version": 1}
    expiry_task = {"goal": "expiry probe", "kind": "gui",
                   "payload": {},
                   "payload_hash": payload_hash(
                       "expiry probe", "gui", {}),
                   "version": 1}
    harness = tmp_path / "harness.mjs"
    harness.write_text(
        _render_node_harness(
            (ROOT / "cloudflare-queue" / "worker.js").as_uri(),
            str(ROOT / "cloudflare-queue" / "schema.sql"),
            SECRET),
        encoding="utf-8")
    proc = subprocess.run(
        ["node", str(harness)],
        input=json.dumps({"task": task, "task_diff": task_diff,
                          "gui": gui, "research": research,
                          "expiry_task": expiry_task}),
        capture_output=True, text=True, encoding="utf-8",
        timeout=60, env=_child_env())
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    for tag in ("new", "old"):      # old = pre-acked_at schema
        assert out[tag + "_create"]["status"] == 201, tag
        dup = out[tag + "_dup"]
        assert dup["status"] == 200 and dup["body"]["duplicate"]
        assert not dup["body"]["terminal"]
        assert out[tag + "_dup_diff"]["status"] == 409
        assert out[tag + "_other_device"]["status"] == 409
        assert out[tag + "_list"]["keys"] == ["k1"]
        # Payload survived the round trip byte-semantically.
        assert out[tag + "_list"]["payloads"][0]["note"] \
            == "हिंदी में लिखना"
        assert out[tag + "_ack"]["body"]["acked"] == ["k1"]
        assert out[tag + "_ack_retry"]["body"]["acked"] == ["k1"]
        assert out[tag + "_row"] == {"status": "done",
                                     "acked": True}
        assert out[tag + "_list_after_ack"] == 0
        dup_ack = out[tag + "_dup_after_ack"]
        assert dup_ack["status"] == 409
        assert dup_ack["body"]["terminal"] is True
        assert "acked_at" in out[tag + "_cols"]   # migrated in place
        assert out[tag + "_cron"]["g1"] == "ready_gui"
        assert out[tag + "_cron"]["r1"] == "prepared"
        assert out[tag + "_cron"]["k1"] == "done"
        assert out[tag + "_tamper"] == 401
        assert out[tag + "_skew_future"] == 401
        assert out[tag + "_skew_inside"] == 200
        assert out[tag + "_unknown_device"] == 401
        assert out[tag + "_nonce_first"] == 200
        assert out[tag + "_nonce_replay"] == 401
        assert out[tag + "_wrong_secret"] == 401
    # Clock-skew expiry tolerance (auth window = 300s).
    assert out["expiry_past_skew"]["status"] == 201
    assert out["expiry_future_skew"]["status"] == 201
    assert out["expiry_far_past"]["status"] == 422
    assert out["expiry_far_future"]["status"] == 422
    # Stored expiry clamped into [now, now+30d], never past.
    assert 0 < out["expiry_stored"]["exp-past-skew"] <= 300
    assert out["expiry_stored"]["exp-future-skew"] \
        <= 30 * 86400


# ------------------------------------------------------------------
# Profile toggles E2E
# ------------------------------------------------------------------

def test_profile_toggles_persist_export_import_and_gate(tmp_path):
    store = ProfileStore(tmp_path / "profiles")
    profile = Profile(user_name="T", autonomy_preset="balanced")
    assert not profile.is_enabled("voice_listening")  # mic floor
    profile.set_enabled("proactive_scheduled", False)
    profile.set_enabled("email", False)
    store.create(profile)
    store.set_active("T")

    loaded = store.load("T")               # restart-equivalent
    assert not loaded.is_enabled("proactive_scheduled")
    assert not loaded.is_enabled("email")
    assert loaded.is_enabled("browser")
    gate = ProfileGate(loaded)
    assert not gate.check("proactive_scheduled", "x").allowed
    assert not gate.check("email", "x").allowed
    assert gate.check("browser", "x").allowed
    # Payments always need approval, voice never self-enables.
    assert gate.check("shopping_payments", "x").needs_approval
    assert not gate.check("voice_listening", "x").allowed

    dest = tmp_path / "exported.toml"
    store.export_profile("T", dest)
    store2 = ProfileStore(tmp_path / "profiles2")
    imported = store2.import_profile(dest)
    # Off toggles survive export/import; nothing self-grants.
    assert not imported.is_enabled("proactive_scheduled")
    assert not imported.is_enabled("email")
    assert not imported.is_enabled("voice_listening")
    reloaded = store2.load("T")
    assert {t: int(reloaded.level(t)) for t in TOGGLES} == \
        {t: int(imported.level(t)) for t in TOGGLES}
    # A preset switch never opens the microphone or payments.
    reloaded.apply_preset("limitless")
    assert not reloaded.is_enabled("voice_listening")
    assert int(reloaded.level("shopping_payments")) == 1
    assert reloaded.is_enabled("proactive_scheduled")

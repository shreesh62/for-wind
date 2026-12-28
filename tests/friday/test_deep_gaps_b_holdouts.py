"""Deep-gaps lane B holdouts: cloud ack/hash/poison/daemon
settle, scheduler lease/skip/watcher/retention, memory
forget/merge/recall/retention. Dry-run, fakes only."""
import json
import os
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = "k7Qx9mZ2vR8tY4wN6pL3sD5fH1jK9xQ2"


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


# ---------------------------------------------------------------- cloud
def _queue(tmp_path, clock=None):
    from friday.cloudqueue import LocalQueue
    return LocalQueue(tmp_path / "profile", clock=clock or Clock())


def _client(queue, transport, clock=None):
    from friday.cloudqueue import CloudQueueClient, RequestSigner
    signer = RequestSigner("device-1", lambda: SECRET,
                           clock=clock or Clock())
    return CloudQueueClient(queue, signer, transport)


def test_worker_goal_normalization_cross_vectors(tmp_path):
    """worker.js normalizeGoal == python payload_hash goal form."""
    if shutil.which("node") is None:
        pytest.skip("node not available")
    from friday.cloudqueue import payload_hash
    src = (ROOT / "cloudflare-queue" / "worker.js").read_text(
        encoding="utf-8")
    start = src.index("function normalizeGoal")
    end = src.index("\n}\n", start) + 3
    fn = src[start:end]
    goals = ["Open  Notes!", "  open notes  ", "OPEN NOTES...",
             "open\tnotes?", "मम्मी को  Message.",
             "hello . ", "a  b\tc!!", "already normal"]
    harness = tmp_path / "norm.mjs"
    harness.write_text(
        fn + "\nconsole.log(JSON.stringify("
        + json.dumps(goals) + ".map(normalizeGoal)));\n",
        encoding="utf-8")
    proc = subprocess.run(["node", str(harness)],
                          capture_output=True, text=True,
                          encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    normalized = json.loads(proc.stdout.strip())
    for goal, norm in zip(goals, normalized):
        # Hashing the raw goal in python equals hashing the
        # worker-normalized goal as an already-normal goal
        # only when norm is a fixed point; the direct check
        # is the normalization itself.
        py_norm = " ".join(goal.split()).casefold().rstrip(".!?")
        assert norm == py_norm, goal
    # And a case/whitespace variant hashes as the same task.
    assert payload_hash("Open  Notes!", "gui", {}) == \
        payload_hash("open notes", "gui", {})


WORKER_HARNESS = r"""
import worker from "__WORKER__";
import { createHmac, createHash } from "node:crypto";
const SECRET = "k7Qx9mZ2vR8tY4wN6pL3sD5fH1jK9xQ2";
const tasks = []; const nonces = new Set();
function stmt(sql) {
  let binds = [];
  return {
    bind(...a) { binds = a; return this; },
    async first() {
      if (sql.includes("FROM tasks WHERE idempotency_key")) {
        return tasks.find(
          (t) => t.idempotency_key === binds[0]) || null;
      }
      return null;
    },
    async all() {
      const [device, after, after2, afterKey, limit] = binds;
      const rows = tasks.filter((t) =>
        t.device_id === device && t.acked_at == null &&
        ["queued_cloud","prepared","ready_gui"]
          .includes(t.status) &&
        (t.created_at > after ||
         (t.created_at === after2 &&
          t.idempotency_key > afterKey)))
        .sort((a,b) => a.created_at - b.created_at)
        .slice(0, limit);
      return { results: rows };
    },
    async run() {
      if (sql.startsWith("INSERT INTO nonces")) {
        if (nonces.has(binds[0])) return { meta: { changes: 0 } };
        nonces.add(binds[0]); return { meta: { changes: 1 } };
      }
      if (sql.startsWith("INSERT INTO tasks")) {
        const [key, device, goal, kind, payload, hash, now,
               expires, version] = binds;
        tasks.push({ idempotency_key: key, device_id: device,
          goal, kind, payload, payload_hash: hash,
          status: "queued_cloud", created_at: now,
          expires_at: expires, version, prepared_result: "",
          acked_at: null });
        return { meta: { changes: 1 } };
      }
      if (sql.startsWith("UPDATE tasks SET acked_at")) {
        const [ackedAt, outcome, key, device] = binds;
        const t = tasks.find((x) =>
          x.idempotency_key === key && x.device_id === device);
        if (!t) return { meta: { changes: 0 } };
        if (t.acked_at == null) t.acked_at = ackedAt;
        if (["queued_cloud","prepared","ready_gui"]
            .includes(t.status)) t.status = outcome;
        return { meta: { changes: 1 } };
      }
      if (sql.includes("SET status = 'expired'")) {
        for (const t of tasks) {
          if (t.expires_at < binds[0] && t.acked_at == null &&
              ["queued_cloud","prepared","ready_gui"]
                .includes(t.status)) t.status = "expired";
        }
      }
      return { meta: { changes: 1 } };
    },
  };
}
const env = { JARVIS_QUEUE_SECRET: SECRET,
              DB: { prepare: (sql) => stmt(sql) } };
let n = 0;
async function call(method, path, obj) {
  const bodyText = method === "GET" ? "{}" : JSON.stringify(obj);
  const ts = String(Math.floor(Date.now() / 1000));
  const nonce = "nonce-" + (++n) + "-padpadpad";
  const bodyHash = createHash("sha256").update(bodyText)
    .digest("hex");
  const canonical = ["v2", "dev-a", method, path, ts, nonce,
                     bodyHash].join("\n");
  const sig = createHmac("sha256", SECRET).update(canonical)
    .digest("hex");
  const req = new Request("https://queue.example" + path, {
    method,
    headers: { "x-jarvis-device": "dev-a",
      "x-jarvis-timestamp": ts, "x-jarvis-nonce": nonce,
      "x-jarvis-signature": sig,
      "content-type": "application/json" },
    body: method === "GET" ? undefined : bodyText });
  const resp = await worker.fetch(req, env);
  return { status: resp.status, body: await resp.json() };
}
const out = {};
const future = Date.now() / 1000 + 86400;
// Hash supplied by python for the normalized goal must be
// accepted for the raw variant goal.
out.create = await call("POST", "/v1/tasks", {
  idempotency_key: "k1", goal: "Open  Notes!", kind: "gui",
  payload: {}, payload_hash: "__HASH__",
  expires_at: future, version: 1 });
out.listBefore = (await call(
  "GET", "/v1/tasks?device=dev-a", null))
  .body.tasks.map((t) => t.idempotency_key);
out.ack = await call("POST", "/v1/tasks/ack",
  { acks: [{ idempotency_key: "k1", outcome: "done" },
           { idempotency_key: "ghost", outcome: "done" }] });
out.ackAgain = await call("POST", "/v1/tasks/ack",
  { idempotency_key: "k1", outcome: "failed" });
out.listAfter = (await call(
  "GET", "/v1/tasks?device=dev-a", null))
  .body.tasks.map((t) => t.idempotency_key);
out.dupAfterAck = await call("POST", "/v1/tasks", {
  idempotency_key: "k1", goal: "open notes", kind: "gui",
  payload: {}, payload_hash: "__HASH__",
  expires_at: future, version: 1 });
console.log(JSON.stringify(out));
"""


def test_worker_ack_and_normalized_hash(tmp_path):
    if shutil.which("node") is None:
        pytest.skip("node not available")
    from friday.cloudqueue import payload_hash
    harness = tmp_path / "harness.mjs"
    harness.write_text(
        WORKER_HARNESS
        .replace("__WORKER__",
                 (ROOT / "cloudflare-queue" / "worker.js").as_uri())
        .replace("__HASH__",
                 payload_hash("Open  Notes!", "gui", {})),
        encoding="utf-8")
    proc = subprocess.run(["node", str(harness)],
                          capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["create"]["status"] == 201
    assert out["listBefore"] == ["k1"]
    assert out["ack"]["body"]["acked"] == ["k1"]  # ghost not acked
    assert out["ackAgain"]["body"]["acked"] == ["k1"]  # idempotent
    assert out["listAfter"] == []                 # acked excluded
    assert out["dupAfterAck"]["status"] == 409    # terminal dup
    assert out["dupAfterAck"]["body"]["terminal"] is True


def test_client_acks_terminal_on_sync_and_tombstone_belt(tmp_path):
    from friday.cloudqueue import payload_hash
    clock = Clock()
    q = _queue(tmp_path, clock)
    q.enqueue("done task", kind="gui", idempotency_key="d1")
    q.claim_ready_gui()
    q.complete("d1", "ok")
    calls = []

    def transport(method, path, body, headers):
        calls.append((method, path, json.loads(body or b"{}")))
        if path == "/v1/tasks/ack":
            return 200, {"acked": ["d1"], "count": 1}
        return 200, {"tasks": []}

    out = _client(q, transport, clock).sync()
    assert out["status"] == "ok" and out["acked"] == 1
    assert q.get("d1").acked_at is not None
    assert q.pending_acks() == []

    # Tombstone beyond prune: completed key replays from the
    # cloud after its terminal row was pruned -> not adopted.
    q2 = _queue(tmp_path / "second", clock)
    q2.enqueue("old done", kind="gui", idempotency_key="old1")
    q2.claim_ready_gui()
    q2.complete("old1", "ok")
    with q2._lock:
        q2._conn.execute(
            "INSERT INTO tombstones VALUES (?,?,?,?,?)",
            ("old1", payload_hash("old done", "gui", {}),
             "done", None, clock()))
        q2._conn.execute("DELETE FROM tasks WHERE key='old1'")
        q2._conn.commit()

    def replay(method, path, body, headers):
        if path == "/v1/tasks/ack":
            return 404, {"error": "old worker"}  # ack lost
        return 200, {"tasks": [{
            "idempotency_key": "old1", "goal": "old done",
            "kind": "gui", "payload": {},
            "payload_hash": payload_hash("old done", "gui", {}),
            "status": "ready_gui",
            "expires_at": clock() + 3600, "version": 1,
            "prepared_result": ""}]}

    out = _client(q2, replay, clock).sync()
    assert out["status"] == "ok"
    assert q2.get("old1") is None          # never re-adopted
    assert q2.claim_ready_gui() == []      # never re-executed
    # Explicit re-enqueue of the tombstoned key is a duplicate.
    again = q2.enqueue("old done", kind="gui",
                       idempotency_key="old1")
    assert again.duplicate is True and again.status == "done"


def test_local_key_charset_and_poison_not_head_of_line(tmp_path):
    from friday.cloudqueue import QueueError
    clock = Clock()
    q = _queue(tmp_path, clock)
    for bad in ("has space", "pipe|key", "uniçode", "a/b", ""):
        with pytest.raises(QueueError):
            q.enqueue("goal", idempotency_key=bad)
    # Legacy poison row already in the DB + a good row behind it.
    q.enqueue("good task", kind="gui", idempotency_key="good1")
    with q._lock:
        q._conn.execute(
            "UPDATE tasks SET key='bad key' WHERE key='good1'")
        q._conn.commit()
    q.enqueue("later task", kind="gui", idempotency_key="good2")
    pushed = []

    def transport(method, path, body, headers):
        obj = json.loads(body or b"{}")
        if method == "POST" and path == "/v1/tasks":
            pushed.append(obj["idempotency_key"])
            if obj["idempotency_key"] == "good2":
                return 422, {"error": "bad task"}
            return 201, {"task": {"status": "queued_cloud"}}
        if path == "/v1/tasks/ack":
            return 200, {"acked": [
                a["idempotency_key"] for a in obj["acks"]]}
        return 200, {"tasks": []}

    q.enqueue("third task", kind="gui", idempotency_key="good3")
    out = _client(q, transport, clock).sync()
    assert out["status"] == "ok"
    assert pushed == ["good2", "good3"]  # poison never pushed
    assert q.get("bad key").status == "conflict"
    assert q.get("good2").status == "conflict"   # 422 quarantined
    assert q.get("good3").status == "queued_cloud"


def test_daemon_settle_only_terminal_and_approval_renew(tmp_path):
    os.environ.setdefault("JARVIS_DRY_RUN", "1")
    from friday.cloudqueue import LocalQueue
    from friday.daemon.core import JarvisDaemon
    clock = Clock()
    q = LocalQueue(tmp_path / "profile", clock=clock)
    q.enqueue("gui one", kind="gui", idempotency_key="g1")
    # Sync it to ready_gui state via direct status set.
    q._set("g1", status="ready_gui")
    submits = []
    panel = SimpleNamespace(
        conversation=SimpleNamespace(
            submit_task=lambda goal: (
                submits.append(goal),
                {"id": "panel-1", "status": "waiting_approval"})[1]),
        tasks={"panel-1": SimpleNamespace(
            status="waiting_approval", result="")})
    daemon = JarvisDaemon.__new__(JarvisDaemon)
    daemon.panel = panel
    daemon._governed = lambda: True
    daemon._note_error = lambda *a: None
    claimed = daemon._claim_cloud_tasks(q)
    assert claimed[0]["status"] == "waiting_approval"
    row = q.get("g1")
    assert row.status == "executing"          # not done
    assert row.panel_task_id == "panel-1"     # persisted
    # Lease would have reclaimed: age claimed_at, expire_due
    # must not ready it for a duplicate submit.
    with q._lock:
        q._conn.execute(
            "UPDATE tasks SET claimed_at=? WHERE key='g1'",
            (clock() - 100000,))
        q._conn.commit()
    q.expire_due()
    assert q.get("g1").status == "executing"
    # Next tick polls the panel task, renews, no resubmit.
    claimed = daemon._claim_cloud_tasks(q)
    assert submits == ["gui one"]
    assert claimed[0]["status"] == "waiting_approval"
    # Approval lands, panel task completes: settle with token.
    panel.tasks["panel-1"].status = "done"
    panel.tasks["panel-1"].result = "sent, verified"
    claimed = daemon._claim_cloud_tasks(q)
    assert claimed[0]["status"] == "done"
    assert q.get("g1").status == "done"
    assert submits == ["gui one"]


def test_daemon_queued_running_not_completed(tmp_path):
    from friday.cloudqueue import LocalQueue
    from friday.daemon.core import JarvisDaemon
    clock = Clock()
    q = LocalQueue(tmp_path / "profile", clock=clock)
    for key, status in (("a1", "queued"), ("a2", "running")):
        q.enqueue(f"task {key}", kind="gui", idempotency_key=key)
        q._set(key, status="ready_gui")
    answers = iter([{"id": "p1", "status": "queued"},
                    {"id": "p2", "status": "running"}])
    daemon = JarvisDaemon.__new__(JarvisDaemon)
    daemon.panel = SimpleNamespace(
        conversation=SimpleNamespace(
            submit_task=lambda goal: next(answers)),
        tasks={})
    daemon._governed = lambda: True
    daemon._note_error = lambda *a: None
    claimed = daemon._claim_cloud_tasks(q)
    assert [c["status"] for c in claimed] == ["queued", "running"]
    assert q.get("a1").status == "executing"
    assert q.get("a2").status == "executing"
    assert q.get("a1").panel_task_id == "p1"


# ------------------------------------------------------------ scheduler
def _scheduler(tmp_path, clock, runner=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    gate = ProfileGate(Profile(user_name="Test",
                               autonomy_preset="limitless"))
    return Scheduler(tmp_path, gate, runner=runner, clock=clock)


def test_scheduler_pause_resume_respects_live_lease(tmp_path):
    from friday.brain.scheduler import Job
    clock = Clock()
    ran = []
    sched = _scheduler(
        tmp_path, clock,
        runner=lambda job: ran.append(job.id)
        or {"status": "done"})
    job = sched.create(Job(
        "remind me", "proactive_scheduled", "interval",
        run_at=clock(), interval_seconds=3600))
    # Simulate an in-flight run holding a live lease.
    assert sched._claim(sched.get(job.id), clock())
    paused = sched.pause(job.id)
    assert paused is not None and paused.status == "paused"
    lease = sched._conn.execute(
        "SELECT claim_until FROM jobs WHERE id=?",
        (job.id,)).fetchone()[0]
    assert lease is not None and lease > clock()  # preserved
    resumed = sched.resume(job.id)
    assert resumed is not None and resumed.status == "active"
    lease = sched._conn.execute(
        "SELECT claim_until FROM jobs WHERE id=?",
        (job.id,)).fetchone()[0]
    assert lease is not None and lease > clock()
    # Due but leased: no concurrent duplicate run.
    results = sched.run_due(clock() + 10)
    assert ran == []
    assert any(r["status"] == "claimed_elsewhere"
               for r in results)


def test_scheduler_skip_next_overdue_advances_past_now(tmp_path):
    from friday.brain.scheduler import Job
    clock = Clock()
    sched = _scheduler(tmp_path, clock)
    job = sched.create(Job(
        "hourly", "proactive_scheduled", "interval",
        run_at=clock() - 5 * 3600 - 100, interval_seconds=3600))
    skipped = sched.skip_next(job.id)
    assert skipped.next_run > clock()
    assert skipped.next_run <= clock() + 3600
    daily = sched.create(Job(
        "daily thing", "proactive_scheduled", "daily",
        daily_time="09:00"))
    with sched._lock:
        sched._conn.execute(
            "UPDATE jobs SET next_run=? WHERE id=?",
            (clock() - 10 * 86400, daily.id))
        sched._conn.commit()
    skipped = sched.skip_next(daily.id)
    assert skipped.next_run > clock()
    assert skipped.next_run <= clock() + 86400 + 3600
    # Ends bound: skipping past ends_at ends the job.
    bounded = sched.create(Job(
        "bounded", "proactive_scheduled", "interval",
        run_at=clock() - 7200, interval_seconds=3600,
        ends_at=clock() + 60))
    skipped = sched.skip_next(bounded.id)
    assert skipped.status == "done" and skipped.next_run is None


def test_watcher_fingerprint_middle_change_and_stat_cache(tmp_path):
    from friday.brain import scheduler as sched_mod
    path = tmp_path / "watched.bin"
    data = bytearray(b"A" * 300000)
    path.write_bytes(bytes(data))
    first = sched_mod._fingerprint(str(path))
    # Unchanged stat: cached, file not re-read (make it
    # unreadable; stat still works, cache answers).
    path.chmod(0o000)
    try:
        if not os.access(path, os.R_OK):
            assert sched_mod._fingerprint(str(path)) == first
    finally:
        path.chmod(0o644)
    # Middle change with mtime restored: ctime moves, fuller
    # hash catches it.
    stat = path.stat()
    data[150000] = ord("B")
    path.write_bytes(bytes(data))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert sched_mod._fingerprint(str(path)) != first
    # Large file middle-quarter chunk change also caught.
    big = tmp_path / "big.bin"
    big.write_bytes(b"C" * (6 * 1024 * 1024))
    fp1 = sched_mod._fingerprint(str(big))
    with big.open("r+b") as fh:
        fh.seek(3 * 1024 * 1024)
        fh.write(b"D")
    stat = big.stat()
    os.utime(big, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert sched_mod._fingerprint(str(big)) != fp1


def test_scheduler_terminal_retention_prune(tmp_path):
    from friday.brain.scheduler import Job, _MAX_TERMINAL_JOBS
    clock = Clock()
    sched = _scheduler(tmp_path, clock)
    with sched._lock:
        for i in range(_MAX_TERMINAL_JOBS + 50):
            sched._conn.execute(
                "INSERT INTO jobs (id,goal,toggle,kind,status,"
                "created_at,last_run,last_status,missed_policy) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (f"old-{i}", "g", "proactive_scheduled", "once",
                 "done", clock() + i, clock() + i, "done",
                 "skip"))
        sched._conn.commit()
    sched.create(Job("fresh", "proactive_scheduled", "once",
                     run_at=clock() + 3600))
    terminal = sched._conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE status NOT IN "
        "('active','paused')").fetchone()[0]
    assert terminal <= _MAX_TERMINAL_JOBS
    # Newest terminal rows kept, oldest pruned.
    assert sched.get(f"old-{_MAX_TERMINAL_JOBS + 49}") is not None
    assert sched.get("old-0") is None


# --------------------------------------------------------------- memory
def _brain(tmp_path, clock=None):
    from friday.memory_brain import MemoryBrain
    return MemoryBrain(tmp_path, clock=clock or Clock())


def test_forget_domain_sweeps_derived_copies(tmp_path):
    brain = _brain(tmp_path)
    brain.set_consent("whatsapp", True)
    brain.remember("picnic plan with cousins at lake",
                   tier="semantic", domain="whatsapp",
                   source="export", subject="picnic")
    brain.remember("keep this personal fact about tea",
                   tier="semantic", domain="personal")
    brain.apply_core_block(
        "notes",
        "remember: picnic plan with cousins at lake always",
        approved=True)
    brain.propose_core_block(
        "notes2", "picnic plan with cousins at lake draft")
    out = brain.forget(domain="whatsapp")
    assert out["deleted"] == 1
    assert out["derived_deleted"] >= 2
    assert brain.core_context()["blocks"] == []
    proposals = brain._conn.execute(
        "SELECT count(*) FROM core_block_proposals").fetchone()[0]
    assert proposals == 0
    graph = brain._conn.execute(
        "SELECT count(*) FROM graph_edges WHERE fact LIKE "
        "'%picnic%'").fetchone()[0]
    assert graph == 0
    assert brain.recall("personal fact tea")["items"]


def test_forget_exact_text_derived_whole_match_only(tmp_path):
    brain = _brain(tmp_path)
    brain.remember("favourite colour is green", tier="semantic")
    brain.apply_core_block(
        "longer", "favourite colour is green and also blue "
        "on weekends", approved=True)
    brain.apply_core_block(
        "exact", "favourite colour is green", approved=True)
    out = brain.forget(exact_text="favourite colour is green")
    assert out["deleted"] == 1
    names = [b["name"] for b in brain.core_context()["blocks"]]
    assert names == ["longer"]  # substring copy survives


def test_duplicate_remember_merges_upgrades(tmp_path):
    clock = Clock()
    brain = _brain(tmp_path, clock)
    first = brain.remember("call the dentist tomorrow",
                           tier="episodic", modality="plan")
    trigger = clock() + 86400
    dup = brain.remember("call the dentist tomorrow",
                         tier="prospective", modality="fact",
                         trigger_at=trigger)
    assert dup["status"] == "duplicate"
    assert dup["id"] == first["id"]
    assert dup["tier"] == "prospective"
    assert dup["modality"] == "fact"
    assert dup["trigger_at"] == trigger
    due = brain.due_prospective(now=trigger + 1)
    assert [d["id"] for d in due] == [first["id"]]
    # Weaker restatement does not lose prospective/trigger.
    dup2 = brain.remember("call the dentist tomorrow",
                          tier="working", modality="hypothetical")
    assert dup2["tier"] == "prospective"
    assert dup2["modality"] == "fact"
    assert dup2["trigger_at"] == trigger
    row = brain._conn.execute(
        "SELECT tier,modality,trigger_at,expires_at "
        "FROM brain_items WHERE id=?", (first["id"],)).fetchone()
    assert row[0] == "prospective" and row[2] == trigger
    assert row[3] is None  # expiry never shortened to working TTL


def test_recall_exact_needle_not_crowded(tmp_path):
    brain = _brain(tmp_path)
    for i in range(400):
        brain.remember(f"common words about meeting number {i}",
                       tier="semantic", importance=0.9)
    brain.remember("common words zqxneedle meeting",
                   tier="semantic", importance=0.1)
    out = brain.recall("common words zqxneedle meeting", limit=5)
    texts = [i["text"] for i in out["items"]]
    assert texts and "zqxneedle" in texts[0]


def test_recall_screens_secret_in_source_thread_person(tmp_path):
    brain = _brain(tmp_path)
    brain.remember("ordinary fact about trains", tier="semantic")
    with brain._lock:
        brain._conn.execute(
            "UPDATE brain_items SET source=?, thread=?, "
            "person_id=? WHERE text LIKE '%trains%'",
            ("api_key=sk-live-1234567890abcdef",
             "thread-secret-123", "person-1"))
        brain._conn.commit()
    out = brain.recall("ordinary fact trains")
    assert out["items"] == []


def test_consolidate_superseded_graph_retention_cap(tmp_path):
    brain = _brain(tmp_path)
    brain.remember("current fact about rivers", tier="semantic")
    now = time.time()
    with brain._lock:
        for i in range(1200):
            brain._conn.execute(
                "INSERT INTO brain_items (id,tier,domain,subject,"
                "predicate,text,ts,status,hash) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (f"sup-{i}", "semantic", "personal", "s", "p",
                 f"old fact {i}", now + i, "superseded",
                 f"hash-{i}"))
            brain._conn.execute(
                "INSERT INTO graph_edges (id,source_entity,"
                "relation,fact,item_id,learned_at,valid_to) "
                "VALUES (?,?,?,?,?,?,?)",
                (f"edge-{i}", "s", "p", f"old fact {i}",
                 f"sup-{i}", now + i, now + i))
        brain._conn.commit()
    brain.consolidate()
    superseded = brain._conn.execute(
        "SELECT count(*) FROM brain_items WHERE "
        "status='superseded'").fetchone()[0]
    assert superseded <= 1000
    stale_edges = brain._conn.execute(
        "SELECT count(*) FROM graph_edges WHERE "
        "valid_to IS NOT NULL").fetchone()[0]
    assert stale_edges <= 2000
    # Hash dedup index exists.
    indexes = {r[1] for r in brain._conn.execute(
        "PRAGMA index_list(brain_items)")}
    assert "idx_brain_hash" in indexes
    assert brain.recall("current fact rivers")["items"]

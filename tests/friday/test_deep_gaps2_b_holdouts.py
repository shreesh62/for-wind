"""Deep-gaps2 lane B holdouts: offline/cloud queue/scheduler/
memory/daemon settle/idempotency/watchers/retention.
Dry-run, fakes only; PC untouched, voice off, T21 gated."""
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = "k7Qx9mZ2vR8tY4wN6pL3sD5fH1jK9xQ2"
NOW = 1_800_000_000.0


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


def _queue(tmp_path, clock=None):
    from friday.cloudqueue import LocalQueue
    return LocalQueue(tmp_path / "profile", clock=clock or Clock())


def _client(queue, transport, clock=None):
    from friday.cloudqueue import CloudQueueClient, RequestSigner
    signer = RequestSigner("device-1", lambda: SECRET,
                           clock=clock or Clock())
    return CloudQueueClient(queue, signer, transport)


# ---------------------------------------------------------------- cloud
def test_worker_normalize_casefold_and_js_whitespace(tmp_path):
    if shutil.which("node") is None:
        pytest.skip("node not available")
    from friday.cloudqueue.core import _normalize_goal
    src = (ROOT / "cloudflare-queue" / "worker.js").read_text(
        encoding="utf-8")
    start = src.index("function normalizeGoal")
    end = src.index("\n}\n", start) + 3
    goals = ["Straße öffnen!", "ΟΣ ΣΣ ς", "a\ufeffb", "a\x85b",
             "ﬀ ﬁle", "Ꭰᏸ test", "ᾈ ᾀ", "µ ϐ ϕ", "İSTANBUL",
             "ŉ ſ", "և ﬓ", "open\u00a0notes", "a\u2028b",
             "ΐ ΰ", "  Open   Notes...  "]
    harness = tmp_path / "norm.mjs"
    harness.write_text(
        src[start:end] + "\nconsole.log(JSON.stringify("
        + json.dumps(goals) + ".map(normalizeGoal)));\n",
        encoding="utf-8")
    proc = subprocess.run(["node", str(harness)],
                          capture_output=True, text=True,
                          encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    for goal, norm in zip(goals, json.loads(proc.stdout)):
        assert norm == _normalize_goal(goal), goal


def test_enqueue_refuses_worker_rejected_goals_and_ints(tmp_path):
    from friday.cloudqueue import QueueError
    q = _queue(tmp_path)
    for goal in ("bad\x01goal", "bad\x0bgoal", "bad\x7fgoal"):
        with pytest.raises(QueueError):
            q.enqueue(goal)
    # Tab/newline goals the Worker accepts still queue.
    assert q.enqueue("line one\nline\ttwo").status == \
        "queued_local"
    with pytest.raises(QueueError):
        q.enqueue("big", payload={"n": 2 ** 53})
    ok = q.enqueue("edge", payload={"n": 2 ** 53 - 1})
    assert ok.status == "queued_local"
    with pytest.raises(QueueError):
        q.enqueue("nested", payload={"a": [-(2 ** 53)]})


def test_corrupt_status_fails_and_prunes(tmp_path):
    q = _queue(tmp_path)
    q.enqueue("real", idempotency_key="real1")
    q._conn.execute(
        "INSERT INTO tasks (key,goal,kind,payload,"
        "payload_hash,status,created_at,expires_at,version) "
        "VALUES ('corrupt1','g','gui','{}','h','weird',1,1,1)")
    q._conn.commit()
    q.expire_due()
    assert q.get("corrupt1").status == "failed"
    assert {"idempotency_key": "corrupt1",
            "status": "failed"} in q.pending_acks()
    # No longer counted against the active cap.
    active = q._conn.execute(
        "SELECT count(*) FROM tasks WHERE status NOT IN "
        "('done','expired','conflict','failed')").fetchone()[0]
    assert active == 1


def test_empty_claim_token_is_not_lease_proof(tmp_path):
    from friday.cloudqueue import QueueError
    q = _queue(tmp_path)
    q.enqueue("claim me", kind="gui", idempotency_key="c1")
    claimed = q.claim_ready_gui()
    assert claimed and claimed[0].claim_token
    q._conn.execute(
        "UPDATE tasks SET claim_token='' WHERE key='c1'")
    q._conn.commit()
    for call in (
            lambda: q.complete("c1", "done", claim_token=""),
            lambda: q.fail("c1", "no", claim_token=""),
            lambda: q.renew_claim("c1", claim_token=""),
            lambda: q.complete("c1", "done", claim_token=123)):
        with pytest.raises(QueueError):
            call()
    assert q.get("c1").status == "executing"
    with pytest.raises(QueueError):
        q.complete("c1", "done", panel_task_id="bad\x01id")


def test_queue_limit_and_mark_acked_type_guards(tmp_path):
    q = _queue(tmp_path)
    q.enqueue("a", idempotency_key="a")
    q._set("a", status="done")
    assert q.mark_acked("a") == 0       # string is not a list
    assert q.pending_acks()              # still unacked
    assert q.mark_acked(["a"]) >= 1
    assert q.pending_acks("x") == []
    assert q.pending_acks(None) == []
    assert q.executing_claims(None) == []
    assert q.executing_claims(float("nan")) == []


def test_sync_payload_corrupt_remote_preserves_local(tmp_path):
    q = _queue(tmp_path)
    q.enqueue("open notepad", kind="gui", idempotency_key="k1")
    q._set("k1", status="queued_cloud")

    def transport(method, path, body, headers):
        if method == "GET":
            return 200, {"tasks": [{
                "idempotency_key": "k1", "goal": "open notepad",
                "kind": "gui", "payload": {},
                "payload_corrupt": True,
                "payload_hash": "deadbeef",
                "status": "ready_gui", "version": 2,
                "expires_at": NOW + 86400}], "next_cursor": ""}
        return 200, {"acked": []}

    out = _client(q, transport).sync()
    assert out["conflicts"] == 1
    assert q.get("k1").status == "queued_cloud"  # not conflicted


def test_sync_push_clamps_version_and_expiry(tmp_path):
    q = _queue(tmp_path)
    q.enqueue("v task", idempotency_key="kv")
    q._conn.execute(
        "UPDATE tasks SET version=5000, expires_at=? "
        "WHERE key='kv'", (NOW + 900 * 86400,))
    q._conn.commit()
    seen = []

    def transport(method, path, body, headers):
        if method == "POST" and path == "/v1/tasks":
            seen.append(json.loads(body))
            return 201, {"task": {"idempotency_key": "kv",
                                  "status": "queued_cloud"}}
        if method == "GET":
            return 200, {"tasks": [], "next_cursor": ""}
        return 200, {"acked": []}

    out = _client(q, transport).sync()
    assert out["pushed"] == 1
    assert seen[0]["version"] == 1000
    assert seen[0]["expires_at"] <= NOW + 30 * 86400


def test_sync_legacy_secret_goal_quarantined_not_pushed(tmp_path):
    q = _queue(tmp_path)
    q._conn.execute(
        "INSERT INTO tasks (key,goal,kind,payload,"
        "payload_hash,status,created_at,expires_at,version) "
        "VALUES ('ks','use password hunter2secret now','gui',"
        "'{}','h','queued_local',?,?,1)",
        (NOW, NOW + 86400))
    q._conn.commit()
    bodies = []

    def transport(method, path, body, headers):
        bodies.append(body.decode("utf-8", "replace"))
        if method == "GET":
            return 200, {"tasks": [], "next_cursor": ""}
        return 200, {"acked": ["ks"]}

    out = _client(q, transport).sync()
    assert out["pushed"] == 0 and out["conflicts"] == 1
    assert q.get("ks").status == "conflict"
    assert all("hunter2secret" not in b
               and "[redacted]" not in b for b in bodies)


def test_executing_claims_rotate_by_claim_time(tmp_path):
    clock = Clock()
    q = _queue(tmp_path, clock)
    for i in range(3):
        q.enqueue(f"task {i}", kind="gui",
                  idempotency_key=f"k{i}")
    claimed = q.claim_ready_gui()
    # Renew the oldest: it must go behind unpolled leases so
    # a >page executing set cannot starve the tail forever.
    clock.t += 60
    first = claimed[0]
    assert q.renew_claim(
        first.idempotency_key,
        claim_token=first.claim_token,
        panel_task_id="p0")
    order = [c.idempotency_key
             for c in q.executing_claims(limit=2)]
    assert first.idempotency_key not in order
    assert len(order) == 2


# ------------------------------------------------------------ scheduler
def _scheduler(tmp_path, clock, runner=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    gate = ProfileGate(Profile(user_name="Test",
                               autonomy_preset="limitless"))
    return Scheduler(tmp_path, gate, runner=runner, clock=clock)


def test_watcher_unreadable_never_fires_or_consumes(
        tmp_path, monkeypatch):
    from friday.brain import scheduler as sched_mod
    from friday.brain.scheduler import Job
    clock = Clock()
    ran = []
    sched = _scheduler(
        tmp_path, clock,
        runner=lambda job: ran.append(job.id)
        or {"status": "done"})
    path = tmp_path / "w.txt"
    path.write_text("hello", encoding="utf-8")
    job = sched.create(Job(
        "watch it", "proactive_scheduled", "watch_file",
        watch_path=str(path)))
    state = sched.get(job.id).watch_state
    monkeypatch.setattr(
        sched_mod, "_fingerprint",
        lambda p: "unreadable:PermissionError:1:2:5")
    assert sched.run_due(clock() + 10) == []
    assert ran == []
    assert sched.get(job.id).watch_state == state
    monkeypatch.undo()
    # Real change after access returns still fires once.
    path.write_text("changed content", encoding="utf-8")
    results = sched.run_due(clock() + 20)
    assert ran == [job.id]
    assert results[0]["status"] == "done"
    # Deletion is a change and fires.
    path.unlink()
    sched.run_due(clock() + 30)
    assert ran == [job.id, job.id]


def test_notification_corrupt_read_bounded(tmp_path):
    clock = Clock()
    sched = _scheduler(tmp_path, clock)
    for i in range(1100):
        sched._conn.execute(
            "INSERT INTO notifications VALUES (?,?,?,?,2)",
            (f"n{i}", NOW + i, "t", "b"))
    sched._conn.commit()
    sched.add_notification("fresh", "b")
    total = sched._conn.execute(
        "SELECT COUNT(*) FROM notifications").fetchone()[0]
    assert total <= 1001  # unread cap + the fresh one
    assert sched._conn.execute(
        "SELECT COUNT(*) FROM notifications "
        "WHERE read NOT IN (0,1)").fetchone()[0] == 0


def test_resume_shifts_retry_after(tmp_path):
    from friday.brain.scheduler import Job
    clock = Clock()
    sched = _scheduler(tmp_path, clock)
    job = sched.create(Job(
        "hourly", "proactive_scheduled", "interval",
        run_at=clock() + 3600, interval_seconds=3600))
    sched._conn.execute(
        "UPDATE jobs SET retry_after=? WHERE id=?",
        (clock() + 1800, job.id))
    sched._conn.commit()
    assert sched.pause(job.id) is not None
    clock.t += 7200
    resumed = sched.resume(job.id)
    assert resumed is not None
    assert resumed.next_run == NOW + 3600 + 7200
    assert resumed.retry_after == NOW + 1800 + 7200


# --------------------------------------------------------------- memory
def _brain(tmp_path, clock=None):
    from friday.memory_brain import MemoryBrain
    return MemoryBrain(tmp_path, clock=clock or Clock())


def test_memory_duplicate_variants_merge(tmp_path):
    brain = _brain(tmp_path)
    first = brain.remember("Favourite colour blue hai")
    again = brain.remember("favourite  colour blue hai.")
    assert again["status"] == "duplicate"
    assert again["id"] == first["id"]
    texts = [i["text"] for i in
             brain.recall("favourite colour")["items"]]
    assert texts == ["Favourite colour blue hai"]


def test_forget_person_tombstone_scoped(tmp_path):
    brain = _brain(tmp_path)
    brain.remember("Rahul lives in Pune", person_id="rahul")
    assert brain.forget(person_id="rahul")["deleted"] == 1
    # Same words about another person are a different fact.
    out = brain.remember("Rahul lives in Pune",
                         person_id="priya")
    assert out["status"] == "active"
    # Re-learning the forgotten person's copy still blocks.
    assert brain.remember(
        "Rahul lives in Pune",
        person_id="rahul")["status"] == "tombstoned"


def test_forget_contains_matches_subject_and_exact_long(
        tmp_path):
    brain = _brain(tmp_path)
    brain.remember("lives in Pune", subject="Rahul",
                   predicate="city")
    assert brain.forget(contains="Rahul")["deleted"] == 1
    assert brain.recall("Pune")["items"] == []
    long_text = " ".join(["detail"] * 600) + " endmark"
    brain.remember(long_text)
    assert brain.forget(exact_text=long_text)["deleted"] == 1


def test_future_valid_from_no_recall_gap(tmp_path):
    clock = Clock()
    brain = _brain(tmp_path, clock)
    brain.remember("City Pune hai", subject="me",
                   predicate="city")
    brain.remember("City Mumbai hai", subject="me",
                   predicate="city",
                   valid_from=NOW + 86400)
    now_texts = [i["text"] for i in
                 brain.recall("city")["items"]]
    assert now_texts == ["City Pune hai"]
    clock.t += 2 * 86400
    later = [i["text"] for i in brain.recall("city")["items"]]
    assert later and later[0] == "City Mumbai hai"
    assert "City Pune hai" not in later


def test_expires_before_valid_from_rejected(tmp_path):
    brain = _brain(tmp_path)
    out = brain.remember("future fact", ttl_s=60,
                         valid_from=NOW + 86400)
    assert out["status"] == "rejected"
    assert brain.recall("future fact")["items"] == []


def test_consolidate_never_merges_number_or_negation(tmp_path):
    brain = _brain(tmp_path)
    base = ("the meeting with the design team about the "
            "quarterly roadmap review is scheduled in the "
            "main conference room on floor three at")
    brain.remember(base + " 10")
    brain.remember(base + " 11")
    base2 = ("the design team meeting about the quarterly "
             "roadmap review in the main conference room "
             "on floor three is")
    brain.remember(base2 + " confirmed")
    brain.remember(base2 + " not confirmed")
    out = brain.consolidate()
    assert out["merged_near_duplicates"] == 0
    texts = [i["text"] for i in
             brain.recall("meeting roadmap", limit=10)["items"]]
    assert any(t.endswith(" 10") for t in texts)
    assert any(t.endswith(" 11") for t in texts)
    assert any(t.endswith("not confirmed") for t in texts)


def test_recall_long_query_needle_beyond_first_tokens(tmp_path):
    brain = _brain(tmp_path)
    for i in range(400):
        brain.remember(
            f"filler fact number {i} about cooking travel "
            "music sports weather school friends family")
    brain.remember("zebraquixotic needle fact")
    query = " ".join(f"word{i}" for i in range(20)) \
        + " zebraquixotic"
    texts = [i["text"] for i in brain.recall(query)["items"]]
    assert texts and texts[0] == "zebraquixotic needle fact"

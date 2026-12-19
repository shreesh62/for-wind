"""Slice 7 cloud queue: offline/duplicate/replay/expired/conflict."""
import json
import threading

import pytest

from friday.cloudqueue import (CloudQueueClient, ConflictError,
                               LocalQueue, QueueError, RequestSigner,
                               payload_hash, verify_signature)

SECRET = "test-queue-secret-not-real"


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def make(tmp_path, clock=None):
    return LocalQueue(tmp_path / "profile", clock=clock or Clock())


class FakeCloud:
    """In-memory Worker mirror: idempotency + prepare semantics."""

    def __init__(self, clock):
        self.tasks = {}
        self.clock = clock
        self.online = True
        self.nonces = set()

    def transport(self, method, path, body, headers):
        if not self.online:
            raise OSError("network unreachable")
        # verify signature like the Worker does
        assert verify_signature(
            SECRET, method, path, body, headers, now=self.clock(),
            seen_nonces=self.nonces), "bad signature reached cloud"
        obj = json.loads(body or b"{}")
        if method == "POST":
            key = obj["idempotency_key"]
            if key in self.tasks:
                if self.tasks[key]["payload_hash"] != obj["payload_hash"]:
                    return 409, {"error": "conflict"}
                return 200, {"duplicate": True}
            status = "ready_gui" if obj["kind"] == "gui" else "prepared"
            self.tasks[key] = {**obj, "status": status,
                               "prepared_result": "cloud prepared"}
            return 201, {"task": {"status": "queued_cloud"}}
        return 200, {"tasks": list(self.tasks.values())}


def client(queue, cloud, clock, enabled=True):
    signer = RequestSigner("device-1", lambda: SECRET, clock=clock)
    return CloudQueueClient(queue, signer, cloud.transport,
                            enabled=enabled)


def test_enqueue_offline_then_sync_prepare_and_gui(tmp_path):
    clock = Clock()
    q = make(tmp_path, clock)
    cloud = FakeCloud(clock)
    cloud.online = False
    q.enqueue("research colleges", kind="research",
              idempotency_key="k1")
    q.enqueue("open Gmail and reply", kind="gui", idempotency_key="k2")
    out = client(q, cloud, clock).sync()
    assert out["status"] == "offline"
    assert q.get("k1").status == "queued_local"   # kept, not lost
    cloud.online = True
    out = client(q, cloud, clock).sync()
    assert out["status"] == "ok" and out["pushed"] == 2
    assert q.get("k1").status == "prepared"
    assert q.get("k1").prepared_result == "cloud prepared"
    assert q.get("k2").status == "ready_gui"      # never cloud-done


def test_duplicate_enqueue_and_completion_idempotent(tmp_path):
    q = make(tmp_path)
    a = q.enqueue("task", idempotency_key="dup")
    b = q.enqueue("task", idempotency_key="dup")
    assert b.duplicate and a.idempotency_key == b.idempotency_key
    assert len(q.list()) == 1
    q.claim_ready_gui()
    done = q.complete("dup", "ok")
    again = q.complete("dup", "ok again")
    assert done.status == "done" and again.duplicate
    assert again.result == "ok"


def test_same_key_different_payload_conflict(tmp_path):
    q = make(tmp_path)
    q.enqueue("task one", idempotency_key="c1")
    with pytest.raises(ConflictError):
        q.enqueue("task two", idempotency_key="c1")


def test_huge_payload_and_bad_inputs_rejected(tmp_path):
    q = make(tmp_path)
    with pytest.raises(QueueError):
        q.enqueue("x" * 200_000)
    with pytest.raises(QueueError):
        q.enqueue("ok", payload={"blob": "y" * 100_000})
    with pytest.raises(QueueError):
        q.enqueue("")
    with pytest.raises(QueueError):
        q.enqueue("ok", kind="teleport")
    with pytest.raises(QueueError):
        q.enqueue("ok", ttl_seconds=31 * 86400)
    with pytest.raises(QueueError):
        q.enqueue("ok", ttl_seconds=-5)


def test_devanagari_hinglish_task_roundtrip(tmp_path):
    clock = Clock()
    q = make(tmp_path, clock)
    cloud = FakeCloud(clock)
    goal = "मम्मी को WhatsApp par message bhejo, कल सुबह 9 baje"
    q.enqueue(goal, kind="gui", idempotency_key="hi1",
              payload={"note": "हिंदी में लिखना"})
    assert client(q, cloud, clock).sync()["status"] == "ok"
    assert q.get("hi1").goal == goal
    assert cloud.tasks["hi1"]["goal"] == goal


def test_expired_never_claimed_or_synced(tmp_path):
    clock = Clock()
    q = make(tmp_path, clock)
    q.enqueue("stale", kind="gui", idempotency_key="e1",
              ttl_seconds=60)
    clock.t += 120
    assert q.expire_due() == 1
    assert q.get("e1").status == "expired"
    assert q.claim_ready_gui() == []


def test_claim_exactly_once_concurrent(tmp_path):
    q = make(tmp_path)
    q.enqueue("gui task", kind="gui", idempotency_key="g1")
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(q.claim_ready_gui()))
        for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    claimed = [task for batch in results for task in batch]
    assert len(claimed) == 1


def test_signature_replay_and_stale_and_tamper(tmp_path):
    clock = Clock()
    signer = RequestSigner("device-1", lambda: SECRET, clock=clock)
    body = b'{"a":1}'
    headers = signer.sign("POST", "/v1/tasks", body)
    seen = set()
    assert verify_signature(SECRET, "POST", "/v1/tasks", body,
                            headers, now=clock(), seen_nonces=seen)
    # replay: same nonce again
    assert not verify_signature(SECRET, "POST", "/v1/tasks", body,
                                headers, now=clock(),
                                seen_nonces=seen)
    # tampered body
    h2 = signer.sign("POST", "/v1/tasks", body)
    assert not verify_signature(SECRET, "POST", "/v1/tasks",
                                b'{"a":2}', h2, now=clock())
    # stale timestamp
    h3 = signer.sign("POST", "/v1/tasks", body)
    assert not verify_signature(SECRET, "POST", "/v1/tasks", body,
                                h3, now=clock() + 10_000)
    # wrong secret / missing headers
    assert not verify_signature("wrong", "POST", "/v1/tasks", body,
                                signer.sign("POST", "/v1/tasks", body),
                                now=clock())
    assert not verify_signature(SECRET, "POST", "/v1/tasks", body,
                                {}, now=clock())
    # secret never in headers
    assert SECRET not in json.dumps(headers)


def test_cloud_conflict_and_gui_done_downgraded(tmp_path):
    clock = Clock()
    q = make(tmp_path, clock)
    q.enqueue("local version", kind="gui", idempotency_key="x1")

    def transport(method, path, body, headers):
        if method == "POST":
            return 201, {}
        return 200, {"tasks": [{
            "idempotency_key": "x1", "goal": "local version",
            "kind": "gui", "payload": {},
            "payload_hash": payload_hash("local version", "gui", {}),
            "status": "done", "expires_at": clock() + 3600,
            "version": 2, "prepared_result": "cloud claims done"}]}
    signer = RequestSigner("d", lambda: SECRET, clock=clock)
    CloudQueueClient(q, signer, transport).sync()
    # cloud can never mark GUI done; desktop still executes
    assert q.get("x1").status == "ready_gui"

    q.enqueue("another", kind="research", idempotency_key="x2")

    def conflict_transport(method, path, body, headers):
        if method == "POST":
            return 409, {"error": "conflict"}
        return 200, {"tasks": []}
    out = CloudQueueClient(q, signer, conflict_transport).sync()
    assert out["conflicts"] == 1
    assert q.get("x2").status == "conflict"


def test_adopt_task_created_while_laptop_off(tmp_path):
    clock = Clock()
    q = make(tmp_path, clock)

    def transport(method, path, body, headers):
        return 200, {"tasks": [{
            "idempotency_key": "phone1", "goal": "book cab tomorrow",
            "kind": "gui", "payload": {},
            "payload_hash": payload_hash("book cab tomorrow", "gui", {}),
            "status": "ready_gui", "expires_at": clock() + 86400,
            "version": 1, "prepared_result": ""}]}
    signer = RequestSigner("d", lambda: SECRET, clock=clock)
    out = CloudQueueClient(q, signer, transport).sync()
    assert out["pulled"] == 1
    assert q.get("phone1").status == "ready_gui"
    assert [t.idempotency_key for t in q.claim_ready_gui()] == ["phone1"]


def test_disabled_queue_sync_noop_and_corrupt_db(tmp_path):
    clock = Clock()
    q = make(tmp_path, clock)
    cloud = FakeCloud(clock)
    q.enqueue("held", idempotency_key="h1")
    out = client(q, cloud, clock, enabled=False).sync()
    assert out["status"] == "disabled"
    assert cloud.tasks == {}
    q.close()
    # corrupt the DB file: quarantine + fresh queue, no crash
    db = tmp_path / "profile" / "cloud-queue.db"
    db.write_bytes(b"not a database at all" * 50)
    q2 = LocalQueue(tmp_path / "profile", clock=clock)
    assert q2.quarantined
    q2.enqueue("fresh start", idempotency_key="f1")
    assert q2.get("f1").status == "queued_local"
    assert q2.status_view()["quarantined_db"]


def test_finished_work_never_resurrected(tmp_path):
    clock = Clock()
    q = make(tmp_path, clock)
    q.enqueue("done task", kind="gui", idempotency_key="d1")
    q.claim_ready_gui()
    q.complete("d1", "sent, verified in Sent")

    def transport(method, path, body, headers):
        return 200, {"tasks": [{
            "idempotency_key": "d1", "goal": "done task", "kind": "gui",
            "payload": {},
            "payload_hash": payload_hash("done task", "gui", {}),
            "status": "ready_gui", "expires_at": clock() + 3600,
            "version": 5, "prepared_result": "replay"}]}
    signer = RequestSigner("d", lambda: SECRET, clock=clock)
    CloudQueueClient(q, signer, transport).sync()
    assert q.get("d1").status == "done"
    assert q.claim_ready_gui() == []

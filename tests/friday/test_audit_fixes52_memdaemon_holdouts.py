"""audit-fixes52 memdaemon holdouts: residual defects, unseen variants."""
import json
import time

import pytest


# --- contradictory verdicts: every copy must agree -------------------


# --- secret-labelled keys ---------------------------------------------
def test_secret_keys_widened_metadata_and_daemon_safe_value():
    from friday.daemon.core import _safe_value
    from friday.memory.interfaces import clean_metadata
    raw = {"totp": "plain123", "cvc": "plain234",
           "card_number": "plain345", "security_answer": "plain456",
           "recovery_phrase": "plain567", "two_factor": "plain678",
           "signing_key": "plain789", "ssh_key": "plain890",
           "passphrase": "plain901", "pwd": "plain012",
           "encryption_key": "plain111", "access_key": "plain222",
           "jwt": "plain333", "csrf": "plain444",
           "seed_phrase": "plain555", "mnemonic": "plain666",
           "auth": "plain777", "author": "Shreesh",
           "verification_status": "verified"}
    for out in (clean_metadata(raw), _safe_value(raw)):
        dumped = json.dumps(out)
        for value in raw.values():
            if value.startswith("plain"):
                assert value not in dumped, out
        assert out["author"] == "Shreesh"
        assert out["verification_status"] == "verified"


def test_lock_holder_secret_keys_dropped():
    from friday.daemon.lock import AlreadyRunning
    exc = AlreadyRunning({"pid": 123, "totp": "plain123",
                          "security_answer": "plain456",
                          "jwt": "plain333", "card_number": "plain345",
                          "author": "Shreesh"})
    dumped = json.dumps(exc.holder)
    assert "plain" not in dumped
    assert exc.holder["author"] == "Shreesh"


def test_observer_send_variants_and_secret_steps():
    from friday.memory_import.observer import ObservationPlan
    for action in ("send_message ", "SEND", "send-message",
                   "send\u200bmessage", "Reply"):
        plan = ObservationPlan(
            True, "preview_only", steps=[{"action": action}])
        assert plan.to_dict()["allowed"] is False, action
    plan = ObservationPlan(
        True, "preview_only",
        steps=[{"action": "read_preview", "chat": "Bob",
                "totp": "plain123",
                "note": "password=hunter2secretvalue"}],
        warnings=["password=hunter2secretvalue"])
    dumped = json.dumps(plan.to_dict())
    assert "plain123" not in dumped
    assert "hunter2secretvalue" not in dumped
    assert plan.to_dict()["allowed"] is True


# --- duplicate JSON / corrupt linked records ---------------------------
def test_heartbeat_duplicate_json_keys_corrupt(tmp_path):
    from friday.daemon.core import JarvisDaemon
    (tmp_path / "heartbeat.json").write_text(
        '{"state": "stopped", "state": "running",'
        f' "heartbeat_at": {time.time()}}}', encoding="utf-8")
    assert JarvisDaemon.read_heartbeat(tmp_path) is None


def test_cloudqueue_duplicate_payload_keys_fail_closed(tmp_path):
    from friday.cloudqueue.core import LocalQueue
    queue = LocalQueue(tmp_path)
    queue.enqueue("do thing", idempotency_key="k1")
    with queue._lock:
        queue._conn.execute(
            "UPDATE tasks SET payload=? WHERE key=?",
            ('{"a": 1, "a": 2}', "k1"))
        queue._conn.commit()
    assert queue.get("k1").status == "failed"


def test_brain_diff_duplicate_keys_and_self_merge(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    brain = MemoryBrain(tmp_path)
    brain.remember("alpha fact about tea", tier="semantic",
                   domain="personal")
    rows = brain._conn.execute(
        "SELECT id FROM brain_items").fetchall()
    item_id = rows[0][0]
    brain._conn.execute(
        "INSERT INTO consolidation_diffs VALUES (?,?,?, ?,NULL)",
        ("dup1", '{"merges": [], "merges": [{"keep": "x",'
         f' "drop": "{item_id}"}}], "prunes": []}}',
         "pending", time.time()))
    brain._conn.execute(
        "INSERT INTO consolidation_diffs VALUES (?,?,?, ?,NULL)",
        ("self1", json.dumps({"merges": [
            {"keep": item_id, "drop": item_id}], "prunes": []}),
         "pending", time.time()))
    brain._conn.commit()
    assert brain.decide_consolidation(
        "dup1", approved=True)["status"] == "corrupt_diff"
    out = brain.decide_consolidation("self1", approved=True)
    assert out["applied"] == 0
    status = brain._conn.execute(
        "SELECT status FROM brain_items WHERE id=?",
        (item_id,)).fetchone()[0]
    assert status == "active"


# --- embeddings explicit failure beside vector/order -------------------
def test_embeddings_failure_beside_success_rejected():
    from friday.memory_brain.embeddings import HttpEmbedder, HttpReranker
    with pytest.raises(ValueError):
        HttpEmbedder._validated_vector(
            {"ok": False, "data": [{"embedding": [1.0, 0.0]}]})
    with pytest.raises(ValueError):
        HttpEmbedder._validated_vector(
            {"status": "partial-failure",
             "data": [{"embedding": [1.0, 0.0]}]})
    with pytest.raises(ValueError):
        HttpReranker._validated_order(
            {"ok": False,
             "results": [{"index": 0, "score": 1.0}]}, 1)
    with pytest.raises(ValueError):
        HttpReranker._validated_order(
            {"verdict": "failed",
             "results": [{"index": 0, "score": 1.0}]}, 1)


def test_embeddings_duplicate_json_response_rejected(monkeypatch):
    import friday.memory_brain.embeddings as emb

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size=-1):
            return (b'{"ok": false, "ok": true,'
                    b' "data": [{"embedding": [1.0, 0.0]}]}')

    class _Opener:
        def open(self, req, timeout=None):
            return _Resp()

    monkeypatch.setattr(
        emb.urllib.request, "build_opener", lambda *a: _Opener())
    with pytest.raises(ValueError):
        emb._post_json("http://127.0.0.1:1/embeddings", {}, 1.0)


# --- import secret hint --------------------------------------------------
def test_import_secret_hint_widened():
    from friday.memory_import.store import _SECRET_HINT
    for text in ("totp=plain123", "jwt=plain333",
                 "passphrase=plain901",
                 "security answer: plain456",
                 "recovery phrase: plain567"):
        assert _SECRET_HINT.search(text), text

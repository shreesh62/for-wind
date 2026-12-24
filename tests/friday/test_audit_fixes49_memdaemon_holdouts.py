"""audit-fixes49 memdaemon holdouts: residual defects, unseen variants."""
import json
import time
from types import SimpleNamespace

import pytest


# --- interfaces -------------------------------------------------------
def test_huge_int_clamps_instead_of_defaulting():
    from friday.memory.interfaces import finite_float, safe_int
    assert safe_int(10 ** 400, 0, hi=10) == 10
    assert safe_int(-(10 ** 400), 0, lo=-5) == -5
    assert finite_float(10 ** 400, 0.0, hi=1.0) == 1.0
    assert safe_int(5, 0, lo=10 ** 400) == 10 ** 400


def test_clean_metadata_zero_width_and_glued_secret_keys():
    from friday.memory.interfaces import clean_metadata
    out = clean_metadata({
        "api\u200bkey": "plainvalue123",
        "pass\u200bword": "plainvalue456",
        "myclientsecret": "plainvalue789",
        "author": "Shreesh",
    })
    assert out["api\u200bkey"] == "[redacted]"
    assert "plainvalue3" not in json.dumps(out)
    assert out["myclientsecret"] == "[redacted]"
    assert out["author"] == "Shreesh"


# --- episodic / observer ----------------------------------------------
def test_episode_tags_dedupe_after_truncation_and_command_alias(tmp_path):
    from friday.memory.episodic import Episode, EpisodicMemory
    ep = Episode(user_text="x", assistant_response="y",
                 tags=["a" * 600 + "X", "a" * 600 + "Y"])
    assert len(ep.tags) == len(set(ep.tags))
    mem = EpisodicMemory(str(tmp_path / "e.json"))
    base = "open " + "z" * 600
    mem.record(Episode(user_text=base + " alpha", assistant_response=""))
    mem.record(Episode(user_text=base + " beta", assistant_response=""))
    cmds = mem.get_frequent_commands()
    assert len(cmds) == 2 and all(c["count"] == 1 for c in cmds)


def test_observer_zero_width_exclusion_and_refusal_beside_allowed():
    from friday.memory_import.observer import (
        ObservationPlan, plan_observation)
    plan = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True, mode="preview_only",
        changed_chats=["Alic\u200be", "Bob"],
        excluded_chats=["Alice"])
    chats = [s.get("chat") for s in plan.steps]
    assert "Bob" in chats
    assert not any(c and "lic" in c for c in chats)
    bad = ObservationPlan(
        True, "open_changed", refusals=["surface paused"],
        steps=[{"action": "send_message", "chat": "Bob"}])
    assert bad.to_dict()["allowed"] is False


# --- capability / failure event dedupe + explicit failure -------------
def test_capability_overlong_and_int_event_ids_dedupe(tmp_path):
    from friday.memory.capability_memory import CapabilityMemory
    mem = CapabilityMemory(str(tmp_path / "c.json"))
    for eid in ("e" * 600, 4242):
        for conf in (0.9, 0.1):
            mem._on_competence(SimpleNamespace(
                id=eid, payload={"capability": "click",
                                 "environment": "web",
                                 "confidence": conf, "attempts": 3}))
        rec = mem.recall(capability="click")[0]
        assert rec.confidence == 0.9  # duplicate not re-recorded


def test_capability_explicit_failure_and_nan_do_not_erase(tmp_path):
    from friday.memory.capability_memory import CapabilityMemory
    mem = CapabilityMemory(str(tmp_path / "c.json"))
    mem.record_capability(capability="click", confidence=0.9, attempts=3)
    mem._on_competence(SimpleNamespace(id="a1", payload={
        "capability": "click", "confidence": 0.1, "attempts": 4,
        "error": "probe failed"}))
    assert mem.recall(capability="click")[0].confidence == 0.9
    mem._on_competence(SimpleNamespace(id="a2", payload={
        "capability": "click", "confidence": float("nan"),
        "attempts": 4}))
    assert mem.recall(capability="click")[0].confidence == 0.9


def test_failure_satisfied_beside_error_and_ok_suppresses(tmp_path):
    from friday.memory.failure_memory import FailureMemory
    mem = FailureMemory(str(tmp_path / "f.json"))
    mem._on_verification(SimpleNamespace(id="v1", payload={
        "satisfied": True, "error": "verifier crashed",
        "requirement": "open chrome"}))
    assert mem.failure_count() == 1
    mem._on_verification(SimpleNamespace(id="v2", payload={
        "ok": True, "requirement": "open chrome"}))
    assert mem.failure_count() == 1


def test_failure_overlong_event_id_dedupe_and_chosen_error(tmp_path):
    from friday.memory.failure_memory import FailureMemory
    mem = FailureMemory(str(tmp_path / "f.json"))
    for _ in range(2):
        mem._on_verification(SimpleNamespace(id="e" * 600, payload={
            "satisfied": False, "requirement": "req", "goal_id": "g1"}))
    assert mem.failure_count() == 1
    mem._on_recovery(SimpleNamespace(payload={
        "goal_id": "g1", "failure_class": "retry",
        "chosen": {"action": "retry", "error": "no route"}}))
    assert mem.recall()[0].recovery_actionable is False


# --- procedural ---------------------------------------------------------
def test_procedural_overlong_context_hash_not_aliased(tmp_path):
    from friday.memory.procedural import ActionPattern, ProceduralMemory
    mem = ProceduralMemory(str(tmp_path / "p.json"))
    ctx = "c" * 600
    mem.record_success(ActionPattern(
        action_type="click", target_description="btn",
        context_hash=ctx + "A", steps=["step-a"]))
    assert mem.suggest_strategy("click", ctx + "B") is None
    assert mem.suggest_strategy("click", ctx + "A") == ["step-a"]


def test_procedural_truncated_steps_not_proven(tmp_path):
    from friday.memory.procedural import ActionPattern, ProceduralMemory
    mem = ProceduralMemory(str(tmp_path / "p.json"))
    mem.record_success(ActionPattern(
        action_type="click", target_description="btn",
        context_hash="h1", steps=[f"s{i}" for i in range(201)]))
    assert mem.suggest_strategy("click", "h1") is None
    mem.record_success(ActionPattern(
        action_type="type", target_description="box",
        context_hash="h2", steps=["x" * 2001]))
    assert mem.suggest_strategy("type", "h2") is None


def test_suggest_repair_failures_outweigh_success(tmp_path):
    from friday.memory.procedural import ProceduralMemory, RepairOutcome
    mem = ProceduralMemory(str(tmp_path / "p.json"))
    ts = time.time()
    for i in range(2):
        mem.record_repair(RepairOutcome(
            failure_type="timeout", repair_strategy="retry-hard",
            succeeded=True, action_type="click", timestamp=ts + i))
    for i in range(5):
        mem.record_repair(RepairOutcome(
            failure_type="timeout", repair_strategy="retry-hard",
            succeeded=False, action_type="click", timestamp=ts + 10 + i))
    mem.record_repair(RepairOutcome(
        failure_type="timeout", repair_strategy="wait-then-click",
        succeeded=True, action_type="click", timestamp=ts + 20))
    assert mem.suggest_repair("timeout", "click") == "wait-then-click"


# --- retrieval router ---------------------------------------------------
def test_router_tier_string_and_dedupe_full_content():
    from friday.memory.retrieval_router import RetrievalRouter
    from friday.memory.interfaces import MemoryEntry, MemoryTier

    class Src:
        def retrieve(self, query, top_k):
            base = "alpha " + "z" * 21000
            return [
                MemoryEntry(content=base + " one",
                            tier=MemoryTier.EPISODIC, entry_id=""),
                MemoryEntry(content=base + " two",
                            tier=MemoryTier.EPISODIC, entry_id=""),
                MemoryEntry(content="alpha dead",
                            tier=MemoryTier.EPISODIC, entry_id="d1",
                            metadata={"superseded_by": "newer"}),
            ]
    router = RetrievalRouter()
    router.register_source("ep", MemoryTier.EPISODIC, Src())
    out = router.route("alpha", tiers="episodic", top_k=10)
    assert len(out) == 2  # distinct past truncation; dead skipped
    assert all("dead" not in o.content for o in out)


# --- working --------------------------------------------------------------
def test_working_failed_goal_and_url_fragment():
    from friday.memory.working import ActiveGoal, WorkingMemory
    wm = WorkingMemory()
    wm.set_goal(ActiveGoal(text="open chrome", status="failed"))
    assert "[Active Goal:" not in wm.get_context_for_llm()
    wm.add_state_snapshot(
        {"browser_url": "example.com/page#access_token=supersecretvalue"})
    ctx = wm.get_context_for_llm()
    assert "supersecretvalue" not in ctx
    wm.add_state_snapshot(
        {"browser_url": "https://example.com/reset/abc123short"})
    assert "abc123short" not in wm.get_context_for_llm()


# --- controller -----------------------------------------------------------


# --- semantic / preference ------------------------------------------------
def test_semantic_category_alias_and_update_scope(tmp_path):
    from friday.memory.semantic import Fact, SemanticMemory
    sem = SemanticMemory(str(tmp_path / "s.json"))
    cat = "c" * 100
    sem.add_fact(Fact(content="fact one", category=cat + "A"))
    assert sem.get_facts_by_category(cat + "B") == []
    sem.add_fact(Fact(content="shared text", category="user"))
    sem.add_fact(Fact(content="shared text", category="app"))
    assert sem.update_fact("shared text", "new text", category="user")
    app = [f for f in sem.get_facts_by_category("app")
           if f.content == "shared text"]
    assert app and app[0].is_currently_valid
    with pytest.raises(ValueError):
        sem.update_fact("new text", "   ", category="user")


def test_preference_corrupt_confidence_and_expired_resurrection(tmp_path):
    from friday.memory.preference_memory import (
        PreferenceMemory, PreferenceRecord)
    assert PreferenceRecord(key="k", value=1,
                            confidence=float("nan")).confidence == 0.0
    mem = PreferenceMemory(str(tmp_path / "p.json"))
    mem.record_preference("browser", "old-value")
    # Newest row for the key is superseded AND expired: the older
    # duplicate must not resurrect as current.
    entry = PreferenceRecord(
        key="browser", value="new-value",
        superseded_by="other").to_memory_entry()
    entry.expires_at = time.time() - 10
    mem._store.store(entry)
    assert mem.get("browser") is None
    assert all(r.key != "browser" for r in mem.all())


# --- stores -----------------------------------------------------------------
def test_store_duplicate_json_keys_and_empty_id_dupes(tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "s.json"
    row = {"content": "hello world", "tier": "episodic",
           "timestamp": time.time(), "relevance_score": 0,
           "tags": [], "metadata": {}, "entry_id": "",
           "expires_at": None}
    dup = json.dumps(row).replace(
        '"content": "hello world"',
        '"content": "first", "content": "hello world"')
    path.write_text("[" + dup + "," + json.dumps(row) + ","
                    + json.dumps(row) + "]", encoding="utf-8")
    store = JSONFileStore(str(path))
    # duplicate-key row dropped; identical empty-id rows deduped
    assert store.count() == 1
    assert store.quarantined


# --- daemon core / main -----------------------------------------------------
def test_daemon_safe_value_glued_secret_keys_and_explicit_failure():
    from friday.daemon.core import _explicit_failure, _safe_value
    out = _safe_value({"mypassword": "plainvalue1",
                       "clientsecret": "plainvalue2",
                       "pass\u200bword": "plainvalue3",
                       "author": "Shreesh"})
    assert out["mypassword"] == "[redacted]"
    assert out["clientsecret"] == "[redacted]"
    assert "plainvalue3" not in json.dumps(out)
    assert out["author"] == "Shreesh"
    assert _explicit_failure({"ok": True, "failed": True})
    assert _explicit_failure({"ok": True, "errors": ["boom"]})
    assert _explicit_failure({"status": "partial_failure"})
    assert _explicit_failure({"pushed": False, "status": "ok"})
    assert not _explicit_failure({"ok": True, "errors": []})


def test_daemon_control_duplicate_json_rejected(tmp_path):
    from friday.daemon.core import JarvisDaemon
    daemon = JarvisDaemon.__new__(JarvisDaemon)
    path = tmp_path / "control.json"
    path.write_text('{"action": "status", "action": "kill",'
                    ' "ts": 1, "id": "x"}', encoding="utf-8")
    with pytest.raises(ValueError):
        daemon._read_control_record(path)


def test_daemon_main_fresh_stopped_and_error_beside_running(tmp_path):
    from friday.daemon.__main__ import _heartbeat_assessment, main
    state = tmp_path / "daemon"
    state.mkdir()
    (state / "heartbeat.json").write_text(json.dumps(
        {"state": "stopped", "heartbeat_at": time.time()}), encoding="utf-8")
    code = main(["pause", "--profile-dir", str(tmp_path)])
    assert code == 1
    (state / "heartbeat.json").write_text(json.dumps(
        {"state": "running", "heartbeat_at": time.time(),
         "error": "loop crashed"}), encoding="utf-8")
    _payload, code, _fresh = _heartbeat_assessment(state)
    assert code == 1


# --- lock ---------------------------------------------------------------------
def test_lock_holder_token_variants_and_duplicate_json():
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    exc = AlreadyRunning({"pid": 123, "Token": "s3cr3tvalue",
                          "tok\u200ben": "s3cr3tvalue2"})
    assert "s3cr3tvalue" not in json.dumps(exc.holder)
    with pytest.raises(ValueError):
        SingleInstanceLock._parse_record(
            '{"pid": 1, "pid": 2, "token": "x"}')


# --- autostart ------------------------------------------------------------------
def test_autostart_to_dict_redacts_and_status_verifies_task():
    from friday.daemon.autostart import AutostartManager, AutostartSpec
    spec = AutostartSpec(
        command="pythonw.exe",
        description="password=hunter2secretvalue")
    assert "hunter2secretvalue" not in json.dumps(spec.to_dict())
    mgr = AutostartManager(
        runner=lambda argv: (0, "TaskName: \\Other Task\nStatus: Ready"))
    assert mgr.status()["installed"] is False
    mgr2 = AutostartManager(runner=lambda argv: (0, "garbage output"))
    assert mgr2.status()["installed"] is False


def test_autostart_uninstall_verifies_absence():
    from friday.daemon.autostart import AutostartManager
    calls = []

    def runner(argv):
        calls.append(argv[1])
        if argv[1] == "/Query":
            return 0, "TaskName: \\JARVIS Daemon\nStatus: Ready"
        return 0, "ERROR: Access is denied"
    mgr = AutostartManager(runner=runner)
    # Delete success code beside an explicit error body.
    assert mgr.uninstall()["uninstalled"] is False


# --- cloudqueue -------------------------------------------------------------------
def test_cloudqueue_redact_before_truncate_and_expiry_counts(tmp_path):
    from friday.cloudqueue.core import LocalQueue, QueueTask
    secret = "sk-" + "B" * 60
    task = QueueTask(
        idempotency_key="k1", goal="g" * 1970 + " api_key=" + secret,
        kind="gui", payload={}, status="queued_local",
        created_at=time.time(), expires_at=time.time() + 100)
    assert secret[:20] not in json.dumps(task.to_dict())
    now = [time.time()]
    queue = LocalQueue(tmp_path, clock=lambda: now[0])
    queue.enqueue("do thing", idempotency_key="old", ttl_seconds=60)
    now[0] += 3600
    assert queue.list() == [] or queue.list()[0].status == "expired"
    assert queue.get("old").status == "expired"


def test_cloudqueue_sync_4xx_not_ok_and_failure_body(tmp_path):
    from friday.cloudqueue.core import (
        CloudQueueClient, LocalQueue, RequestSigner)
    queue = LocalQueue(tmp_path)
    queue.enqueue("do thing", idempotency_key="k1")
    signer = RequestSigner("dev1", lambda: "queue-secret-value")

    def transport(method, path, body, headers):
        if method == "POST":
            return 403, {"error": "forbidden"}
        return 200, {"tasks": []}
    client = CloudQueueClient(queue, signer, transport)
    result = client.sync()
    assert result["status"] != "ok"
    assert queue.get("k1").status == "queued_local"


# --- memory brain / embeddings -----------------------------------------------------
def test_brain_counts_expired_and_corrupt_buckets(tmp_path):
    from friday.memory_brain.core import MemoryBrain, tokenize
    assert tokenize("ali\u200bce") == ["alice"]
    brain = MemoryBrain(tmp_path)
    brain.remember("expired fact about tea", tier="semantic",
                   domain="personal", ttl_s=0.001)
    time.sleep(0.01)
    counts = brain.counts()["by_tier_domain"]
    assert counts.get("semantic/personal", 0) == 0


def test_embeddings_error_beside_success_rejected():
    from friday.memory_brain.embeddings import HttpEmbedder, HttpReranker
    with pytest.raises(ValueError):
        HttpEmbedder._validated_vector(
            {"error": {"message": "boom"},
             "data": [{"embedding": [1.0, 0.0]}]})
    with pytest.raises(ValueError):
        HttpReranker._validated_order(
            {"error": "boom",
             "results": [{"index": 0, "score": 1.0}]}, 1)


# --- import knowledge / parsers ------------------------------------------------------
def test_knowledge_told_whom_non_string_safe(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    know = PeopleKnowledge(tmp_path)
    assert know.told_whom(person={"x": 1}) == []
    assert know.told_whom(topic=["x"]) == []


def test_parsers_preview_source_redacted():
    from friday.memory_import.parsers import ParseResult
    result = ParseResult(
        source="password=hunter2secretvalue", fingerprint="abc")
    assert "hunter2secretvalue" not in json.dumps(result.preview())


# --- runtime ---------------------------------------------------------------------------

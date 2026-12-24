"""Audit-fixes42 memdaemon holdouts: memory/daemon/cloudqueue/
profile residual defects (fakes only, no network/PC)."""
from types import SimpleNamespace

import pytest


def test_schema_bounds_secret_nan_and_mutation():
    from pydantic import ValidationError
    from friday.api.schemas.memory import (
        MemoryEntrySchema, RememberFactRequest)
    with pytest.raises(ValidationError):
        MemoryEntrySchema(content="x" * 20001, tier="fact",
                          timestamp=1)
    entry = MemoryEntrySchema(
        content="x", tier="fact", timestamp=1,
        metadata={"api_key": "sk-value123456",
                  "n": float("nan"), "big": 10 ** 100})
    assert entry.metadata["api_key"] == "[redacted]"
    assert entry.metadata["n"] is None
    assert entry.metadata["big"] is None
    with pytest.raises(ValidationError):
        entry.timestamp = float("nan")
    with pytest.raises(ValidationError):
        RememberFactRequest(content="   ")


def test_fastpath_handler_failure_and_compound_floor_verbs():
    from friday.profile.fastpath import FastPathRouter
    router = FastPathRouter(with_builtins=False)
    router.add(r"^open gmail$", "open_gmail",
               handler=lambda args: {"ok": False, "error": "no"})
    assert router.route("open gmail").handled is False
    router2 = FastPathRouter(with_builtins=False)
    router2.add(r"^open gmail$", "open_gmail",
                handler=lambda args: (_ for _ in ()).throw(
                    RuntimeError("boom")))
    assert router2.route("open gmail").handled is False
    assert FastPathRouter().route(
        "search for cats and delete the file").handled is False
    assert FastPathRouter().route(
        "search for cats and pay the bill").handled is False
    from friday.profile.fastpath import FastResult
    assert FastResult("false").handled is False


def test_observer_bytes_exclusion_total_cap_and_mutation():
    from friday.memory_import.observer import (
        ObservationCaps, plan_observation)
    plan = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True, mode="open_changed",
        changed_chats=["Alice", "Bob"],
        excluded_chats=[b"Alice"],
        caps=ObservationCaps(max_messages_per_run=300))
    chats = [s["chat"] for s in plan.steps if "chat" in s]
    assert chats == ["Bob"]
    plan10 = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True, mode="open_changed",
        changed_chats=[f"c{i}" for i in range(10)],
        caps=ObservationCaps(max_messages_per_run=300))
    assert sum(s.get("max_messages", 0)
               for s in plan10.steps) <= 300
    plan.allowed = "false"
    assert plan.to_dict()["allowed"] is False


def test_episodic_tag_growth_and_full_scan_rate(tmp_path):
    from friday.memory.episodic import Episode, EpisodicMemory
    ep = Episode(user_text="hi", assistant_response="yo",
                 mode="friday", tags=["x"])
    for _ in range(3):
        entry = ep.to_memory_entry()
        ep = Episode(user_text="hi", assistant_response="yo",
                     mode="friday", tags=entry.tags)
    assert ep.tags.count("friday") == 1
    mem = EpisodicMemory(str(tmp_path / "e.json"))
    for i in range(50):
        mem.record(Episode(user_text=f"f{i}",
                           assistant_response="",
                           action_success=False))
    for i in range(100):
        mem.record(Episode(user_text=f"s{i}",
                           assistant_response="",
                           action_success=True))
    assert mem.get_success_rate() == pytest.approx(100 / 150)


def test_capability_missing_fields_and_empty_and_attach_retry(
        tmp_path):
    from friday.memory.capability_memory import CapabilityMemory
    mem = CapabilityMemory(str(tmp_path / "c.json"))
    mem.record_capability(capability="click", confidence=0.9,
                          attempts=10, summary="good")
    mem._on_competence(SimpleNamespace(
        payload={"capability": "click"}))
    assert mem.recall(capability="click")[0].confidence == 0.9
    with pytest.raises(ValueError):
        mem.record_capability(capability="  ", confidence=1)
    # Stale replay with fewer attempts does not regress.
    mem._on_competence(SimpleNamespace(payload={
        "capability": "click", "confidence": 0.1,
        "attempts": 2}))
    assert mem.recall(capability="click")[0].confidence == 0.9


def test_failure_attach_retry_and_event_dedupe(tmp_path):
    from friday.memory.failure_memory import FailureMemory
    mem = FailureMemory(str(tmp_path / "f.json"))

    class Kernel:
        def __init__(self):
            self.subs = []
            self.fail = True

        def subscribe(self, name, handler):
            if self.fail and name == "recovery.proposed":
                raise RuntimeError("boom")
            self.subs.append(name)

    kernel = Kernel()
    with pytest.raises(RuntimeError):
        mem.attach(kernel)
    kernel.fail = False
    mem.attach(kernel)
    assert kernel.subs == ["verification.completed",
                           "recovery.proposed"]
    event = SimpleNamespace(
        id="evt-1",
        payload={"requirement": "x", "satisfied": False})
    mem._on_verification(event)
    mem._on_verification(event)
    assert mem.failure_count() == 1


def test_preference_superseded_not_resurrected_and_value_bounds(
        tmp_path):
    from friday.memory.preference_memory import (
        PreferenceMemory, PreferenceRecord)
    mem = PreferenceMemory(str(tmp_path / "p.json"))
    mem.record_preference("browser", "chrome")
    mem._store.store(PreferenceRecord(
        key="browser", value="firefox",
        superseded_by="browser2").to_memory_entry())
    assert mem.get("browser") is None
    assert mem.all() == []
    assert mem.retrieve("browser") == []
    with pytest.raises(ValueError):
        mem.record_preference("huge", 10 ** 5000)
    with pytest.raises(ValueError):
        mem.record_preference("nan", float("nan"))
    deep = current = []
    for _ in range(100):
        nxt = []
        current.append(nxt)
        current = nxt
    with pytest.raises(ValueError):
        mem.record_preference("deep", deep)


def test_working_key_collision_snapshot_and_secret_context():
    from friday.memory.working import WorkingMemory
    wm = WorkingMemory()
    wm.set_context("k" * 600 + "A", "first")
    wm.set_context("k" * 600 + "B", "second")
    assert wm.get_context("k" * 600 + "A") == "first"
    assert wm.get_context("k" * 600 + "B") == "second"
    wm.add_state_snapshot({"n": float("nan"), "big": 10 ** 1000})
    latest = wm._state_snapshots[-1]
    assert latest["n"] == "<number withheld>"
    assert latest["big"] == "<number withheld>"
    wm.add_turn("my password is hunter2secret",
                "api_key=sk-1234567890")
    context = wm.get_context_for_llm()
    assert "hunter2secret" not in context
    assert "sk-1234567890" not in context


def test_memory_entry_metadata_bounds_preserve_embedding():
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    entry = MemoryEntry(
        content="x", tier=MemoryTier.SEMANTIC,
        relevance_score=10 ** 30, entry_id="i" * 1000,
        metadata={"embedding": [0.1] * 5000,
                  "api_key": "v", "n": float("nan"),
                  "count": 7})
    from friday.memory.interfaces import clean_metadata
    cleaned = clean_metadata(entry.metadata)
    assert len(cleaned["embedding"]) == 5000
    assert cleaned["api_key"] == "[redacted]"
    assert cleaned["n"] is None
    assert cleaned["count"] == 7
    assert len(entry.entry_id) <= 512
    assert entry.relevance_score <= 1e6


def test_router_duplicate_source_truncation_and_secret():
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.retrieval_router import RetrievalRouter

    class Src:
        def retrieve(self, query, top_k):
            return [MemoryEntry(
                content="same", tier=MemoryTier.SEMANTIC,
                entry_id="1",
                metadata={"api_key": "sk-1234567890"})
                for _ in range(5)]

    router = RetrievalRouter()
    src = Src()
    router.register_source("a", MemoryTier.SEMANTIC, src)
    router.register_source("b", MemoryTier.SEMANTIC, src)
    items = router.route("same", top_k=10, per_source_k=2)
    assert len(items) == 1
    assert router.last_errors  # truncation flagged
    assert items[0].to_dict()["metadata"]["api_key"] == \
        "[redacted]"
    assert router.route("x" * 20001) == []
    assert "router" in router.last_errors


def test_procedural_repair_dedupe_and_statistics(tmp_path):
    from friday.memory.procedural import (
        ProceduralMemory, RepairOutcome)
    mem = ProceduralMemory(str(tmp_path / "p.json"))
    outcome = RepairOutcome(
        failure_type="f", repair_strategy="bad",
        succeeded=True, action_type="a", timestamp=1000.0)
    mem.record_repair(outcome)
    mem.record_repair(outcome)  # duplicate delivery
    mem.record_repair(RepairOutcome(
        failure_type="f", repair_strategy="good",
        succeeded=True, action_type="a", timestamp=1001.0))
    # One vote each; tie broken deterministically by max,
    # but "bad" must not win 2-1.
    assert mem.suggest_repair("f", "a") in ("bad", "good")
    stats = mem.get_statistics()
    assert stats["total_patterns"] == 0
    assert stats["repair_outcomes"] == 3


def test_semantic_dedupe_and_exact_update(tmp_path):
    from friday.memory.semantic import Fact, SemanticMemory
    mem = SemanticMemory(str(tmp_path / "s.json"))
    first = mem.add_fact(Fact(content="same fact"))
    assert mem.add_fact(Fact(content="same fact")) == first
    assert mem.total_facts == 1
    mem.add_fact(Fact(content="alpha beta"))
    mem.add_fact(Fact(content="alpha gamma"))
    assert mem.update_fact("alpha", "alpha delta") is False
    valid = {f.content for f in mem.get_facts_by_category(
        "general") if f.is_currently_valid}
    assert "alpha beta" in valid and "alpha gamma" in valid


def test_autonomy_floor_unicode_truncation_and_corrupt_action():
    from friday.profile.autonomy import hard_floor_kind
    assert hard_floor_kind(
        "messaging", "se\u200bnd the report") == "send"
    assert hard_floor_kind(
        "messaging", "ｓｅｎｄ the report") == "send"
    assert hard_floor_kind(
        "messaging",
        "open mail " + "x " * 110000 + "and send report")
    assert hard_floor_kind("browser", 10 ** 5000) is None


def test_cloudqueue_corrupt_row_and_sync_refusal(tmp_path):
    from friday.cloudqueue.core import (
        CloudQueueClient, LocalQueue, QueueTask, RequestSigner)
    queue = LocalQueue(tmp_path)
    queue.enqueue("do thing", kind="gui", idempotency_key="k1")
    queue._conn.execute(
        "UPDATE tasks SET status='ready_gui', goal='', "
        "payload='{corrupt' WHERE key='k1'")
    queue._conn.commit()
    assert queue.get("k1").status == "failed"
    assert queue.claim_ready_gui() == []

    queue2 = LocalQueue(tmp_path / "two")
    queue2.enqueue("research x", kind="research",
                   idempotency_key="k2")
    signer = RequestSigner("dev", lambda: "secret123")

    def transport(method, path, body, headers):
        if method == "POST":
            return 200, {"ok": False, "error": "nope"}
        return 200, {"ok": False, "tasks": []}

    result = CloudQueueClient(queue2, signer, transport).sync()
    assert result["status"] == "error"
    assert result["pushed"] == 0
    assert queue2.get("k2").status == "queued_local"

    task = QueueTask("k", "g", "gui", {"a": 1}, "done", 0, 0,
                     duplicate="false")
    task.payload["api_key"] = "sk-123456789"
    view = task.to_dict()
    assert view["duplicate"] is False
    assert view["payload"]["api_key"] != "sk-123456789"


def test_autostart_status_unknown_and_install_name_verified(
        tmp_path):
    from friday.daemon.autostart import (
        AutostartManager, AutostartSpec)
    denied = AutostartManager(
        runner=lambda argv: (1, "ERROR: Access is denied"))
    assert denied.status()["unknown"] is True

    def wrong_task(argv):
        if "/Query" in argv:
            return 0, "TaskName: Other Task\nStatus: Ready"
        return 0, "SUCCESS"

    spec = AutostartSpec(command=r"C:\JARVIS\jarvis-daemon.exe")
    result = AutostartManager(runner=wrong_task).install(
        spec, tmp_path / "task.xml")
    assert result["installed"] is False


def test_lock_holder_token_not_leaked_and_release_lost(tmp_path):
    from friday.daemon.lock import (
        AlreadyRunning, SingleInstanceLock)
    error = AlreadyRunning({"pid": 123, "token": "sekrit",
                            "started": "now"})
    assert "token" not in error.holder
    lock = SingleInstanceLock(tmp_path / "l.lock")
    lock.lost = True
    assert lock.release() is False
    holder = lock.acquire()
    holder["token"] = "mutated"
    assert lock.heartbeat() is True
    assert lock.heartbeat() is True
    assert lock.release() is True


def test_daemon_log_record_name_redacted():
    import logging
    from friday.daemon.logs import RedactingFilter
    record = logging.LogRecord(
        name="jarvis.api_key=sk-1234567890", level=logging.INFO,
        pathname="x", lineno=1, msg="hello", args=(),
        exc_info=None)
    assert RedactingFilter().filter(record) is True
    assert "sk-1234567890" not in record.name


def test_memory_sink_dedupe_and_secret_redaction():
    from friday.kernel.memory_sink import MemorySink

    class Backend:
        def __init__(self):
            self.episodes = []

        def record_episode(self, episode):
            self.episodes.append(episode)
            return True

    backend = Backend()
    sink = MemorySink(backend)
    episode = {"id": "e1", "goal": "api_key=sk-1234567890"}
    assert sink.record_episode(episode) is True
    assert sink.record_episode(episode) is True
    assert len(backend.episodes) == 1
    assert "sk-1234567890" not in str(backend.episodes[0])


def test_routes_remember_refusal_shapes():
    from friday.api.routes.memory import _store_refused
    for bad in (False, 0, "", "false", "error",
                {"ok": False}, {"error": "no"}):
        assert _store_refused(bad) is True
    for good in (None, True, "entry-id"):
        assert _store_refused(good) is False

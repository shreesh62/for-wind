"""memdaemon39 holdouts: smallest-residual audit.

VM/fakes only. Each test fails on base c96cb1b.
"""
import io
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SECRET = "abc123secretvalue"


def test_semantic_invalidate_huge_int_invalid_at(tmp_path):
    from friday.memory.semantic import Fact, SemanticMemory
    path = tmp_path / "s.json"
    sem = SemanticMemory(str(path))
    sem.add_fact(Fact(content="alpha fact"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data[0]["metadata"]["invalid_at"] = 10 ** 400
    path.write_text(json.dumps(data), encoding="utf-8")
    assert SemanticMemory(str(path)).invalidate("alpha") is True


def test_store_future_timestamp_clamped_and_quarantine_unique(tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "m.json"
    path.write_text(json.dumps([
        {"content": "future", "tier": "episodic",
         "timestamp": time.time() + 10 ** 12, "entry_id": "future"},
        {"content": "now", "tier": "episodic",
         "timestamp": time.time(), "entry_id": "now"}]), encoding="utf-8")
    store = JSONFileStore(str(path))
    future = [e for e in store.list_recent(2)
              if e.entry_id == "future"][0]
    assert future.timestamp <= time.time() + 300
    path.write_text('[{"content": 123}]', encoding="utf-8")
    JSONFileStore(str(path))
    path.write_text('[{"content": 456}]', encoding="utf-8")
    JSONFileStore(str(path))
    quarantined = list(tmp_path.glob("m.json.corrupt-*"))
    assert len(quarantined) == 2


def test_procedural_truncated_steps_not_proven(tmp_path):
    from friday.memory.procedural import ActionPattern, ProceduralMemory
    pm = ProceduralMemory(str(tmp_path / "p.json"))
    pm.record_success(ActionPattern(
        "click", "btn", "h", ["open", "", "click"]))
    assert pm.suggest_strategy("click", "h") is None


def test_router_dedupe_keeps_cross_source_same_id():
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.retrieval_router import RetrievalRouter

    class Src:
        def __init__(self, content):
            self.content = content

        def retrieve(self, query, top_k):
            return [MemoryEntry(content=self.content,
                                tier=MemoryTier.EPISODIC,
                                entry_id="same")]

    router = RetrievalRouter()
    router.register_source("a", MemoryTier.EPISODIC, Src("alpha"))
    router.register_source("b", MemoryTier.SEMANTIC, Src("beta"))
    assert {i.content for i in router.route("x")} == {"alpha", "beta"}


def test_working_snapshot_and_context_bounded():
    from friday.memory.working import WorkingMemory
    wm = WorkingMemory()
    wm.add_state_snapshot({f"k{i}": "x" * 10000 for i in range(1000)})
    latest = wm._state_snapshots[-1]
    assert len(latest) <= 129
    assert sum(len(str(v)) for v in latest.values()) < 600000
    wm.set_context("big", "x" * 1000000)
    assert len(wm.get_context("big")) <= 100000


def test_preference_future_verified_and_huge_counts_capped():
    from friday.memory.capability_memory import CapabilityRecord
    from friday.memory.preference_memory import PreferenceRecord
    rec = PreferenceRecord(key="k", value=1, reuse_count=10 ** 30,
                           corrections=10 ** 30,
                           last_verified=time.time() + 10 ** 12)
    assert rec.last_verified <= time.time() + 300
    assert rec.reuse_count <= 10 ** 9
    assert rec.corrections <= 10 ** 9
    assert CapabilityRecord(
        capability="c", attempts=10 ** 30).attempts <= 10 ** 9


def test_output_tail_join_huge_timeout():
    from friday.daemon.supervisor import _OutputTail
    tail = _OutputTail(io.BytesIO(b"x"))
    tail.join(timeout=10 ** 400)  # must not OverflowError


def test_supervisor_status_key_redacted():
    from friday.daemon.supervisor import LoopSupervisor
    sup = LoopSupervisor()
    sup.add(f"token={SECRET}", lambda: None, 60)
    assert all(SECRET not in key for key in sup.status())


def test_daemon_logs_redact_basic_and_quoted_password():
    from friday.daemon.logs import redact
    assert "dXNlcjpwYXNz" not in redact(
        "Authorization: Basic dXNlcjpwYXNz")
    out = redact("password = 'hunter 2 secretphrase'")
    assert "hunter" not in out and "secretphrase" not in out


def test_daemon_status_truncated_loops_degraded(tmp_path):
    from friday.daemon.core import JarvisDaemon
    d = object.__new__(JarvisDaemon)
    d.panel = SimpleNamespace(
        paused=False, kill=SimpleNamespace(tripped=False),
        scheduler=SimpleNamespace(active_summary=lambda: {
            "count": 0, "next_run": None, "watchers": 0}),
        tasks={}, approvals={},
        orb_state=SimpleNamespace(value="idle"), progress=None)
    d.state_dir = tmp_path
    d.clock = time.time
    d.paused = False
    d.started_at = None
    d.events, d.errors = [], []
    d.maintenance_state = {}
    d._state_lock = threading.RLock()
    d._tick_errors = {}
    d._log_error = ""
    d._stop = threading.Event()
    d._ever_started = False
    d._stopped_clean = d._stop_failed = False
    loops = {f"loop{i}": {"state": "stopped"} for i in range(40)}
    d.supervisor = SimpleNamespace(
        running=False, status=lambda: dict(loops))
    d.lock = SimpleNamespace(held=False, last_error="")
    status = d.status()
    assert status["health"] == "degraded"
    assert any("truncated" in r for r in status["degraded_reasons"])


@pytest.mark.parametrize("bad_limit", [0, -5, 0.5])
def test_cloudqueue_list_nonpositive_limit_empty(tmp_path, bad_limit):
    from friday.cloudqueue.core import LocalQueue
    queue = LocalQueue(Path(tmp_path))
    queue.enqueue("g", idempotency_key="k")
    if bad_limit == 0.5:
        assert len(queue.list(limit=bad_limit)) == 0
    else:
        assert queue.list(limit=bad_limit) == []


@pytest.mark.parametrize("bad", [0, False, "", []])
def test_standing_rule_corrupt_falsy_expiry_not_live(bad):
    from friday.profile.autonomy import _rule_live
    from friday.profile.model import StandingRule
    assert _rule_live(StandingRule(
        toggle="files", expires_at=bad)) is False
    assert _rule_live(StandingRule(toggle="files")) is True


def test_origin_public_suffix_and_non_string():
    from friday.profile.credentials import origin_matches
    assert origin_matches(
        "https://github.io", "https://www.github.io") is False
    assert origin_matches(123, "https://example.com") is False
    assert origin_matches("https://example.com", 123) is False


def test_credential_locked_capped_and_sink_refusal():
    from friday.profile.credentials import (
        LOCKOUT_MAX_SECONDS, CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    profile = Profile(user_name="Test")
    profile.toggle_levels["browser"] = 3
    broker = CredentialBroker(profile, backend=InMemoryBackend())
    handle = broker.store(
        "provider:openrouter", "user", "sk-or-v1-" + "a" * 40)
    assert broker.inject(
        handle, toggle="browser", sink=lambda s: False) is False
    broker._attempts[handle.id] = {
        "failures": 1, "locked_until": time.time() + 10 ** 12}
    assert broker.locked_seconds(handle) <= LOCKOUT_MAX_SECONDS


def test_strip_secrets_token_keys():
    from friday.profile.store import _strip_secrets
    out = _strip_secrets({
        "session": "a", "cookie": "b", "otp_code": "123456",
        "pin": "9999", "bearer": "x", "author": "keep",
        "pinned": "keep2"})
    assert out == {"author": "keep", "pinned": "keep2"}


def test_import_authority_keys_case_insensitive(tmp_path):
    from friday.profile.store import ProfileStore, dumps_toml
    src = tmp_path / "in.toml"
    src.write_text(dumps_toml({
        "schema_version": 1, "identity": {"user_name": "Imp"},
        "autonomy": {"preset": "balanced", "toggles": {}},
        "settings": {"Terminal.root": "/etc", "Consent.x": True,
                     "Memory.Import_Enabled": True},
        "standing_rules": []}), encoding="utf-8")
    profile = ProfileStore(tmp_path / "root").import_profile(src)
    assert profile.settings == {}


def test_registry_corrupt_secret_flag_fail_closed():
    from friday.profile.registry import SettingSpec, SettingsRegistry
    spec = SettingSpec("x.y", "str", "defaultsecret", "d",
                       secret=False)
    object.__setattr__(spec, "secret", "false")
    assert spec.json_schema()["default"] is None
    registry = SettingsRegistry()
    registry._specs["x.y"] = spec
    assert "x.y" not in registry.defaults()


def test_registry_bounded():
    from friday.profile.registry import SettingSpec, SettingsRegistry
    registry = SettingsRegistry()
    for i in range(1000):
        registry.register(SettingSpec(f"k{i}.x", "str", "", "d"))
    with pytest.raises(ValueError):
        registry.register(SettingSpec("overflow.x", "str", "", "d"))

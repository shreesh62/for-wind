"""Audit-fixes35 repaircore35 holdouts: residual defects in
repair/recovery/hardening/observability/events + core wiring
helpers. Fakes/tmp only; no network/PC/Windows calls."""
from __future__ import annotations

import hashlib
import json
import zipfile
from types import SimpleNamespace

import pytest

HUGE = 10 ** 400


# ---------------------------------------------------------- huge-int / strict bool
def test_poll_huge_timeout_and_clock_do_not_overflow():
    from friday.polling import poll_until
    out = poll_until(lambda: (True, 1), timeout_s=HUGE,
                     interval_s=HUGE)
    assert out.met is True and out.clamped is True
    with pytest.raises((TypeError, ValueError)):
        poll_until(lambda: (True, 1), timeout_s=1,
                   clock=lambda: HUGE)


def test_poll_outcome_corrupt_flags_rejected():
    from friday.polling import PollOutcome
    with pytest.raises((TypeError, ValueError)):
        PollOutcome(met="false")
    with pytest.raises((TypeError, ValueError)):
        PollOutcome(met=True, timed_out=1)


def test_bounded_io_huge_caps_refused_not_overflow(tmp_path):
    from friday.bounded_io import read_bytes_capped, tail_lines
    p = tmp_path / "a.txt"
    p.write_text("x\ny\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_bytes_capped(p, HUGE)
    with pytest.raises(ValueError):
        tail_lines(p, HUGE)


def test_recovery_huge_competence_and_payload_redacted():
    from friday.recovery.engine import (
        FailureClass, RecoveryAlternative, RecoveryEngine,
        RecoveryLevel, RecoveryPlan, RollbackKind)
    plan = RecoveryEngine().recover(
        goal_id="g", requirement="x", evidence=None,
        reversible=False, competence=HUGE)
    assert plan.chosen is None  # unknown competence, not perfect
    alt = RecoveryAlternative(
        RecoveryLevel.LOCAL, "password: hunter2secret",
        "cap", 0.5, 0.3)
    payload = RecoveryPlan(
        "g", FailureClass.UNKNOWN, RecoveryLevel.LOCAL,
        RollbackKind.UNDO, (alt,), alt, True).to_payload()
    assert "hunter2secret" not in json.dumps(payload)


def test_hardening_latency_huge_elapsed_unknown():
    from friday.hardening.core import LatencyBudgets
    out = LatencyBudgets().check("fastpath", HUGE)
    assert out["ok"] is False


def test_self_awareness_huge_now_and_memory_ready_strict():
    from friday.self_awareness import capability_registry, decide
    assert decide("what time is it", now=HUGE).mode == "answer"
    reg = capability_registry(wiring={"memory_ready": "false"})
    memory = [c for c in reg["capabilities"]
              if c["id"] == "memory"][0]
    assert memory["ready"] is False
    reg2 = capability_registry(wiring={})
    memory2 = [c for c in reg2["capabilities"]
               if c["id"] == "memory"][0]
    # Local by design: no wiring fact keeps memory ready.
    assert memory2["ready"] is True


def test_core_config_huge_timeout_sanitised():
    from friday.core import EngineConfig, FridayEngine
    cfg = FridayEngine._sanitise_config(
        EngineConfig(perception_timeout_ms=HUGE))
    assert cfg.perception_timeout_ms == 2000.0


def test_wiring_vision_and_lifecycle_huge_int():
    from friday.wiring import LifecyclePoller, RouterVisionProvider
    assert RouterVisionProvider(lambda: None,
                                max_dim=HUGE)._max_dim == 1280
    poller = LifecyclePoller(
        SimpleNamespace(providers_view=lambda: []))
    assert poller.due_providers(now=HUGE) == []


def test_placeholder_control_chars_not_a_key():
    from friday.placeholder_keys import (
        is_placeholder_key, real_key_or_empty)
    assert is_placeholder_key("abc\r\nInjected: value123") is True
    assert real_key_or_empty("abc\ndef123456") == ""


# ---------------------------------------------------------- secrets
def test_secrets_private_key_body_and_basic_and_signed_url():
    from friday.secrets_text import contains_secret, redact
    pem = ("-----BEGIN PRIVATE KEY-----\n"
           "MIIBsecretbody1234567890abcdef\n"
           "-----END PRIVATE KEY-----")
    assert "MIIBsecretbody" not in redact(pem)
    basic = "Authorization: Basic dXNlcjpwYXNzd29yZA=="
    assert contains_secret(basic) is True
    assert "dXNlcjpwYXNz" not in redact(basic)
    for url in ("https://example.com/cb?auth=abc123secret&x=1",
                "https://example.com/cb?sig=abc123secret",
                "https://example.com/cb?signature=abc123secret"):
        assert contains_secret(url) is True, url
        assert "abc123secret" not in redact(url), url
    cookie = "Cookie: session=abc123; other=def456secret"
    assert "def456secret" not in redact(cookie)


def test_secrets_secret_key_variants_in_obj():
    from friday.secrets_text import payload_has_secret, redact_obj
    for key in ("secret_key", "access_key", "token_value",
                "password_hash", "auth"):
        assert payload_has_secret({key: "abc123"}) is True, key
        assert redact_obj({key: "abc123"})[key] == "[redacted]"


def test_exc_note_basic_and_ws_query_redacted():
    from friday.exc_note import exc_note
    note = exc_note(RuntimeError(
        "Authorization: Basic dXNlcjpwYXNz "
        "ws://host/path?auth=abc123secret"))
    assert "dXNlcjpwYXNz" not in note
    assert "abc123secret" not in note


# ---------------------------------------------------------- repair gate
def test_repair_backslash_consequential_and_git_casefold():
    from friday.repair.core import PatchProposal
    assert PatchProposal(
        {"friday\\repair\\core.py": "x"}).is_consequential()
    assert PatchProposal(
        {"friday\\profile\\model.py": "x"}).is_consequential()
    assert PatchProposal({".GIT/config": "x"}).validate()
    assert PatchProposal(
        {"a.py": "x = 'ghp_1234567890abcdef'\n"}).validate()


def test_repair_surrogate_content_invalid_not_hash_collision():
    from friday.repair.core import PatchProposal
    assert PatchProposal({"a.py": "\ud800"}).validate()
    assert PatchProposal({"a.py": "\ud800"}).patch_hash != \
        PatchProposal({"a.py": "\ud801"}).patch_hash


def _repair_tree(tmp_path):
    src = tmp_path / "src"
    (src / "tests").mkdir(parents=True)
    (src / "a.py").write_text("old\n", encoding="utf-8")
    (src / "tests" / "test_a.py").write_text("def test_a(): pass\n", encoding="utf-8")
    return src, tmp_path / "work"


def _ok_runner(cwd, targets):
    return SimpleNamespace(passed=1, failed=0, timed_out=False,
                           output="")


def test_repair_promote_tmp_symlink_not_followed(tmp_path):
    from friday.repair.core import PatchProposal, RepairPipeline
    src, work = _repair_tree(tmp_path)
    victim = tmp_path / "victim.txt"
    victim.write_text("victim", encoding="utf-8")
    (src / "a.py.repair-tmp").symlink_to(victim)
    pipe = RepairPipeline(src, work,
                          golden_tests=["tests/test_a.py"],
                          test_runner=_ok_runner)
    out = pipe.repair("boom", PatchProposal({"a.py": "new\n"}))
    assert victim.read_text(encoding="utf-8") == "victim"
    assert out.status == "promoted"
    assert not (src / "a.py").is_symlink()
    assert (src / "a.py").read_text(encoding="utf-8") == "new\n"


def test_repair_proposal_mutation_after_proof_not_promoted(tmp_path):
    from friday.repair.core import PatchProposal, RepairPipeline
    src, work = _repair_tree(tmp_path)
    prop = PatchProposal({"a.py": "tested\n"})

    def runner(cwd, targets):
        prop.files["a.py"] = "UNTESTED\n"
        return _ok_runner(cwd, targets)

    pipe = RepairPipeline(src, work,
                          golden_tests=["tests/test_a.py"],
                          test_runner=runner)
    out = pipe.repair("boom", prop)
    assert out.status == "promoted"
    assert (src / "a.py").read_text(encoding="utf-8") == "tested\n"


def test_repair_golden_truncation_not_proof(tmp_path):
    from friday.repair.core import PatchProposal, RepairPipeline
    src, work = _repair_tree(tmp_path)
    golden = [f"tests/test_{i}.py" for i in range(101)]
    pipe = RepairPipeline(src, work, golden_tests=golden,
                          test_runner=_ok_runner)
    out = pipe.repair("boom", PatchProposal({"a.py": "new\n"}))
    assert out.status != "promoted"
    assert (src / "a.py").read_text(encoding="utf-8") == "old\n"


def test_audit_trail_nested_secret_and_blank_tail(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    trail.record("x", nested={"password": "hunter2secret"})
    assert "hunter2secret" not in path.read_text(encoding="utf-8")
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    trail.record("y")
    assert trail.verify() is True


def test_repair_diagnose_failing_names_redacted():
    from friday.repair.core import diagnose
    diag = diagnose(
        "FAILED tests/test_x.py::test_password_hunter2secret\n")
    assert "hunter2secret" not in json.dumps(diag.to_dict())


# ---------------------------------------------------------- hardening backup/restore


# ---------------------------------------------------------- doctor / import health
def test_doctor_corrupt_facts_warn_not_ok():
    from friday.hardening.doctor import doctor_report
    report = doctor_report(
        toggles="false", telemetry_enabled="true",
        abilities={"rejected": {"x": 1}},
        background=[{"feasible": False}])
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["toggles"]["status"] == "warn"
    assert by_name["telemetry"]["status"] == "warn"


def test_doctor_import_health_incomplete_counts_warn():
    from friday.hardening.doctor import doctor_report
    # Bool counts are corrupt, not 1/1 healthy. (ok+skipped
    # below total is pinned-acceptable accounting.)
    report = doctor_report(
        import_health={"total": True, "ok": True, "failed": [],
                       "skipped": []},
        abilities={"rejected": {"x": 1}},
        background=[{"feasible": False}])
    check = [c for c in report["checks"]
             if c["name"] == "import_health"][0]
    assert check["status"] == "warn"


def test_doctor_voice_truncation_and_downloads_huge():
    from friday.hardening.doctor import (
        _downloads_check, _voice_models_check)
    models = [{"id": str(i), "status": "installed",
               "hash_verified": True} for i in range(100)]
    models.append({"id": "bad", "status": "corrupt"})
    assert _voice_models_check(models)["status"] == "warn"
    out = _downloads_check({"status": "running", "percent": HUGE})
    assert out["status"] in ("ok", "warn")


def test_doctor_chrome_install_corrupt_warn():
    from friday.hardening.doctor import _chrome_check, _install_check
    assert _chrome_check({
        "mode": "primary", "executable_found": "false",
        "profiles_found": "0"})["status"] == "warn"
    assert _install_check({
        "kind": "weird",
        "profile_writable": "false"})["status"] == "warn"


def test_import_health_long_module_not_truncated():
    from friday.hardening.import_health import check_import_health
    result = check_import_health(modules=["x" * 300], timeout_s=1)
    assert result["ok"] == 0
    assert result["failed"]
    assert result["failed"][0]["module"] == "x" * 300


# ---------------------------------------------------------- events
def test_event_direct_corrupt_and_future_wall_refused():
    from friday.events.event import Event, make_event
    with pytest.raises((TypeError, ValueError)):
        Event(id=123, logical_time="false", wall_time=float("nan"),
              event_type="", source="", payload="abc")
    with pytest.raises((TypeError, ValueError)):
        make_event("x.y", "s", 1, wall_time=1e30)
    with pytest.raises((TypeError, ValueError)):
        make_event("x.y", "s", 1, wall_time=-5)


def test_frozendict_hash_consistent_with_equality():
    from friday.events.event import FrozenDict
    assert FrozenDict({1: "a"}) == FrozenDict({True: "a"})
    assert hash(FrozenDict({1: "a"})) == \
        hash(FrozenDict({True: "a"}))


def test_event_store_append_tampered_refused(tmp_path):
    from friday.events.event import FrozenDict, make_event
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "e.jsonl"))
    event = make_event("x.y", "s", 1, {"a": 1})
    object.__setattr__(event, "payload", FrozenDict({"a": 2}))
    with pytest.raises(ValueError):
        store.append(event)
    with pytest.raises((TypeError, ValueError)):
        list(store.replay(from_logical_time=float("inf")))


def test_event_bus_handler_log_redacted_and_unsubscribe_safe(
        caplog):
    import logging
    from friday.events.bus import EventBus
    from friday.events.event import make_event
    bus = EventBus()

    def boom(event):
        raise RuntimeError("password: hunter2secret")

    bus.subscribe("x.*", boom)
    with caplog.at_level(logging.WARNING):
        assert bus.publish(make_event("x.y", "s", 1)) == 0
    assert "hunter2secret" not in caplog.text
    assert bus.unsubscribe([]) is False
    with pytest.raises((TypeError, ValueError)):
        bus.route(SimpleNamespace(event_type="x." + "a" * 100000))


def test_event_store_checkpoint_symlink_refused(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "e.jsonl"))
    checkpoint = store.checkpoint({"x": 1}, 5)
    link = tmp_path / "link.json"
    link.symlink_to(checkpoint)
    with pytest.raises((OSError, ValueError)):
        store.load_checkpoint(str(link))


# ---------------------------------------------------------- core / wiring / mechanisms
def test_core_explicit_action_failure_not_success():
    from friday.core import EngineConfig, FridayEngine
    engine = object.__new__(FridayEngine)
    engine._config = EngineConfig()
    for raw in (False, {"ok": False}, {"ok": "false"},
                SimpleNamespace(ok=False)):
        result = engine.execute_verified(
            lambda raw=raw: raw, "click", "x",
            skip_perception=True)
        assert result.is_success is False, raw


def test_wiring_upgrade_sensitivity_shapes():
    from friday.wiring import upgrade_sensitivity
    assert upgrade_sensitivity(
        "public", "password: hunter2secret") == "secret"
    assert upgrade_sensitivity("public", [{
        "role": "assistant", "content": "",
        "tool_calls": [{"function": {
            "arguments": "password: hunter2secret"}}],
    }]) == "secret"
    assert upgrade_sensitivity("public", [{
        "role": "user",
        "content": [{"type": "image_url", "image_url": {
            "url": "https://x/?token=abc123secret"}}],
    }]) == "secret"


def test_wiring_corrupt_sensitivity_not_public():
    from friday.wiring import upgrade_sensitivity
    assert upgrade_sensitivity("PUBLIC", [{
        "role": "user",
        "content": "password: hunter2secret"}]) == "secret"
    assert upgrade_sensitivity(None, [{
        "role": "user", "content": "hello"}]) == "personal"
    assert upgrade_sensitivity("secret", [{
        "role": "user", "content": "hello"}]) == "secret"


def test_wiring_vision_openrouter_alias_nonfree_refused():
    from friday.wiring import RouterVisionProvider
    adapter = SimpleNamespace(complete_text=lambda *a, **k:
        SimpleNamespace(ok=True, text="ok",
                        provider="OpenRouter",
                        model="evil/model", detail=""))
    provider = RouterVisionProvider(lambda: adapter)
    provider._data_url = lambda path: "data:image/png;base64,x"
    with pytest.raises(RuntimeError):
        provider("prompt", "x.png")


def test_mechanisms_heartbeat_kill_corrupt_and_audit_alias():
    from friday.mechanisms import Heartbeat, security_audit
    beat = Heartbeat(lambda: {"ok": True},
                     kill=SimpleNamespace(tripped="false"))
    assert beat.beat()["status"] == "killed"
    audit = security_audit(
        settings={}, toggles={},
        providers=[{"id": "my-nvidia-proxy",
                    "privacy": "personal"}])
    assert audit["ok"] is False


def test_sqlite_disk_malformed_is_corruption_not_operational():
    import sqlite3
    from friday.sqlite_guard import _is_operational
    assert _is_operational(sqlite3.DatabaseError(
        "database disk image is malformed")) is False
    assert _is_operational(sqlite3.OperationalError(
        "database is locked")) is True


def test_lifecycle_future_last_poll_does_not_block_forever():
    from friday.wiring import LifecyclePoller
    service = SimpleNamespace(providers_view=lambda: [
        {"id": "p", "key": {"saved": True}}])
    poller = LifecyclePoller(service)
    poller.last_poll["p"] = 999999999999.0
    assert poller.due_providers(now=100000.0) == ["p"]

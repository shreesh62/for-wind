"""audit-repairrouter31 holdouts: repair/** + router/** second pass.

Fake transport only. Each test names a defect that was live on
audit-fixes30 8e8622d: strict-bool approvals/availability,
fabricated success, NaN/inf quotas/timeouts, unbounded
prompts/subtasks/candidates, secret leakage in errors,
landed-unknown duplicate calls, approval-hash collisions,
symlink/path confinement in repair copy/test/promote, and
env/secret scrubbing of the isolated copy.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import pytest

NAN = float("nan")
INF = float("inf")
SECRET = "nvapi-" + "A" * 24


# ---------------------------------------------------------------- repair
def _pipe(tmp_path, runner=None, approve=None, **kw):
    from friday.repair.core import RepairPipeline, TestResult
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "friday" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (src / "tests").mkdir()
    (src / "tests" / "test_g.py").write_text("def test_g():\n    pass\n", encoding="utf-8")
    return RepairPipeline(
        src, tmp_path / "work", golden_tests=["tests/test_g.py"],
        test_runner=runner or (lambda cwd, targets: TestResult(1, 0, "ok")),
        approve=approve, **kw), src


def test_repair_approve_string_false_never_executes_or_promotes(tmp_path):
    from friday.repair.core import PatchProposal
    ran = []
    pipe, src = _pipe(
        tmp_path,
        runner=lambda cwd, targets: ran.append(1) or __import__(
            "friday.repair.core", fromlist=["TestResult"]).TestResult(1, 0),
        approve=lambda proposal: "false")
    # tests/ path is consequential: approval gates execution itself.
    out = pipe.repair("ValueError: boom", PatchProposal(
        {"tests/test_g.py": "def test_g():\n    assert True\n"}))
    assert out.status == "needs_approval"
    assert ran == []
    assert "assert True" not in (src / "tests" / "test_g.py").read_text(encoding="utf-8")


def test_repair_patch_hash_no_concatenation_collision():
    from friday.repair.core import PatchProposal
    assert PatchProposal({"ab": "c"}).patch_hash != \
        PatchProposal({"a": "bc"}).patch_hash
    assert PatchProposal({"a": "b", "c": "d"}).patch_hash != \
        PatchProposal({"a": "bc", "d": ""}).patch_hash
    assert PatchProposal({"a": None}).patch_hash != \
        PatchProposal({"a": "\0DELETE\0"}).patch_hash


def test_repair_validate_types_duplicates_ads_reserved_and_count():
    from friday.repair.core import PatchProposal
    assert PatchProposal({"a/b.py": "x", "a\\b.py": "y"}).validate()
    assert PatchProposal({"A.py": "x", "a.py": "y"}).validate()
    assert PatchProposal({"./a.py": "x", "a.py": "y"}).validate()
    assert PatchProposal({"dir/a.py:ads": "x"}).validate()
    assert PatchProposal({"CON.py": "x"}).validate()
    assert PatchProposal({"a.py ": "x"}).validate()
    assert PatchProposal({"a.py": b"x"}).validate()  # type: ignore
    assert PatchProposal({1: "x"}).validate()  # type: ignore
    assert PatchProposal(
        {f"f{i}.py": "x" for i in range(500)}).validate()


def test_repair_nan_budget_window_and_attempts_do_not_bypass(tmp_path):
    pipe, _src = _pipe(tmp_path, max_attempts_per_fingerprint=NAN,
                       budget_window_seconds=NAN)
    assert 1 <= pipe.max_attempts <= 100
    assert math.isfinite(pipe.window) and pipe.window > 0
    pipe2, _ = _pipe(tmp_path / "b", budget_window_seconds=-5)
    assert pipe2.window > 0


def test_repair_fabricated_runner_result_never_promotes(tmp_path):
    from friday.repair.core import PatchProposal

    class FakeResult:
        passed, failed, output, timed_out = 0, 0, "ok", False
        ok = True  # fabricated: zero tests ran

    pipe, src = _pipe(tmp_path, runner=lambda cwd, t: FakeResult())
    out = pipe.repair("ValueError: boom",
                      PatchProposal({"friday/mod.py": "x = 2\n"}))
    assert out.status != "promoted"
    assert (src / "friday" / "mod.py").read_text(encoding="utf-8") == "x = 1\n"


def test_repair_targeted_tests_confined_to_copy(tmp_path):
    from friday.repair.core import (Diagnosis, PatchProposal,
                                    targeted_tests_for)
    diag = Diagnosis("test_failure", "x", failing_tests=[
        "/etc/passwd", "../outside/test_evil.py", "-p", "evilplugin",
        "--collect-only", "tests/test_ok.py::test_a",
        "C:\\evil\\test_x.py"])
    targets = targeted_tests_for(
        PatchProposal({"friday/mod.py": "x=2"}), diag)
    assert targets == ["tests/test_ok.py::test_a",
                       "tests/friday/test_mod.py"] or \
        set(targets) == {"tests/test_ok.py::test_a",
                         "tests/friday/test_mod.py"}


def test_repair_runner_rejects_option_targets_and_nan_timeout(tmp_path):
    from friday.repair.core import default_test_runner
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "test_out.py").write_text("def test_out():\n    pass\n", encoding="utf-8")
    copy = tmp_path / "copy"
    copy.mkdir()
    # Absolute target outside the isolated copy must never run,
    # and a NaN timeout must not hang the gate.
    result = default_test_runner(
        copy, [str(outside / "test_out.py")], timeout=NAN)
    assert not result.ok and result.failed >= 1


def test_repair_symlink_parent_cannot_promote_outside(tmp_path):
    from friday.repair.core import PatchProposal
    pipe, src = _pipe(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim.py").write_text("safe\n", encoding="utf-8")
    try:
        os.symlink(outside, src / "linkdir")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    out = pipe.repair("ValueError: boom", PatchProposal(
        {"linkdir/victim.py": "pwned\n"}))
    assert out.status != "promoted"
    assert (outside / "victim.py").read_text(encoding="utf-8") == "safe\n"


def test_repair_copy_excludes_key_material_and_symlinks(tmp_path):
    from friday.repair.core import PatchProposal, TestResult
    seen = {}

    def runner(cwd, targets):
        seen["files"] = sorted(
            str(p.relative_to(cwd)) for p in Path(cwd).rglob("*")
            if p.is_file() or p.is_symlink())
        return TestResult(1, 0, "ok")

    pipe, src = _pipe(tmp_path, runner=runner)
    (src / "id_rsa").write_text(SECRET, encoding="utf-8")
    (src / "cert.pem").write_text(SECRET, encoding="utf-8")
    (src / "api.key").write_text(SECRET, encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text(SECRET, encoding="utf-8")
    try:
        os.symlink(outside, src / "innocent.txt")
    except (OSError, NotImplementedError):
        pass
    out = pipe.repair("ValueError: boom",
                      PatchProposal({"friday/mod.py": "x = 2\n"}))
    assert out.status == "promoted"
    assert not any(name in seen["files"] for name in
                   ("id_rsa", "cert.pem", "api.key", "innocent.txt"))


def test_repair_rollback_tampered_manifest_is_safe_false(tmp_path):
    pipe, src = _pipe(tmp_path)
    snap = pipe.work / "snapshots" / "abc123"
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text(json.dumps(
        {"../escape.py": {"existed": "false", "sha256": None}}), encoding="utf-8")
    assert pipe.rollback("abc123") is False
    assert not (tmp_path / "escape.py").exists()
    (snap / "manifest.json").write_text("{not json", encoding="utf-8")
    assert pipe.rollback("abc123") is False
    (snap / "manifest.json").write_text(json.dumps(["x"]), encoding="utf-8")
    assert pipe.rollback("abc123") is False


def test_repair_errors_and_rationale_redact_secrets(tmp_path):
    from friday.repair.core import PatchProposal

    def runner(cwd, targets):
        raise RuntimeError(f"failed with {SECRET} Bearer {SECRET}")

    pipe, _src = _pipe(tmp_path, runner=runner)
    out = pipe.repair(f"ValueError: {SECRET}", PatchProposal(
        {"friday/mod.py": "x = 2\n"}, rationale=f"use {SECRET}"))
    assert SECRET not in out.detail
    audit = (pipe.work / "repair-audit.jsonl").read_text(encoding="utf-8")
    assert SECRET not in audit


def test_repair_diagnose_bounds_lists():
    from friday.repair.core import diagnose
    text = "\n".join(
        f'File "/x/f{i}.py", line 1\nFAILED tests/test_{i}.py::t'
        for i in range(500))
    diag = diagnose(text)
    assert len(diag.files) <= 100
    assert len(diag.failing_tests) <= 100


# ---------------------------------------------------------------- quota
def _ledger(tmp_path):
    from friday.router.providers import ProviderRegistry
    from friday.router.quota import QuotaLedger
    registry = ProviderRegistry()
    return registry, QuotaLedger(path=tmp_path / "q.db")


def test_quota_nan_est_and_negative_tokens_never_bypass(tmp_path):
    from friday.router.providers import Role
    registry, ledger = _ledger(tmp_path)
    spec = registry.get("openrouter")
    allowed, _why = ledger.headroom(
        spec, Role.EXECUTOR, est_tokens=NAN)
    assert allowed is False
    ledger.record(spec, "m:free", Role.EXECUTOR, ok="false",
                  tokens_in=-100000, tokens_out=NAN)
    assert ledger.tokens_last_minute(spec) >= 0
    assert ledger.used_today(spec) == 1  # failed attempt counts here


def test_quota_nan_model_quota_fails_closed(tmp_path):
    from dataclasses import replace
    from friday.router.providers import Role
    registry, ledger = _ledger(tmp_path)
    spec = registry.get("gemini")
    model = replace(spec.models[0], rpd=NAN, rpm=INF)
    spec = replace(spec, models=(model,))
    allowed, _why = ledger.headroom(
        spec, Role.EXECUTOR, model_id=model.id)
    assert allowed is False
    assert ledger.scarcity(spec, model_id=model.id) == 1.0


def test_health_and_breaker_poisoned_values_sanitized():
    from friday.router.quota import Breaker, Health
    health = Health()
    health.observe(ok="false", latency_s=NAN, tool_valid="false",
                   now=NAN)
    assert math.isfinite(health.latency_ewma_s)
    assert health.success_ewma == 0.0
    assert health.tool_valid_ewma == 0.0
    breaker = Breaker()
    breaker.on_failure("rate_limited", retry_after_s=NAN, now=1000.0)
    assert math.isfinite(breaker.disabled_until)
    assert breaker.allows(1000.0 + 7200)[0] is True
    breaker.on_failure("rate_limited", retry_after_s=-100, now=1000.0)
    assert breaker.disabled_until > 1000.0


def test_healthstore_corrupt_state_bounded_and_typed(tmp_path):
    from friday.router.quota import HealthStore
    path = tmp_path / "h.json"
    path.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
    store = HealthStore(state_path=path)  # must not crash
    assert store.view() == {}
    path.write_text(json.dumps(
        {"p|m": {"disabled_reason": "rate_limited",
                 "disabled_until": INF, "opened_at": 1}}), encoding="utf-8")
    store = HealthStore(state_path=path)
    assert store.breaker("p", "m").disabled_reason == ""


# ---------------------------------------------------------------- adapter
def _adapter(handler=None, spec_id="nvidia", base=None, quirks=None):
    from dataclasses import replace
    from friday.router.adapter import OpenAIAdapter, TransportResponse
    from friday.router.providers import ProviderRegistry
    spec = ProviderRegistry().get(spec_id)
    if quirks is not None:
        spec = replace(spec, quirks=quirks)
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append({"url": url, "payload": payload,
                      "timeout": timeout, "headers": headers})
        if handler:
            return handler(method, url, headers, payload, timeout)
        return TransportResponse(200, {}, {"choices": [
            {"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    adapter = OpenAIAdapter(
        spec, base or "https://integrate.api.nvidia.com/v1",
        transport, headers_fn=lambda: {"Authorization": "Bearer x"})
    return adapter, calls


def test_adapter_timeout_and_max_tokens_bounded():
    adapter, calls = _adapter()
    model = adapter.spec.models[0].id
    adapter.chat(model, [{"role": "user", "content": "hi"}],
                 timeout_s=NAN, max_tokens=10 ** 9)
    assert math.isfinite(calls[0]["timeout"])
    assert calls[0]["payload"]["max_tokens"] <= 32768
    adapter.chat(model, [{"role": "user", "content": "hi"}],
                 timeout_s=INF, max_tokens=NAN)
    assert math.isfinite(calls[1]["timeout"])
    assert isinstance(calls[1]["payload"]["max_tokens"], int)


def test_adapter_openrouter_host_forces_free_and_deny():
    adapter, calls = _adapter(
        spec_id="openrouter", base="https://openrouter.ai/api/v1",
        quirks=())
    with pytest.raises(ValueError):
        adapter.build_chat_payload(
            "paid/model", [{"role": "user", "content": "hi"}])
    # Unknown :free model under deny host: unprobed, fail closed.
    with pytest.raises(ValueError):
        adapter.build_chat_payload(
            "unknown/model:free", [{"role": "user", "content": "hi"}])
    assert calls == []


def test_adapter_refuses_groq_and_plain_http_cloud_base():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import ProviderRegistry
    spec = ProviderRegistry().get("nvidia")
    for base in ("https://api.groq.com/openai/v1",
                 "http://integrate.api.nvidia.com/v1",
                 "https://user:pass@integrate.api.nvidia.com/v1"):
        with pytest.raises(ValueError):
            OpenAIAdapter(spec, base, lambda *a: None)


def test_adapter_malformed_chat_body_never_crashes_or_fakes_ok():
    from friday.router.adapter import TransportResponse, _parse_chat
    for body in (
            {"choices": "x", "usage": {"prompt_tokens": "zz"}},
            {"choices": [{"message": "x"}], "usage": "x"},
            {"choices": [{"message": {"content": 42,
                                      "tool_calls": "x"}}]},
            {"choices": [{"message": {"content": "",
                                      "tool_calls": [{"function": {
                                          "name": "",
                                          "arguments": "{}"}}]}}],
             "usage": {"prompt_tokens": -5,
                       "completion_tokens": NAN}}):
        result = _parse_chat(TransportResponse(200, {}, body), [])
        assert result.ok is False
        assert result.tokens_in >= 0 and result.tokens_out >= 0


def test_adapter_embeddings_empty_data_is_not_success():
    from friday.router.adapter import TransportResponse
    adapter, _calls = _adapter(handler=lambda *a: TransportResponse(
        200, {}, {"data": [], "usage": {"prompt_tokens": "x"}}))
    result = adapter.embeddings("nvidia/nemotron-3.5-embed-1b",
                                ["hello"])
    assert result.ok is False


def test_adapter_probe_model_path_confined():
    adapter, calls = _adapter()
    with pytest.raises(ValueError):
        adapter.probe_model("../../chat/completions?x=1")
    assert calls == []


def test_adapter_strip_retry_never_drops_tools():
    from friday.router.adapter import TransportResponse
    seen = []

    def handler(method, url, headers, payload, timeout):
        seen.append(payload)
        if len(seen) == 1:
            return TransportResponse(400, {}, {"error": {
                "message": "unsupported parameter: tools"}})
        return TransportResponse(200, {}, {"choices": [
            {"message": {"content": "plain answer"}}]})

    adapter, _calls = _adapter(handler=handler)
    result = adapter.chat(
        adapter.spec.models[0].id,
        [{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "ping"}}])
    assert len(seen) == 1  # no semantic-changing duplicate call
    assert result.ok is False


def test_redact_broad_secret_shapes():
    from friday.router.adapter import redact
    for raw in (SECRET, "sk-or-v1-" + "b" * 30, "AKIA" + "A" * 16,
                "ghp_" + "c" * 30, "xoxb-" + "1" * 20,
                "password=hunter2secret", "x-api-key: abcdefgh123456",
                "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart"):
        assert raw not in redact(f"leak {raw} end")


# ---------------------------------------------------------------- providers
def test_privacy_allows_string_sensitivity_fail_closed():
    from friday.router.providers import ProviderRegistry, Sensitivity
    registry = ProviderRegistry(settings={
        "router.cloudflare_account_id": "acct123"})
    assert registry.privacy_allows("cloudflare", "secret") is False
    assert registry.privacy_allows("cloudflare", "bogus") is False
    assert registry.privacy_allows(
        "cloudflare", Sensitivity.PERSONAL) is True
    assert registry.privacy_allows("nvidia", "personal") is False


def test_base_url_override_error_never_echoes_value():
    from friday.router.providers import ProviderRegistry
    registry = ProviderRegistry(settings={
        "router.nvidia_base_url":
            f"https://evil.example/{SECRET}/v1"})
    with pytest.raises(ValueError) as caught:
        registry.base_url("nvidia")
    assert SECRET not in str(caught.value)
    assert "evil.example" not in str(caught.value)


def test_row_keyed_chat_strict_saved_and_availability():
    from friday.router.providers import row_keyed_chat
    assert row_keyed_chat({"id": "x", "key": {"saved": "false"}}) \
        is False
    assert row_keyed_chat({"id": "x", "key": {"saved": True},
                           "chat_available": "false"}) is False


def test_add_custom_bounds_models():
    from friday.router.providers import ProviderRegistry
    registry = ProviderRegistry(providers=[])
    with pytest.raises(ValueError):
        registry.add_custom({
            "id": "custom1", "base_url": "https://example.com/v1",
            "models": [{"id": f"m{i}"} for i in range(1000)]})


# ---------------------------------------------------------------- routing
def _router(tmp_path, adapter_result=None, stream=None):
    from friday.router.providers import ProviderRegistry
    from friday.router.quota import HealthStore, QuotaLedger
    from friday.router.routing import ModelRouter

    class Vault:
        local_present = {}

        def has_key(self, pid):
            return pid == "nvidia"

        def adapter(self, pid):
            return adapter_result

    registry = ProviderRegistry()
    return ModelRouter(registry, Vault(),
                       QuotaLedger(path=tmp_path / "q.db"),
                       HealthStore())


def test_routing_fabricated_adapter_ok_empty_is_failure(tmp_path):
    from friday.router.adapter import ChatResult
    from friday.router.providers import Role, Sensitivity
    from friday.router.routing import RouteRequest

    class Adapter:
        def chat(self, *a, **kw):
            return ChatResult(ok="false", status=200, text="",
                              tokens_in=NAN, latency_s=NAN)

    router = _router(tmp_path, Adapter())
    result = router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "hello there friend"}])
    assert result.ok is False


def test_routing_landed_result_survives_ledger_failure(tmp_path):
    from friday.router.adapter import ChatResult
    from friday.router.providers import Role, Sensitivity
    from friday.router.routing import RouteRequest

    class Adapter:
        def chat(self, *a, **kw):
            return ChatResult(ok=True, status=200, text="landed",
                              tokens_in=1, tokens_out=1)

    router = _router(tmp_path, Adapter())

    def boom(*a, **kw):
        raise RuntimeError(SECRET)

    router.ledger.record = boom
    result = router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "hello there friend"}])
    assert result.ok is True and result.text == "landed"


def test_routing_semaphore_concurrency_clamped(tmp_path):
    from dataclasses import replace
    router = _router(tmp_path)
    spec = replace(router.registry.get("nvidia"),
                   quota=replace(router.registry.get("nvidia").quota,
                                 concurrency=INF))
    semaphore = router._semaphore(spec)
    assert semaphore._value <= 64


def test_subtask_split_bounded_and_pin_preserved(tmp_path):
    from friday.router.answer_verification import split_subtasks
    text = " ".join(
        f"Also task {i} travel trip hotel flight plan details here. "
        "Separately shopping phone compare buy charger details here."
        for i in range(30))
    assert len(split_subtasks(text)) <= 6


def test_data_answer_strict_ok(tmp_path):
    router = _router(tmp_path)
    import friday.abilities.adapters as adapters
    original = adapters.chat_data_answer
    adapters.chat_data_answer = lambda q, roots: {
        "text": "total 5", "engine": "duckdb", "ok": "false"}
    try:
        result = router._data_answer("total?")
    finally:
        adapters.chat_data_answer = original
    assert result.verified is False


# ---------------------------------------------------------------- vault
def _vault(tmp_path, transport=None):
    from friday.profile import CredentialBroker, InMemoryBackend, Profile
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    profile = Profile(user_name="Test User")
    registry = ProviderRegistry()
    calls = []

    def fake(method, url, headers, payload, timeout):
        calls.append((method, url, headers, payload))
        from friday.router.adapter import TransportResponse
        return TransportResponse(200, {}, {"choices": [
            {"message": {"content": "ok"}}]})

    vault = KeyVault(registry,
                     CredentialBroker(profile, InMemoryBackend()),
                     transport or fake)
    return vault, profile, calls


def test_vault_local_present_and_cloud_allowed_strict(tmp_path):
    vault, profile, _calls = _vault(tmp_path)
    vault.set_local_present("local-llamacpp", "false")
    assert vault.local_present["local-llamacpp"] is False
    profile.settings["system_control"] = "false"
    # Toggle value shapes are the broker's; a non-True answer from
    # is_enabled must not read as allowed.
    vault.broker._profile.is_enabled = lambda toggle: "false"
    assert vault.cloud_allowed("nvidia") is False


def test_vault_stream_never_bypasses_cloud_toggle(tmp_path):
    vault, _profile, calls = _vault(tmp_path)
    vault.store_key("nvidia", "nvapi-Ab3dEf6hIjKlMnOpQrStUvWx")
    vault.broker._profile.is_enabled = lambda toggle: False
    adapter = vault.adapter("nvidia")
    with pytest.raises(Exception):
        list(adapter.chat_stream(
            "nvidia/nemotron-3.5-lightning-30b-a3b",
            [{"role": "user", "content": "personal secret stuff"}]))
    assert calls == []


def test_vault_headers_never_silent_empty_for_keyed_provider(tmp_path):
    vault, _profile, calls = _vault(tmp_path)
    # No key stored: a payload call must refuse, not send the
    # prompt unauthenticated to the cloud endpoint. (Catalogue
    # GETs carry no payload and may still run unkeyed.)
    adapter = vault.adapter("nvidia")
    with pytest.raises(Exception):
        adapter.chat("nvidia/nemotron-3.5-lightning-30b-a3b",
                     [{"role": "user", "content": "personal"}])
    assert calls == []


def test_vault_persisted_nan_checked_at_not_green(tmp_path):
    vault, _profile, _calls = _vault(tmp_path)
    vault.store_key("nvidia", "nvapi-Ab3dEf6hIjKlMnOpQrStUvWx")
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"nvidia": {
        "state": "green", "checked_at": NAN, "detail": "ok"}}), encoding="utf-8")
    vault.state_path = state
    vault._load_persisted()
    assert vault.status("nvidia").state != "green"


# ---------------------------------------------------------------- lifecycle
def test_lifecycle_strict_bool_gates():
    from friday.router.lifecycle import (CanaryResult, Lifecycle,
                                         classify_error)
    from friday.router.providers import Role
    assert classify_error(200, {}, empty="false").kind == "ok"
    assert classify_error(200, {}, tool_valid="false").kind == \
        "malformed"
    assert CanaryResult("p", "m", Role.EXECUTOR, 1, 1,
                        "false", 0.1, 1.0).ok is False
    assert CanaryResult("p", "m", Role.EXECUTOR, 2, 1,
                        True, 0.1, 1.0).ok is False
    life = Lifecycle()
    from friday.router.lifecycle import ChainEntry
    life.set_chain(Role.EXECUTOR, [ChainEntry(
        "p", "m", "active", pinned="false")])
    assert life.chains[Role.EXECUTOR][0].pinned is False


def test_lifecycle_sunset_successor_not_echoed_raw():
    from friday.router.lifecycle import ChainEntry, Lifecycle
    from friday.router.providers import Role
    import time
    life = Lifecycle()
    life.set_chain(Role.EXECUTOR, [ChainEntry("p", "m", "active")])
    text = life.on_sunset(
        "p", "m", time.time() + 86400,
        successor=f"javascript:alert('{SECRET}')")
    assert SECRET not in text
    assert "javascript:" not in text


# ---------------------------------------------------------------- service/buddy/classifier
def test_service_explain_invalid_inputs_do_not_crash(tmp_path):
    from friday.profile import CredentialBroker, InMemoryBackend, Profile
    from friday.router.service import RouterService
    profile = Profile(user_name="Test User")
    svc = RouterService(profile,
                        CredentialBroker(profile, InMemoryBackend()),
                        tmp_path, transport=lambda *a: None)
    with pytest.raises(ValueError):
        svc.explain(role="bogus", sensitivity="bogus")
    view = svc.explain(est_context_tokens=NAN,
                       needs_tools="false", modalities="text")
    assert view["primary"] is None
    assert view["rejected"]


def test_buddy_presence_strict_and_qos_no_fabricated_cap():
    from friday.router.buddy import (Presence, WindowsQoS,
                                     _ctypes_qos, background_decision)
    decision = background_decision(Presence(
        thermal_throttling="false", fullscreen_app="false",
        meeting_or_mic="false", user_cpu_percent=1))
    assert decision.defer is False
    ok, _detail = _ctypes_qos("job_cpu_rate", 25)
    assert ok is False  # validated only; no cap was applied here
    qos = WindowsQoS(backend=lambda name, *a: ("false", "x"))
    assert qos.job_cpu_rate_cap(25)[0] is False


def test_classifier_and_request_router_bounds_and_redaction():
    from friday.router.classifier import RequestClassifier
    from friday.router.request_router import RequestRouter
    result = RequestClassifier().classify(None, wake_word=123)
    assert result is not None
    router = RequestRouter(
        jarvis_handler=lambda text, ctx: (_ for _ in ()).throw(
            RuntimeError(SECRET)))
    routed = router.route("what is this?")
    assert SECRET not in routed.response


def test_answer_verification_huge_digits_and_text_bounded():
    from friday.router.answer_verification import solve, verify_answer
    huge = "calculate " + "9" * 5000 + " * " + "9" * 5000
    assert solve(huge) is None
    check = verify_answer("hello there", "x" * 200000)
    assert len(check.text) <= 100000

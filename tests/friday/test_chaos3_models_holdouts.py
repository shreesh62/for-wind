"""Chaos round 3 models holdouts.

Literal-read defects in friday/models, friday/cloudqueue,
friday/onboarding, friday/router (quota/lifecycle/registry),
friday/brain quota and friday/repair snapshot retention.
Fakes only: no network, no real keys, voice off.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import threading
import time

import pytest


# --------------------------------------------------------------- quota
def test_router_quota_reservation_shared_across_instances(tmp_path):
    """Two ledgers on one profile dir = two processes: the last
    free slot can only be reserved once between them."""
    from dataclasses import replace

    from friday.router import ProviderRegistry, QuotaLedger, Role
    reg = ProviderRegistry()
    base = reg.get("openrouter")
    spec = replace(base, quota=replace(base.quota, rpd=1, rpm=None))
    first_ledger = QuotaLedger(tmp_path)
    second_ledger = QuotaLedger(tmp_path)
    token = first_ledger.reserve(spec, Role.PLANNER, est_tokens=10,
                                 model_id="m:free", now=1_700_000_000.0)
    assert token is not None
    assert second_ledger.reserve(
        spec, Role.PLANNER, est_tokens=10, model_id="m:free",
        now=1_700_000_000.0) is None
    allowed, _ = second_ledger.headroom(
        spec, Role.PLANNER, model_id="m:free", now=1_700_000_000.0)
    assert allowed is False
    # Release frees it for the other instance; a stale (>1h)
    # reservation from a crashed process must not hold forever.
    first_ledger.release_reservation(token)
    token2 = second_ledger.reserve(
        spec, Role.PLANNER, est_tokens=10, model_id="m:free",
        now=1_700_000_000.0)
    assert token2 is not None
    assert first_ledger.reserve(
        spec, Role.PLANNER, est_tokens=10, model_id="m:free",
        now=1_700_000_000.0 + 7200) is not None


def test_brain_quota_inflight_shared_across_instances(tmp_path):
    from friday.brain import PrivacyClass, PrivacyRouter, QuotaExceeded
    from friday.brain.providers import QuotaLedger as BrainLedger
    from friday.models.router import ModelResponse
    from friday.profile import Profile

    profile = Profile(user_name="T", settings={
        "brain.public_provider": "gemini",
        "brain.public_daily_quota": 1,
    })
    entered = threading.Event()
    release = threading.Event()
    calls = []

    class FakeRouter:
        def get_available_providers(self):
            return ["gemini"]

        async def complete(self, prompt, **kwargs):
            calls.append(prompt)
            entered.set()
            await asyncio.to_thread(release.wait, 10)
            return ModelResponse(text="ok", model_used="m",
                                 provider="gemini", tokens_used=1)

    router_a = PrivacyRouter(FakeRouter(), profile, BrainLedger(tmp_path))
    router_b = PrivacyRouter(FakeRouter(), profile, BrainLedger(tmp_path))
    outcomes = []

    def call(router):
        try:
            router.complete_sync("research black holes",
                                 privacy=PrivacyClass.PUBLIC,
                                 timeout_s=15)
            outcomes.append("ok")
        except QuotaExceeded:
            outcomes.append("quota")

    thread = threading.Thread(target=call, args=(router_a,))
    thread.start()
    assert entered.wait(timeout=10)
    # Second instance (another process) must see the in-flight
    # claim against the 1/day slot, not mint its own.
    call_b = threading.Thread(target=call, args=(router_b,))
    call_b.start()
    call_b.join(timeout=5)
    release.set()
    thread.join(timeout=20)
    call_b.join(timeout=20)
    assert sorted(outcomes) == ["ok", "quota"], outcomes
    assert len(calls) == 1


# ------------------------------------------------------- legacy router
class _FakeProvider:
    def __init__(self, name, models, behaviour):
        self._name = name
        self._models = models
        self.behaviour = behaviour
        self.calls = []

    @property
    def name(self):
        return self._name

    @property
    def available(self):
        return True

    @property
    def models(self):
        return list(self._models)

    async def complete(self, prompt, *, model=None, **kwargs):
        from friday.models.router import ModelResponse
        self.calls.append(model)
        outcome = self.behaviour(model, len(self.calls))
        if isinstance(outcome, Exception):
            raise outcome
        return ModelResponse(text=outcome, model_used=model,
                             provider=self._name, tokens_used=1)


def _model(provider, model_id):
    from friday.models.router import ModelCapability, ModelInfo
    return ModelInfo(provider=provider, model_id=model_id,
                     capabilities=[ModelCapability.REASONING],
                     priority=10)


def test_legacy_router_refuses_groq_even_untagged():
    from friday.models.router import ModelRouter
    groq = _FakeProvider("my-groq-proxy", [_model("my-groq-proxy", "llama")],
                         lambda m, n: "hi")
    router = ModelRouter()
    router.register_provider(groq)
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("hello"))
    assert groq.calls == []
    # A groq model id under a neutral provider name is refused too.
    neutral = _FakeProvider("neutral", [_model("neutral", "vendor/groq-llama")],
                            lambda m, n: "hi")
    router2 = ModelRouter()
    router2.register_provider(neutral)
    with pytest.raises(RuntimeError):
        asyncio.run(router2.complete("hello", model="vendor/groq-llama"))
    assert neutral.calls == []


def test_legacy_router_unavailable_model_expires_and_strikes_reset(monkeypatch):
    import friday.models.router as router_mod
    from friday.models.router import ModelRouter

    now = [1_700_000_000.0]
    monkeypatch.setattr(router_mod.time, "time", lambda: now[0])

    state = {"fail": True}

    def behaviour(model, n):
        if model == "flaky" and state["fail"]:
            return RuntimeError("429 rate limited")
        return "ok"

    provider = _FakeProvider(
        "neutral", [_model("neutral", "flaky"),
                    _model("neutral", "steady")], behaviour)
    # flaky first by priority tweak
    provider._models[0].priority = 20
    router = ModelRouter()
    router.register_provider(provider)

    # Two failures mark flaky unavailable; steady serves.
    for _ in range(2):
        assert asyncio.run(router.complete("hi")).text == "ok"
    assert "neutral/flaky" in router.unavailable_models
    calls_before = list(provider.calls)
    asyncio.run(router.complete("hi"))
    assert provider.calls[len(calls_before):] == ["steady"]
    # Expiry: hours later the model is probed again (429 is
    # transient; a process-lifetime ban strands a healed model).
    state["fail"] = False
    now[0] += 7200
    assert asyncio.run(router.complete("hi")).model_used == "flaky"
    assert "neutral/flaky" not in router.unavailable_models
    # A success resets strikes: one later failure must not
    # instantly re-ban it.
    state["fail"] = True
    asyncio.run(router.complete("hi"))   # flaky fails, steady serves
    state["fail"] = False
    assert asyncio.run(router.complete("hi")).model_used == "flaky"


# ------------------------------------------------- registry / adapter
def test_adapter_identity_aliases_cannot_rebrand_groq_or_openrouter():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import (ModelSpec, ProviderConfigError,
                                         ProviderSpec, Role)
    groq = ProviderSpec(id="groq2", name="Fast inference",
                        base_url="https://proxy.example.com/v1")
    with pytest.raises(ProviderConfigError):
        OpenAIAdapter(groq, "https://proxy.example.com/v1",
                      transport=lambda *a, **k: None)
    openrouter = ProviderSpec(
        id="openrouter2", name="Router",
        base_url="https://proxy.example.com/v1",
        models=[ModelSpec(id="vendor/paid-model", roles=(Role.EXECUTOR,))])
    adapter = OpenAIAdapter(openrouter, "https://proxy.example.com/v1",
                            transport=lambda *a, **k: None)
    with pytest.raises(ValueError):
        adapter.build_chat_payload(
            "vendor/paid-model", [{"role": "user", "content": "hi"}])


def test_replace_models_refuses_paid_groq_and_malformed_ids():
    from friday.router.providers import (ModelSpec, ProviderRegistry,
                                         Role)
    reg = ProviderRegistry()
    before = [m.id for m in reg.get("openrouter").models]
    assert reg.replace_models("openrouter", [
        ModelSpec(id="vendor/paid-model", roles=(Role.EXECUTOR,))]) is False
    assert [m.id for m in reg.get("openrouter").models] == before
    assert reg.replace_models("nvidia", [
        ModelSpec(id="groq/llama", roles=(Role.EXECUTOR,))]) is False
    assert reg.replace_models("nvidia", [
        ModelSpec(id="a b", roles=(Role.EXECUTOR,))]) is False
    assert reg.replace_models("nvidia", [
        ModelSpec(id="ok/model", roles=(Role.EXECUTOR,)),
        ModelSpec(id="ok/model", roles=(Role.EXECUTOR,))]) is True
    assert [m.id for m in reg.get("nvidia").models] == ["ok/model"]


def test_lifecycle_canary_cannot_resurrect_retired_model():
    from friday.router import Lifecycle, Role
    from friday.router.lifecycle import ChainEntry
    life = Lifecycle()
    life.set_chain(Role.EXECUTOR, [
        ChainEntry("p", "old", "active"),
        ChainEntry("p", "new", "watch"),
    ])

    def runner(task):
        # 410 lands while the canary is running.
        life.on_retired("p", "new")
        return ("1 2 3 def add return red blue email vector", "", True, 0.1)

    life.canary_candidate(Role.EXECUTOR, "p", "new", runner)
    entry = [e for e in life.chains[Role.EXECUTOR]
             if e.model == "new"][0]
    assert entry.state == "retired"
    assert life.promote(Role.EXECUTOR, "p", "new",
                        min_shadow=1, min_agreement=0.5) is False


# ------------------------------------------------------------- nvidia
def _fake_post(responses, calls):
    """responses: list of (status, headers, body_bytes) or Exception.

    Observer41: the provider lane is pinned_fetch now, so the
    fake seam is _post_capped, not a generic HTTP client."""
    queue = list(responses)

    async def fake_post(url, *, payload, headers, cap, timeout):
        calls.append(1)
        item = queue.pop(0) if queue else queue
        if isinstance(item, Exception):
            raise item
        return item

    return fake_post


def test_nvidia_availability_reacts_to_key_change(monkeypatch):
    import friday.models.providers.nvidia_provider as nv
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    provider = nv.NvidiaProvider(
        config=nv.NvidiaConfig(api_key=""))
    assert provider.available is False
    provider._config.api_key = "nvapi-9f8e7d6c5b4a3210fedcba9876543210"
    assert provider.available is True
    provider._config.api_key = ""
    assert provider.available is False


def test_nvidia_corrupt_200_and_timeout_are_not_retried(monkeypatch):
    import friday.models.providers.nvidia_provider as nv
    provider = nv.NvidiaProvider(config=nv.NvidiaConfig(
        api_key="nvapi-9f8e7d6c5b4a3210fedcba9876543210", max_retries=3))
    calls = []
    monkeypatch.setattr(nv, "_post_capped", _fake_post(
        [(200, {}, b"{not json")] * 3, calls))
    with pytest.raises(RuntimeError):
        asyncio.run(provider.complete("hi", sensitivity="public"))
    assert len(calls) == 1, "corrupt landed 200 must not burn quota retries"

    calls2 = []
    monkeypatch.setattr(nv, "_post_capped", _fake_post(
        [TimeoutError("timed out")] * 3, calls2))
    with pytest.raises(RuntimeError, match="timed out"):
        asyncio.run(provider.complete("hi", sensitivity="public"))
    assert len(calls2) == 1, "landed-unknown timeout must not duplicate"


def test_nvidia_410_is_not_retried_and_429_recovers(monkeypatch):
    import json as _json

    import friday.models.providers.nvidia_provider as nv
    provider = nv.NvidiaProvider(config=nv.NvidiaConfig(
        api_key="nvapi-9f8e7d6c5b4a3210fedcba9876543210", max_retries=3))
    calls = []
    monkeypatch.setattr(nv, "_post_capped", _fake_post(
        [(410, {}, b"gone")] * 3, calls))
    with pytest.raises(RuntimeError, match="410"):
        asyncio.run(provider.complete("hi", sensitivity="public"))
    assert len(calls) == 1

    ok_body = _json.dumps({
        "model": provider._config.default_model,
        "choices": [{"message": {"content": "ok"},
                     "finish_reason": "stop"}],
        "usage": {"total_tokens": 3}}).encode()
    calls2 = []
    monkeypatch.setattr(nv, "_post_capped", _fake_post(
        [(429, {"Retry-After": "0.01"}, b"slow down"),
         (200, {}, ok_body)], calls2))
    result = asyncio.run(provider.complete("hi", sensitivity="public"))
    assert result.text == "ok"
    assert len(calls2) == 2


# ---------------------------------------------------------- onboarding
def _spec(tmp_path, data=b"model-bytes"):
    import hashlib as _hashlib

    from friday.onboarding.models import ModelSpec
    return ModelSpec(
        id="m", role="stt_pack", filename="m.bin",
        url="https://example.com/m.bin", licence="MIT",
        approx_bytes=len(data), exact_bytes=len(data),
        sha256=_hashlib.sha256(data).hexdigest(),
        hash_verified=True, pinned=True)


def test_download_empty_chunk_stream_honours_cancel(tmp_path):
    from friday.onboarding.models import ModelDownloader
    cancel = threading.Event()
    consumed = [0]

    def stream():
        for _ in range(100000):
            consumed[0] += 1
            if consumed[0] == 10:
                cancel.set()
            yield b""
        yield b"model-bytes"

    downloader = ModelDownloader(
        tmp_path, opener=lambda url, headers: (200, {}, stream()),
        free_space=lambda p: 10 ** 12)
    result = downloader.download(_spec(tmp_path), consent=True,
                                 cancel=cancel)
    assert result.status == "cancelled"
    assert consumed[0] < 5000
    assert not (tmp_path / "m.bin").exists()


def test_download_429_is_retryable_interrupted(tmp_path):
    from friday.onboarding.models import ModelDownloader
    downloader = ModelDownloader(
        tmp_path,
        opener=lambda url, headers: (
            429, {"Retry-After": "30"}, iter([b"slow down"])),
        free_space=lambda p: 10 ** 12)
    result = downloader.download(_spec(tmp_path), consent=True)
    assert result.status == "interrupted"
    assert "429" in result.detail
    assert not (tmp_path / "m.bin").exists()


def test_download_symlinked_dest_is_not_installed(tmp_path):
    from friday.onboarding.models import ModelDownloader
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"model-bytes")
    models = tmp_path / "models"
    models.mkdir()
    os.symlink(outside, models / "m.bin")
    downloader = ModelDownloader(models)
    spec = _spec(tmp_path)
    assert downloader.installed(spec) is False
    assert downloader.state(spec, verify=True)["status"] == "corrupt"


# ----------------------------------------------------------- cloudqueue
def test_cloudqueue_concurrent_duplicate_enqueue_is_idempotent(tmp_path):
    from friday.cloudqueue import LocalQueue
    queues = [LocalQueue(tmp_path) for _ in range(4)]
    outcomes, errors = [], []
    barrier = threading.Barrier(16)

    def enqueue(i):
        try:
            barrier.wait(timeout=10)
            task = queues[i % 4].enqueue(
                "do it", kind="gui", payload={"n": 1},
                idempotency_key="same-key")
            outcomes.append(task.duplicate)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=enqueue, args=(i,))
               for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert outcomes.count(False) == 1
    assert outcomes.count(True) == 15


def test_cloudqueue_canonical_hash_matches_js_numbers():
    from friday.cloudqueue import payload_hash
    cases = {
        1e-7: "1e-7",
        1e15: "1000000000000000",
        1e16: "10000000000000000",
        1e21: "1e+21",
        0.000001: "0.000001",
        123.456: "123.456",
        -0.0: "0",
    }
    for value, js in cases.items():
        canonical = ('{"goal":"g","kind":"gui","payload":{"x":'
                     + js + "}}")
        expect = hashlib.sha256(canonical.encode()).hexdigest()
        assert payload_hash("g", "gui", {"x": value}) == expect, value


def test_cloudqueue_sync_malformed_transport_never_crashes(tmp_path):
    from friday.cloudqueue import CloudQueueClient, LocalQueue, RequestSigner
    queue = LocalQueue(tmp_path)
    queue.enqueue("do it", kind="gui", idempotency_key="k1")
    signer = RequestSigner("dev", lambda: "queue-secret")
    for bad in (None, (200,), (200, {}, "extra"), "nope", 42):
        client = CloudQueueClient(queue, signer,
                                  lambda *a, _b=bad: _b)
        result = client.sync()
        assert result["status"] in ("error", "offline", "backoff"), result
        assert queue.get("k1").status == "queued_local"


def test_cloudqueue_prune_never_keeps_corrupt_rows_over_legit(tmp_path):
    from friday.cloudqueue import LocalQueue
    queue = LocalQueue(tmp_path)
    now = time.time()
    with queue._lock:
        for i in range(500):
            queue._conn.execute(
                "INSERT INTO tasks (key,goal,kind,payload,payload_hash,"
                "status,created_at,expires_at,version) VALUES "
                "(?,?,?,?,?,'done',?,?,1)",
                (f"corrupt-{i}", "g", "gui", "{}", "h",
                 "not-a-time", now + 9999))
        queue._conn.execute(
            "INSERT INTO tasks (key,goal,kind,payload,payload_hash,"
            "status,created_at,expires_at,version) VALUES "
            "(?,?,?,?,?,'done',?,?,1)",
            ("legit-newest", "g", "gui", "{}", "h", now, now + 9999))
        queue._conn.commit()
        queue._prune_terminal_locked()
    assert queue.get("legit-newest") is not None


# --------------------------------------------------------------- repair
def test_repair_snapshot_retention_is_bounded(tmp_path):
    from friday.repair.core import (PatchProposal, RepairPipeline,
                                    TestResult)
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "friday" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (src / "tests").mkdir()
    (src / "tests" / "test_g.py").write_text(
        "def test_g():\n    pass\n", encoding="utf-8")
    work = tmp_path / "work"
    snapshots = work / "snapshots"
    snapshots.mkdir(parents=True)
    base_time = time.time() - 100000
    for i in range(30):
        snap = snapshots / f"old{i:02d}"
        snap.mkdir()
        (snap / "manifest.json").write_text("{}", encoding="utf-8")
        os.utime(snap, (base_time + i, base_time + i))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    os.symlink(outside, snapshots / "linked-snap")
    pipe = RepairPipeline(
        src, work, golden_tests=["tests/test_g.py"],
        test_runner=lambda cwd, targets: TestResult(1, 0, "ok"))
    out = pipe.repair("ValueError: boom", PatchProposal(
        {"friday/mod.py": "x = 2\n"}))
    assert out.status == "promoted"
    remaining = [p for p in snapshots.iterdir() if p.is_dir()
                 and not p.is_symlink()]
    assert len(remaining) <= 21, [p.name for p in remaining]
    assert (snapshots / out.snapshot_id).is_dir()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"
    # Rollback to the retained current snapshot still works.
    assert pipe.rollback(out.snapshot_id) is True
    assert (src / "friday" / "mod.py").read_text(
        encoding="utf-8") == "x = 1\n"

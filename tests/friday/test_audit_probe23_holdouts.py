"""Audit probe23 holdouts: residual probe/doctor honesty.

- test_key follows catalogue pagination (bounded, exact-origin
  next-links only): complete = exact models_seen, incomplete =
  typed lower bound, malformed page = typed failure not green,
  seed presence across pages, probe marks nothing removed.
- Legacy doctor rows asserting only local_present=True (or
  seed placeholders / probing / a fabricated chat flag over
  embed-only models) are unknown/not chat-ready in doctor,
  keyed/escalation-source and offline-drill consumers, while
  real chat evidence still passes.
- Identical concurrent local detects coalesce to the one
  in-flight probe; distinct probes still serialize/fresh-probe,
  and a stuck leader yields an honest probing result.

Fake transport/opener only, no network, no PC, voice off."""
from __future__ import annotations

import json
import threading
import types

import pytest

from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile)
from friday.router import (
    ChainEntry, Role, RouterService, TransportResponse)
from friday.router.providers import row_chat_available, row_keyed_chat
from friday.wiring import (
    RouterServiceAdapter, detect_local_models,
    local_chat_available, local_detect_in_progress)

LLAMA = "local-llamacpp"
OLLAMA = "local-ollama"
SEED = "gemma-4-31B-it"          # sambanova executor seed
FAKE_KEY = "fake-test-key-1234567890"


class ProbeTransport:
    """GET pages scripted; POST chat/tool always succeeds."""

    def __init__(self, pages):
        self.pages = list(pages)   # (status, headers, body)
        self.calls = []

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append({"method": method, "url": url,
                           "headers": dict(headers),
                           "payload": payload})
        if method == "GET":
            status, hdrs, body = self.pages.pop(0)
            return TransportResponse(status, hdrs, body)
        if payload and payload.get("tools"):
            return TransportResponse(200, {}, {"choices": [
                {"message": {"content": "", "tool_calls": [
                    {"function": {"name": "ping",
                                  "arguments": '{"ok": true}'}}]}}]})
        return TransportResponse(200, {}, {"choices": [
            {"message": {"content": "ok"}}]})

    @property
    def gets(self):
        return [c for c in self.calls if c["method"] == "GET"]

    @property
    def posts(self):
        return [c for c in self.calls if c["method"] == "POST"]


def page(*ids, **extra):
    return (200, {}, {"data": [{"id": i} for i in ids], **extra})


def make_probe_service(tmp_path, pages, provider="sambanova"):
    profile = Profile(user_name="Test User")
    broker = CredentialBroker(profile, InMemoryBackend())
    transport = ProbeTransport(pages)
    svc = RouterService(profile, broker, tmp_path,
                        transport=transport)
    svc.store_key(provider, FAKE_KEY)
    return svc, transport


def check(report, name):
    return next(c for c in report["checks"]
                if c["name"] == name)


# ------------------------------------------- test_key pagination
def test_multipage_models_seen_exact_seed_on_page2(tmp_path):
    svc, transport = make_probe_service(tmp_path, [
        page("other-a", "other-b", next_cursor="c2"),
        page(SEED, "other-a", "other-c"),
    ])
    result = svc.test_key("sambanova")
    assert result["state"] == "green", result
    # Exact unique total across both pages, not page 1 alone.
    assert result["models_seen"] == 4
    assert result["models_incomplete"] is False
    assert result["models_pages"] == 2
    assert result["code"] == ""
    assert "lower bound" not in result["detail"]
    # Seed found on page 2 is the probe model.
    assert transport.posts[0]["payload"]["model"] == SEED
    assert transport.gets[1]["url"].endswith(
        "/models?cursor=c2")
    assert FAKE_KEY not in json.dumps(result)


def test_truncated_lower_bound_typed_never_removals(tmp_path):
    svc, _t = make_probe_service(tmp_path, [
        page(SEED, "other-a", has_more=True),  # no continuation
    ])
    svc.lifecycle.catalogues["sambanova"] = ["old-model", SEED]
    svc.lifecycle.set_chain(Role.EXECUTOR, [
        ChainEntry("sambanova", "old-model", "active",
                   pinned=True)])
    result = svc.test_key("sambanova")
    # Chat proof greens the key; the count stays a lower bound.
    assert result["state"] == "green", result
    assert result["models_seen"] == 2
    assert result["models_incomplete"] is True
    assert result["code"] == "incomplete_catalogue"
    assert result["catalogue_reason"] == \
        "truncated_no_continuation"
    assert "at least 2 models seen" in result["detail"]
    assert "lower bound" in result["detail"]
    # Probe cannot mark removals/lifecycle from a partial page.
    assert svc.lifecycle.catalogues["sambanova"] == \
        ["old-model", SEED]
    entry = svc.lifecycle.chains[Role.EXECUTOR][0]
    assert entry.state == "active" and entry.pinned
    assert svc.lifecycle._unavailable == {}
    assert not svc.lifecycle.notifications


def test_deadline_truncated_lower_bound(tmp_path, monkeypatch):
    import friday.router.vault as vault
    monkeypatch.setattr(vault, "_CATALOGUE_POLL_DEADLINE_S",
                        0.000001)
    _ticks = iter(range(1000, 100000, 10))
    monkeypatch.setattr(vault.time, "monotonic",
                        lambda: float(next(_ticks)))
    svc, transport = make_probe_service(tmp_path, [
        page(SEED, next_cursor="c2"),
        page("other-a"),
    ])
    result = svc.test_key("sambanova")
    assert result["models_incomplete"] is True
    assert result["catalogue_reason"] == "deadline_exceeded"
    assert result["models_seen"] == 1
    assert len(transport.gets) == 1


@pytest.mark.parametrize("link", [
    "https://evil.example/v1/models?after=x",
    "http://api.sambanova.ai/v1/models?after=x",
])
def test_cross_origin_next_link_refused_key_not_sent(
        tmp_path, link):
    svc, transport = make_probe_service(tmp_path, [
        (200, {"Link": f'<{link}>; rel="next"'},
         {"data": [{"id": SEED}, {"id": "other-a"}]}),
    ])
    result = svc.test_key("sambanova")
    assert result["models_incomplete"] is True
    assert result["catalogue_reason"] == "invalid_next_link"
    assert result["models_seen"] == 2
    # The hostile next link was never requested, so the auth
    # header never left the provider origin.
    assert len(transport.gets) == 1
    assert all("evil.example" not in c["url"]
               for c in transport.calls)
    assert all(c["headers"].get("Authorization")
               == f"Bearer {FAKE_KEY}"
               for c in transport.calls)


@pytest.mark.parametrize("pages", [
    [(200, {}, {"nope": True})],
    [(200, {}, {"data": []})],
    [page(SEED, next_cursor="c2"),
     (200, {}, {"data": [{"id": 123}]})],
    [page(SEED, next_cursor="c2"), (200, {}, {"nope": True})],
])
def test_malformed_page_typed_failure_not_green(tmp_path, pages):
    svc, transport = make_probe_service(tmp_path, pages)
    result = svc.test_key("sambanova")
    assert result["state"] == "red", result
    assert result["code"] == "malformed_catalogue"
    assert result["models_incomplete"] is True
    assert "malformed" in result["detail"]
    # No chat quota spent proving a key over a broken page.
    assert transport.posts == []


def test_mid_page_http_failure_incomplete_lower_bound(tmp_path):
    svc, _t = make_probe_service(tmp_path, [
        page(SEED, "other-a", next_cursor="c2"),
        (500, {}, {"error": "boom"}),
    ])
    result = svc.test_key("sambanova")
    assert result["state"] == "green", result
    assert result["models_incomplete"] is True
    assert result["catalogue_reason"] == "page_http_status"
    assert result["models_seen"] == 2
    assert result["models_pages"] == 2


def test_first_page_auth_failure_unchanged(tmp_path):
    svc, transport = make_probe_service(tmp_path, [
        (401, {}, {"error": "nope"})])
    result = svc.test_key("sambanova")
    assert result["state"] == "red"
    assert "rejected" in result["detail"]
    assert result["models_incomplete"] is False
    assert transport.posts == []


def test_persisted_incomplete_green_stays_typed(tmp_path):
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    profile = Profile(user_name="Test User")
    broker = CredentialBroker(profile, InMemoryBackend())
    state = tmp_path / "provider-status.json"
    transport = ProbeTransport([page(SEED, has_more=True)])
    vault = KeyVault(ProviderRegistry(), broker, transport,
                     state_path=state)
    vault.store_key("sambanova", FAKE_KEY)
    assert vault.test_key("sambanova").state == "green"
    vault2 = KeyVault(ProviderRegistry(), broker, transport,
                      state_path=state)
    status = vault2.status("sambanova")
    assert status.state == "green"
    assert status.models_incomplete is True
    assert status.models_seen == 1
    assert status.code == "incomplete_catalogue"
    assert "lower bound" in status.detail


# --------------------------------------- legacy doctor row honesty
LEGACY_ROWS = [
    # Presence claim only, no model evidence at all.
    {"id": OLLAMA, "needs_key": False, "local_present": True,
     "key": {"state": "local", "saved": False}},
    # Presence over seed placeholders, flag asserted anyway.
    {"id": LLAMA, "needs_key": False, "local_present": True,
     "chat_available": True, "embedding_available": True,
     "key": {"state": "local", "saved": False},
     "models": [{"id": "local", "roles": ["executor"],
                 "seed": True},
                {"id": "local-embed", "roles": ["embeddings"],
                 "seed": True}]},
    # Fabricated chat flag over embed-only models.
    {"id": OLLAMA, "needs_key": False, "local_present": True,
     "chat_available": True,
     "key": {"state": "local", "saved": False},
     "models": [{"id": "bge-m3", "roles": ["embeddings"],
                 "seed": False}]},
    # Still probing, however confident the other fields look.
    {"id": LLAMA, "needs_key": False, "local_present": True,
     "status": "probing", "chat_available": True,
     "key": {"state": "local", "saved": False},
     "models": [{"id": "chat-7b", "roles": ["executor"],
                 "seed": False}]},
    # Local green with presence only.
    {"id": OLLAMA, "needs_key": False, "local_present": True,
     "key": {"state": "green", "saved": True}},
]


@pytest.mark.parametrize("row", LEGACY_ROWS)
def test_legacy_presence_only_row_not_chat_ready(row):
    from friday.hardening.doctor import doctor_report
    from friday.self_awareness import capability_registry
    assert row_chat_available(row) is False
    assert row_keyed_chat(row) is False
    report = doctor_report(providers=[row])
    providers = check(report, "providers")
    assert providers["status"] == "warn", providers
    assert "no cloud key needed" not in providers["detail"]
    assert "Local model available" not in providers["detail"]
    # Escalation source (adapter fallback over provider rows)
    # and self-awareness see no keyed chat either.
    adapter = RouterServiceAdapter(types.SimpleNamespace(
        providers_view=lambda: [row]))
    assert adapter.keyed_providers() == []
    assert adapter.get_available_providers() == []
    reg = capability_registry(router_providers=[row])
    assert reg["model_providers_ready"] == []


@pytest.mark.parametrize("row", [
    {"id": LLAMA, "needs_key": False, "local_present": True,
     "chat_available": True,
     "key": {"state": "local", "saved": False},
     "models": [{"id": "chat-7b", "roles": ["executor"],
                 "seed": False}]},
    # Legacy listed chat model with no seed flag is evidence.
    {"id": OLLAMA, "needs_key": False, "local_present": True,
     "key": {"state": "local", "saved": False},
     "models": [{"id": "chat-7b", "roles": ["executor"]}]},
])
def test_chat_evidence_row_still_passes(row):
    from friday.hardening.doctor import doctor_report
    assert row_chat_available(row) is True
    assert row_keyed_chat(row) is True
    report = doctor_report(providers=[row])
    assert check(report, "providers")["status"] == "ok"
    adapter = RouterServiceAdapter(types.SimpleNamespace(
        providers_view=lambda: [row]))
    assert adapter.keyed_providers() == [row["id"]]


def test_offline_drill_presence_and_probing_not_reasoning():
    from friday.hardening.core import offline_drill
    for state in (
            {"status": "ready", "local_present": True},
            {"status": "probing", "chat_available": True},
            {"status": "not_probed", "chat_available": True},
            {"detected": {LLAMA: ["bge-m3"]}},
            {"status": "ready", "detected": {LLAMA: ["chat-7b"]},
             "chat_available": False}):
        assert local_chat_available(state) is False, state
        drill = offline_drill(
            local_model=local_chat_available(state),
            queue_available=False)
        reasoning = next(
            c for c in drill["checks"]
            if c["capability"] == "local model reasoning")
        assert reasoning["works"] is False, state
    assert local_chat_available(
        {"status": "ready", "chat_available": True}) is True


def test_providers_view_seed_presence_not_chat_available(tmp_path):
    profile = Profile(user_name="Test User")
    svc = RouterService(
        profile, CredentialBroker(profile, InMemoryBackend()),
        tmp_path,
        transport=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("no transport")))
    svc.vault.set_local_present(LLAMA, True)
    row = next(r for r in svc.providers_view()
               if r["id"] == LLAMA)
    # Presence over seed placeholders: unknown, not available.
    assert row["local_present"] is True
    assert row["chat_available"] is False
    assert row["embedding_available"] is False
    assert row_chat_available(row) is False


# ------------------------------------------- detect coalescing
def make_local_service(tmp_path):
    profile = Profile(user_name="Test User")
    return RouterService(
        profile, CredentialBroker(profile, InMemoryBackend()),
        tmp_path,
        transport=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("no transport")))


def catalogue(*ids):
    return json.dumps({"data": [{"id": i} for i in ids]})


def test_concurrent_identical_detect_coalesces(tmp_path):
    entered = []
    release = threading.Event()
    first_entered = threading.Event()
    model = {"id": "first-model"}

    def opener(url, _timeout):
        if ":8080" not in url:
            return 404, "{}"
        entered.append(url)
        if len(entered) == 1:
            first_entered.set()
            assert release.wait(10)
        return 200, catalogue(model["id"])

    service = make_local_service(tmp_path)
    results = {}

    def run(name):
        results[name] = detect_local_models(
            service, opener=opener)

    first = threading.Thread(target=run, args=("first",))
    second = threading.Thread(target=run, args=("second",))
    first.start()
    assert first_entered.wait(10)
    assert local_detect_in_progress(service) is True
    second.start()
    second.join(0.3)
    assert len(entered) == 1     # no second probe entered
    release.set()
    first.join(10)
    second.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert len(entered) == 1     # coalesced, not re-probed
    assert results["first"]["detected"][LLAMA] == ["first-model"]
    assert results["second"]["detected"][LLAMA] == ["first-model"]
    assert results["second"].get("coalesced") is True
    assert "coalesced" not in results["first"]
    assert local_detect_in_progress(service) is False
    # A detect after completion probes fresh.
    model["id"] = "second-model"
    again = detect_local_models(service, opener=opener)
    assert len(entered) == 2
    assert again["detected"][LLAMA] == ["second-model"]
    assert "coalesced" not in again


def test_distinct_detect_serializes_and_probes_fresh(tmp_path):
    entered = []
    release = threading.Event()
    first_entered = threading.Event()

    def opener(url, _timeout):
        if ":8080" not in url:
            return 404, "{}"
        entered.append(url)
        if len(entered) == 1:
            first_entered.set()
            assert release.wait(10)
            return 200, catalogue("first-model")
        return 200, catalogue("second-model")

    service = make_local_service(tmp_path)
    results = {}
    first = threading.Thread(target=lambda: results.__setitem__(
        "first", detect_local_models(service, opener=opener)))
    # Different timeout = a distinct probe: it must not
    # coalesce onto the first, nor interleave with it.
    second = threading.Thread(target=lambda: results.__setitem__(
        "second", detect_local_models(
            service, opener=opener, timeout_s=2.5)))
    first.start()
    assert first_entered.wait(10)
    second.start()
    second.join(0.3)
    assert len(entered) == 1
    release.set()
    first.join(10)
    second.join(10)
    assert results["second"]["detected"][LLAMA] == \
        ["second-model"]
    assert "coalesced" not in results["second"]


def test_stuck_leader_waiter_gets_honest_probing(tmp_path):
    release = threading.Event()
    entered = threading.Event()

    def opener(url, _timeout):
        if ":8080" not in url:
            return 404, "{}"
        entered.set()
        assert release.wait(30)
        return 200, catalogue("chat-7b")

    service = make_local_service(tmp_path)
    results = {}
    leader = threading.Thread(target=lambda: results.__setitem__(
        "leader", detect_local_models(
            service, opener=opener, timeout_s=0.05)))
    leader.start()
    assert entered.wait(10)
    # Identical waiter: bounded wait, then probing/unknown --
    # never a fabricated absent or available claim, and no
    # interleaving second probe.
    waiter = detect_local_models(
        service, opener=opener, timeout_s=0.05)
    assert waiter["status"] == "probing"
    assert waiter["in_progress"] is True
    assert waiter["chat_available"] is False
    assert waiter["detected"] == {}
    assert local_chat_available(waiter) is False
    release.set()
    leader.join(10)
    assert not leader.is_alive()
    assert results["leader"]["chat_available"] is True


def test_reentrant_detect_does_not_deadlock(tmp_path):
    service = make_local_service(tmp_path)
    state = {"reentered": False, "inner": None}

    def opener(url, _timeout):
        if ":8080" not in url:
            return 404, "{}"
        if not state["reentered"]:
            state["reentered"] = True
            state["inner"] = detect_local_models(
                service, opener=opener)
        return 200, catalogue("chat-7b")

    result = detect_local_models(service, opener=opener)
    assert result["detected"][LLAMA] == ["chat-7b"]
    assert state["inner"]["detected"][LLAMA] == ["chat-7b"]

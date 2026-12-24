"""Audit-catalog21 holdouts: catalogue poll/diff/lifecycle/
canary/promotion hardening. Fake transport only, no network,
no real keys. Unknown/malformed must never read as removed,
free-lost, or gate-passed."""

from __future__ import annotations

import math
import time

import pytest

from friday.profile import CredentialBroker, InMemoryBackend, Profile
from friday.router import (
    ChainEntry, Lifecycle, ProviderRegistry, Role, RouterService,
    TransportResponse, classify_error, diff_catalogue,
    parse_deprecation_headers, run_canary,
)
from friday.router.lifecycle import CatalogueDiff, GoldenTask
from friday.router.providers import (
    ModelSpec, Sensitivity)
from friday.router.quota import HealthStore, QuotaLedger
from friday.router.routing import ModelRouter, RouteRequest
from friday.router.vault import (
    _catalogue_snapshot, _model_ids, _probe_models,
)

NAN = float("nan")
INF = float("inf")


class ScriptedTransport:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append((method, url))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        status, body = item
        return TransportResponse(status, {}, body)


def make_service(tmp_path, script):
    profile = Profile(user_name="Test User")
    broker = CredentialBroker(profile, InMemoryBackend())
    return RouterService(profile, broker, tmp_path,
                         transport=ScriptedTransport(script))


def catalogue(*rows):
    return {"data": list(rows)}


def row(model_id, **extra):
    return {"id": model_id, **extra}


def good_runner(task):
    text = " ".join(task.expect_contains) + " def add return 1 2 3"
    return text, task.expect_tool or "ping", True, 0.1


# --------------------------------------------------------------- poll
@pytest.mark.parametrize("body", [
    None, {}, {"data": []}, {"data": None}, {"data": "m-a"},
    {"data": [{"id": 123}, {"id": None}, {"nope": 1}]},
    {"error": {"message": "x"}}, "m-a", 42,
    {"data": [{"id": "x" * 300}]},
])
def test_malformed_or_empty_200_preserves_snapshot(tmp_path, body):
    svc = make_service(tmp_path, [
        (200, catalogue(row("m-a"), row("m-b"))),
        (200, body),
    ])
    svc.lifecycle.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "m-a", "active", pinned=True)])
    assert svc.poll_catalogue("nvidia")["ok"]
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] is False
    assert result["snapshot_preserved"] is True
    assert svc.lifecycle.catalogues["nvidia"] == ["m-a", "m-b"]
    entry = svc.lifecycle.chains[Role.PLANNER][0]
    assert entry.state == "active" and entry.pinned
    assert not svc.lifecycle.notifications


def test_poll_adapter_exception_and_unknown_provider(tmp_path):
    svc = make_service(tmp_path, [
        (200, catalogue(row("m-a"))),
        RuntimeError("boom with secret-looking text"),
    ])
    assert svc.poll_catalogue("nvidia")["ok"]
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] is False and result["status"] == 0
    assert "secret-looking" not in result["detail"]
    assert svc.lifecycle.catalogues["nvidia"] == ["m-a"]
    unknown = svc.poll_catalogue("no-such-provider")
    assert unknown["ok"] is False


def test_first_poll_is_baseline_not_mass_added(tmp_path):
    svc = make_service(tmp_path, [
        (200, catalogue(row("m-a"), row("m-b"), row("m-c"))),
        (200, catalogue(row("m-a"), row("m-b"))),
    ])
    first = svc.poll_catalogue("nvidia")
    assert first["ok"] and first["baseline"] is True
    assert first["diff"] == {"provider": "nvidia", "added": [],
                             "removed": [], "free_mark_lost": []}
    second = svc.poll_catalogue("nvidia")
    assert second["baseline"] is False
    assert second["diff"]["removed"] == ["m-c"]


def test_poll_removal_watches_and_unpins_every_state(tmp_path):
    svc = make_service(tmp_path, [
        (200, catalogue(row("m-a"), row("m-b"))),
        (200, catalogue(row("m-b"))),
        (200, catalogue(row("m-b"))),
    ])
    svc.lifecycle.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "m-a", "shadow", pinned=True),
        ChainEntry("nvidia", "m-b", "active")])
    svc.lifecycle.rollback[Role.PLANNER] = \
        svc.lifecycle.chains[Role.PLANNER][0]
    for _ in range(5):
        svc.lifecycle.record_shadow(Role.PLANNER, "nvidia", "m-a", True)
    assert svc.poll_catalogue("nvidia")["ok"]
    result = svc.poll_catalogue("nvidia")
    entry = svc.lifecycle.chains[Role.PLANNER][0]
    assert entry.state == "watch" and not entry.pinned
    assert result["actions"]
    # Removed model: no promote, no re-pin, no rollback, shadow
    # evidence dropped, canary runner never spent on it.
    assert not svc.lifecycle.promote(Role.PLANNER, "nvidia", "m-a")
    svc.lifecycle.pin(Role.PLANNER, "nvidia", "m-a")
    assert not entry.pinned
    assert svc.lifecycle.rollback[Role.PLANNER] is None
    assert svc.lifecycle.shadow_agreement(
        Role.PLANNER, "nvidia", "m-a") == (0, 0.0)
    calls = []
    result_canary = svc.lifecycle.canary_candidate(
        Role.PLANNER, "nvidia", "m-a",
        lambda task: calls.append(task) or good_runner(task))
    assert not result_canary.ok and calls == []
    # Repeat poll is idempotent: no new actions/notifications.
    notes = len(svc.lifecycle.notifications)
    again = svc.poll_catalogue("nvidia")
    assert again["actions"] == []
    assert len(svc.lifecycle.notifications) == notes


def test_removed_model_reappearing_clears_hold(tmp_path):
    svc = make_service(tmp_path, [
        (200, catalogue(row("m-a"))),
        (200, catalogue(row("m-b"))),
        (200, catalogue(row("m-a"), row("m-b"))),
    ])
    svc.lifecycle.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "m-a", "active")])
    svc.poll_catalogue("nvidia")
    svc.poll_catalogue("nvidia")
    assert not svc.lifecycle.promote(Role.PLANNER, "nvidia", "m-a")
    svc.poll_catalogue("nvidia")
    for _ in range(5):
        svc.lifecycle.record_shadow(Role.PLANNER, "nvidia", "m-a", True)
    assert svc.lifecycle.promote(Role.PLANNER, "nvidia", "m-a")


# --------------------------------------------------------------- free
def free_service(tmp_path, script):
    svc = make_service(tmp_path, script)
    svc.lifecycle.set_chain(Role.ANSWER, [
        ChainEntry("openrouter", "x/model:free", "active",
                   pinned=True),
        ChainEntry("openrouter", "y/other:free", "watch")])
    return svc


def test_free_mark_lost_from_pricing_despite_suffix(tmp_path):
    svc = free_service(tmp_path, [
        (200, catalogue(
            row("x/model:free",
                pricing={"prompt": "0", "completion": "0"}),
            row("y/other:free",
                pricing={"prompt": "0", "completion": "0"}))),
        (200, catalogue(
            row("x/model:free",
                pricing={"prompt": "0.000001",
                         "completion": "0"}),
            row("y/other:free",
                pricing={"prompt": "0", "completion": "0"}))),
    ])
    assert svc.poll_catalogue("openrouter")["ok"]
    result = svc.poll_catalogue("openrouter")
    assert result["diff"]["free_mark_lost"] == ["x/model:free"]
    assert result["diff"]["removed"] == []
    entry = svc.lifecycle.chains[Role.ANSWER][0]
    assert entry.state == "watch" and not entry.pinned
    assert any("no longer free" in a for a in result["actions"])
    assert not svc.lifecycle.promote(
        Role.ANSWER, "openrouter", "x/model:free")


def test_free_status_unknown_is_not_lost(tmp_path):
    svc = free_service(tmp_path, [
        (200, catalogue(row(
            "x/model:free",
            pricing={"prompt": "0", "completion": "0"}))),
        # Pricing metadata disappears entirely: unknown.
        (200, catalogue(row("x/model:free"))),
        # Then explicit paid pricing appears: now it is lost.
        (200, catalogue(row(
            "x/model:free",
            pricing={"prompt": "1", "completion": "1"}))),
    ])
    svc.poll_catalogue("openrouter")
    # Suffix alone still marks free; use a non-suffix id to
    # prove unknown-preservation separately below.
    result = svc.poll_catalogue("openrouter")
    assert result["diff"]["free_mark_lost"] == []
    result = svc.poll_catalogue("openrouter")
    assert result["diff"]["free_mark_lost"] == ["x/model:free"]


def test_free_unknown_preserved_for_plain_id(tmp_path):
    svc = make_service(tmp_path, [
        (200, catalogue(row(
            "plain-model",
            pricing={"prompt": 0, "completion": 0}))),
        (200, catalogue(row("plain-model"))),
        (200, catalogue(row("plain-model", free=False))),
        (200, catalogue(row(
            "plain-model",
            pricing={"prompt": "0", "completion": "0"}))),
    ])
    svc.lifecycle.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "plain-model", "active")])
    svc.poll_catalogue("nvidia")
    assert svc.poll_catalogue("nvidia")["diff"][
        "free_mark_lost"] == []
    assert svc.lifecycle.chains[Role.PLANNER][0].state == "active"
    assert svc.poll_catalogue("nvidia")["diff"][
        "free_mark_lost"] == ["plain-model"]
    assert svc.lifecycle.chains[Role.PLANNER][0].state == "watch"
    # Known free again clears the hold.
    svc.poll_catalogue("nvidia")
    for _ in range(5):
        svc.lifecycle.record_shadow(
            Role.PLANNER, "nvidia", "plain-model", True)
    assert svc.lifecycle.promote(
        Role.PLANNER, "nvidia", "plain-model")


def test_baseline_known_not_free_seed_is_held(tmp_path):
    svc = free_service(tmp_path, [
        (200, catalogue(row(
            "x/model:free",
            pricing={"prompt": "0.5", "completion": "0.5"}))),
    ])
    result = svc.poll_catalogue("openrouter")
    assert result["ok"] and result["baseline"] is True
    entry = svc.lifecycle.chains[Role.ANSWER][0]
    assert entry.state == "watch" and not entry.pinned


def test_catalogue_presence_never_registers_routable(tmp_path):
    svc = make_service(tmp_path, [
        (200, catalogue(row("brand/new-paid-model"),
                        row("another:free"))),
    ])
    before = {role: [e.key() for e in chain]
              for role, chain in svc.lifecycle.chains.items()}
    assert svc.poll_catalogue("openrouter")["ok"]
    after = {role: [e.key() for e in chain]
             for role, chain in svc.lifecycle.chains.items()}
    assert before == after


# --------------------------------------------------------------- parsing
def test_model_ids_dedupe_and_reject_phantoms():
    body = {"data": [
        {"id": "a"}, {"id": "a"}, {"id": " b "}, {"id": 7},
        {"id": ["c"]}, {"id": "has space"}, {"id": ""},
        "d", None, {"id": "x" * 257},
    ]}
    assert _model_ids(body) == ["a", "b", "d"]
    assert _model_ids({"data": "abcd"}) == []
    assert _model_ids({"models": [{"id": "m"}]}) == ["m"]
    assert _model_ids([{"id": "m"}]) == ["m"]


def test_snapshot_huge_and_conflicting_duplicates():
    huge = {"data": [{"id": f"m{i}"} for i in range(10001)]}
    assert _catalogue_snapshot(huge) is None
    snap = _catalogue_snapshot({"data": [
        {"id": "m:free",
         "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "m:free",
         "pricing": {"prompt": "2", "completion": "0"}},
        {"id": "n", "pricing": {"prompt": "-1"}},
    ]})
    assert snap["ids"] == ["m:free", "n"]
    assert snap["free"] == []
    assert snap["not_free"] == ["m:free", "n"]


def test_diff_catalogue_defensive_inputs():
    diff = diff_catalogue("p", "solo", ["solo", "solo", 3, ["x"]],
                          free_previous="solo", free_current=[])
    assert diff.added == [] and diff.removed == []
    assert diff.free_mark_lost == ["solo"]
    assert diff_catalogue("p", None, None).changed is False


# --------------------------------------------------------------- probe
def test_probe_never_arbitrary_catalogue_model():
    spec = ProviderRegistry().get("openrouter")
    # Paid/unknown catalogue ids are never probed; only a
    # registered seed may be (catalogue can be partial).
    probes = _probe_models(spec, ["some/paid-model",
                                  "other/unknown:free"])
    assert probes and all(spec.model(p) is not None
                          for p in probes)
    assert "some/paid-model" not in probes
    assert "other/unknown:free" not in probes
    nvidia = ProviderRegistry().get("nvidia")
    probes = _probe_models(nvidia, ["totally/unknown"])
    assert probes and "totally/unknown" not in probes
    assert all(nvidia.model(p) is not None for p in probes)


def test_probe_empty_catalogue_seeds_stay_free_and_deny_ok():
    spec = ProviderRegistry().get("openrouter")
    probes = _probe_models(spec, [])
    assert probes
    for model_id in probes:
        assert model_id.endswith(":free")
        assert spec.model(model_id).deny_compatible is True
        assert not spec.model(model_id).tools_required


# --------------------------------------------------------------- chains
def test_multiple_active_invariant_everywhere():
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("p", "a", "active"),
        ChainEntry("p", "b", "active"),
        ChainEntry("p", "c", "shadow")])
    assert [e.state for e in life.chains[Role.PLANNER]] == \
        ["active", "watch", "shadow"]
    for _ in range(5):
        life.record_shadow(Role.PLANNER, "p", "c", True)
    assert life.promote(Role.PLANNER, "p", "c")
    assert [e.model for e in life.chains[Role.PLANNER]
            if e.state == "active"] == ["c"]
    assert life.active(Role.PLANNER).model == "c"
    assert life.rollback_role(Role.PLANNER)
    assert [e.model for e in life.chains[Role.PLANNER]
            if e.state == "active"] == ["a"]


def test_shadow_candidate_death_does_not_displace_active():
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("p", "candidate", "shadow"),
        ChainEntry("p", "successor", "canary"),
        ChainEntry("p", "healthy", "active")])
    assert life.on_retired("p", "candidate") is None
    assert life.active(Role.PLANNER).model == "healthy"
    states = {e.model: e.state for e in life.chains[Role.PLANNER]}
    assert states == {"candidate": "retired",
                      "successor": "canary", "healthy": "active"}


def test_on_retired_skips_unavailable_successor():
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("p", "old", "active"),
        ChainEntry("p", "gone", "shadow"),
        ChainEntry("p", "next", "watch")])
    life.on_catalogue(CatalogueDiff("p", removed=["gone"]))
    promoted = life.on_retired("p", "old")
    assert promoted is not None and promoted.model == "next"
    assert [e.model for e in life.chains[Role.PLANNER]
            if e.state == "active"] == ["next"]


@pytest.mark.parametrize("kwargs", [
    {"min_shadow": 0}, {"min_shadow": -1}, {"min_shadow": NAN},
    {"min_shadow": INF}, {"min_shadow": "5"},
    {"min_agreement": 0}, {"min_agreement": -0.5},
    {"min_agreement": NAN}, {"min_agreement": INF},
    {"min_agreement": 1.5},
])
def test_promote_numeric_gates_fail_closed(kwargs):
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("p", "old", "active"),
        ChainEntry("p", "new", "shadow")])
    assert not life.promote(Role.PLANNER, "p", "new", **kwargs)
    assert life.active(Role.PLANNER).model == "old"


def test_rollback_blocked_by_pin_and_unavailable():
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("p", "old", "watch"),
        ChainEntry("p", "new", "active", pinned=True)])
    life.rollback[Role.PLANNER] = life.chains[Role.PLANNER][0]
    assert not life.rollback_role(Role.PLANNER)
    life.chains[Role.PLANNER][1].pinned = False
    life.on_catalogue(CatalogueDiff("p", removed=["old"]))
    assert life.rollback[Role.PLANNER] is None
    assert not life.rollback_role(Role.PLANNER)


def test_pin_retired_or_past_sunset_refused():
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("p", "dead", "retired"),
        ChainEntry("p", "old", "watch",
                   sunset_at=time.time() - 10)])
    life.pin(Role.PLANNER, "p", "dead")
    life.pin(Role.PLANNER, "p", "old")
    assert not any(e.pinned for e in life.chains[Role.PLANNER])


# --------------------------------------------------------------- canary
def test_canary_runs_and_latency_validation():
    calls = []

    def runner(task):
        calls.append(task)
        return "email", "ping", True, NAN

    result = run_canary("p", "m", Role.CLASSIFIER, runner,
                        runs=10 ** 9)
    assert not result.ok and result.passed == 0
    assert len(calls) <= 5 * 2  # runs capped, 2 classifier tasks
    assert math.isfinite(result.p95_latency_s)
    neg = run_canary("p", "m", Role.CLASSIFIER,
                     lambda t: ("email", "ping", True, -1.0))
    assert not neg.ok
    weird = run_canary("p", "m", Role.CLASSIFIER,
                       lambda t: (123, None, "yes", "fast"))
    assert not weird.ok
    assert run_canary("p", "m", Role.CLASSIFIER, good_runner,
                      runs=NAN).ok


@pytest.mark.parametrize("kwargs", [
    {"tolerance": INF}, {"tolerance": NAN},
    {"tolerance": -1.0}, {"active_score": NAN},
    {"active_score": -1.0}, {"active_score": 2.0},
])
def test_canary_bar_validation_fails_closed(kwargs):
    life = Lifecycle()
    life.set_chain(Role.EXECUTOR, [ChainEntry("p", "old", "active")])

    def half_runner(task):
        # Passes content but tool name wrong: score 0, not ok.
        return "def add return 1 2 3", "wrong", True, 0.1

    life.canary_candidate(Role.EXECUTOR, "p", "new", half_runner,
                          **({"active_score": 0.5}
                             if "tolerance" in kwargs else {}),
                          **kwargs)
    entry = next(e for e in life.chains[Role.EXECUTOR]
                 if e.model == "new")
    assert entry.state == "canary"


def test_canary_of_active_failure_goes_watch_not_vacant():
    life = Lifecycle()
    life.set_chain(Role.EXECUTOR, [
        ChainEntry("p", "old", "active"),
        ChainEntry("p", "other", "watch")])
    life.canary_candidate(Role.EXECUTOR, "p", "old",
                          lambda t: ("wrong", "", False, 0.1))
    assert life.chains[Role.EXECUTOR][0].state == "watch"
    assert life.active(Role.EXECUTOR) is not None


def test_shadow_samples_bounded_and_strict_bool():
    life = Lifecycle()
    for _ in range(500):
        life.record_shadow(Role.PLANNER, "p", "m", True)
    count, agreement = life.shadow_agreement(Role.PLANNER, "p", "m")
    assert count == 100 and agreement == 1.0
    life.record_shadow(Role.PLANNER, "p", "n", "yes")
    assert life.shadow_agreement(Role.PLANNER, "p", "n") == (1, 0.0)
    for i in range(1000):
        life.record_shadow(Role.PLANNER, "p", f"m{i}", True)
    assert len(life._shadow) <= 256


def test_notifications_bounded_and_cleaned():
    life = Lifecycle()
    for i in range(1000):
        life.notify(f"note {i}\nwith\x00control" + "x" * 1000)
    assert len(life.notifications) == 200
    assert all("\n" not in n.text and len(n.text) <= 500
               for n in life.notifications)


# --------------------------------------------------------------- headers
def test_header_parsing_untrusted_values():
    parsed = parse_deprecation_headers({
        "Deprecation": "@inf",
        "Sunset": "Fri, 01 Jan 9999 00:00:00 GMT",
        "Retry-After": "nan",
        "Link": '<javascript:alert(1)>; rel="successor-version"',
    })
    assert parsed == {"deprecated_at": None, "sunset_at": None,
                      "successor": "", "retry_after_s": None}
    for retry in ("inf", "-5", "1e400"):
        assert parse_deprecation_headers(
            {"Retry-After": retry})["retry_after_s"] is None
    assert parse_deprecation_headers(
        {"Retry-After": 45})["retry_after_s"] == 45
    assert parse_deprecation_headers(
        {"Retry-After": None, 7: "x"})["retry_after_s"] is None
    assert parse_deprecation_headers(None)["sunset_at"] is None
    assert parse_deprecation_headers(
        {"Deprecation": "@-100"})["deprecated_at"] is None


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "data:text/html,x", "file:///etc/passwd",
    "//evil.example/x", "http://example.com/x",
    "https://user:pass@example.com/x", "https://exa mple.com/x",
])
def test_successor_url_schemes_rejected(url):
    parsed = parse_deprecation_headers(
        {"Link": f'<{url}>; rel="successor-version"'})
    assert parsed["successor"] == ""


def test_successor_https_and_rel_tokens_kept():
    parsed = parse_deprecation_headers({
        "Link": '<https://example.com/new>; '
                'rel="alternate successor-version"'})
    assert parsed["successor"] == "https://example.com/new"


def test_classify_error_malformed_inputs():
    assert classify_error("410").kind == "timeout"
    assert classify_error(NAN).kind == "timeout"
    assert classify_error(True).kind == "timeout"
    assert classify_error(404, detail=None).kind == "not_served"
    assert classify_error(429, {"Retry-After": INF}).retry_after_s \
        is None


def test_on_sunset_validation_and_dedupe():
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("p", "m", "shadow")])
    assert life.on_sunset("p", "m", NAN) == ""
    assert life.on_sunset("p", "m", INF) == ""
    assert life.on_sunset("p", "unknown", time.time() + 100) == ""
    sunset = time.time() + 86400
    assert "sunsets" in life.on_sunset("p", "m", sunset)
    assert life.chains[Role.PLANNER][0].state == "watch"
    notes = len(life.notifications)
    life.on_sunset("p", "m", sunset)
    assert len(life.notifications) == notes
    # Past sunset blocks promotion.
    life.on_sunset("p", "m", time.time() - 10)
    for _ in range(5):
        life.record_shadow(Role.PLANNER, "p", "m", True)
    assert not life.promote(Role.PLANNER, "p", "m")


def test_golden_task_latency_cap_validated():
    task = GoldenTask(Role.CLASSIFIER, "t", "p",
                      expect_contains=("email",),
                      max_latency_s=INF)
    result = run_canary("p", "m", Role.CLASSIFIER, good_runner,
                        tasks=[task])
    assert not result.ok


# ------------------------------------------- integration: routing
class _KeyedVault:
    local_present = {}

    def has_key(self, provider_id):
        return True


def _planner_router(tmp_path):
    registry = ProviderRegistry()
    registry.replace_models("nvidia", [
        ModelSpec(id="m-best", roles=(Role.PLANNER,),
                  quality=0.99, seed=False),
        ModelSpec(id="m-next", roles=(Role.PLANNER,),
                  quality=0.5, seed=False),
    ])
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "m-best", "active", pinned=True),
        ChainEntry("nvidia", "m-next", "watch"),
    ])
    router = ModelRouter(registry, _KeyedVault(),
                         QuotaLedger(tmp_path), HealthStore(),
                         lifecycle=life)
    return router, life


def _route(router):
    return router.route(RouteRequest(
        role=Role.PLANNER, sensitivity=Sensitivity.PUBLIC,
        pinned_provider="nvidia"))


def test_routing_excludes_free_lost_and_removed(tmp_path):
    router, life = _planner_router(tmp_path)
    # Plain watch state is a legitimate fallback, pin wins first.
    assert _route(router).primary.model == "m-best"
    # Pricing-based free-loss (invisible to the :free suffix
    # guard) must exclude the model from routing entirely.
    life.on_catalogue(
        CatalogueDiff("nvidia", removed=[], added=[],
                      free_mark_lost=["m-best"]),
        current=["m-best", "m-next"],
        free_current=["m-next"],
        not_free_current=["m-best"])
    decision = _route(router)
    assert decision.primary.model == "m-next"
    assert decision.fallback is None or \
        decision.fallback.model != "m-best"
    assert any(r["model"] == "m-best"
               and "free_lost" in r["reason"]
               for r in decision.rejected)
    # Known free again restores routability.
    life.on_catalogue(
        CatalogueDiff("nvidia", removed=[], added=[]),
        current=["m-best", "m-next"],
        free_current=["m-best", "m-next"],
        not_free_current=[])
    assert _route(router).primary.model == "m-best"
    # Catalogue removal excludes too; reappearance restores.
    life.on_catalogue(
        CatalogueDiff("nvidia", removed=["m-best"], added=[]),
        current=["m-next"], free_current=["m-next"],
        not_free_current=[])
    decision = _route(router)
    assert decision.primary.model == "m-next"
    assert any(r["model"] == "m-best"
               and "removed" in r["reason"]
               for r in decision.rejected)
    life.on_catalogue(
        CatalogueDiff("nvidia", removed=[], added=["m-best"]),
        current=["m-best", "m-next"],
        free_current=["m-best", "m-next"],
        not_free_current=[])
    assert _route(router).primary.model == "m-best"

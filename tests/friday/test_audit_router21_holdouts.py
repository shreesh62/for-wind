"""Audit router21 holdouts: local placeholder honesty, custom
provider spec validation, base-url override guards, privacy
toggle parsing, buddy caps/residency, routing request and
score sanitisation.  Fake/no network throughout.
"""

from __future__ import annotations

import math

import pytest

from friday.router.buddy import BuddyBudgets, LocalModelCaps, Presence, WindowsQoS, background_decision, local_model_caps
from friday.router.providers import (
    ModelSpec, PrivacyClass, ProviderRegistry, ProviderSpec, Role,
    Sensitivity)
from friday.router.quota import HealthStore, QuotaLedger
from friday.router.routing import ModelRouter, RouteRequest

NAN = float("nan")
INF = float("inf")


class FakeVault:
    def __init__(self, present=None, keyed=True):
        self.local_present = present if present is not None else {}
        self.keyed = keyed

    def has_key(self, provider_id):
        return self.keyed


def make_router(tmp_path, registry=None, present=None, keyed=True):
    return ModelRouter(
        registry or ProviderRegistry(settings={
            "router.cloudflare_account_id": "acct-test"}),
        FakeVault(present, keyed),
        QuotaLedger(tmp_path), HealthStore())


# ------------------------------------------------- local placeholder
def test_unknown_local_placeholder_not_auto_routed(tmp_path):
    router = make_router(tmp_path)
    secret = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET))
    assert secret.primary is None and secret.fallback is None
    assert any("not detected yet" in r["reason"]
               for r in secret.rejected)
    personal = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PERSONAL))
    assert personal.primary.provider == "cloudflare"
    assert personal.fallback is None or \
        not personal.fallback.provider.startswith("local-")


def test_detected_local_and_explicit_pin_still_route(tmp_path):
    detected = make_router(tmp_path, present={
        "local-llamacpp": True, "local-ollama": True})
    d = detected.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET))
    assert d.primary.provider.startswith("local-")
    # Explicit local pin with presence still unknown: the user
    # asserted the server; routing honours the pin.
    unknown = make_router(tmp_path)
    pinned = unknown.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET,
        pinned_provider="local"))
    assert pinned.primary.provider.startswith("local-")
    pinned_model = unknown.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET,
        pinned_model="local"))
    assert pinned_model.primary is not None
    # Probed-absent still refuses even an explicit pin.
    absent = make_router(tmp_path, present={
        "local-llamacpp": False, "local-ollama": False})
    refused = absent.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET,
        pinned_provider="local"))
    assert refused.primary is None


def test_real_local_catalogue_id_routes_when_unknown(tmp_path):
    registry = ProviderRegistry()
    registry.replace_models("local-ollama", [ModelSpec(
        id="qwen-real-9b", roles=(Role.EXECUTOR,), seed=False)])
    router = make_router(tmp_path, registry=registry)
    d = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET,
        pinned_provider="local-ollama"))
    assert d.primary.model == "qwen-real-9b"
    auto = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET))
    assert auto.primary is not None
    assert auto.primary.model == "qwen-real-9b"


def test_local_present_wrong_shape_does_not_crash(tmp_path):
    for present in (None, "yes", {"local-ollama": "false"}):
        router = make_router(tmp_path, present=present)
        d = router.route(RouteRequest(
            role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET))
        assert d.primary is None, present


# ------------------------------------------------- custom providers
def custom(cfg):
    registry = ProviderRegistry(providers=[])
    base = {"id": "acme", "base_url": "https://api.acme.example/v1",
            "models": [{"id": "m1"}]}
    base.update(cfg)
    return registry.add_custom(base)


@pytest.mark.parametrize("model", [
    {"id": "m", "context": -5}, {"id": "m", "context": 0},
    {"id": "m", "context": NAN}, {"id": "m", "context": INF},
    {"id": "m", "context": True}, {"id": "m", "context": 1.5},
    {"id": "m", "quality": NAN}, {"id": "m", "quality": INF},
    {"id": "m", "quality": 99}, {"id": "m", "quality": -0.1},
    {"id": "m", "quality": True},
    {"id": "m", "modalities": ["text", "smell"]},
    {"id": "m", "modalities": []},
    {"id": "m", "tools": "sometimes"},
    {"id": "m", "deny_compatible": "maybe"},
    {"id": "  "}, {"id": 123}, {"id": "has space"},
])
def test_custom_model_spec_rejected(model):
    with pytest.raises(ValueError):
        custom({"models": [model]})


def test_custom_bare_strings_and_false_strings():
    spec = custom({"models": [{
        "id": "m", "roles": "executor", "modalities": "image",
        "tools": "false", "tools_required": "false",
        "deny_compatible": "false", "context": "32768",
        "quality": "0.5"}],
        "quirks": "some_quirk", "needs_key": "false",
        "trains_on_data": "false"})
    model = spec.models[0]
    assert model.roles == (Role.EXECUTOR,)
    assert model.modalities == ("image",)
    assert model.tools is False and model.tools_required is False
    assert model.deny_compatible is False
    assert spec.quirks == ("some_quirk",)
    assert spec.needs_key is False and spec.trains_on_data is False


def test_custom_duplicate_models_and_provider_ids():
    with pytest.raises(ValueError):
        custom({"models": [{"id": "m"}, {"id": "m"}]})
    registry = ProviderRegistry()
    with pytest.raises(ValueError):
        registry.add_custom({
            "id": "NVIDIA", "base_url": "https://x.example/v1",
            "models": [{"id": "m"}]})
    # Duplicate ids in a constructor list never replace the first.
    first = ProviderSpec(id="dup", name="first",
                         base_url="https://a.example/v1")
    second = ProviderSpec(id="dup", name="second",
                          base_url="https://b.example/v1",
                          privacy=PrivacyClass.PERSONAL_OK)
    assert ProviderRegistry(
        providers=[first, second]).get("dup").name == "first"
    # Stored duplicate customs: first wins, boot never blocks.
    stored = ProviderRegistry(providers=[], settings={
        "router.custom_providers": [
            {"id": "acme", "base_url": "https://a.example/v1",
             "models": [{"id": "m"}]},
            {"id": "acme", "base_url": "https://b.example/v1",
             "models": [{"id": "m"}]}]})
    assert stored.base_url("acme") == "https://a.example/v1"


@pytest.mark.parametrize("pid", [
    "../etc", "a/b", "a b", "-lead", "local", "local-evil",
    "groq", "groq-fast", "", "x.y"])
def test_custom_provider_id_shape(pid):
    with pytest.raises(ValueError):
        custom({"id": pid})


@pytest.mark.parametrize("url", [
    "https://user:pass@api.acme.example/v1",
    "https://api.acme.example/v1?key=x",
    "https://api.acme.example/v1#frag",
    "https:///v1", "https://api.acme.example:99999/v1",
    "https://api.acme.example/{account_id}/v1",
    "http://api.acme.example/v1",
    "https://api.acme.example/v1/../admin",
    "https://api.acme.example/v1%2fadmin",
    "ftp://api.acme.example/v1", "not a url",
])
def test_custom_base_url_rejected(url):
    with pytest.raises(ValueError):
        custom({"base_url": url})


def test_custom_trains_contradicts_personal_ok():
    spec = custom({"privacy": "personal-ok",
                   "trains_on_data": True})
    assert spec.privacy is PrivacyClass.PUBLIC_ONLY
    registry = ProviderRegistry(providers=[spec])
    assert not registry.privacy_allows(
        "acme", Sensitivity.PERSONAL)
    # Even a directly-constructed contradictory spec is gated.
    direct = ProviderRegistry(providers=[ProviderSpec(
        id="direct", name="d", base_url="https://d.example/v1",
        privacy=PrivacyClass.PERSONAL_OK, trains_on_data=True)])
    assert not direct.privacy_allows("direct",
                                     Sensitivity.PERSONAL)
    # Remote host wearing a local label is not local.
    fake_local = ProviderRegistry(providers=[ProviderSpec(
        id="fake", name="f", base_url="https://f.example/v1",
        privacy=PrivacyClass.LOCAL)])
    assert not fake_local.privacy_allows("fake",
                                        Sensitivity.PERSONAL)
    assert not fake_local.privacy_allows("fake",
                                        Sensitivity.SECRET)


def test_custom_openrouter_and_nvidia_hosts_keep_hard_rules():
    spec = custom({"id": "fastfree",
                   "base_url": "https://openrouter.ai/api/v1",
                   "privacy": "personal-ok",
                   "models": [{"id": "x/y:free"}]})
    assert spec.privacy is PrivacyClass.PUBLIC_ONLY
    assert "free_suffix_models" in spec.quirks
    assert "data_collection_deny" in spec.quirks
    nv = custom({"id": "nvclone",
                 "base_url": "https://integrate.api.nvidia.com/v1",
                 "privacy": "personal-ok"})
    assert nv.privacy is PrivacyClass.PUBLIC_ONLY
    registry = ProviderRegistry(
        providers=[nv],
        settings={"router.allow_personal_nvclone": True})
    assert not registry.privacy_allows("nvclone",
                                       Sensitivity.PERSONAL)


def test_custom_auth_validation():
    with pytest.raises(ValueError):
        custom({"auth": "cookie-jar"})
    with pytest.raises(ValueError):
        custom({"auth": "none-local"})  # remote host
    spec = custom({"base_url": "http://127.0.0.1:1234/v1",
                   "auth": "none-local", "privacy": "local"})
    assert spec.privacy is PrivacyClass.LOCAL


# ------------------------------------------------- base-url overrides
@pytest.mark.parametrize("pid,url", [
    ("nvidia", "http://integrate.api.nvidia.com/v1"),
    ("nvidia", "https://integrate.api.nvidia.com:8443/v1"),
    ("nvidia", "https://user:pass@integrate.api.nvidia.com/v1"),
    ("nvidia", "https://integrate.api.nvidia.com/v1?x=1"),
    ("nvidia", "https://integrate.api.nvidia.com/v1#frag"),
    ("nvidia", "//integrate.api.nvidia.com/v1"),
    ("nvidia", "https://integrate.api.nvidia.com@evil.example/v1"),
    ("openrouter", "http://openrouter.ai/api/v1"),
    ("local-ollama", "http://evil.example/v1"),
    ("local-ollama", "ftp://127.0.0.1/v1"),
    ("local-ollama", "http://user:pass@127.0.0.1:11434/v1"),
    ("local-ollama", "http://127.0.0.1:11434/v1?x=1"),
    ("local-ollama", "http://0.0.0.0:11434/v1"),
])
def test_base_url_override_refused(pid, url):
    registry = ProviderRegistry(
        settings={f"router.{pid}_base_url": url})
    with pytest.raises(ValueError):
        registry.base_url(pid)
    # And privacy fails closed on the refused override.
    assert not registry.privacy_allows(pid, Sensitivity.PUBLIC)


def test_base_url_override_legitimate_shapes():
    registry = ProviderRegistry(settings={
        "router.nvidia_base_url":
            "https://integrate.api.nvidia.com/v1/",
        "router.local-ollama_base_url":
            "http://127.0.0.1:9999/v1",
        "router.cloudflare_account_id": "acct123"})
    assert registry.base_url("nvidia") == \
        "https://integrate.api.nvidia.com/v1"
    assert registry.base_url("local-ollama") == \
        "http://127.0.0.1:9999/v1"
    assert registry.base_url("cloudflare").endswith(
        "/accounts/acct123/ai/v1")
    # Account-id injection never rewrites the URL path.
    for bad in ("../evil", "a/b", "a?x=1", "a#frag"):
        reg = ProviderRegistry(settings={
            "router.cloudflare_account_id": bad})
        # Refused typed (audit-cloudflare22), value never echoed.
        with pytest.raises(ValueError) as caught:
            reg.base_url("cloudflare")
        assert bad not in str(caught.value)


# ------------------------------------------------- privacy toggles
@pytest.mark.parametrize("value", [
    "false", "no", "off", "0", "", 0, False, None, [], ["x"],
    "maybe"])
def test_allow_personal_false_strings_never_allow(value):
    registry = ProviderRegistry(settings={
        "router.allow_personal_gemini": value})
    assert not registry.personal_allowed("gemini")
    assert not registry.privacy_allows("gemini",
                                       Sensitivity.PERSONAL)


@pytest.mark.parametrize("value", [True, 1, "true", "yes", "on"])
def test_allow_personal_true_shapes(value):
    registry = ProviderRegistry(settings={
        "router.allow_personal_gemini": value})
    assert registry.privacy_allows("gemini",
                                   Sensitivity.PERSONAL)
    # Secret and NVIDIA stay hard-blocked whatever the toggle.
    assert not registry.privacy_allows("gemini",
                                       Sensitivity.SECRET)
    nv = ProviderRegistry(settings={
        "router.allow_personal_nvidia": value,
        "router.allow_personal_providers": "nvidia"})
    assert not nv.privacy_allows("nvidia", Sensitivity.PERSONAL)


@pytest.mark.parametrize("value", [
    123, {"gemini": True}, [123], ["false"], "false"])
def test_allow_personal_list_wrong_shapes(value):
    registry = ProviderRegistry(settings={
        "router.allow_personal_providers": value})
    assert not registry.personal_allowed("gemini")


# ------------------------------------------------- routing request
@pytest.mark.parametrize("est", [NAN, INF, -100, True, "lots",
                                 None, [4096]])
def test_invalid_est_context_refuses_route(tmp_path, est):
    router = make_router(tmp_path)
    d = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC,
        est_context_tokens=est))
    assert d.primary is None
    assert "est_context_tokens" in d.explain


@pytest.mark.parametrize("deadline", [NAN, INF, -5, True, "soon"])
def test_invalid_deadline_falls_back_to_role_budget(
        tmp_path, deadline):
    router = make_router(tmp_path)
    d = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC,
        deadline_s=deadline))
    assert d.primary is not None
    assert d.deadline_s == 30.0
    huge = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC,
        deadline_s=10 ** 9))
    assert huge.deadline_s <= 600.0


def test_modalities_and_tools_flag_shapes(tmp_path):
    router = make_router(tmp_path)
    bare = router.route(RouteRequest(
        role=Role.VISION, sensitivity=Sensitivity.PUBLIC,
        modalities="image"))
    assert bare.primary is not None
    empty = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC,
        modalities=()))
    assert empty.primary is not None
    bogus = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC,
        modalities=("smell",)))
    assert bogus.primary is None
    none_mod = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC,
        modalities=None))
    assert none_mod.primary is not None
    # "false" must not demand tools (tool-only models stay out
    # of plain chat, and plain models stay eligible).
    plain = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC,
        needs_tools="false", pinned_provider="openrouter"))
    assert plain.primary is not None
    assert "toolcall" not in plain.primary.model


def test_invalid_role_sensitivity_now(tmp_path):
    router = make_router(tmp_path)
    assert router.route(RouteRequest(
        role="bogus")).primary is None
    assert router.route(RouteRequest(
        sensitivity="bogus")).primary is None
    coerced = router.route(RouteRequest(
        role="executor", sensitivity="public"))
    assert coerced.primary is not None
    for now in (NAN, INF, -1, True, "soon"):
        d = router.route(RouteRequest(
            role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC),
            now=now)
        assert d.primary is not None, now


def test_nan_quality_and_health_never_poison_sort(tmp_path):
    registry = ProviderRegistry(providers=[
        ProviderSpec(
            id="aaa", name="A", base_url="https://a.example/v1",
            models=[ModelSpec(id="good", roles=(Role.EXECUTOR,),
                              quality=0.9)]),
        ProviderSpec(
            id="bbb", name="B", base_url="https://b.example/v1",
            models=[ModelSpec(id="nanq", roles=(Role.EXECUTOR,),
                              quality=NAN)]),
        ProviderSpec(
            id="ccc", name="C", base_url="https://c.example/v1",
            models=[ModelSpec(id="infq", roles=(Role.EXECUTOR,),
                              quality=INF)]),
        ProviderSpec(
            id="ddd", name="D", base_url="https://d.example/v1",
            models=[ModelSpec(id="ok", roles=(Role.EXECUTOR,),
                              quality=0.5)]),
    ])
    router = make_router(tmp_path, registry=registry)
    health = router.health.health("aaa", "good")
    health.latency_ewma_s = NAN
    health.success_ewma = NAN
    d = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC))
    assert d.primary is not None
    assert math.isfinite(d.primary.score)
    assert d.primary.model in ("good", "ok")
    assert d.fallback is None or d.fallback.model in ("good", "ok")
    assert any("quality" in r["reason"] for r in d.rejected)


def test_fallback_never_same_model(tmp_path):
    registry = ProviderRegistry(providers=[ProviderSpec(
        id="solo", name="S", base_url="https://s.example/v1",
        models=[ModelSpec(id="m", roles=(Role.EXECUTOR,),
                          quality=0.9),
                ModelSpec(id="m", roles=(Role.EXECUTOR,),
                          quality=0.8)])])
    router = make_router(tmp_path, registry=registry)
    d = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PUBLIC))
    assert d.primary.model == "m"
    assert d.fallback is None


# ------------------------------------------------- buddy
@pytest.mark.parametrize("kwargs", [
    {"ram_gb": NAN}, {"ram_gb": INF}, {"ram_gb": -16},
    {"ram_gb": 0}, {"ram_gb": True}, {"ram_gb": "16"},
    {"physical_cores": NAN}, {"physical_cores": True},
    {"physical_cores": -4}, {"vram_mb": INF},
    {"vram_mb": NAN}, {"vram_mb": -100}, {"vram_mb": True},
])
def test_local_caps_invalid_inputs_stay_sane(kwargs):
    caps = local_model_caps(**kwargs)
    assert caps.threads >= 1
    assert caps.max_ram_mb >= 0
    assert 0 <= caps.max_vram_mb < INF
    assert caps.context_tokens >= 1
    assert math.isfinite(caps.idle_unload_s)
    assert caps.idle_unload_s >= 0
    assert caps.max_loaded == 1 and caps.parallel >= 1
    assert all(not arg.startswith("-")
               for arg in caps.llama_cpp_args()[1::2])


def test_buddy_budgets_invalid_values_default():
    budgets = BuddyBudgets(
        local_idle_unload_s=NAN, vram_reserve_mb=-99999,
        idle_ram_mb=-1, battery_defer_below_percent=999,
        user_cpu_defer_percent=NAN)
    assert budgets.local_idle_unload_s == 180.0
    assert budgets.vram_reserve_mb == 1536
    assert budgets.battery_defer_below_percent <= 100
    caps = local_model_caps(ram_gb=16, vram_mb=8192,
                            budgets=budgets)
    assert caps.max_vram_mb == 8192 - 1536
    assert caps.idle_unload_s == 180.0
    negative = BuddyBudgets(local_idle_unload_s=-5)
    assert negative.local_idle_unload_s == 180.0
    assert not budgets.check_idle(NAN, 100)
    assert not budgets.check_idle(-1, 100)
    assert BuddyBudgets().check_idle(1.0, 100)


def test_background_decision_invalid_presence():
    assert background_decision(
        Presence(user_cpu_percent=NAN)).defer
    assert background_decision(
        Presence(user_cpu_percent=-50)).defer
    assert background_decision(Presence(
        on_battery=True, battery_percent=NAN)).defer
    assert background_decision(Presence(
        on_battery=True, battery_percent=-5)).defer
    assert not background_decision(Presence(
        on_battery=True, battery_percent=150)).defer
    assert not background_decision(Presence()).defer


def test_caps_direct_construction_sanitised():
    caps = LocalModelCaps(
        threads=-2, max_ram_mb=-1, max_vram_mb=NAN,
        context_tokens=-5, idle_unload_s=NAN, parallel=0,
        max_loaded=9)
    args = caps.llama_cpp_args()
    assert "-2" not in args and "-5" not in args
    env = caps.ollama_env()
    assert env["OLLAMA_MAX_LOADED_MODELS"] == "1"
    assert env["OLLAMA_NUM_PARALLEL"] == "1"
    assert caps.idle_unload_s == 180.0


def test_qos_caps_invalid():
    qos = WindowsQoS(backend=lambda name, *a: (True, "ok"))
    assert qos.job_cpu_rate_cap(999)[0]
    assert not qos.job_cpu_rate_cap(NAN)[0]
    assert not qos.job_cpu_rate_cap(True)[0]
    assert not qos.job_memory_cap(INF)[0]
    assert qos.job_memory_cap(128)[0]

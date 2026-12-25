"""Slice 1 profile-core tests: profile, toggles, autonomy, broker,
registry, fast path. Hermetic: temp dirs + in-memory keychain only."""

import json

import pytest

from friday.profile import TOGGLES, AutonomyLevel, CredentialBroker, FastPathRouter, InMemoryBackend, Profile, ProfileGate, ProfileStore, SettingSpec, SettingsRegistry, core_registry


# -- profile round-trip ---------------------------------------------------
def test_profile_round_trip(tmp_path):
    store = ProfileStore(tmp_path)
    p = Profile(user_name="Test User", assistant_name="Jarvis",
                wake_phrase="Hey Jarvis", language="en",
                autonomy_preset="limitless")
    p.set_enabled("messaging", False)
    store.create(p)
    loaded = store.load("Test User")
    assert loaded.user_name == "Test User"
    assert loaded.autonomy_preset == "limitless"
    assert loaded.level("browser") == AutonomyLevel.FREE
    assert loaded.level("messaging") == AutonomyLevel.OFF
    assert store.list_profiles() == ["test-user"]


def test_nine_broad_toggles_and_presets():
    assert len(TOGGLES) == 9
    for preset in ("cautious", "balanced", "limitless"):
        p = Profile(autonomy_preset=preset)
        # Payments hard floor: ASK in every preset.
        assert p.level("shopping_payments") == AutonomyLevel.ASK
    assert Profile(autonomy_preset="cautious").level("email") \
        == AutonomyLevel.ASK
    assert Profile(autonomy_preset="limitless").level("email") \
        == AutonomyLevel.FREE


def test_unknown_toggle_and_preset_rejected():
    with pytest.raises(KeyError):
        Profile().level("gmail_api")
    with pytest.raises(ValueError):
        Profile.from_dict({"autonomy": {"preset": "yolo"}})
    with pytest.raises(ValueError):
        Profile.from_dict({"autonomy": {"toggles": {"nope": 3}}})


def test_export_strips_secrets_and_imports(tmp_path):
    store = ProfileStore(tmp_path)
    p = Profile(user_name="Exporter")
    p.settings = {"voice.speed": 1.2, "api_key": "should-not-export"}
    store.create(p)
    dest = store.export_profile("Exporter", tmp_path / "out.toml")
    text = dest.read_text(encoding="utf-8")
    assert "should-not-export" not in text
    store2 = ProfileStore(tmp_path / "other")
    imported = store2.import_profile(dest)
    assert imported.settings == {"voice.speed": 1.2}


# -- autonomy / standing rules ---------------------------------------------
def test_gate_levels_and_standing_rule():
    p = Profile(autonomy_preset="balanced")
    gate = ProfileGate(p)
    assert gate.check("browser", "navigate").allowed is True
    # Balanced email is NOTIFY, but a send sits on the hard floor:
    # notify-only is not approval. Reading mail stays notify-free.
    d = gate.check("email", "send_email")
    assert d.allowed is False
    assert d.needs_approval is True
    assert d.notify is False
    d = gate.check("email", "read_email")
    assert d.allowed is True and d.notify is True
    d = gate.check("system_control", "change_setting")
    assert d.allowed is False and d.needs_approval is True
    # One-time approval -> standing rule -> never asked again.
    gate.approve_once("system_control", "change_setting", always=True)
    assert gate.check("system_control", "change_setting").allowed is True
    # Toggle off beats everything.
    p.set_enabled("browser", False)
    assert gate.check("browser", "navigate").allowed is False


def test_payments_need_capped_standing_rule():
    p = Profile(autonomy_preset="limitless")
    gate = ProfileGate(p)
    assert gate.check("shopping_payments", "pay",
                      amount=100).needs_approval is True
    gate.approve_once("shopping_payments", "pay", always=True, cap=500)
    assert gate.check("shopping_payments", "pay",
                      amount=100).allowed is True
    assert gate.check("shopping_payments", "pay",
                      amount=900).needs_approval is True
    assert gate.check("shopping_payments",
                      "pay").needs_approval is True  # no amount


def test_expired_standing_rule_ignored():
    p = Profile(autonomy_preset="cautious")
    gate = ProfileGate(p)
    gate.approve_once("email", "send_email", always=True, cap=5,
                      expires_at="2020-01-01T00:00:00Z")
    assert gate.check("email", "send_email",
                      amount=1).needs_approval


def test_gate_integrates_existing_action_gate():
    from friday.safety.action_gate import ActionGate
    p = Profile(autonomy_preset="limitless")
    gate = ProfileGate(p, action_gate=ActionGate())
    # Profile says free; safety gate still judges the capability.
    d = gate.check("browser", "navigate", capability="navigate_url")
    assert d.allowed is True


# -- credential broker ------------------------------------------------------
def test_broker_handle_isolation_and_inject():
    p = Profile(autonomy_preset="balanced")
    broker = CredentialBroker(p, backend=InMemoryBackend())
    handle = broker.store("example.com", "user@example.com",
                          "s3cr3t-value",
                          origin="https://example.com")
    # The handle the brain sees carries no secret anywhere.
    assert "s3cr3t-value" not in json.dumps(handle.to_dict())
    seen = []
    # Password injection without a page origin fails closed.
    assert not broker.inject(handle, toggle="browser",
                             sink=seen.append)
    assert broker.inject(handle, toggle="browser", sink=seen.append,
                         origin="https://example.com/login")
    assert seen == ["s3cr3t-value"]
    # Audit records the event, never the value.
    assert "s3cr3t-value" not in json.dumps(
        [e.to_dict() for e in broker.audit])
    # Toggle off -> refused, sink never called.
    p.set_enabled("browser", False)
    seen.clear()
    assert not broker.inject(handle, toggle="browser",
                             sink=seen.append,
                             origin="https://example.com/login")
    assert seen == []
    assert broker.audit[-1].action == "refused"


def test_broker_delete_and_missing():
    broker = CredentialBroker(Profile(), backend=InMemoryBackend())
    handle = broker.store("example.com", "u", "pw")
    assert broker.delete(handle) is True
    assert broker.inject(handle, toggle="browser",
                         sink=lambda s: None) is False


# -- settings registry --------------------------------------------------------
def test_registry_resolve_and_schema():
    reg = core_registry()
    resolved = reg.resolve({"voice.speed": 1.5})
    assert resolved["voice.speed"] == 1.5
    assert resolved["ui.orb_always_visible"] is True
    schema = reg.json_schema()
    voice = [s for s in schema["settings"]
             if s["key"] == "voice.speed"]
    assert len(voice) == 1
    with pytest.raises(ValueError):
        reg.resolve({"voice.speed": 99})
    with pytest.raises(ValueError):
        reg.resolve({"unknown.key": 1})


def test_registry_rejects_secrets_in_profile():
    reg = SettingsRegistry()
    reg.register(SettingSpec("provider.api_key", "str", "",
                             "API key", secret=True))
    assert "provider.api_key" not in reg.defaults()
    with pytest.raises(ValueError):
        reg.resolve({"provider.api_key": "abc"})


# -- fast path ------------------------------------------------------------------
def test_fastpath_common_commands():
    router = FastPathRouter()
    assert router.route("open gmail").routine == "open_gmail"
    assert router.route("Jarvis, open gmail").routine == "open_gmail"
    r = router.route("open maps for airport")
    assert r.routine == "open_maps" and r.args["query"] == "airport"
    assert router.route("what's the time").routine == "tell_time"
    # Complex work falls through to the operator brain.
    assert not router.route(
        "research universities under my budget and email the best three"
    ).handled


def test_fastpath_handler():
    router = FastPathRouter(with_builtins=False)
    router.add(r"^ping$", "ping", handler=lambda args: "pong")
    assert router.route("ping").output == "pong"

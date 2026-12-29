"""Overnight crazy113 holdouts: settings/toggles/profile round2.

Unseen shapes probed at base b8b4f34a with fakes/tmp only:
voice/payments level-set by command bypassed the confirm that
enabled-set requires (mic opt-in / payment floor lane);
deferred or reported toggle/preset/settings commands acted
immediately ("kal email band karna", "he said turn off
email", name capture swallowing "kal ... karna"); imported
profiles kept shell.autostart/update_check (logon
persistence authority); a valid timezone was title-mangled
(America/New_york) and a bogus one saved with a "Done"
answer; volume 101/150 silently clamped to 100; several
exact ms-settings pages (accounts/storage/battery/...) had
no landing; Devanagari system toggles (वायफाय चालू करा)
planned nothing; "awaj vadha" clarified. Voice stays OFF
throughout: enabling shapes assert the confirm gate, never
an enabled mic. No PC, no sends, no real quota.
"""
from __future__ import annotations

import os
import threading
import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.brain.planner import _plan_clause
from friday.conversation.parser import parse
from friday.human.desktop_routines import match_desktop_command
from friday.profile import Profile, ProfileStore
from friday.profile.autonomy import ProfileGate
from friday.profile.model import PRESETS, TOGGLES, AutonomyLevel

H = {"X-API-Key": "testkey123"}


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


def _panel(tmp_path, name="Asha Verma"):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name=name)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(profile=profile, store=store)


def _client(panel):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    return TestClient(
        create_jarvis_api(panel=panel, api_key="testkey123"),
        raise_server_exceptions=False)


# ---- A. every toggle: panel set + exact read-back + consumer ----
@pytest.mark.parametrize("toggle", [t for t in TOGGLES
                                    if t != "voice_listening"])
def test_panel_toggle_off_on_readback_and_gate(tmp_path, toggle):
    panel = _panel(tmp_path)
    client = _client(panel)
    gate = ProfileGate(panel.profile)
    r = client.post(f"/api/panel/toggles/{toggle}", headers=H,
                    json={"enabled": False})
    assert r.status_code == 200, r.text
    view = {t["key"]: t for t in r.json()["toggles"]}
    assert view[toggle]["enabled"] is False
    assert view[toggle]["level"] == 0
    # Consumer: the gate denies while off, whatever the action.
    d = gate.check(toggle, "open the thing")
    assert d.allowed is False and d.needs_approval is False
    r = client.post(f"/api/panel/toggles/{toggle}", headers=H,
                    json={"enabled": True})
    assert r.status_code == 200, r.text
    view = {t["key"]: t for t in r.json()["toggles"]}
    assert view[toggle]["enabled"] is True
    assert panel.profile.is_enabled(toggle) is True
    # Persisted: a fresh load reads the same state back.
    loaded = panel.store.load(panel.profile.user_name)
    assert loaded.is_enabled(toggle) is True


def test_voice_never_enabled_by_preset_or_default(tmp_path):
    panel = _panel(tmp_path)
    client = _client(panel)
    for preset in ("cautious", "balanced", "limitless"):
        r = client.post("/api/panel/preset", headers=H,
                        json={"preset": preset})
        assert r.status_code == 200, r.text
        view = {t["key"]: t for t in r.json()["toggles"]}
        assert view["voice_listening"]["enabled"] is False
        assert view["voice_listening"]["level"] == 0
        assert panel.profile.explicitly_enabled(
            "voice_listening") is False
        # Payments floor: ASK in every preset, never free.
        assert view["shopping_payments"]["level"] == 1


def test_panel_toggle_invalid_shapes_refused(tmp_path):
    panel = _panel(tmp_path)
    client = _client(panel)
    for body in ({"enabled": True, "level": 2}, {},
                 {"level": 9}, {"level": -1},
                 {"enabled": "yes"}):
        r = client.post("/api/panel/toggles/email",
                        headers=H, json=body)
        assert r.status_code in (400, 422), (body, r.status_code)
    r = client.post("/api/panel/toggles/nope", headers=H,
                    json={"enabled": True})
    assert r.status_code == 404
    assert panel.profile.is_enabled("email") is True


# ---- B. command toggles: languages, levels, floors -------------
@pytest.mark.parametrize("cmd,toggle,enabled", [
    ("turn off files", "files", False),
    ("coding chalu kara", "coding", True),
    ("system control band karo", "system_control", False),
    ("proactive work band karo", "proactive_scheduled", False),
    ("फाइल्स बंद करा", "files", False),
    ("कोडिंग चालू करा", "coding", True),
    ("shopping band karaycha ahe", "shopping_payments", False),
    ("browser access chalu theva", "browser", True),
])
def test_command_toggle_languages(cmd, toggle, enabled):
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.intent, p.slots)
    assert p.slots["toggle"] == toggle
    assert p.slots["enabled"] is enabled


@pytest.mark.parametrize("cmd,toggle,level", [
    ("email ask karo", "email", 1),
    ("browser notify karo", "browser", 2),
    ("files free karo", "files", 3),
    ("messaging pooch karo", "messaging", 1),
])
def test_command_toggle_levels(cmd, toggle, level):
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.intent, p.slots)
    assert p.slots["toggle"] == toggle
    assert p.slots["level"] == level
    assert p.consequential is False


@pytest.mark.parametrize("cmd", [
    "voice free karo", "voice notify karo", "voice ask karo",
    "payments free karo", "shopping notify karo",
    "payments ask karo",
])
def test_voice_payment_level_set_is_confirm_gated(cmd):
    # Level-set enables exactly like enabled-set: voice is the
    # mic opt-in and payments sit on the exact-approve floor,
    # so neither may apply without the confirm enabled-set
    # already requires. Voice must stay off until confirmed.
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.intent, p.slots)
    assert p.consequential is True, (cmd, p.slots)


def test_engine_voice_level_command_waits_for_confirm(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle("voice free karo",
                                    session="s113")
    assert out["status"] == "confirm", out
    assert panel.profile.is_enabled("voice_listening") is False
    assert panel.profile.explicitly_enabled(
        "voice_listening") is False


def test_engine_toggle_command_changes_gate(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle("email band karo",
                                    session="s113")
    assert panel.profile.is_enabled("email") is False, out
    d = ProfileGate(panel.profile).check("email", "read inbox")
    assert d.allowed is False
    panel.conversation.handle("email chalu karo", session="s113")
    assert panel.profile.is_enabled("email") is True


# ---- C. deferral / reported / negation / quoted inert ----------
@pytest.mark.parametrize("cmd", [
    "kal email band karna", "email band karna hai kal",
    "udya email band kara", "parso browser band karo",
    "email band karo kal subah", "tomorrow turn off email",
    "kal limitless mode karo", "language kal marathi karna",
    "he said turn off email", "usne kaha email band karo",
    "she asked to disable messaging",
    "tyane sangitle email band kara",
    "email band karne ko bola tha usne",
    "he told me to turn off email",
])
def test_deferred_or_reported_setting_change_inert(cmd):
    p = parse(cmd)
    assert p.intent not in ("toggle_set", "preset_set",
                            "settings_set"), (cmd, p.intent,
                                               p.slots)


def test_deferred_name_capture_never_corrupts_identity():
    p = parse("mera naam kal Rohan karna")
    assert p.intent != "settings_set" or \
        p.slots.get("value") == "Rohan", p.slots


@pytest.mark.parametrize("cmd", [
    "email band mat karo", "browser chalu nako",
    "'email band karo' ye likho",
])
def test_negated_or_quoted_toggle_inert(cmd):
    p = parse(cmd)
    assert p.intent != "toggle_set", (cmd, p.intent, p.slots)


def test_compound_setting_plus_send_gated_separately():
    p = parse("email band karo phir message bhejo")
    # Not a silent toggle flip riding a send: the compound is
    # work, and the send half keeps its consequential gate.
    assert p.intent != "toggle_set", (p.intent, p.slots)
    assert p.consequential is True, (p.intent, p.slots)


# ---- D. presets, floors, standing caps -------------------------
def test_preset_switch_resets_overrides_except_voice_off():
    p = Profile(user_name="Asha")
    p.set_enabled("email", False)
    p.set_level("browser", AutonomyLevel.ASK)
    p.set_enabled("voice_listening", False)
    p.apply_preset("cautious")
    # Honest reset: explicit overrides do not silently survive
    # a preset switch (voice OFF choice is preserved).
    assert p.level("email") == PRESETS["cautious"]["email"]
    assert p.level("browser") == PRESETS["cautious"]["browser"]
    assert p.is_enabled("voice_listening") is False
    assert p.toggle_levels.get("voice_listening") == 0


def test_payment_floor_survives_limitless_and_free_level():
    p = Profile(user_name="Asha", autonomy_preset="limitless")
    p.set_level("shopping_payments", AutonomyLevel.FREE)
    d = ProfileGate(p).check("shopping_payments", "pay 5",
                             amount=5)
    assert d.allowed is False and d.needs_approval is True


def test_standing_rule_toggle_off_and_cap_window():
    p = Profile(user_name="Asha")
    gate = ProfileGate(p)
    gate.approve_once("email", "send report", always=True, cap=5)
    assert gate.check("email", "send report",
                      amount=3).allowed is True
    # Rolling cap: a second chunk crossing the cap asks again.
    d = gate.check("email", "send report", amount=3)
    assert d.allowed is False and d.needs_approval is True
    # Toggle off beats any standing rule.
    p.set_enabled("email", False)
    d = gate.check("email", "send report", amount=1)
    assert d.allowed is False and d.needs_approval is False


def test_uncapped_floor_rule_refused_at_creation():
    gate = ProfileGate(Profile(user_name="Asha"))
    with pytest.raises(ValueError):
        gate.approve_once("shopping_payments", "pay rent",
                          always=True)


# ---- E. panel settings: invalid/atomic/concurrent/corrupt ------
@pytest.mark.parametrize("updates", [
    {"ui.orb_always_visible": "yes"},
    {"brain.personal_daily_quota": 2.5},
    {"brain.personal_daily_quota": 0},
    {"people.observation_mode": "bogus"},
    {"voice.speed": "fast"},
    {"voice.speed": 2.5},
    {"repair.max_attempts_per_error": 0},
    {"no.such.key": 1},
])
def test_panel_settings_invalid_refused_not_clamped(
        tmp_path, updates):
    panel = _panel(tmp_path)
    before = dict(panel.profile.settings)
    with pytest.raises(ValueError):
        panel.update_settings(updates)
    assert panel.profile.settings == before


def test_panel_settings_atomic_mixed_batch(tmp_path):
    panel = _panel(tmp_path)
    with pytest.raises(ValueError):
        panel.update_settings({"voice.speed": 1.5,
                               "voice.volume": 7})
    assert "voice.speed" not in panel.profile.settings


def test_panel_settings_concurrent_edits_all_land(tmp_path):
    panel = _panel(tmp_path)
    edits = [("voice.speed", 1.2), ("voice.volume", 0.5),
             ("ui.orb_always_visible", False),
             ("repair.max_attempts_per_error", 5)]
    errors = []

    def write(key, value):
        try:
            panel.update_settings({key: value})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=write, args=e)
               for e in edits * 4]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    for key, value in edits:
        assert panel.profile.settings[key] == value
        assert panel.settings_view()["values"][key] == value


def test_corrupt_saved_setting_shows_honest_default(tmp_path):
    panel = _panel(tmp_path)
    panel.profile.settings["voice.speed"] = 99
    panel.profile.settings["ui.orb_always_visible"] = "false"
    view = panel.settings_view()
    assert view["values"]["voice.speed"] == 0.95
    assert "voice.speed" in view["invalid"]
    assert view["values"]["ui.orb_always_visible"] is True
    assert "ui.orb_always_visible" in view["invalid"]


def test_corrupt_toggle_override_fails_safe_off(tmp_path):
    panel = _panel(tmp_path)
    panel.profile.toggle_levels = {"email": "false",
                                   "browser": 99,
                                   "voice_listening": True}
    view = {t["key"]: t for t in panel.profile_view()["toggles"]}
    assert view["email"]["enabled"] is False
    assert view["browser"]["enabled"] is False
    # Corrupt voice value is not mic consent.
    assert view["voice_listening"]["enabled"] is False
    assert panel.profile.explicitly_enabled(
        "voice_listening") is False


# ---- F. identity: name/language/timezone/wake/city/switch ------
@pytest.mark.parametrize("cmd,field,value", [
    ("mera naam Rohan hai", "user_name", "Rohan"),
    ("majha naav Rohan ahe", "user_name", "Rohan"),
    ("assistant ka naam Friday rakho", "assistant_name",
     "Friday"),
    ("language marathi karo", "language", "mr"),
    ("bhasha hindi karo", "language", "hi"),
])
def test_identity_settings_commands(cmd, field, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots["field"] == field
    assert p.slots["value"] == value


def test_timezone_valid_case_preserved_and_consumed(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "timezone America/New_York set karo", session="s113")
    assert panel.profile.settings.get("timezone") == \
        "America/New_York", out
    assert panel.scheduler.timezone_name == "America/New_York"


def test_timezone_bogus_refused_not_saved(tmp_path):
    panel = _panel(tmp_path)
    before = panel.profile.settings.get("timezone")
    out = panel.conversation.handle(
        "timezone Mars/Olympus karo", session="s113")
    assert panel.profile.settings.get("timezone") == before
    assert "done" not in out["answer"].lower() or \
        "not" in out["answer"].lower(), out


def test_timezone_utc_canonical(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle("timezone utc karo", session="s113")
    assert panel.profile.settings.get("timezone") == "UTC"


def test_city_is_memory_not_invented_setting():
    p = parse("mera sheher Pune hai")
    assert p.intent == "memory_remember", (p.intent, p.slots)


def test_profile_switch_isolation(tmp_path):
    store = ProfileStore(tmp_path)
    a = Profile(user_name="Asha")
    a.set_enabled("email", False)
    a.settings["voice.speed"] = 1.4
    store.create(a)
    b = Profile(user_name="Bala")
    b.set_enabled("browser", False)
    store.create(b)
    la, lb = store.load("Asha"), store.load("Bala")
    assert la.is_enabled("email") is False
    assert la.is_enabled("browser") is True
    assert lb.is_enabled("browser") is False
    assert lb.is_enabled("email") is True
    assert lb.settings.get("voice.speed") is None
    assert la.is_enabled("voice_listening") is False
    assert lb.is_enabled("voice_listening") is False


def test_generic_profile_no_owner_hardcoding():
    p = Profile(user_name="Zoya Khan", language="mr",
                autonomy_preset="cautious")
    assert p.validate() == []
    d = ProfileGate(p).check("browser", "open news")
    assert d.allowed is True and d.notify is True


# ---- G. system settings commands -------------------------------
@pytest.mark.parametrize("cmd,canon,want", [
    ("wifi chalu kara", "wifi", "on"),
    ("bluetooth band kara", "bluetooth", "off"),
    ("dark mode chalu kara", "dark_mode", "on"),
    ("airplane mode band kara", "airplane_mode", "off"),
    ("night light chalu kara", "night_light", "on"),
    ("focus assist chalu kara", "do_not_disturb", "on"),
    ("वायफाय चालू करा", "wifi", "on"),
    ("ब्लूटूथ बंद करा", "bluetooth", "off"),
])
def test_system_toggle_marathi_devanagari(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd


@pytest.mark.parametrize("cmd,action,target,text", [
    ("volume 50 karo", "volume", "set", "50"),
    ("volume 0 karo", "volume", "set", "0"),
    ("volume 100 karo", "volume", "set", "100"),
    ("awaj vadha", "volume", "up", "10"),
    ("awaj kami kara", "volume", "down", "10"),
])
def test_volume_exact_and_relative(cmd, action, target, text):
    steps = _steps(match_desktop_command(cmd)) or \
        _steps(_plan_clause(cmd))
    assert steps and steps[0] == (action, target, text), \
        (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "volume 101 karo", "volume 150 karo",
    "volume up by 150", "volume badhao 150 percent",
])
def test_volume_out_of_range_refused_not_clamped(cmd):
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


def test_brightness_percent_exact_and_invalid():
    steps = _steps(_plan_clause("brightness 70 percent karo"))
    assert steps and steps[0][0] == "brightness" and \
        steps[0][1] == "0.70", steps
    assert _steps(_plan_clause(
        "brightness 150 percent karo")) in (None, [])


def test_unavailable_toggle_hardware_honest():
    from friday.human.os_actions import (
        SettingsToggleError, run_settings_toggle)

    class _Surface:
        def open(self, uri):
            return "opened"

        def find_toggle(self, canon):
            return None

    with pytest.raises((SettingsToggleError, Exception)):
        run_settings_toggle(_Surface(), "wifi", "on",
                            attempts=1, sleep=lambda s: None)


# ---- H. settings landing pages ---------------------------------
@pytest.mark.parametrize("cmd,uri", [
    ("accounts settings kholo", "ms-settings:emailandaccounts"),
    ("storage settings kholo", "ms-settings:storagesense"),
    ("battery settings kholo", "ms-settings:batterysaver"),
    ("mouse settings kholo", "ms-settings:mousetouchpad"),
    ("keyboard settings kholo", "ms-settings:typing"),
    ("printer settings kholo", "ms-settings:printers"),
    ("fonts settings kholo", "ms-settings:fonts"),
    ("region settings kholo", "ms-settings:regionlanguage"),
    ("personalization settings kholo",
     "ms-settings:personalization"),
    ("gaming settings kholo", "ms-settings:gaming-gamebar"),
    ("about settings kholo", "ms-settings:about"),
    ("clipboard settings kholo", "ms-settings:clipboard"),
])
def test_settings_pages_exact_uri(cmd, uri):
    steps = _steps(match_desktop_command(cmd))
    assert steps == [("open", uri, "")], (cmd, steps)
    from friday.windows.shell import SETTINGS_PAGES
    assert uri in SETTINGS_PAGES.values()


@pytest.mark.parametrize("cmd", [
    "fridge settings kholo", "kal display settings kholo",
    "display settings kholo nako",
])
def test_settings_landing_inert_shapes(cmd):
    steps = _steps(match_desktop_command(cmd))
    assert not steps or not str(steps[0][1]).startswith(
        "ms-settings:"), (cmd, steps)


# ---- I. export / import / migration ----------------------------
def test_import_strips_shell_persistence_authority(tmp_path):
    store = ProfileStore(tmp_path / "profiles")
    src = tmp_path / "imp.toml"
    src.write_text(
        'schema_version = 1\n[identity]\nuser_name = "Imp"\n'
        '[autonomy]\npreset = "limitless"\n'
        '[autonomy.toggles]\nvoice_listening = 2\n'
        'shopping_payments = 3\n[settings]\n'
        '"shell.autostart" = true\n'
        '"shell.update_check" = true\n'
        '"voice.speed" = 1.5\n', encoding="utf-8")
    prof = store.import_profile(src)
    assert prof.autonomy_preset == "balanced"
    assert prof.is_enabled("voice_listening") is False
    assert "voice_listening" not in prof.toggle_levels
    assert prof.level("shopping_payments") == AutonomyLevel.ASK
    assert "shell.autostart" not in prof.settings
    assert "shell.update_check" not in prof.settings
    assert prof.settings.get("voice.speed") == 1.5


def test_export_secret_free_and_rules_not_authority(tmp_path):
    store = ProfileStore(tmp_path / "profiles")
    p = Profile(user_name="Asha")
    p.settings["apps.browser"] = "sk-live-1234567890abcdef"
    store.create(p)
    dest = tmp_path / "export.toml"
    store.export_profile("Asha", dest)
    text = dest.read_text(encoding="utf-8")
    assert "sk-live-1234567890abcdef" not in text


def test_old_flat_profile_shape_migrates():
    p = Profile.from_dict({
        "user_name": "Old Timer", "language": "hi",
        "autonomy": {"preset": "cautious", "toggles": {}},
        "settings": {"background.dedicated_chrome_enabled":
                     False,
                     "onboarding.voice_models_consented": True}})
    assert p.user_name == "Old Timer"
    assert p.language == "hi"
    assert "background.dedicated_chrome_enabled" \
        not in p.settings
    assert "onboarding.voice_models_consented" not in p.settings
    assert p.is_enabled("voice_listening") is False


def test_future_schema_refused_loudly():
    with pytest.raises(ValueError):
        Profile.from_dict({
            "schema_version": 99,
            "identity": {"user_name": "Asha"}})


def test_corrupt_profile_values_honest(tmp_path):
    # Unknown language must not validate/save as-is.
    p = Profile.from_dict({"identity": {
        "user_name": "Asha", "language": "xx"}})
    assert p.validate() != []
    store = ProfileStore(tmp_path)
    with pytest.raises(ValueError):
        store.create(p)

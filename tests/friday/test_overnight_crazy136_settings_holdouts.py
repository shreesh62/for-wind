"""Overnight crazy136 holdouts: settings/system round3.

Unseen shapes probed at base b72cf394 with fakes/tmp only:
app-scoped dark/theme commands flipped profile capability
toggles (chrome dark mode -> browser toggle); Devanagari
airplane/night-light/DND/settings-page/language nouns
planned nothing; timezone America/Indiana/Indianapolis
truncated and Etc/GMT+5 mangled; volume theva/set-kara,
unmute-karo and brightness bare/theva/rakho shapes missed
while volume -10 read as relative-down; clipboard kholo
opened a fake app, taskbar opened Task Manager, bare
installed-apps/lock-screen/themes/backup/recovery opened
fake apps, wifi settings search went to Google; window
minimize-kara/snap-left-karo missed; sleep/hibernate/
log-off/lock-kara and Marathi conditional/exception power
were ungated. Voice stays OFF: enabling shapes assert the
confirm gate only. No PC, no sends, no real quota.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.brain.planner import _plan_clause
from friday.conversation.parser import parse
from friday.human.desktop_routines import match_desktop_command
from friday.human.os_actions import (
    SettingsToggleError, run_settings_toggle)
from friday.profile import Profile, ProfileStore
from friday.profile.model import AutonomyLevel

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


# ---- A. system toggles: scope, Devanagari, polarity -----------
@pytest.mark.parametrize("cmd", [
    "chrome cha dark mode chalu kara",
    "chrome dark mode band karo",
    "whatsapp dark mode on karo",
    "gmail dark mode chalu karo",
    "instagram dark theme chalu karo",
    "system dark mode chalu kara",
    "windows dark mode on karo",
    "chrome wifi band karo",
    "whatsapp bluetooth chalu karo",
])
def test_app_or_system_scoped_setting_never_profile_toggle(cmd):
    # The qualified sub-object owns the command; flipping the
    # broad browser/messaging/system capability is wrong scope.
    p = parse(cmd)
    assert p.intent != "toggle_set", (cmd, p.intent, p.slots)


@pytest.mark.parametrize("cmd,canon,want", [
    ("एअरप्लेन मोड बंद करा", "airplane_mode", "off"),
    ("एअरप्लेन मोड चालू करा", "airplane_mode", "on"),
    ("नाईट लाईट चालू करा", "night_light", "on"),
    ("नाइट लाइट बंद करो", "night_light", "off"),
    ("डू नॉट डिस्टर्ब चालू करा", "do_not_disturb", "on"),
    ("डू नॉट डिस्टर्ब बंद करा", "do_not_disturb", "off"),
    ("light mode chalu kara", "dark_mode", "off"),
    ("light mode band karo", "dark_mode", "on"),
    ("system theme dark karo", "dark_mode", "on"),
    ("windows theme light karo", "dark_mode", "off"),
    ("dark theme chalu kara", "dark_mode", "on"),
    ("focus mode chalu kara", "do_not_disturb", "on"),
    ("focus mode band karo", "do_not_disturb", "off"),
])
def test_system_toggle_devanagari_and_theme(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd


@pytest.mark.parametrize("cmd", [
    "wifi toggle karo", "bluetooth toggle kara",
    "dark mode toggle karo", "wifi chalu karo nahi tar band kara",
    "wifi ani bluetooth band kara",
    "wifi band karo bluetooth chalu karo",
    "kal wifi band karo", "wifi on karo kal",
    "usne kaha wifi band karo", "wifi band karne ko bola",
    "wifi band mat karo", "wifi chalu nako karu",
    "wifi on karu ka",
])
def test_toggle_indeterminate_compound_deferred_inert(cmd):
    # Toggle-without-state, two toggles at once, deferred and
    # reported shapes never blind-plan exactly one flip.
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert parse(cmd).intent != "toggle_set", cmd


class _Ctrl:
    def __init__(self, state, after=None):
        self.state = state
        self.after = state if after is None else after
        self.clicks = 0

    def read_state(self):
        return self.after if self.clicks else self.state

    def click(self):
        self.clicks += 1


@pytest.mark.parametrize("canon,want,state", [
    ("wifi", True, True), ("bluetooth", False, False),
    ("dark_mode", True, True), ("do_not_disturb", False, False),
    ("airplane_mode", True, True), ("night_light", False, False),
])
def test_toggle_already_set_read_before_no_click(canon, want, state):
    ctrl = _Ctrl(state)
    out = run_settings_toggle(
        canon, want, open_page=lambda uri: None,
        find_control=lambda spec: ctrl, attempts=2,
        sleep=lambda s: None)
    assert ctrl.clicks == 0
    assert "already set" in out


@pytest.mark.parametrize("state", [None, 1, 0, "on", "off"])
def test_toggle_indeterminate_state_never_clicks(state):
    ctrl = _Ctrl(state, after=True)
    with pytest.raises(SettingsToggleError):
        run_settings_toggle(
            "wifi", True, open_page=lambda uri: None,
            find_control=lambda spec: ctrl, attempts=2,
            sleep=lambda s: None)
    assert ctrl.clicks == 0


def test_toggle_clicks_exactly_once_and_verifies():
    ctrl = _Ctrl(False, after=True)
    out = run_settings_toggle(
        "bluetooth", True, open_page=lambda uri: None,
        find_control=lambda spec: ctrl, attempts=2,
        sleep=lambda s: None)
    assert ctrl.clicks == 1 and "clicked once" in out
    stuck = _Ctrl(False, after=False)
    with pytest.raises(SettingsToggleError):
        run_settings_toggle(
            "bluetooth", True, open_page=lambda uri: None,
            find_control=lambda spec: stuck, attempts=2,
            sleep=lambda s: None)
    assert stuck.clicks == 1  # never a blind second flip


def test_toggle_unknown_name_and_bad_desired_refused():
    for name, want in (("hotspot", True), ("vpn", True),
                       ("wifi", "on"), ("wifi", 1)):
        with pytest.raises(SettingsToggleError):
            run_settings_toggle(
                name, want, open_page=lambda uri: None,
                find_control=lambda spec: _Ctrl(True),
                attempts=1, sleep=lambda s: None)


# ---- B. volume / brightness exact, relative, range ------------
@pytest.mark.parametrize("cmd,target,text", [
    ("volume 50 theva", "set", "50"),
    ("volume 50 set kara", "set", "50"),
    ("awaj 40 var theva", "set", "40"),
    ("awaz 40 par rakho", "set", "40"),
    ("volume mute kara", "mute", ""),
    ("volume unmute karo", "unmute", ""),
    ("volume unmute kara", "unmute", ""),
    ("mute kara", "mute", ""),
    ("unmute kara", "unmute", ""),
    ("volume jast vadha", "up", "10"),
    ("volume khup kami kara", "down", "10"),
])
def test_volume_marathi_shapes_exact(cmd, target, text):
    steps = _steps(match_desktop_command(cmd))
    assert steps == [("volume", target, text)], (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "volume -10 karo", "volume -50", "brightness -5 karo",
    "volume 101 theva", "brightness 101 karo",
    "brightness 150 percent theva",
])
def test_volume_brightness_out_of_range_refused(cmd):
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


@pytest.mark.parametrize("cmd,level", [
    ("brightness 70 karo", "0.70"),
    ("brightness 70 theva", "0.70"),
    ("brightness 70 rakho", "0.70"),
    ("brightness 70 set kara", "0.70"),
    ("brightness 50% theva", "0.50"),
    ("brightness 0 karo", "0.00"),
    ("brightness 100 karo", "1.00"),
    ("screen brightness 60 karo", "0.60"),
    ("screen chi brightness 60 kara", "0.60"),
    ("display brightness 60 karo", "0.60"),
])
def test_brightness_absolute_marathi_exact(cmd, level):
    steps = _steps(_plan_clause(cmd))
    assert steps and steps[0] == ("brightness", level, ""), \
        (cmd, steps)


@pytest.mark.parametrize("cmd,dirn", [
    ("display chi brightness kami kara", "down"),
    ("brightness jast kara", "up"),
    ("brightness khup kami kara", "down"),
])
def test_brightness_relative_marathi(cmd, dirn):
    steps = _steps(_plan_clause(cmd))
    assert steps and steps[0][0] == "brightness" \
        and steps[0][1] == dirn, (cmd, steps)


# ---- C. settings landings, search-settings, fake apps ---------
@pytest.mark.parametrize("cmd,uri", [
    ("installed apps settings kholo", "ms-settings:appsfeatures"),
    ("sign-in options settings kholo", "ms-settings:signinoptions"),
    ("sign in options settings kholo", "ms-settings:signinoptions"),
    ("lock screen settings kholo",
     "ms-settings:personalization-lock"),
    ("themes settings kholo", "ms-settings:themes"),
    ("taskbar settings kholo", "ms-settings:taskbar"),
    ("start settings kholo", "ms-settings:personalization-start"),
    ("search settings kholo", "ms-settings:search"),
    ("backup settings kholo", "ms-settings:backup"),
    ("recovery settings kholo", "ms-settings:recovery"),
    ("activation settings kholo", "ms-settings:activation"),
    ("troubleshoot settings kholo", "ms-settings:troubleshoot"),
    ("एकाउंट सेटिंग्स खोलो", "ms-settings:emailandaccounts"),
    ("डिस्प्ले सेटिंग्स खोलो", "ms-settings:display"),
    ("साउंड सेटिंग्स खोलो", "ms-settings:sound"),
])
def test_settings_pages_round3_exact(cmd, uri):
    steps = _steps(match_desktop_command(cmd))
    assert steps == [("open", uri, "")], (cmd, steps)
    from friday.windows.shell import SETTINGS_PAGES
    assert uri in SETTINGS_PAGES.values()


@pytest.mark.parametrize("cmd", [
    "installed apps kholo", "lock screen kholo",
    "themes kholo", "taskbar kholo", "backup kholo",
    "recovery kholo", "clipboard kholo",
])
def test_bare_settings_noun_never_fake_app(cmd):
    for plan in (match_desktop_command(cmd), _plan_clause(cmd)):
        steps = _steps(plan)
        assert not steps or steps[0][0] != "open" or \
            steps[0][1].startswith("ms-settings:"), (cmd, steps)


def test_taskbar_is_not_task_manager():
    steps = _steps(match_desktop_command("taskbar kholo"))
    assert steps == [("open", "ms-settings:taskbar", "")], steps


@pytest.mark.parametrize("cmd", [
    "vscode settings kholo", "telegram settings kholo",
    "instagram settings kholo", "fridge settings kholo",
])
def test_unknown_app_settings_refused(cmd):
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    steps = _steps(_plan_clause(cmd))
    assert not steps or "settings" not in steps[0][1] \
        or steps[0][1].startswith("ms-settings:"), (cmd, steps)


@pytest.mark.parametrize("cmd,term", [
    ("wifi settings search karo", "wifi"),
    ("bluetooth settings shodha", "bluetooth"),
    ("settings search wifi", "wifi"),
    ("settings madhe wifi shodha", "wifi"),
])
def test_search_settings_stays_in_settings_never_web(cmd, term):
    steps = _steps(_plan_clause(cmd))
    assert steps, cmd
    assert steps[0] == ("open", "ms-settings:", ""), (cmd, steps)
    assert ("type", "", term) in steps, (cmd, steps)
    assert not any("google" in str(s[1]) for s in steps)


# ---- D. clipboard / snap / window ------------------------------
@pytest.mark.parametrize("cmd", [
    "clipboard kholo", "clipboard ughda", "clipboard dikhao",
    "clipboard history kholo", "clipboard history ughda",
])
def test_clipboard_history_is_win_v(cmd):
    steps = _steps(match_desktop_command(cmd)) or \
        _steps(_plan_clause(cmd))
    assert steps == [("key", "win+v", "")], (cmd, steps)


@pytest.mark.parametrize("cmd,key", [
    ("window minimize kara", "win+down"),
    ("window maximize kara", "win+up"),
    ("window left la snap kara", "win+left"),
    ("window right la snap kara", "win+right"),
    ("snap left karo", "win+left"),
    ("snap right kara", "win+right"),
    ("window davya bajula snap kara", "win+left"),
    ("window ujvya bajula snap kara", "win+right"),
])
def test_snap_window_marathi_chords(cmd, key):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", key, "")], cmd


def test_window_snap_planner_no_fake_window_app():
    steps = _steps(_plan_clause("window left snap karo"))
    assert not steps or all(
        s != ("open", "window", "") for s in steps), steps


# ---- E. power gating: confirm, conditional, exception ---------
@pytest.mark.parametrize("cmd", [
    "sleep karo", "hibernate kara", "log off karo",
    "laptop lock kara", "screen lock kara", "pc lock kara",
    "sign out kara", "shutdown kara", "restart kara",
    "download complete zala ki shutdown kara",
    "battery low asel tar shutdown kara",
    "shutdown karo agar download complete hai",
    "if battery low then shutdown",
    "restart except downloads",
    "pc band karo except chrome",
])
def test_power_shapes_always_gated_never_blind(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    for plan in (_plan_clause(cmd), match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("shutdown", "restart", "power")
            for a, _t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "kal pc band karo", "usne kaha pc band karo",
    "pc band mat karo", "restart karu nako",
    "shutdown karu nako",
])
def test_power_deferred_reported_negated_inert(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    p = parse(cmd)
    assert p.intent in ("answer", "schedule_create") or \
        p.consequential is True, (cmd, p.intent)


# ---- F. timezone / language canonical --------------------------
@pytest.mark.parametrize("cmd,value", [
    ("timezone America/Indiana/Indianapolis karo",
     "America/Indiana/Indianapolis"),
    ("timezone america/indiana/indianapolis karo",
     "America/Indiana/Indianapolis"),
    ("timezone Etc/GMT+5 karo", "Etc/GMT+5"),
    ("timezone etc/gmt-3 karo", "Etc/GMT-3"),
    ("timezone asia kolkata karo", "Asia/Kolkata"),
    ("timezone America/Port-au-Prince karo",
     "America/Port-au-Prince"),
])
def test_timezone_canonical_exact(cmd, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots["field"] == "timezone"
    assert p.slots["value"] == value, (cmd, p.slots)


@pytest.mark.parametrize("cmd,value", [
    ("भाषा मराठी करा", "mr"),
    ("भाषा हिंदी करो", "hi"),
    ("bhasha english theva", "en"),
    ("language hinglish karo", "hinglish"),
])
def test_language_devanagari_canonical(cmd, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots["value"] == value, (cmd, p.slots)


# ---- G. profile settings: atomic, secret, import/export -------
def test_panel_batch_secret_placeholder_and_invalid_atomic(tmp_path):
    panel = _panel(tmp_path)
    client = _client(panel)
    secret = "sk-live-136placeholder"
    r = client.put("/api/panel/settings", headers=H,
                   json={"settings": {"apps.browser": secret,
                                      "voice.speed": 1.2}})
    assert r.status_code == 200, r.text
    # Placeholder + one invalid key: whole batch rejected,
    # secret and the valid neighbour both untouched.
    r = client.put("/api/panel/settings", headers=H,
                   json={"settings": {
                       "apps.browser": "<redacted>",
                       "voice.speed": 9}})
    assert r.status_code == 422, r.text
    assert panel.profile.settings["apps.browser"] == secret
    assert panel.profile.settings["voice.speed"] == 1.2
    assert secret not in r.text


def test_panel_live_apply_and_readback_exact(tmp_path):
    panel = _panel(tmp_path)
    client = _client(panel)
    r = client.put("/api/panel/settings", headers=H,
                   json={"settings": {"voice.speed": 1.5,
                                      "ui.orb_always_visible": False}})
    assert r.status_code == 200, r.text
    view = client.get("/api/panel/settings", headers=H).json()
    assert view["values"]["voice.speed"] == 1.5
    assert view["values"]["ui.orb_always_visible"] is False
    loaded = panel.store.load(panel.profile.user_name)
    assert loaded.settings["voice.speed"] == 1.5
    assert loaded.is_enabled("voice_listening") is False


def test_import_authority_stripped_round3(tmp_path):
    store = ProfileStore(tmp_path / "profiles")
    src = tmp_path / "imp.toml"
    src.write_text(
        'schema_version = 1\n[identity]\nuser_name = "Imp136"\n'
        '[autonomy]\npreset = "limitless"\n'
        '[autonomy.toggles]\nvoice_listening = 3\n'
        'shopping_payments = 3\nemail = 3\n'
        '[settings]\n"shell.autostart" = true\n'
        '"voice.speed" = 1.5\n'
        '[[standing_rules]]\ntoggle = "email"\n'
        'action = "send report"\n', encoding="utf-8")
    prof = store.import_profile(src)
    assert prof.autonomy_preset == "balanced"
    assert prof.is_enabled("voice_listening") is False
    assert "voice_listening" not in prof.toggle_levels
    assert prof.level("shopping_payments") == AutonomyLevel.ASK
    assert prof.level("email") == AutonomyLevel.ASK
    assert "shell.autostart" not in prof.settings
    assert prof.settings.get("voice.speed") == 1.5
    assert prof.standing_rules == []


def test_export_exact_and_secret_free_round3(tmp_path):
    store = ProfileStore(tmp_path / "profiles")
    p = Profile(user_name="Asha136")
    p.settings["voice.speed"] = 1.5
    p.settings["apps.browser"] = "sk-live-136exportsecret"
    p.set_enabled("email", False)
    store.create(p)
    dest = tmp_path / "export.toml"
    store.export_profile("Asha136", dest)
    text = dest.read_text(encoding="utf-8")
    assert "sk-live-136exportsecret" not in text
    assert "1.5" in text
    # Round-trip: exported profile imports with voice still off
    # and the email choice intact, never elevated.
    prof = store.import_profile(dest, overwrite=True)
    assert prof.is_enabled("voice_listening") is False
    assert prof.is_enabled("email") is False


def test_voice_enable_command_confirm_gated_never_on(tmp_path):
    panel = _panel(tmp_path)
    for cmd in ("voice chalu karo", "voice free karo",
                "mic on karo"):
        out = panel.conversation.handle(cmd, session="s136")
        assert out["status"] == "confirm", (cmd, out)
        assert panel.profile.is_enabled("voice_listening") is False
        assert panel.profile.explicitly_enabled(
            "voice_listening") is False

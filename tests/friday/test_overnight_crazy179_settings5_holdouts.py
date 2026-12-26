"""Overnight crazy179 holdouts: settings round5.

Unseen shapes probed at base 57d73d5d with fakes/tmp only:
round5 pages (power-and-sleep/privacy-and-security/apps-and-
features/printers-and-scanners split into fake multi-opens;
app/camera/mic/location permissions, default app/browser,
diagnostics/feedback, windows-security/defender/firewall,
device-encryption, find-my-device, developers, insider,
delivery-optimization, advanced-display, volume-mixer,
audio/speaker, network-status, known-networks) planned
nothing or fake apps. Devanagari dhvani/adhisuchana/
gopniyata/parwangi/anumati/default-apps/startup/power/
veej/jhop/viman-mode/hawai-jahaj-mode/suchana/security/
firewall/pc/laptop nouns missed, and anumati tripped the
mat-negation substring. "wifi chalu karun theva" and
"light theme chalu karo" planned nothing. Startup-context
commands hijacked profile toggles ("chrome startup chalu
karo" flipped the browser capability, voice/payments
likewise). Admin/security/default-app/startup/permission
changes queued ungated. "wifi status batao" answered
JARVIS status, never the wifi state. Executor fakes:
open/find/read/click raising leaked raw errors with no
unknown-state wording, and a vanished fresh control fell
back to the stale pre-click wrapper for read-back proof.
Voice OFF, T21 gated. No PC/sends/quota.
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


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


def _panel(tmp_path, name="Asha179"):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name=name)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(profile=profile, store=store)


# ---- A. round5 pages: exact landing, never fake multi-open ----
@pytest.mark.parametrize("cmd,uri", [
    ("power and sleep settings kholo",
     "ms-settings:powersleep"),
    ("power & sleep settings kholo", "ms-settings:powersleep"),
    ("sleep settings kholo", "ms-settings:powersleep"),
    ("privacy and security settings kholo",
     "ms-settings:privacy"),
    ("apps and features settings kholo",
     "ms-settings:appsfeatures"),
    ("printers and scanners settings kholo",
     "ms-settings:printers"),
    ("default app settings kholo", "ms-settings:defaultapps"),
    ("default browser settings kholo",
     "ms-settings:defaultapps"),
    ("app permissions settings kholo", "ms-settings:privacy"),
    ("permissions settings kholo", "ms-settings:privacy"),
    ("camera permissions settings kholo",
     "ms-settings:privacy-webcam"),
    ("microphone permissions settings kholo",
     "ms-settings:privacy-microphone"),
    ("location permissions settings kholo",
     "ms-settings:privacy-location"),
    ("background apps settings kholo",
     "ms-settings:privacy-backgroundapps"),
    ("app diagnostics settings kholo",
     "ms-settings:privacy-appdiagnostics"),
    ("diagnostics settings kholo",
     "ms-settings:privacy-feedback"),
    ("diagnostics and feedback settings kholo",
     "ms-settings:privacy-feedback"),
    ("feedback settings kholo", "ms-settings:privacy-feedback"),
    ("windows security settings kholo",
     "ms-settings:windowsdefender"),
    ("security settings kholo",
     "ms-settings:windowsdefender"),
    ("defender settings kholo",
     "ms-settings:windowsdefender"),
    ("firewall settings kholo",
     "ms-settings:windowsdefender"),
    ("device encryption settings kholo",
     "ms-settings:deviceencryption"),
    ("find my device settings kholo",
     "ms-settings:findmydevice"),
    ("for developers settings kholo",
     "ms-settings:developers"),
    ("developer settings kholo", "ms-settings:developers"),
    ("windows insider settings kholo",
     "ms-settings:windowsinsider"),
    ("delivery optimization settings kholo",
     "ms-settings:delivery-optimization"),
    ("advanced display settings kholo",
     "ms-settings:display-advanced"),
    ("volume mixer settings kholo",
     "ms-settings:apps-volume"),
    ("audio settings kholo", "ms-settings:sound"),
    ("speaker settings kholo", "ms-settings:sound"),
    ("network status settings kholo",
     "ms-settings:network-status"),
    ("known networks settings kholo",
     "ms-settings:network-wifi"),
    ("bluetooth devices settings kholo",
     "ms-settings:bluetooth"),
    ("display settings ughda", "ms-settings:display"),
    ("sound settings ughda", "ms-settings:sound"),
    ("notifications settings ughda",
     "ms-settings:notifications"),
    ("settings ughda bluetooth wali",
     "ms-settings:bluetooth"),
    ("bluetooth settings khol do na",
     "ms-settings:bluetooth"),
])
def test_settings_pages_round5_exact(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    from friday.windows.shell import (
        SETTINGS_PAGES, validate_launch_target)
    assert uri in SETTINGS_PAGES.values(), uri
    assert validate_launch_target(uri) == uri


@pytest.mark.parametrize("cmd,uri", [
    ("default apps ughda", "ms-settings:defaultapps"),
    ("startup apps ughda", "ms-settings:startupapps"),
    ("app permissions ughda", "ms-settings:privacy"),
    ("windows security ughda", "ms-settings:windowsdefender"),
    ("power and sleep ughda", "ms-settings:powersleep"),
    ("privacy and security ughda", "ms-settings:privacy"),
    ("apps and features ughda", "ms-settings:appsfeatures"),
    ("printers and scanners ughda", "ms-settings:printers"),
])
def test_bare_round5_noun_never_fake_app(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    steps = _steps(_plan_clause(cmd))
    assert not steps or steps == [("open", uri, "")], \
        (cmd, steps)


# ---- B. Devanagari round5 nouns, both lanes -------------------
@pytest.mark.parametrize("cmd,uri", [
    ("ध्वनी सेटिंग्ज उघडा", "ms-settings:sound"),
    ("अधिसूचना सेटिंग्ज उघडा", "ms-settings:notifications"),
    ("गोपनीयता सेटिंग्ज उघडा", "ms-settings:privacy"),
    ("परवानगी सेटिंग्ज उघडा", "ms-settings:privacy"),
    ("अनुमति सेटिंग्स खोलो", "ms-settings:privacy"),
    ("डिफॉल्ट अॅप्स सेटिंग्ज उघडा",
     "ms-settings:defaultapps"),
    ("स्टार्टअप सेटिंग्ज उघडा", "ms-settings:startupapps"),
    ("पॉवर सेटिंग्ज उघडा", "ms-settings:powersleep"),
    ("वीज सेटिंग्ज उघडा", "ms-settings:powersleep"),
    ("झोप सेटिंग्ज उघडा", "ms-settings:powersleep"),
    ("विमान मोड सेटिंग्ज उघडा",
     "ms-settings:network-airplanemode"),
    ("हवाई जहाज मोड सेटिंग्स खोलो",
     "ms-settings:network-airplanemode"),
    ("सुरक्षा सेटिंग्ज उघडा",
     "ms-settings:windowsdefender"),
    ("फायरवॉल सेटिंग्ज उघडा",
     "ms-settings:windowsdefender"),
])
def test_settings_pages_devanagari_round5(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    # Anumati contains the mat substring; it is permission,
    # never a negation.
    assert parse(cmd).intent == "operator_task", cmd


# ---- C. toggles: karun-theva, light theme, Devanagari ---------
@pytest.mark.parametrize("cmd,canon,want", [
    ("wifi chalu karun theva", "wifi", "on"),
    ("wifi band karun theva", "wifi", "off"),
    ("bluetooth on karun theva", "bluetooth", "on"),
    ("airplane mode band karun thev", "airplane_mode", "off"),
    ("वायफाय बंद ठेवा", "wifi", "off"),
    ("ब्लूटूथ चालू ठेवा", "bluetooth", "on"),
    ("वायफाय चालू करून ठेवा", "wifi", "on"),
    ("विमान मोड चालू करा", "airplane_mode", "on"),
    ("हवाई जहाज मोड बंद करो", "airplane_mode", "off"),
    ("सूचना बंद करा", "do_not_disturb", "on"),
    ("सूचना चालू करा", "do_not_disturb", "off"),
    ("light theme chalu karo", "dark_mode", "off"),
    ("light theme band karo", "dark_mode", "on"),
    ("dark theme band karo", "dark_mode", "off"),
    ("notifications band karun theva",
     "do_not_disturb", "on"),
])
def test_toggle_round5_exact(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd


# ---- D. conditional / reported / thinking inert; status read --
@pytest.mark.parametrize("cmd", [
    "jar wifi chalu asel tar band karo",
    "agar wifi on hai to band karo",
    "if wifi is on turn it off",
    "wifi chalu asel tar mala sanga",
    "tyala sanga wifi band karayla",
    "wifi band karaycha vichar karat ahe",
    "kal wifi band kele hote",
    "wifi band karne ko kaha tha",
    "download sampala ki wifi band karo",
    "battery full zali ki bluetooth band karo",
    "wifi band karaycha ka",
    "bluetooth chalu karo ki nahi",
])
def test_toggle_conditional_reported_inert(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert parse(cmd).intent != "toggle_set", cmd


@pytest.mark.parametrize("cmd,uri", [
    ("wifi status batao", "ms-settings:network-wifi"),
    ("bluetooth status sanga", "ms-settings:bluetooth"),
    ("airplane mode status batao",
     "ms-settings:network-airplanemode"),
    ("dark mode status batao",
     "ms-settings:personalization-colors"),
    ("wifi status check karo", "ms-settings:network-wifi"),
    ("bluetooth status dikhao", "ms-settings:bluetooth"),
])
def test_toggle_status_is_read_lane_not_jarvis_status(cmd, uri):
    # Unknown state is never claimed from chat: the exact
    # page opens and is read, or the task queues read-only.
    steps = _steps(_plan_clause(cmd))
    assert steps == [("open", uri, ""), ("read", "", "")] or \
        steps == [("open", uri, "")], (cmd, steps)
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd


def test_status_question_panel_never_claims_state(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "wifi status batao", session="s179")
    answer = str(out.get("answer", "")).lower()
    assert "wifi on" not in answer and "wifi off" not in answer
    assert "jarvis is stopped" not in answer, out


# ---- E. admin/security/default/startup/permissions gated ------
@pytest.mark.parametrize("cmd", [
    "windows security band karo", "defender band karo",
    "firewall band karo", "antivirus band karo",
    "uac band karo", "user account control band karo",
    "tamper protection band karo",
    "real time protection band karo",
    "windows update band karo",
    "automatic updates band karo",
    "bitlocker band karo", "device encryption band karo",
    "secure boot band karo", "फायरवॉल बंद करा",
    "सुरक्षा बंद करा", "admin rights do",
    "change default browser to chrome",
    "chrome ko default browser banao",
    "chrome default browser kara",
    "default browser chrome kara",
    "pdf default app chrome kara",
    "startup madhe spotify band karo",
    "spotify startup band karo",
    "spotify startup varun kadha",
    "chrome startup madhe chalu karo",
    "camera permission band karo",
    "chrome camera permission band karo",
    "location permission chalu karo",
    "app permissions band karo",
    "microphone permission band karo",
    "permissions madhe camera band kara",
    "privacy madhe location band kara",
])
def test_admin_security_change_gated_never_blind(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", cmd
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a != "settings_toggle" for a, _t, _x in steps), \
            (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "chrome startup chalu karo",
    "browser startup madhe chalu karo",
    "voice startup chalu karo",
    "payments startup chalu karo",
])
def test_startup_context_never_profile_toggle(cmd, tmp_path):
    # Startup-app enable is not the JARVIS capability toggle.
    assert parse(cmd).intent != "toggle_set", cmd
    panel = _panel(tmp_path)
    before = panel.profile.is_enabled("voice_listening")
    out = panel.conversation.handle(cmd, session="s179")
    assert out.get("intent") != "toggle_set", out
    assert panel.profile.is_enabled(
        "voice_listening") is before


@pytest.mark.parametrize("cmd", [
    "shutdown theva", "sleep mode chalu karo",
    "pc band karun theva", "पीसी बंद करा",
    "लॅपटॉप बंद करा", "pc band kara",
    "download sampala ki pc band karo",
    "battery full zali ki shutdown karo",
])
def test_power_round5_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("shutdown", "restart", "power")
            for a, _t, _x in steps), (cmd, steps)


# ---- F. executor failure read-backs: unknown never claimed ----
class _Ctrl:
    def __init__(self, states, click_exc=None, read_exc_at=None):
        self.states = list(states)
        self.clicks = 0
        self.click_exc = click_exc
        self.reads = 0
        self.read_exc_at = read_exc_at

    def read_state(self):
        self.reads += 1
        if self.read_exc_at == self.reads:
            raise RuntimeError("uia boom token=sekrit179")
        return self.states.pop(0) \
            if len(self.states) > 1 else self.states[0]

    def click(self):
        self.clicks += 1
        if self.click_exc:
            raise RuntimeError("click boom token=sekrit179")


def _run(ctrl=None, **kw):
    return run_settings_toggle(
        kw.pop("toggle", "wifi"), kw.pop("want", True),
        open_page=kw.pop("open_page", lambda uri: None),
        find_control=kw.pop(
            "find_control", lambda spec: ctrl),
        attempts=kw.pop("attempts", 3), poll_s=0,
        sleep=lambda s: None)


@pytest.mark.parametrize("states", [
    [False, None], [False, False], ["on"], [1], [None],
])
def test_toggle_unproven_state_never_claimed(states):
    ctrl = _Ctrl(states)
    with pytest.raises(SettingsToggleError) as err:
        _run(ctrl)
    assert "evidence" not in str(err.value)
    assert ctrl.clicks <= 1


def test_toggle_click_raises_unknown_not_claimed():
    ctrl = _Ctrl([False, True], click_exc=True)
    with pytest.raises(SettingsToggleError) as err:
        _run(ctrl)
    msg = str(err.value).lower()
    assert "unknown" in msg or "not verified" in msg
    assert "sekrit179" not in msg
    assert ctrl.clicks == 1


def test_toggle_first_read_raises_no_click_unknown():
    ctrl = _Ctrl([True], read_exc_at=1)
    with pytest.raises(SettingsToggleError) as err:
        _run(ctrl)
    assert "sekrit179" not in str(err.value)
    assert ctrl.clicks == 0


def test_toggle_readback_raises_unknown_not_claimed():
    ctrl = _Ctrl([False, True], read_exc_at=2)
    with pytest.raises(SettingsToggleError) as err:
        _run(ctrl)
    msg = str(err.value).lower()
    assert "unknown" in msg or "not verified" in msg
    assert "sekrit179" not in msg
    assert ctrl.clicks == 1


def test_toggle_open_raises_named_error():
    def boom(uri):
        raise RuntimeError("open boom token=sekrit179")
    with pytest.raises(SettingsToggleError) as err:
        _run(_Ctrl([True]), open_page=boom)
    assert "sekrit179" not in str(err.value)


def test_toggle_find_raises_named_error():
    def boom(spec):
        raise RuntimeError("find boom token=sekrit179")
    with pytest.raises(SettingsToggleError) as err:
        _run(find_control=boom)
    assert "sekrit179" not in str(err.value)


def test_toggle_fresh_control_vanishes_no_stale_proof():
    # After the click the fresh lookup finds nothing: the
    # stale pre-click wrapper must not prove the new state.
    ctrl = _Ctrl([False, True])
    with pytest.raises(SettingsToggleError):
        _run(find_control=lambda spec:
             ctrl if ctrl.clicks == 0 else None)
    assert ctrl.clicks == 1


def test_toggle_already_set_no_click_verified():
    ctrl = _Ctrl([True])
    out = _run(ctrl)
    assert "wifi=on" in out and "no click" in out
    assert ctrl.clicks == 0


def test_toggle_click_then_verified_once():
    ctrl = _Ctrl([False, True])
    out = _run(ctrl)
    assert "wifi=on" in out and "clicked once" in out
    assert ctrl.clicks == 1


@pytest.mark.parametrize("toggle,want", [
    ("hotspot", True), ("vpn", False), ("wifi", "on"),
    ("wifi", 1), ("", True), (None, True),
])
def test_toggle_unallowlisted_or_bad_desired_refused(
        toggle, want):
    ctrl = _Ctrl([True])
    with pytest.raises(SettingsToggleError):
        _run(ctrl, toggle=toggle, want=want)
    assert ctrl.clicks == 0

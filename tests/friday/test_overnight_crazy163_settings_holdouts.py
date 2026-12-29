"""Overnight crazy163 holdouts: settings/system round4.

Unseen shapes probed at base ce911013 with fakes/tmp only:
round4 settings pages (touchpad/pen/focus/date-and-time/
speech/vpn/proxy/ethernet/accessibility subpages/startup
apps/optional features/offline maps/family/your-info/
work-access/other-users/sync/multitasking/projecting/
phone/tablet/night-light/airplane/colors/background/data/
cellular/usb/autoplay/typing/devices/battery-saver/
captions/eye-control/voice-access/text-size/mouse-pointer)
planned nothing, "date and time settings kholo" split into
fake opens of "date"/"time settings", bare printer/mouse/
keyboard opened fake apps in the desktop matcher, and
"do not disturb settings kholo" died on the negation guard.
Devanagari focus/privacy/battery/update/clipboard/volume/
printer nouns missed; planner missed Devanagari settings
pages the desktop matcher landed. Brightness word-number/
full/max/half and ekdam/thoda relative shapes missed,
volume thoda-kami/ekdam-kami/pachas-percent-theva missed.
Timezone GMT and vel/samay-kshetra/time-zone frames missed.
Clipboard cha-itihas opened a fake app; snap top/var and
window close/next-monitor Marathi missed; "laptop band
theva" was ungated power. Unsupported toggles (hotspot/
vpn/location/camera/battery-saver) must never fake-flip:
their exact settings page is the landing. Voice OFF,
payments confirm-gated. No PC/sends/quota.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.brain.planner import _plan_clause
from friday.conversation.parser import parse
from friday.human.desktop_routines import match_desktop_command
from friday.profile import Profile, ProfileStore


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


def _panel(tmp_path, name="Asha163"):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name=name)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(profile=profile, store=store)


# ---- A. toggles: polarity, Devanagari, inert neighbours -------
@pytest.mark.parametrize("cmd,canon,want", [
    ("wifi suru kara", "wifi", "on"),
    ("wifi band theva", "wifi", "off"),
    ("bluetooth chalu theva", "bluetooth", "on"),
    ("flight mode chalu karo", "airplane_mode", "on"),
    ("वायफाय चालू करा", "wifi", "on"),
    ("ब्लूटूथ बंद करा", "bluetooth", "off"),
    ("डार्क मोड चालू करा", "dark_mode", "on"),
    ("फोकस मोड चालू करा", "do_not_disturb", "on"),
    ("फोकस मोड बंद करा", "do_not_disturb", "off"),
    ("dnd chalu karo", "do_not_disturb", "on"),
    ("focus assist band kara", "do_not_disturb", "off"),
    ("night light suru kara", "night_light", "on"),
    ("dark mode off theva", "dark_mode", "off"),
])
def test_toggle_round4_exact(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd


@pytest.mark.parametrize("cmd", [
    "wifi chalu karo ki nahi", "wifi chalu karaycha ka",
    "udya wifi band karo", "parva bluetooth chalu karo",
    "tyane sangitle wifi band karo",
    "ti mhnali bluetooth chalu karo",
    "wifi ani bluetooth chalu kara",
    "wifi chalu kara mag bluetooth band kara",
    "wifi band karo nako",
])
def test_toggle_deferred_reported_compound_inert(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert parse(cmd).intent != "toggle_set", cmd


@pytest.mark.parametrize("cmd", [
    "hotspot chalu karo", "mobile hotspot band kara",
    "vpn chalu karo", "location band kara",
    "camera chalu karo", "battery saver chalu karo",
    "बैटरी सेवर चालू करो",
])
def test_unsupported_toggle_never_fake_flip(cmd):
    # No allowlisted read-before-click control exists for
    # these; planning a flip (or a profile toggle) is a lie.
    for plan in (_plan_clause(cmd), match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a != "settings_toggle" for a, _t, _x in steps), \
            (cmd, steps)
    assert parse(cmd).intent != "toggle_set", cmd


# ---- B. settings pages round4: exact landing, allowlisted -----
@pytest.mark.parametrize("cmd,uri", [
    ("touchpad settings kholo", "ms-settings:devices-touchpad"),
    ("pen settings kholo", "ms-settings:pen"),
    ("focus settings kholo", "ms-settings:quiethours"),
    ("focus assist settings kholo", "ms-settings:quiethours"),
    ("do not disturb settings kholo",
     "ms-settings:notifications"),
    ("date time settings kholo", "ms-settings:dateandtime"),
    ("date and time settings kholo",
     "ms-settings:dateandtime"),
    ("speech settings kholo", "ms-settings:speech"),
    ("xbox game bar settings kholo",
     "ms-settings:gaming-gamebar"),
    ("game bar settings kholo", "ms-settings:gaming-gamebar"),
    ("remote desktop settings kholo",
     "ms-settings:remotedesktop"),
    ("proxy settings kholo", "ms-settings:network-proxy"),
    ("vpn settings kholo", "ms-settings:network-vpn"),
    ("ethernet settings kholo",
     "ms-settings:network-ethernet"),
    ("dial-up settings kholo", "ms-settings:network-dialup"),
    ("ease of access settings kholo",
     "ms-settings:easeofaccess"),
    ("magnifier settings kholo",
     "ms-settings:easeofaccess-magnifier"),
    ("color filters settings kholo",
     "ms-settings:easeofaccess-colorfilter"),
    ("high contrast settings kholo",
     "ms-settings:easeofaccess-highcontrast"),
    ("contrast themes settings kholo",
     "ms-settings:easeofaccess-highcontrast"),
    ("narrator settings kholo",
     "ms-settings:easeofaccess-narrator"),
    ("startup apps settings kholo",
     "ms-settings:startupapps"),
    ("optional features settings kholo",
     "ms-settings:optionalfeatures"),
    ("offline maps settings kholo", "ms-settings:maps"),
    ("family settings kholo", "ms-settings:family-group"),
    ("your info settings kholo", "ms-settings:yourinfo"),
    ("sign-in settings kholo", "ms-settings:signinoptions"),
    ("sign in settings kholo", "ms-settings:signinoptions"),
    ("work access settings kholo", "ms-settings:workplace"),
    ("other users settings kholo", "ms-settings:otherusers"),
    ("sync settings kholo", "ms-settings:sync"),
    ("multitasking settings kholo",
     "ms-settings:multitasking"),
    ("projecting settings kholo", "ms-settings:project"),
    ("shared experiences settings kholo",
     "ms-settings:crossdevice"),
    ("phone settings kholo", "ms-settings:mobile-devices"),
    ("tablet settings kholo", "ms-settings:tabletmode"),
    ("night light settings kholo", "ms-settings:nightlight"),
    ("nightlight settings kholo", "ms-settings:nightlight"),
    ("airplane mode settings kholo",
     "ms-settings:network-airplanemode"),
    ("colors settings kholo",
     "ms-settings:personalization-colors"),
    ("background settings kholo",
     "ms-settings:personalization-background"),
    ("wallpaper settings kholo",
     "ms-settings:personalization-background"),
    ("data usage settings kholo", "ms-settings:datausage"),
    ("cellular settings kholo", "ms-settings:network-cellular"),
    ("usb settings kholo", "ms-settings:usb"),
    ("autoplay settings kholo", "ms-settings:autoplay"),
    ("typing settings kholo", "ms-settings:typing"),
    ("battery saver settings kholo",
     "ms-settings:batterysaver"),
    ("captions settings kholo",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("eye control settings kholo",
     "ms-settings:easeofaccess-eyecontrol"),
    ("voice access settings kholo",
     "ms-settings:easeofaccess-voiceaccess"),
    ("text size settings kholo",
     "ms-settings:easeofaccess-display"),
    ("mouse pointer settings kholo",
     "ms-settings:easeofaccess-mousepointer"),
    ("hotspot settings kholo",
     "ms-settings:network-mobilehotspot"),
    ("location settings kholo",
     "ms-settings:privacy-location"),
])
def test_settings_pages_round4_exact(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    from friday.windows.shell import (
        SETTINGS_PAGES, validate_launch_target)
    assert uri in SETTINGS_PAGES.values(), uri
    assert validate_launch_target(uri) == uri


@pytest.mark.parametrize("cmd,uri", [
    ("वायफाय सेटिंग्स खोलो", "ms-settings:network-wifi"),
    ("ब्लूटूथ सेटिंग्स खोलो", "ms-settings:bluetooth"),
    ("प्राइवेसी सेटिंग्स खोलो", "ms-settings:privacy"),
    ("बैटरी सेटिंग्स खोलो", "ms-settings:batterysaver"),
    ("अपडेट सेटिंग्स खोलो", "ms-settings:windowsupdate"),
    ("सेटिंग्स खोलो", "ms-settings:"),
    ("सेटिंग्ज उघडा", "ms-settings:"),
])
def test_settings_pages_devanagari_both_lanes(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd


@pytest.mark.parametrize("cmd,uri", [
    ("printer kholo", "ms-settings:printers"),
    ("mouse kholo", "ms-settings:mousetouchpad"),
    ("keyboard kholo", "ms-settings:typing"),
    ("touchpad kholo", "ms-settings:devices-touchpad"),
])
def test_bare_page_noun_never_fake_app_round4(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    steps = _steps(_plan_clause(cmd))
    assert not steps or steps == [("open", uri, "")], (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "chrome printer settings kholo",
    "whatsapp privacy settings kholo",
    "kal printer settings kholo",
    "usne kaha wifi settings kholo",
    "printer settings mat kholo",
    "email settings kholo", "calendar settings kholo",
])
def test_app_scoped_or_inert_settings_never_page(cmd):
    for plan in (match_desktop_command(cmd), _plan_clause(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            not str(t).startswith("ms-settings:")
            for _a, t, _x in steps), (cmd, steps)


# ---- C. volume / brightness round4 ----------------------------
@pytest.mark.parametrize("cmd,target,text", [
    ("volume thoda kami kara", "down", "10"),
    ("volume ekdam kami kara", "down", "10"),
    ("volume pachas percent theva", "set", "50"),
    ("व्हॉल्यूम ५० करा", "set", "50"),
    ("volume 0 karo", "set", "0"),
    ("volume full karo", "set", "100"),
])
def test_volume_round4_exact(cmd, target, text):
    assert _steps(match_desktop_command(cmd)) == [
        ("volume", target, text)], cmd


@pytest.mark.parametrize("cmd,level", [
    ("brightness pachas karo", "0.50"),
    ("brightness fifty karo", "0.50"),
    ("brightness pachas percent karo", "0.50"),
    ("brightness full karo", "1.00"),
    ("brightness max theva", "1.00"),
    ("brightness aadhi karo", "0.50"),
    ("brightness half karo", "0.50"),
    ("brightness zero karo", "0.00"),
])
def test_brightness_word_and_extreme_exact(cmd, level):
    steps = _steps(_plan_clause(cmd))
    assert steps and steps[0] == ("brightness", level, ""), \
        (cmd, steps)


@pytest.mark.parametrize("cmd,dirn", [
    ("brightness ekdam kami kara", "down"),
    ("display brightness kami theva", "down"),
    ("ब्राइटनेस कमी करा", "down"),
    ("उजेड कमी करा", "down"),
    ("brightness thodi kami kara", "down"),
])
def test_brightness_relative_round4(cmd, dirn):
    steps = _steps(_plan_clause(cmd))
    assert steps and steps[0] == ("brightness", dirn, ""), \
        (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "volume 50.5 karo", "brightness 33.3 karo",
    "volume -0 karo", "brightness 101 karo",
])
def test_level_decimal_or_out_of_range_refused(cmd):
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


# ---- D. timezone / language ------------------------------------
@pytest.mark.parametrize("cmd,value", [
    ("timezone GMT karo", "Etc/GMT"),
    ("time zone asia kolkata karo", "Asia/Kolkata"),
    ("vel kshetra asia kolkata karo", "Asia/Kolkata"),
    ("samay kshetra europe london karo", "Europe/London"),
    ("timezone Europe/London karo", "Europe/London"),
    ("timezone Asia/Kathmandu karo", "Asia/Kathmandu"),
    ("samay kshetra asia karachi karo", "Asia/Karachi"),
    ("timezone america indiana indianapolis karo",
     "America/Indiana/Indianapolis"),
])
def test_timezone_round4_canonical(cmd, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots["value"] == value, (cmd, p.slots)


def test_timezone_bogus_refused_by_engine_not_saved(tmp_path):
    panel = _panel(tmp_path)
    before = panel.profile.settings.get("timezone")
    out = panel.conversation.handle(
        "timezone Mars/Olympus karo", session="s163")
    assert panel.profile.settings.get("timezone") == before
    assert out["status"] != "done" or \
        "Mars" not in str(out), out


@pytest.mark.parametrize("cmd,value", [
    ("language marathi theva", "mr"),
    ("bhasha hindi theva", "hi"),
    ("भाषा इंग्रजी करा", "en"),
])
def test_language_round4(cmd, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots["value"] == value, (cmd, p.slots)


@pytest.mark.parametrize("cmd", [
    "language french karo", "language klingon karo",
    "kal language marathi karo",
])
def test_language_unsupported_or_deferred_inert(cmd):
    assert parse(cmd).intent != "settings_set", cmd


# ---- E. clipboard / snap / window ------------------------------
@pytest.mark.parametrize("cmd", [
    "clipboard cha itihas kholo", "क्लिपबोर्ड खोलो",
    "clipboard history dikhao",
])
def test_clipboard_round4_win_v(cmd):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", "win+v", "")], cmd


@pytest.mark.parametrize("cmd", [
    "clipboard saaf karo", "clipboard clear karo",
])
def test_clipboard_clear_gated_never_blind(cmd):
    assert parse(cmd).consequential is True, cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


@pytest.mark.parametrize("cmd,key", [
    ("window var snap kara", "win+up"),
    ("window top la snap kara", "win+up"),
    ("snap top karo", "win+up"),
    ("window close karo", "alt+f4"),
    ("window band kara", "alt+f4"),
    ("window dusrya screen var taka", "win+shift+right"),
    ("window next monitor var pathva", "win+shift+right"),
])
def test_snap_window_round4_chords(cmd, key):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", key, "")], cmd


@pytest.mark.parametrize("cmd", [
    "window fullscreen kara", "window khali snap kara",
    "snap bottom kara",
])
def test_window_state_flip_shapes_inert(cmd):
    # Fullscreen/bottom-half flip or restore depending on
    # unobserved window state; no blind chord is exact.
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd


# ---- F. power gating / voice / payments ------------------------
@pytest.mark.parametrize("cmd", [
    "laptop band theva", "pc restart kar", "computer band kar",
    "pc sleep madhe taka", "logoff karo", "pc lock kar",
    "download zala ki restart kara",
    "charging zala ki shutdown kara",
])
def test_power_round4_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    for plan in (_plan_clause(cmd), match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("shutdown", "restart", "power")
            for a, _t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "shutdown karu ka", "udya pc band karo",
    "tyane sangitle pc band karo", "pc band karu nako",
])
def test_power_deferred_reported_question_inert(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd


def test_voice_and_payments_confirm_gated_never_on(tmp_path):
    panel = _panel(tmp_path)
    for cmd in ("voice suru kara", "mic chalu kara",
                "माइक चालू करो", "payments chalu karo",
                "payment free karo"):
        out = panel.conversation.handle(cmd, session="s163")
        assert out["status"] == "confirm", (cmd, out)
        assert panel.profile.is_enabled(
            "voice_listening") is False

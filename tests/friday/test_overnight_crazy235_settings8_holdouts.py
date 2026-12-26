"""Overnight crazy235 holdouts: settings round8.

Unseen shapes probed at base bd19e0aa with fakes/tmp only:
round8 pages (about-this-pc/check-for-updates/windows-hello/
password/pin/fingerprint/face/projecting/snap-windows/alt-tab/
task-view/hdr/auto-hdr/variable-refresh/lid/mobile-hotspot/sim/
nearby-sharing/phone-link/your-phone/casting/wireless-display/
touch/inking-workspace/contrast/closed-captions/subtitles/
spatial-sound/sound-output-input/webcam/quiet-hours/emoji/
suggestions/recommendations/advertising/app-launch-tracking/
music-library/downloads-bluetooth-permissions/wi-fi/flight-mode/
clock/timezone/regional-format/speech-language/keyboard-layout/
input-method/file-associations/protocol/autoplay-devices/
scanners/trackpad/scroll/cursor/pointer/game-dvr-captures/
gaming-features/virus-protection/guest-work-school-microsoft-
local-account/disk/drive/programs) planned nothing; lock-screen
page gated and do-not-disturb/quiet-hours page answered as
absent feature. Frames open-kara/ughadun-dakhva/che-ka-setting
(fake app open)/krupaya/pahije and Devanagari ki-setting/
dakhav-na missed. Status battery-takke/percentage-kiti/charge/
charging/level-kiti/screen-takke/storage-baki-bacha/disk-space/
windows-version/update-available/vpn-ethernet-connected/mic-
camera-chalu (mic queued voice-on!) and bagh tail answered
chat or gated, never read on the exact page. Toggle identities
jahaj/udaan/ratri-prakash/andhar/quiet mode, suchana and
Devanagari jara missed; do-not-disturb band kara answered
absent while planner toggled. Unsupported auto-brightness/hdr/
game-mode/storage-sense/auto-update/hello-biometric/remote-
desktop/nearby-sync-backup/find-my/developer/usb-debugging/
accessibility-tools/spatial/autoplay-neighbour/background-
startup-apps/app-toast-notifications/gps-mobile-data/internet-
net/rotation toggles had no exact-page gated landing (internet
band flipped the browser capability). Brightness/volume
navvad/vis/daha/pandhra/ek word levels, Devanagari aishi/
navvad/vis, ardhi-ardha half, halu down and speaker-awaz
missed. Timezone bare signed offset and new cities missed,
unknown city ungated, automatic-time/date/sync/barobar ungated.
Clipboard copy-history/copied-text/madhe-kay-copy missed; snap
maximize-minimize-kara/ardhi-side/dusrya-monitor/desktop-
dakhva/task-view-ughda/alt-tab/window-switch/minimize-karun-
taka missed and dusri-window fake-opened. Power lock-screen-
kara/user-switch/jhopav/jhop-mode ungated or unplanned. Voice
aikayla/aikna and Devanagari bolna missed.
Inert honar/hoil/havay/garaj/vatata/vichar-hota/tharavla/
jar-battery-tar/ratri-roj-darroj queued as operator work.
Admin registry/bios/boot-menu fake-opened; license/serial-key,
password-badla, new-user/admin-account, windows-format,
safe/recovery-mode, system-restore, bitlocker/secure-boot/
hyper-v chalu and admin-mhanun-cmd ungated or clarified.
Executor control property raising secret-shaped text leaked
raw; terminal listing errors echoed the raw folder.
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
    SettingsToggleError, canonical_toggle, run_settings_toggle,
    terminal_listing_command)
from friday.profile import Profile, ProfileStore


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


def _panel(tmp_path, name="Asha235"):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name=name)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(profile=profile, store=store)


# ---- A. round8 pages: exact landing, never fake multi-open ----
@pytest.mark.parametrize("cmd,uri", [
    ("about this pc settings kholo", "ms-settings:about"),
    ("check for updates settings kholo",
     "ms-settings:windowsupdate"),
    ("windows hello settings kholo",
     "ms-settings:signinoptions"),
    ("password settings kholo", "ms-settings:signinoptions"),
    ("pin settings kholo", "ms-settings:signinoptions"),
    ("fingerprint settings kholo",
     "ms-settings:signinoptions"),
    ("face recognition settings kholo",
     "ms-settings:signinoptions"),
    ("projecting to this pc settings kholo",
     "ms-settings:project"),
    ("snap windows settings kholo",
     "ms-settings:multitasking"),
    ("alt tab settings kholo", "ms-settings:multitasking"),
    ("task view settings kholo", "ms-settings:multitasking"),
    ("hdr settings kholo", "ms-settings:display"),
    ("auto hdr settings kholo",
     "ms-settings:display-advancedgraphics"),
    ("variable refresh rate settings kholo",
     "ms-settings:display-advanced"),
    ("lid settings kholo", "ms-settings:powersleep"),
    ("mobile hotspot settings kholo",
     "ms-settings:network-mobilehotspot"),
    ("sim settings kholo", "ms-settings:network-cellular"),
    ("nearby sharing settings kholo",
     "ms-settings:crossdevice"),
    ("phone link settings kholo",
     "ms-settings:mobile-devices"),
    ("your phone settings kholo",
     "ms-settings:mobile-devices"),
    ("casting settings kholo", "ms-settings:project"),
    ("wireless display settings kholo",
     "ms-settings:project"),
    ("touch settings kholo", "ms-settings:devices-touchpad"),
    ("inking workspace settings kholo", "ms-settings:pen"),
    ("contrast settings kholo",
     "ms-settings:easeofaccess-highcontrast"),
    ("closed captions settings kholo",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("subtitles settings kholo",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("spatial sound settings kholo", "ms-settings:sound"),
    ("sound output settings kholo", "ms-settings:sound"),
    ("sound input settings kholo", "ms-settings:sound"),
    ("webcam settings kholo", "ms-settings:privacy-webcam"),
    ("quiet hours settings kholo", "ms-settings:quiethours"),
    ("do not disturb settings kholo",
     "ms-settings:notifications"),
    ("lock screen settings kholo",
     "ms-settings:personalization-lock"),
    ("emoji settings kholo", "ms-settings:typing"),
    ("suggestions settings kholo",
     "ms-settings:privacy-general"),
    ("recommendations settings kholo",
     "ms-settings:privacy-general"),
    ("advertising settings kholo",
     "ms-settings:privacy-general"),
    ("app launch tracking settings kholo",
     "ms-settings:privacy-general"),
    ("music library settings kholo",
     "ms-settings:privacy-musiclibrary"),
    ("downloads permissions settings kholo",
     "ms-settings:privacy-downloadsfolder"),
    ("bluetooth permissions settings kholo",
     "ms-settings:privacy-radios"),
    ("wi fi settings kholo", "ms-settings:network-wifi"),
    ("flight mode settings kholo",
     "ms-settings:network-airplanemode"),
    ("clock settings kholo", "ms-settings:dateandtime"),
    ("timezone settings kholo", "ms-settings:dateandtime"),
    ("time zone settings kholo", "ms-settings:dateandtime"),
    ("regional format settings kholo",
     "ms-settings:regionlanguage"),
    ("speech language settings kholo", "ms-settings:speech"),
    ("keyboard layout settings kholo",
     "ms-settings:regionlanguage"),
    ("input method settings kholo",
     "ms-settings:regionlanguage"),
    ("file associations settings kholo",
     "ms-settings:defaultapps"),
    ("protocol settings kholo", "ms-settings:defaultapps"),
    ("autoplay devices settings kholo",
     "ms-settings:autoplay"),
    ("scanners settings kholo", "ms-settings:printers"),
    ("trackpad settings kholo",
     "ms-settings:devices-touchpad"),
    ("scroll settings kholo", "ms-settings:mousetouchpad"),
    ("cursor settings kholo",
     "ms-settings:easeofaccess-mousepointer"),
    ("pointer settings kholo",
     "ms-settings:easeofaccess-mousepointer"),
    ("game dvr settings kholo", "ms-settings:gaming-gamedvr"),
    ("game captures settings kholo",
     "ms-settings:gaming-gamedvr"),
    ("gaming features settings kholo",
     "ms-settings:gaming-gamebar"),
    ("virus protection settings kholo",
     "ms-settings:windowsdefender"),
    ("guest account settings kholo",
     "ms-settings:otherusers"),
    ("work account settings kholo", "ms-settings:workplace"),
    ("school account settings kholo",
     "ms-settings:workplace"),
    ("microsoft account settings kholo",
     "ms-settings:emailandaccounts"),
    ("local account settings kholo", "ms-settings:yourinfo"),
    ("disk settings kholo", "ms-settings:storagesense"),
    ("drive settings kholo", "ms-settings:storagesense"),
    ("programs settings kholo", "ms-settings:appsfeatures"),
    ("बॅटरी सेटिंग्ज उघडा", "ms-settings:batterysaver"),
    ("नेटवर्क सेटिंग्ज उघडा", "ms-settings:network"),
    ("कीबोर्ड सेटिंग्ज उघडा", "ms-settings:typing"),
    ("प्रिंटर सेटिंग्ज उघडा", "ms-settings:printers"),
    ("कॅमेरा सेटिंग्ज उघडा", "ms-settings:privacy-webcam"),
    ("सिस्टम सेटिंग्ज उघडा", "ms-settings:about"),
])
def test_settings_pages_round8_exact(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    from friday.windows.shell import (
        SETTINGS_PAGES, validate_launch_target)
    assert uri in SETTINGS_PAGES.values(), uri
    assert validate_launch_target(uri) == uri
    assert parse(cmd).consequential is False, cmd


@pytest.mark.parametrize("cmd,uri", [
    ("wifi settings open kara", "ms-settings:network-wifi"),
    ("wifi settings ughadun dakhva",
     "ms-settings:network-wifi"),
    ("wifi che settings ughda", "ms-settings:network-wifi"),
    ("wifi ka setting kholo", "ms-settings:network-wifi"),
    ("display che settings dakhva", "ms-settings:display"),
    ("krupaya wifi settings ughda",
     "ms-settings:network-wifi"),
    ("mala wifi settings pahije", "ms-settings:network-wifi"),
    ("wifi settings pahijet", "ms-settings:network-wifi"),
    ("वायफाय की सेटिंग खोलो", "ms-settings:network-wifi"),
    ("वायफाय सेटिंग्ज दाखव ना", "ms-settings:network-wifi"),
    ("वायफाय का सेटिंग खोलो", "ms-settings:network-wifi"),
])
def test_page_frames_round8_exact(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    assert parse(cmd).consequential is False, cmd


# ---- B. state read-back: exact page read, never claimed -------
@pytest.mark.parametrize("cmd,uri", [
    ("wifi chalu ahe ka bagh", "ms-settings:network-wifi"),
    ("battery kiti takke ahe", "ms-settings:batterysaver"),
    ("battery percentage kiti ahe",
     "ms-settings:batterysaver"),
    ("charge kiti ahe", "ms-settings:batterysaver"),
    ("charging chalu ahe ka", "ms-settings:batterysaver"),
    ("laptop charge hot ahe ka", "ms-settings:batterysaver"),
    ("volume level kiti ahe", "ms-settings:sound"),
    ("brightness level kiti ahe", "ms-settings:display"),
    ("screen brightness kiti takke ahe",
     "ms-settings:display"),
    ("awaz kiti takke ahe", "ms-settings:sound"),
    ("storage kiti baki ahe", "ms-settings:storagesense"),
    ("storage kitna bacha hai", "ms-settings:storagesense"),
    ("disk space kiti ahe", "ms-settings:storagesense"),
    ("windows version konta ahe", "ms-settings:about"),
    ("windows update available ahe ka",
     "ms-settings:windowsupdate"),
    ("update available hai kya", "ms-settings:windowsupdate"),
    ("vpn chalu ahe ka", "ms-settings:network-vpn"),
    ("vpn connected hai kya", "ms-settings:network-vpn"),
    ("ethernet connected ahe ka",
     "ms-settings:network-ethernet"),
    ("mic chalu ahe ka", "ms-settings:privacy-microphone"),
    ("camera chalu ahe ka", "ms-settings:privacy-webcam"),
    ("बॅटरी किती टक्के आहे", "ms-settings:batterysaver"),
    ("आवाज किती टक्के आहे", "ms-settings:sound"),
    ("स्टोरेज किती बाकी आहे", "ms-settings:storagesense"),
    ("चार्जिंग चालू आहे का", "ms-settings:batterysaver"),
])
def test_state_question_round8_reads_exact(cmd, uri):
    steps = _steps(_plan_clause(cmd))
    assert steps == [("open", uri, ""), ("read", "", "")] or \
        steps == [("open", uri, "")], (cmd, steps)
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd
    assert p.slots.get("read_only") is True, (cmd, p.slots)


# ---- C. toggles: new spoken identities ------------------------
@pytest.mark.parametrize("cmd,canon,want", [
    ("jahaj mode chalu karo", "airplane_mode", "on"),
    ("udaan mode chalu karo", "airplane_mode", "on"),
    ("ratri prakash band kara", "night_light", "off"),
    ("andhar mode chalu kara", "dark_mode", "on"),
    ("quiet mode chalu karo", "do_not_disturb", "on"),
    ("suchana band kara", "do_not_disturb", "on"),
    ("do not disturb band kara", "do_not_disturb", "off"),
    ("जरा वायफाय बंद कर", "wifi", "off"),
])
def test_toggle_round8_exact(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd
    p = parse(cmd)
    assert p.intent != "answer", (cmd, p.intent, p.slots)


@pytest.mark.parametrize("cmd,uri", [
    ("auto brightness chalu karo", "ms-settings:display"),
    ("adaptive brightness band karo", "ms-settings:display"),
    ("hdr chalu karo", "ms-settings:display"),
    ("game mode chalu karo", "ms-settings:gaming-gamemode"),
    ("game mode band karo", "ms-settings:gaming-gamemode"),
    ("storage sense chalu karo", "ms-settings:storagesense"),
    ("auto update chalu karo", "ms-settings:windowsupdate"),
    ("windows hello chalu karo", "ms-settings:signinoptions"),
    ("fingerprint chalu karo", "ms-settings:signinoptions"),
    ("face unlock chalu karo", "ms-settings:signinoptions"),
    ("pin chalu karo", "ms-settings:signinoptions"),
    ("remote desktop chalu karo", "ms-settings:remotedesktop"),
    ("nearby sharing chalu karo", "ms-settings:crossdevice"),
    ("quick share band karo", "ms-settings:crossdevice"),
    ("sync chalu karo", "ms-settings:sync"),
    ("backup chalu karo", "ms-settings:backup"),
    ("find my device chalu karo", "ms-settings:findmydevice"),
    ("developer mode chalu karo", "ms-settings:developers"),
    ("usb debugging chalu karo", "ms-settings:developers"),
    ("magnifier chalu karo",
     "ms-settings:easeofaccess-magnifier"),
    ("narrator chalu karo",
     "ms-settings:easeofaccess-narrator"),
    ("color filter chalu karo",
     "ms-settings:easeofaccess-colorfilter"),
    ("high contrast chalu karo",
     "ms-settings:easeofaccess-highcontrast"),
    ("sticky keys chalu karo",
     "ms-settings:easeofaccess-keyboard"),
    ("live captions chalu karo",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("mono audio chalu karo", "ms-settings:easeofaccess-audio"),
    ("spatial sound chalu karo", "ms-settings:sound"),
    ("background apps band karo",
     "ms-settings:privacy-backgroundapps"),
    ("startup apps band karo", "ms-settings:startupapps"),
    ("app notifications band karo", "ms-settings:notifications"),
    ("toast notifications band karo",
     "ms-settings:notifications"),
    ("location services band karo",
     "ms-settings:privacy-location"),
    ("gps band karo", "ms-settings:privacy-location"),
    ("gps chalu karo", "ms-settings:privacy-location"),
    ("mobile data band karo", "ms-settings:network-cellular"),
    ("internet band karo", "ms-settings:network-status"),
    ("net band karo", "ms-settings:network-status"),
    ("rotation lock chalu karo", "ms-settings:display"),
    ("auto rotate band karo", "ms-settings:display"),
    ("screen rotation band kara", "ms-settings:display"),
])
def test_unsupported_toggle_round8_gated(cmd, uri):
    # No verified toggle spec: exact page landing, gated,
    # never a fake flip or a capability toggle.
    assert _steps(_plan_clause(cmd)) == [("open", uri, "")], cmd
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", (cmd, p.slots)


# ---- D. brightness / volume levels and relative --------------
@pytest.mark.parametrize("cmd,action,target", [
    ("brightness navvad takke theva", "brightness", "0.90"),
    ("brightness vis takke theva", "brightness", "0.20"),
    ("brightness daha takke theva", "brightness", "0.10"),
    ("brightness pandhra takke theva", "brightness", "0.15"),
    ("brightness ek takka theva", "brightness", "0.01"),
    ("brightness ऐंशी टक्के ठेवा", "brightness", "0.80"),
    ("brightness नव्वद टक्के ठेवा", "brightness", "0.90"),
    ("brightness वीस टक्के ठेवा", "brightness", "0.20"),
    ("volume navvad takke kara", "volume", "0.90"),
    ("volume vis takke theva", "volume", "0.20"),
    ("volume daha takke theva", "volume", "0.10"),
    ("volume pandhra takke theva", "volume", "0.15"),
    ("आवाज ऐंशी टक्के ठेवा", "volume", "0.80"),
    ("brightness ardhi kara", "brightness", "0.50"),
    ("brightness ardhya var theva", "brightness", "0.50"),
    ("volume ardha kara", "volume", "0.50"),
    ("awaz ardhi theva", "volume", "0.50"),
    ("awaz halu kara", "volume", "down"),
    ("volume halu kara", "volume", "down"),
    ("speaker awaz vadhav", "volume", "up"),
])
def test_level_round8_planner(cmd, action, target):
    assert _steps(_plan_clause(cmd)) == [
        (action, target, "")], cmd


@pytest.mark.parametrize("cmd,target", [
    ("volume navvad takke kara", "90"),
    ("awaz jast kara", "up"),
    ("awaz halu kara", "down"),
])
def test_volume_round8_desktop(cmd, target):
    steps = _steps(match_desktop_command(cmd))
    assert steps and steps[0][0] == "volume", (cmd, steps)
    assert steps[0][1] == (
        "set" if target.isdigit() else target), (cmd, steps)
    if target.isdigit():
        assert steps[0][2] == target, (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "brightness double karo", "volume double karo",
    "brightness 150 takke kara", "volume 150 takke kara",
    "brightness -10 kara", "volume minus daha kara",
    "brightness 101 takke theva", "volume 200 takke theva",
])
def test_level_out_of_range_never_planned(cmd):
    # Double/out-of-range depends on unobserved current
    # level or exceeds the scale: never a blind set.
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd


# ---- E. timezone identity: offset, cities, auto --------------
@pytest.mark.parametrize("cmd,value", [
    ("timezone +5:30 karo", "Asia/Kolkata"),
    ("timezone -5 karo", "Etc/GMT+5"),
    ("timezone +9 karo", "Etc/GMT-9"),
    ("timezone ahmedabad karo", "Asia/Kolkata"),
    ("timezone jaipur theva", "Asia/Kolkata"),
    ("timezone nagpur karo", "Asia/Kolkata"),
    ("timezone islamabad karo", "Asia/Karachi"),
    ("timezone colombo karo", "Asia/Colombo"),
    ("timezone jakarta karo", "Asia/Jakarta"),
    ("timezone seoul karo", "Asia/Seoul"),
    ("timezone beijing karo", "Asia/Shanghai"),
    ("timezone hong kong karo", "Asia/Hong_Kong"),
    ("timezone perth karo", "Australia/Perth"),
    ("timezone auckland karo", "Pacific/Auckland"),
    ("timezone madrid karo", "Europe/Madrid"),
    ("timezone istanbul karo", "Europe/Istanbul"),
    ("timezone cairo karo", "Africa/Cairo"),
    ("timezone sao paulo karo", "America/Sao_Paulo"),
    ("timezone mexico city karo", "America/Mexico_City"),
])
def test_timezone_round8_canonical(cmd, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots.get("field") == "timezone", (cmd, p.slots)
    assert p.slots.get("value") == value, (cmd, p.slots)


@pytest.mark.parametrize("cmd", [
    "timezone unknowncity karo", "timezone atlantis karo",
])
def test_timezone_unknown_never_saved(cmd):
    p = parse(cmd)
    assert p.intent != "settings_set", (cmd, p.slots)
    assert p.consequential is True, (cmd, p.intent, p.slots)


@pytest.mark.parametrize("cmd", [
    "automatic time chalu karo", "vel automatic theva",
    "samay automatic karo", "date automatic theva",
    "time sync karo", "clock sync karo",
    "vel barobar kara", "samay sahi karo",
    "ghadyal barobar theva",
])
def test_automatic_time_round8_gated(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "settings_set", cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", "ms-settings:dateandtime", "")], cmd


# ---- F. clipboard / snap / window ----------------------------
@pytest.mark.parametrize("cmd", [
    "copy history dakhva", "clipboard dakhav",
])
def test_clipboard_round8_win_v(cmd):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", "win+v", "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+v", "")], cmd


@pytest.mark.parametrize("cmd", [
    "copied text dakhva", "clipboard madhe kay copy ahe",
])
def test_clipboard_content_round8_read(cmd):
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+v", ""), ("read", "", "")], cmd
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.slots.get("read_only") is True, (cmd, p.slots)
    assert p.consequential is False, cmd


@pytest.mark.parametrize("cmd,key", [
    ("window maximize kara", "win+up"),
    ("window minimize kara", "win+down"),
    ("window minimize karun taka", "win+down"),
    ("window davikade ardhi theva", "win+left"),
    ("window ujavikade ardhi theva", "win+right"),
    ("window var ardhi theva", "win+up"),
    ("window dusrya monitor var theva", "win+shift+right"),
    ("window dusrya screen var taka", "win+shift+right"),
    ("desktop dakhva", "win+d"),
    ("desktop var ja", "win+d"),
    ("task view ughda", "win+tab"),
    ("alt tab kara", "alt+tab"),
    ("window switch kara", "alt+tab"),
])
def test_snap_window_round8_chords(cmd, key):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", key, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", key, "")], cmd


@pytest.mark.parametrize("cmd", [
    "window full screen kara",
    "full screen band kara", "window ardhi kara",
    "dusri window ughda", "window restore kara",
])
def test_window_state_flip_still_inert(cmd):
    # Fullscreen/restore flip by unobserved state, half
    # without a side and dusri-window identity are unknown.
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


@pytest.mark.parametrize("cmd", [
    "sarv khidkya band kara", "saglya windows band kara",
    "all windows close karo",
])
def test_close_all_windows_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd


# ---- G. power / voice / admin gating -------------------------
@pytest.mark.parametrize("cmd", [
    "lock screen kara", "pc lock kara", "screen lock kara",
])
def test_lock_round8_chord_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    assert _steps(match_desktop_command(cmd)) == [
        ("key", "win+l", "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+l", "")], cmd


@pytest.mark.parametrize("cmd", [
    "user switch kara", "pc jhopav",
    "laptop jhop mode var taka", "sign out kara",
    "logout kara", "restart udya kara",
])
def test_power_round8_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("shutdown", "restart", "power")
            for a, _t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "jarvis aikayla suru kar", "aikna suru karo",
    "aikayla suru kara",
    "बोलणं सुरू कर", "ऐकायला सुरू कर",
])
def test_voice_start_round8_confirm_gated(cmd):
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.intent, p.slots)
    assert p.slots.get("toggle") == "voice_listening", cmd
    assert p.slots.get("enabled") is True, cmd
    assert p.consequential is True, cmd


def test_voice_round8_panel_never_on_unconfirmed(tmp_path):
    panel = _panel(tmp_path)
    for cmd in ("aikna suru karo", "aikayla suru kara",
                "बोलणं सुरू कर"):
        out = panel.conversation.handle(cmd, session="s235")
        assert out["status"] == "confirm", (cmd, out)
        assert panel.profile.is_enabled(
            "voice_listening") is False


@pytest.mark.parametrize("cmd", [
    "registry ughda", "bios ughda", "boot menu ughda",
    "safe mode madhe ja", "recovery mode madhe ja",
    "system restore karo", "restore point banva",
    "license key taka", "serial key taka",
    "password badla", "new user banva", "admin account banva",
    "windows format karo", "bitlocker chalu karo",
    "secure boot chalu karo", "hyper v chalu karo",
    "admin mhanun cmd chalva", "credential manager settings kholo",
])
def test_admin_round8_gated(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", cmd
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a != "settings_toggle" for a, _t, _x in steps), \
            (cmd, steps)
    desk = _steps(match_desktop_command(cmd))
    assert not desk or all(
        not (a == "open" and not t.startswith("ms-settings:"))
        for a, t, _x in desk), (cmd, desk)
    plan = _steps(_plan_clause(cmd))
    assert not plan or all(
        not (a == "open" and not t.startswith("ms-settings:"))
        for a, t, _x in plan), (cmd, plan)


# ---- H. conditional/reported/past/deferred/negated inert -----
@pytest.mark.parametrize("cmd", [
    "wifi band honar ahe",
    "wifi band hoil",
    "wifi band karayla havay",
    "wifi band karaychi garaj ahe",
    "mala vatata wifi band karava",
    "wifi band karaycha vichar hota",
    "wifi band karaycha tharavla",
    "jar battery kami asel tar brightness kami kara",
    "ratri wifi band kara",
    "roj ratri wifi band kara",
    "darroj wifi band kara",
    "wifi band karu naye",
    "wifi band karaycha ahe ka",
    "wifi band kela ka",
    "wifi band zala ka",
    "tyala sang wifi band karayla",
    "tila sanga bluetooth band karayla",
])
def test_toggle_inert_round8(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    p = parse(cmd)
    assert p.intent != "toggle_set", cmd
    assert p.intent == "answer", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd


# ---- I. executor unknown: no leak, aliases -------------------
class _Ctrl:
    def __init__(self, states):
        self.states = list(states)
        self.clicks = 0

    def read_state(self):
        return self.states.pop(0) \
            if len(self.states) > 1 else self.states[0]

    def click(self):
        self.clicks += 1


def _run(ctrl=None, **kw):
    return run_settings_toggle(
        kw.pop("toggle", "wifi"), kw.pop("want", True),
        open_page=kw.pop("open_page", lambda uri: None),
        find_control=kw.pop(
            "find_control", lambda spec: ctrl),
        attempts=kw.pop("attempts", 3),
        poll_s=kw.pop("poll_s", 0),
        sleep=kw.pop("sleep", lambda s: None))


class _ExplodingCtrl:
    @property
    def read_state(self):
        raise RuntimeError("boom token=sekrit235")

    @property
    def click(self):
        raise RuntimeError("boom token=sekrit235")


def test_executor_exploding_control_never_leaks():
    with pytest.raises(SettingsToggleError) as err:
        _run(find_control=lambda spec: _ExplodingCtrl())
    assert "sekrit235" not in str(err.value)
    assert "not found" in str(err.value) or \
        "unknown" in str(err.value)


def test_terminal_listing_error_never_echoes_folder(tmp_path):
    for bad in ("token=sekrit235;rm", "../sekrit235",
                "/etc/sekrit235"):
        with pytest.raises(ValueError) as err:
            terminal_listing_command(bad, home=tmp_path)
        assert "sekrit235" not in str(err.value), bad


@pytest.mark.parametrize("toggle,canon,page", [
    ("jahaj mode", "airplane_mode",
     "ms-settings:network-airplanemode"),
    ("udaan mode", "airplane_mode",
     "ms-settings:network-airplanemode"),
    ("ratri prakash", "night_light", "ms-settings:display"),
    ("andhar mode", "dark_mode",
     "ms-settings:personalization-colors"),
    ("quiet mode", "do_not_disturb", "ms-settings:notifications"),
])
def test_executor_alias_identity_round8(toggle, canon, page):
    assert canonical_toggle(toggle) == canon, toggle
    opened = []
    out = _run(_Ctrl([True]), toggle=toggle,
               open_page=opened.append)
    assert opened == [page], toggle
    assert "read-back verified" in out

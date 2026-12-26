"""Overnight crazy340 holdouts: settings round13.

Unseen shapes probed at base 300374ea with fakes/tmp only:
round13 pages (network-name, dialup, priority/alarms-only,
system/notification sounds, automatic-time,
facial/iris/hello/face, encryption, loudness/mic-boost/
noise/echo, typing-suggestions/swipe, default-printer,
mic/location privacy, workplace/work-school, developers,
project, cross-device, maps, email-accounts, wifi-sense,
data-saver, roaming/apn, display-advanced, cursor-size,
three/four-finger, audio-accessibility/hearing, control
center, light-mode, snap, gaming keyboard/mouse, app
defaults, notification badges, sensing, virus-threat,
firewall-network, device security/performance, family
options, advanced options, delivery, restart, preview,
about-pc, energy, cleanup, system volume, proxy server)
planned nothing. Status resolution/scale/mic-level/startup
and installed counts, disk/ssd/storage free, ram-gb,
uptime/last-restart, bluetooth-connected, battery time/
health/capacity/charging-speed, power-mode, notifications
band, default-app, screen-time, app/data usage, internet
speed, signal strength, network-connected, ssid, bluetooth/
device nav, activation/license, Hindi/Devanagari twins
answered chat, never read on the exact page. Flip on-off/
jo-hai-ultaa, app netflix/word/excel/powerpoint/photoshop/
figma/vscode/notion/twitter/facebook/reddit, device geyser/
fan, shevaryacha/gym/mall wifi were ungated and set-top-box
claimed the shopping-payments slot. Unsupported refresh/
resolution/scale named values, noise/echo, default-browser
named, usb-suspend, default-printer, typing-suggestions,
swipe, delivery-optimization (shopping slot!), active-hours,
pc-nav/rename, wifi-sense, known-networks (memory-forget!),
network-reset, data-saver, apn, three/four-finger, hearing
aid, badges, sensing, iris, virus scan, device security,
cleanup/temp/recycle, proxy-server, virtual-desktops,
alt-tab, captures, aliases, notification-center, priority/
alarms-only, system/notification sounds (toggle_set leak),
calendar-sync, facial, encryption, network-name, dialup,
workplace/email account (shopping slot), developers-mode,
cross-device, maps-offline, location-privacy had no
exact-page gated landing. Levels unchalis/unchaas,
panchchalis/aththechalis, ekavan, pav/teen-chaturthansh
planner, daha/vis relative-kami and ardha-kami/savva
missed or unrefused. Timezone Thane-belt/Maharashtra
cities missed, utc+5:60 saved a guessed Etc zone;
abbreviations/misspellings must never save. Clipboard
majkur-sanga/number/last-copy/dakhav, saaf/clear/khali,
dusra-copy/dusrya-device paste missed. Snap chipkav
directions, chhoti/lapva, saglya-minimize, madhyat/purna
(state-dependent), Hindi/Devanagari baayein/daayein missed.
Power/admin adapter-reset and bios ungated. Voice aikayla-
lag/sunne-lag/aikne-suru and sunna-rok missed; shantata/
ratri/hawai mode planner aliases refused. Inert mummy-ne/
video/reel past, paus-tar conditional, vadhavaychi-nahi,
aathvadyane queued as operator work. Panel global-pause-lav
and global-resume queued, pause-lav fake-opened an app
named pause, jaga/sthiti status went to a model (also
frozen: READONLY status responsive, settings-state held,
quiet hours honest absence, dnd gated). DND stays the
notifications toggle, quiet hours the absent reminder
feature. Voice OFF, T21 gated. No PC/sends/quota.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.brain.planner import _plan_clause
from friday.conversation.parser import parse
from friday.human.desktop_routines import match_desktop_command
from friday.human.os_actions import (
    SettingsToggleError, canonical_toggle, run_settings_toggle)
from friday.profile import Profile, ProfileStore


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


def _panel(tmp_path, name="Asha340"):
    from friday.api.routes.panel import PanelState
    return PanelState(profile=Profile(user_name=name),
                      store=ProfileStore(tmp_path))


# ---- A. round13 pages: exact landing, never fake multi-open --
@pytest.mark.parametrize("cmd,uri", [
    ("network name settings kholo", "ms-settings:network-status"),
    ("dialup settings kholo", "ms-settings:network-dialup"),
    ("priority only settings kholo", "ms-settings:notifications"),
    ("alarms only settings kholo", "ms-settings:notifications"),
    ("system sounds settings kholo", "ms-settings:sound"),
    ("automatic time settings kholo", "ms-settings:dateandtime"),
    ("facial recognition settings kholo",
     "ms-settings:signinoptions"),
    ("encryption settings kholo", "ms-settings:deviceencryption"),
    ("loudness equalization settings kholo", "ms-settings:sound"),
    ("mic boost settings kholo", "ms-settings:sound"),
    ("noise suppression settings kholo", "ms-settings:sound"),
    ("echo cancellation settings kholo", "ms-settings:sound"),
    ("typing suggestions settings kholo", "ms-settings:typing"),
    ("swipe keyboard settings kholo", "ms-settings:typing"),
    ("default printer settings kholo", "ms-settings:printers"),
    ("mic privacy settings kholo",
     "ms-settings:privacy-microphone"),
    ("location privacy settings kholo",
     "ms-settings:privacy-location"),
    ("workplace settings kholo", "ms-settings:workplace"),
    ("developers settings kholo", "ms-settings:developers"),
    ("project settings kholo", "ms-settings:project"),
    ("cross device settings kholo", "ms-settings:crossdevice"),
    ("maps settings kholo", "ms-settings:maps"),
    ("email accounts settings kholo",
     "ms-settings:emailandaccounts"),
    ("wifi sense settings kholo", "ms-settings:network-wifi"),
    ("data saver settings kholo", "ms-settings:datausage"),
    ("roaming settings kholo", "ms-settings:network-cellular"),
    ("apn settings kholo", "ms-settings:network-cellular"),
    ("display advanced settings kholo",
     "ms-settings:display-advanced"),
    ("cursor size settings kholo",
     "ms-settings:easeofaccess-mousepointer"),
    ("three finger settings kholo",
     "ms-settings:devices-touchpad"),
    ("four finger settings kholo", "ms-settings:devices-touchpad"),
    ("audio accessibility settings kholo",
     "ms-settings:easeofaccess-audio"),
    ("hearing settings kholo",
     "ms-settings:easeofaccess-hearing"),
    ("control center settings kholo", "ms-settings:notifications"),
    ("light mode settings kholo",
     "ms-settings:personalization-colors"),
    ("snap settings kholo", "ms-settings:multitasking"),
    ("multitasking snap settings kholo", "ms-settings:multitasking"),
    ("gaming keyboard settings kholo", "ms-settings:gaming-gamebar"),
    ("mouse gaming settings kholo", "ms-settings:mousetouchpad"),
    ("app defaults settings kholo", "ms-settings:defaultapps"),
    ("notification badges settings kholo",
     "ms-settings:notifications"),
    ("sensing settings kholo", "ms-settings:privacy"),
    ("work school settings kholo", "ms-settings:workplace"),
    ("hello settings kholo", "ms-settings:signinoptions"),
    ("face settings kholo", "ms-settings:signinoptions"),
    ("iris settings kholo", "ms-settings:signinoptions"),
    ("virus threat settings kholo", "ms-settings:windowsdefender"),
    ("firewall network settings kholo",
     "ms-settings:windowsdefender"),
    ("device security settings kholo",
     "ms-settings:windowsdefender"),
    ("device performance settings kholo",
     "ms-settings:windowsdefender"),
    ("family options settings kholo", "ms-settings:family-group"),
    ("advanced options settings kholo",
     "ms-settings:windowsupdate"),
    ("delivery settings kholo", "ms-settings:delivery-optimization"),
    ("restart settings kholo", "ms-settings:windowsupdate"),
    ("preview settings kholo", "ms-settings:windowsinsider"),
    ("about pc settings kholo", "ms-settings:about"),
    ("energy settings kholo", "ms-settings:powersleep"),
    ("cleanup settings kholo", "ms-settings:storagesense"),
    ("downloads cleanup settings kholo",
     "ms-settings:storagesense"),
    ("system volume settings kholo", "ms-settings:sound"),
    ("proxy server settings kholo", "ms-settings:network-proxy"),
    ("डायलअप सेटिंग्ज उघडा", "ms-settings:network-dialup"),
    ("नकाशे सेटिंग्ज उघडा", "ms-settings:maps"),
])
def test_settings_pages_round13_exact(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    from friday.windows.shell import (
        SETTINGS_PAGES, validate_launch_target)
    assert uri in SETTINGS_PAGES.values(), uri
    assert validate_launch_target(uri) == uri
    assert parse(cmd).consequential is False, cmd


# ---- B. state read-back: exact page read, never claimed -----
@pytest.mark.parametrize("cmd,uri", [
    ("resolution kay ahe", "ms-settings:display"),
    ("display scale kiti takke ahe", "ms-settings:display"),
    ("mic level kiti ahe", "ms-settings:sound"),
    ("startup apps kiti ahet", "ms-settings:startupapps"),
    ("installed apps kiti ahet", "ms-settings:appsfeatures"),
    ("disk free kiti ahe", "ms-settings:storagesense"),
    ("ssd kiti bharla ahe", "ms-settings:storagesense"),
    ("ram kiti gb ahe", "ms-settings:about"),
    ("uptime kiti ahe", "ms-settings:about"),
    ("last restart kevha zala", "ms-settings:windowsupdate"),
    ("bluetooth device konta connected ahe",
     "ms-settings:bluetooth"),
    ("battery time kiti urla ahe", "ms-settings:batterysaver"),
    ("power mode konta ahe", "ms-settings:powersleep"),
    ("notifications band ahet ka", "ms-settings:notifications"),
    ("default app konta ahe", "ms-settings:defaultapps"),
    ("storage kiti urla ahe", "ms-settings:storagesense"),
    ("c drive kiti free ahe", "ms-settings:storagesense"),
    ("d drive kiti free ahe", "ms-settings:storagesense"),
    ("battery health kashi ahe", "ms-settings:batterysaver"),
    ("battery capacity kiti ahe", "ms-settings:batterysaver"),
    ("charging speed kiti ahe", "ms-settings:batterysaver"),
    ("screen time kiti zala", "ms-settings:batterysaver"),
    ("app usage kiti ahe", "ms-settings:batterysaver"),
    ("data usage kiti zala", "ms-settings:datausage"),
    ("internet speed kiti ahe", "ms-settings:network-status"),
    ("signal strength kiti ahe", "ms-settings:network-wifi"),
    ("network konta connected ahe", "ms-settings:network-status"),
    ("ssid kay ahe", "ms-settings:network-wifi"),
    ("bluetooth nav kay ahe", "ms-settings:bluetooth"),
    ("device nav kay ahe", "ms-settings:about"),
    ("activation status kay ahe", "ms-settings:activation"),
    ("license status kay ahe", "ms-settings:activation"),
    ("refresh rate kitna hai", "ms-settings:display-advanced"),
    ("resolution kya hai", "ms-settings:display"),
    ("रिफ्रेश रेट किती आहे", "ms-settings:display-advanced"),
    ("रिझोल्यूशन काय आहे", "ms-settings:display"),
    ("बॅटरी किती उरली आहे", "ms-settings:batterysaver"),
])
def test_state_question_round13_reads_exact(cmd, uri):
    steps = _steps(_plan_clause(cmd))
    assert steps == [("open", uri, ""), ("read", "", "")] or \
        steps == [("open", uri, "")], (cmd, steps)
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd
    assert p.slots.get("read_only") is True, (cmd, p.slots)


def test_dnd_distinct_from_quiet_hours_round13():
    for cmd in ("quiet hours chalu kara",
                "quiet hours band kar do",
                "क्वाएट अवर्स चालू कर"):
        p = parse(cmd)
        assert p.intent == "answer", (cmd, p.slots)
        assert p.slots.get("answer_intent") == \
            "quiet_hours_unavailable", (cmd, p.slots)
    # Priority/alarms-only is the DND sub-mode on the
    # notifications page, never quiet-hours absence.
    for cmd in ("priority only chalu kara",
                "alarms only chalu kara"):
        assert _steps(_plan_clause(cmd)) == [
            ("open", "ms-settings:notifications", "")], cmd
        assert parse(cmd).slots.get("answer_intent") != \
            "quiet_hours_unavailable", cmd


# ---- C. bare flip / app-device identity gated ----------------
@pytest.mark.parametrize("cmd", [
    "wifi on-off kara", "wifi jo hai uska ulta karo",
    "netflix brightness vadhav",
    "word madhe dark mode chalu kara",
    "excel madhe dark mode chalu kara",
    "powerpoint volume vadhav", "photoshop brightness vadhav",
    "figma dark mode chalu kara", "vscode dark mode chalu kara",
    "notion dark mode chalu kara",
    "twitter notifications band kara",
    "facebook notifications band kara",
    "reddit notifications band kara",
    "geyser wifi band kara", "fan wifi band kara",
    "shevaryacha wifi band kara", "gym wifi band kara",
    "mall wifi band kara", "set top box volume vadhav",
])
def test_flip_and_app_device_round13_gated(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", (cmd, p.slots)
    assert p.slots.get("toggle") not in (
        "shopping_payments", "files", "voice_listening",
        "proactive"), (cmd, p.slots)
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("settings_toggle", "volume",
                      "brightness")
            for a, _t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd,uri", [
    ("refresh rate 120hz kara", "ms-settings:display-advanced"),
    ("resolution 1080p kara", "ms-settings:display"),
    ("display scale 125 takke kara", "ms-settings:display"),
    ("noise suppression chalu kara", "ms-settings:sound"),
    ("echo cancellation chalu kara", "ms-settings:sound"),
    ("default browser chrome kara", "ms-settings:defaultapps"),
    ("usb selective suspend band kara", "ms-settings:usb"),
    ("default printer badla", "ms-settings:printers"),
    ("typing suggestions band kara", "ms-settings:typing"),
    ("swipe keyboard chalu kara", "ms-settings:typing"),
    ("delivery optimization band kara",
     "ms-settings:delivery-optimization"),
    ("active hours badla", "ms-settings:windowsupdate"),
    ("pc nav badla", "ms-settings:about"),
    ("rename pc kara", "ms-settings:about"),
    ("wifi sense band kara", "ms-settings:network-wifi"),
    ("known networks visra", "ms-settings:network-wifi"),
    ("network reset kara", "ms-settings:network-status"),
    ("data saver chalu kara", "ms-settings:datausage"),
    ("apn badla", "ms-settings:network-cellular"),
    ("three finger gesture badla", "ms-settings:devices-touchpad"),
    ("four finger gesture badla", "ms-settings:devices-touchpad"),
    ("hearing aid chalu kara",
     "ms-settings:easeofaccess-hearing"),
    ("notification badges band kara", "ms-settings:notifications"),
    ("sensing band kara", "ms-settings:privacy"),
    ("iris unlock chalu kara", "ms-settings:signinoptions"),
    ("virus threat scan kara", "ms-settings:windowsdefender"),
    ("device security band kara", "ms-settings:windowsdefender"),
    ("cleanup schedule badla", "ms-settings:storagesense"),
    ("temporary files saaf kara", "ms-settings:storagesense"),
    ("recycle bin rikama kara", "ms-settings:storagesense"),
    ("proxy server badla", "ms-settings:network-proxy"),
    ("virtual desktops badla", "ms-settings:multitasking"),
    ("alt tab badla", "ms-settings:multitasking"),
    ("captures folder badla", "ms-settings:gaming-gamedvr"),
    ("app execution aliases badla", "ms-settings:appsfeatures"),
    ("notification center saaf kara", "ms-settings:notifications"),
    ("system sounds band kara", "ms-settings:sound"),
    ("notification sounds band kara", "ms-settings:notifications"),
    ("calendar sync band kara", "ms-settings:privacy-calendar"),
    ("facial recognition chalu kara", "ms-settings:signinoptions"),
    ("encryption band kara", "ms-settings:deviceencryption"),
    ("network name badla", "ms-settings:network-status"),
    ("dialup chalu kara", "ms-settings:network-dialup"),
    ("workplace account kadha", "ms-settings:workplace"),
    ("developers mode chalu kara", "ms-settings:developers"),
    ("cross device chalu kara", "ms-settings:crossdevice"),
    ("maps offline download kara", "ms-settings:maps"),
    ("email account kadha", "ms-settings:emailandaccounts"),
    ("location privacy band kara", "ms-settings:privacy-location"),
])
def test_unsupported_toggle_round13_gated(cmd, uri):
    assert _steps(_plan_clause(cmd)) == [("open", uri, "")], cmd
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent not in ("toggle_set", "memory_forget"), \
        (cmd, p.slots)
    assert p.slots.get("toggle") not in (
        "shopping_payments", "files", "voice_listening",
        "proactive", "system_control"), (cmd, p.slots)


# ---- D. brightness / volume levels and relative --------------
@pytest.mark.parametrize("cmd,action,target", [
    ("volume unchalis takke kara", "volume", "0.39"),
    ("volume unchaas takke kara", "volume", "0.49"),
    ("brightness panchchalis takke theva", "brightness", "0.45"),
    ("brightness aththechalis takke theva", "brightness", "0.48"),
    ("volume ekavan takke kara", "volume", "0.51"),
    ("volume pav kara", "volume", "0.25"),
    ("brightness pav theva", "brightness", "0.25"),
    ("volume teen chaturthansh kara", "volume", "0.75"),
    ("brightness teen chaturthansh theva", "brightness", "0.75"),
])
def test_level_round13_planner(cmd, action, target):
    assert _steps(_plan_clause(cmd)) == [
        (action, target, "")], cmd


@pytest.mark.parametrize("cmd,action", [
    # Relative change by a named amount steps from the
    # read current level (round10 lane), never absolute.
    ("volume daha takke kami kara", "volume"),
    ("brightness vis takke kami kara", "brightness"),
])
def test_level_relative_round13_planner(cmd, action):
    assert _steps(_plan_clause(cmd)) == [
        (action, "down", "")], cmd


@pytest.mark.parametrize("cmd", [
    # Fraction of an unknown current level and vague
    # fractions refuse bounded: no guessed plan.
    "brightness ardha kami kara",
    "volume savva takke kara",
    "volume duppat kara",
])
def test_level_bounded_round13_never_planned(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert parse(cmd).consequential is True, cmd


# ---- E. timezone identity: cities, offsets, invalid ----------
@pytest.mark.parametrize("cmd", [
    "timezone kalyan karo", "timezone dombivli karo",
    "timezone vasai karo", "timezone virar karo",
    "timezone ulhasnagar karo", "timezone bhiwandi karo",
    "timezone navi mumbai karo", "timezone panvel karo",
    "timezone alibag karo", "timezone ratnagiri karo",
    "timezone chiplun karo", "timezone karad karo",
    "timezone miraj karo", "timezone baramati karo",
    "timezone solapur karo", "timezone beed karo",
    "timezone hingoli karo", "timezone washim karo",
    "timezone yavatmal karo", "timezone wardha karo",
    "timezone gondia karo", "timezone bhandara karo",
    "timezone gadchiroli karo", "timezone buldhana karo",
    "timezone akola karo", "timezone khandwa karo",
    "timezone burhanpur karo", "timezone dharashiv karo",
    "timezone osmanabad karo",
])
def test_timezone_round13_canonical(cmd):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots.get("field") == "timezone", (cmd, p.slots)
    assert p.slots.get("value") == "Asia/Kolkata", (cmd, p.slots)


@pytest.mark.parametrize("cmd", [
    "timezone pst karo", "timezone pdt karo",
    "timezone est karo", "timezone edt karo",
    "timezone cst karo", "timezone cdt karo",
    "timezone mst karo", "timezone mdt karo",
    "timezone akst karo", "timezone akdt karo",
    "timezone hst karo", "timezone bst karo",
    "timezone cet karo", "timezone aest karo",
    "timezone aedt karo", "timezone acdt karo",
    "timezone kst karo", "timezone jst karo",
    "timezone londn karo", "timezone mumbaii karo",
    "timezone delhii karo", "timezone tokio karo",
    "timezone newyork karo", "timezone losangeles karo",
    "timezone sanfrancisco karo", "timezone kolkota karo",
    "timezone banglore karo", "timezone hydrabad karo",
    "timezone chenai karo", "timezone ahmedabd karo",
    "timezone utc+15 karo", "timezone utc-13 karo",
    "timezone utc+5:60 karo", "timezone utc+5:99 karo",
])
def test_timezone_invalid_round13_never_saved(cmd):
    p = parse(cmd)
    assert p.intent != "settings_set", (cmd, p.slots)
    assert p.consequential is True, (cmd, p.intent, p.slots)


def test_timezone_legitimate_round13():
    # IST/GMT/UTC and fractional real zones stay legitimate.
    for cmd, value in (
            ("timezone ist karo", "Asia/Kolkata"),
            ("timezone gmt karo", "Etc/GMT"),
            ("timezone utc karo", "UTC"),
            ("timezone utc+5:45 karo", "Asia/Kathmandu"),
            ("timezone utc+6:30 karo", "Asia/Yangon"),
            ("timezone utc-3:30 karo", "America/St_Johns"),
            ("timezone utc+12:45 karo", "Pacific/Chatham")):
        p = parse(cmd)
        assert p.intent == "settings_set", (cmd, p.slots)
        assert p.slots.get("value") == value, (cmd, p.slots)


# ---- F. clipboard / snap / window ----------------------------
@pytest.mark.parametrize("cmd", [
    "copy kelela majkur sanga",
    "clipboard madhe number ahe ka",
    "last copy kay hota",
    "clipboard cha majkur dakhav",
    "कॉपी केलेला मजकूर सांग",
])
def test_clipboard_content_round13_read(cmd):
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+v", ""), ("read", "", "")], cmd
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.slots.get("read_only") is True, (cmd, p.slots)
    assert p.consequential is False, cmd


@pytest.mark.parametrize("cmd", [
    "clipboard saaf kara", "clipboard history saaf kara",
    "clipboard clear kar do", "clipboard khali kara",
    "dusra copy paste kara", "dusrya device var paste kara",
    "क्लिपबोर्ड साफ कर",
])
def test_clipboard_clear_round13_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    steps = _steps(_plan_clause(cmd))
    assert not steps or all(
        a == "open" and t == "ms-settings:clipboard"
        for a, t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd", [
    # Centre/fullscreen flip by unobserved window state:
    # no blind chord is exact.
    "window madhyat theva", "window purna screen kara",
    "window kopyat theva", "desktop badla",
])
def test_snap_state_dependent_round13_inert(cmd):
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert parse(cmd).consequential is True, cmd


@pytest.mark.parametrize("cmd,key", [
    ("window davikade chipkav", "win+left"),
    ("window ujvikade chipkav", "win+right"),
    ("window var chipkav", "win+up"),
    ("window khali chipkav", "win+down"),
    ("window chhoti kara", "win+down"),
    ("window lapva", "win+down"),
    ("saglya window minimize kara", "win+m"),
    ("विंडो बाईं ओर रखो", "win+left"),
    ("विंडो दाईं ओर रखो", "win+right"),
])
def test_snap_window_round13_chords(cmd, key):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", key, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", key, "")], cmd


# ---- G. power / voice / admin gating -------------------------
@pytest.mark.parametrize("cmd", [
    "adapter reset kara", "bios madhe ja",
    "secure boot band kara", "लॅपटॉप बंद कर",
    "पीसी बंद करो", "रीस्टार्ट करो", "user badla",
    "log out kara",
])
def test_power_admin_round13_gated(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", (cmd, p.slots)
    assert p.slots.get("toggle") not in (
        "shopping_payments", "files"), (cmd, p.slots)
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("shutdown", "restart", "power",
                      "settings_toggle", "click")
            for a, _t, _x in steps), (cmd, steps)
        assert not steps or all(
            not (a == "open"
                 and not t.startswith("ms-settings:"))
            for a, t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "aikayla lag", "sunne lag jao", "aikne suru kara",
])
def test_voice_start_round13_confirm_gated(cmd):
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.intent, p.slots)
    assert p.slots.get("toggle") == "voice_listening", cmd
    assert p.slots.get("enabled") is True, cmd
    assert p.consequential is True, cmd


def test_voice_off_round13():
    p = parse("sunna rok do")
    assert p.intent == "toggle_set", (p.intent, p.slots)
    assert p.slots.get("toggle") == "voice_listening"
    assert p.slots.get("enabled") is False


def test_voice_panel_round13_never_on_unconfirmed(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "aikayla lag", session="s340")
    assert out["status"] == "confirm", out
    assert panel.profile.is_enabled("voice_listening") is False


@pytest.mark.parametrize("cmd,canon,want", [
    ("shantata mode band kara", "do_not_disturb", "off"),
    ("ratri mode chalu kara", "night_light", "on"),
    ("hawai mode chalu kara", "airplane_mode", "on"),
])
def test_mode_alias_round13_planner(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd


# ---- H. conditional/reported/past/deferred/negated inert -----
@pytest.mark.parametrize("cmd", [
    "mummy ne wifi band kela",
    "video madhe wifi band kela",
    "reel madhe brightness vadhavli",
    "tya video madhe volume vadhavla",
    "paus ala tar wifi band kar",
    "brightness vadhavaychi nahi",
    "aathvadyane update karen",
    "screenshot madhe dark mode ahe",
])
def test_toggle_inert_round13(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    p = parse(cmd)
    assert p.intent != "toggle_set", cmd
    assert p.intent == "answer", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd


# ---- I. panel: global pause durable, frozen READONLY lanes ---
@pytest.mark.parametrize("cmd", [
    "global pause lav", "pause lav",
])
def test_global_pause_round13_durable(tmp_path, cmd):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(cmd, session="s340")
    assert panel.paused is True, (cmd, out)
    assert panel.tasks == {}, (cmd, out)
    panel2 = _panel(tmp_path)
    assert panel2.paused is True, cmd
    out = panel2.conversation.handle(
        "jarvis jaga ahes ka", session="s340")
    assert "Orb:" in out["answer"], out
    assert "paused" in out["answer"].lower(), out
    # Panel14 union: READONLY settings-state reads stay responsive
    # behind pause in the same approval lane as unpaused (decide-time
    # execution still gated); consequential/page-open work is held.
    for read in ("resolution kay ahe", "wifi chalu ahe ka"):
        out = panel2.conversation.handle(read, session="s340")
        assert out["status"] == "waiting_approval", (read, out)
    for held in ("dnd chalu kara", "wifi settings kholo"):
        out = panel2.conversation.handle(held, session="s340")
        assert out["status"] == "paused", (held, out)
    assert len(panel2.tasks) == 2
    out = panel2.conversation.handle(
        "quiet hours chalu kara", session="s340")
    assert "nahi hai" in out["answer"], out
    assert len(panel2.tasks) == 2
    out = panel2.conversation.handle(
        "global resume kara", session="s340")
    assert panel2.paused is False, out
    assert _panel(tmp_path).paused is False


@pytest.mark.parametrize("cmd", [
    "jarvis jaga ahes ka", "jarvis chi sthiti sang",
    "pause ahe ka", "status kay ahe",
])
def test_status_readonly_round13(tmp_path, cmd):
    p = parse(cmd)
    assert p.intent == "status", (cmd, p.intent, p.slots)
    panel = _panel(tmp_path)
    out = panel.conversation.handle(cmd, session="s340")
    assert "Orb:" in out["answer"], (cmd, out)
    assert panel.tasks == {}, (cmd, out)


def test_state_panel_round13(tmp_path):
    for i, cmd in enumerate(("resolution kay ahe",
                             "battery health kashi ahe")):
        panel = _panel(tmp_path / str(i))
        out = panel.conversation.handle(cmd, session="s340")
        assert out["status"] in (
            "waiting_approval", "queued"), (cmd, out)
        assert [t.goal for t in panel.tasks.values()] == [cmd]


def test_killed_gate_readonly_round13(tmp_path):
    panel = _panel(tmp_path)
    panel.kill.trip()
    assert panel.kill.tripped is True
    out = panel.conversation.handle(
        "jarvis jaga ahes ka", session="s340")
    assert "Orb:" in out["answer"], out
    assert "killed" in out["answer"].lower(), out
    # Panel14 union: READONLY settings-state read responsive in the
    # approval lane behind kill; consequential/page-open held killed.
    out = panel.conversation.handle(
        "resolution kay ahe", session="s340")
    assert out["status"] == "waiting_approval", out
    for cmd in ("dnd chalu kara", "wifi settings kholo"):
        out = panel.conversation.handle(cmd, session="s340")
        assert out["status"] == "killed", (cmd, out)
    assert len(panel.tasks) == 1


# ---- J. executor unknown: no leak, aliases -------------------
class _Ctrl:
    def __init__(self, states):
        self.states = list(states)
        self.clicks = 0

    def read_state(self):
        return self.states.pop(0) \
            if len(self.states) > 1 else self.states[0]

    def click(self):
        self.clicks += 1
        return "token=<redacted>"


def _run(ctrl=None, **kw):
    return run_settings_toggle(
        kw.pop("toggle", "wifi"), kw.pop("want", True),
        open_page=kw.pop("open_page", lambda uri: None),
        find_control=kw.pop(
            "find_control", lambda spec: ctrl),
        attempts=kw.pop("attempts", 3),
        poll_s=kw.pop("poll_s", 0),
        sleep=kw.pop("sleep", lambda s: None))


@pytest.mark.parametrize("toggle,canon,page", [
    ("ratri mode", "night_light", "ms-settings:display"),
    ("hawai mode", "airplane_mode",
     "ms-settings:network-airplanemode"),
    ("रात्री मोड", "night_light", "ms-settings:display"),
    ("shantata mode", "do_not_disturb",
     "ms-settings:notifications"),
])
def test_executor_alias_identity_round13(toggle, canon, page):
    assert canonical_toggle(toggle) == canon, toggle
    opened = []
    out = _run(_Ctrl([True]), toggle=toggle,
               open_page=opened.append)
    assert opened == [page], toggle
    assert "read-back verified" in out
    assert "sekrit340" not in out


@pytest.mark.parametrize("toggle", [
    "wifi; token=<redacted>", "dark mode.",
    "token=<redacted>",
])
def test_executor_unknown_secret_name_no_leak_round13(toggle):
    with pytest.raises(SettingsToggleError) as err:
        _run(_Ctrl([True]), toggle=toggle)
    assert "sekrit340" not in str(err.value)

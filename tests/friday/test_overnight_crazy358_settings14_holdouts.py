"""Overnight crazy358 holdouts: settings round14.

Unseen shapes probed at base 0b3577c5 with fakes/tmp only.
New exact-page concepts (multiple monitors, news and
interests, hearing aids, inactive scrolling, library save
locations, windows features, wsl, taskbar end task, file
explorer/extensions, default terminal, clipboard sync,
alarms/priority-only mode, focus assist rules, gaming
mic/mouse/keyboard, gpu scheduling, privacy-* pages,
battery recommendations, sleep button, usb suspend,
automatic saver, animation, audio devices, pairing,
mobile device, title bar, narrator/magnifier commands,
accessibility shortcuts, flash notifications, captions
color, voice typing/dictation/tts/default voice, voice
access, wifi protocol/generation/band/channel/signal,
hotspot devices, cellular, ipv6, vpn/proxy, speeds,
screen/monitor size, aspect, scaling, resolution, hz,
color depth, brightness slider, text scaling, color
blindness, cursor/keyboard rates, scroll, touchpad taps,
pinch, finger gestures, bluetooth/audio codecs, default
speaker/mic, access permissions, cloud protection, core
isolation, memory integrity, secure boot, tpm/defender
versions, firewall profile, edition, build, processor,
ram, boot, uptime, disk type/health, free space, app
archive, folder options, extensions, hidden files,
battery cycle/temperature, cpu/gpu temperature, fan,
adaptive charging, lid/power-button actions, profile,
account, sync, uefi, uninstall updates, insider, license,
dictation/input language, region, first day, timezone
settings, DND submodes, gaming, recent/most-used apps,
search modes, indexing, screen time, default pdf, mouse/
keyboard battery) planned nothing or fake-opened apps.
State reads for those concepts answered chat/model, live
price/weather, status or consequential operator, with
shopping-payments toggle leaks on protection concepts.
Unsupported changes planned nothing, searched the web,
fake-opened apps or leaked capability toggles. DND
submodes were ungated operator work and quiet-time
synonyms queued instead of honest absence. Flip/app/
device shapes (brightness ulta, volume flip, signal,
calculator, paint, notepad, hospital, station, bike,
dusrya pc, bajucha laptop) were ungated. Levels missed
ekun-/aththa-/sattya- spellings, chaubis/pachchis/
bayanve, English twenty-five/ninety-nine/one-hundred,
50% attached percent, nimma/paav, named fractions
(trutiyansh/chaturthansh/panchmansh/shashthansh/
saptmansh/ashtmansh, tihai/chauthai, numeric n/d),
Devanagari thev tails, relative spoken amounts and
halu; dedh/adich/paune takke, ardha-vadhav and .5 were
unrefused. Timezone Maharashtra towns and mexico missed;
invalid offsets, abbreviations and misspellings must
never save a guessed zone (gst leaked shopping slot).
Clipboard copy-kelela/last-copy dakhav, history dakhav,
band, tisra/pahila copy paste and phone-var paste
(fake app phone plus blind ctrl+v) missed or ungated.
Snap ardhi-side and khali-theva missed on one surface.
Lock kara planned nothing; Devanagari log-out ungated.
Voice bolayla-lag, sunna-suru, awaaz/mic aikayla-lag and
hey-jarvis missed the confirm gate. Inert papa-ne,
garaj-padli-tar, swapnat/dream/kalpanet, past-hoti and
vadhavaycha-plan queued as operator work. Negation scope
(dark-mode nako light theva, wifi band nako chalu theva,
fakt/pan tails) answered negated-noop and planned
nothing; compound settings+media fake-opened gaana/
music/song apps or searched Spotify for the sentence.
Panel: screen-size/wifi-protocol reads went to a model
or held paused instead of the responsive READONLY
approval lane; battery/wifi/volume/brightness/storage/
resolution reads must never be orb acks. The fix is
general canonicalisation: the exact-page concept table
is the single settings identity source, a question frame
reads its page and a change frame gates on it. Voice
OFF, T21 gated. No PC/sends/quota.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.brain.planner import _plan_clause, _plan_goal
from friday.conversation.parser import parse
from friday.human.desktop_routines import match_desktop_command
from friday.human.os_actions import (
    SettingsToggleError, canonical_toggle, run_settings_toggle)
from friday.profile import Profile, ProfileStore
from friday.windows.shell import SETTINGS_PAGES, validate_launch_target


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


def _panel(tmp_path, name="Asha358"):
    from friday.api.routes.panel import PanelState
    return PanelState(profile=Profile(user_name=name),
                      store=ProfileStore(tmp_path))



# ---- A. round14 pages: exact landing on every surface ----
@pytest.mark.parametrize("cmd,uri", [['multiple monitors settings kholo', 'ms-settings:display'], ['news and interests settings kholo', 'ms-settings:taskbar'], ['hearing aids settings kholo', 'ms-settings:easeofaccess-hearing'], ['inactive window scrolling settings kholo', 'ms-settings:mousetouchpad'], ['documents library settings kholo', 'ms-settings:storagesense'], ['videos library settings kholo', 'ms-settings:storagesense'], ['new content save settings kholo', 'ms-settings:storagesense'], ['turn windows features on or off settings kholo', 'ms-settings:optionalfeatures'], ['windows subsystem for linux settings kholo', 'ms-settings:developers'], ['taskbar end task settings kholo', 'ms-settings:taskbar'], ['file explorer settings settings kholo', 'ms-settings:storagesense'], ['show hidden files settings kholo', 'ms-settings:storagesense'], ['file extensions settings kholo', 'ms-settings:storagesense'], ['default terminal app settings kholo', 'ms-settings:defaultapps'], ['windows terminal settings settings kholo', 'ms-settings:defaultapps'], ['powershell settings settings kholo', 'ms-settings:defaultapps'], ['command prompt settings settings kholo', 'ms-settings:defaultapps'], ['clipboard sync across devices settings kholo', 'ms-settings:clipboard'], ['alarms only mode settings kholo', 'ms-settings:notifications'], ['priority only mode settings kholo', 'ms-settings:notifications'], ['focus assist rules settings kholo', 'ms-settings:quiethours'], ['microphone recording gaming settings kholo', 'ms-settings:gaming-gamebar'], ['mouse settings gaming settings kholo', 'ms-settings:mousetouchpad'], ['keyboard settings gaming settings kholo', 'ms-settings:typing'], ['hardware gpu scheduling settings kholo', 'ms-settings:display-advancedgraphics'], ['privacy microphone settings kholo', 'ms-settings:privacy-microphone'], ['privacy location settings kholo', 'ms-settings:privacy-location'], ['privacy contacts settings kholo', 'ms-settings:privacy-contacts'], ['privacy calendar settings kholo', 'ms-settings:privacy-calendar'], ['privacy email settings kholo', 'ms-settings:privacy-email'], ['privacy messaging settings kholo', 'ms-settings:privacy-messaging'], ['privacy phone calls settings kholo', 'ms-settings:privacy-phonecalls'], ['privacy tasks settings kholo', 'ms-settings:privacy-tasks'], ['privacy videos settings kholo', 'ms-settings:privacy-videos'], ['privacy music settings kholo', 'ms-settings:privacy-musiclibrary'], ['privacy file system settings kholo', 'ms-settings:privacy-broadfilesystemaccess'], ['privacy background apps settings kholo', 'ms-settings:privacy-backgroundapps'], ['privacy app diagnostics settings kholo', 'ms-settings:privacy-appdiagnostics'], ['privacy automatic downloads settings kholo', 'ms-settings:privacy-automaticfiledownloads'], ['privacy activity history settings kholo', 'ms-settings:privacy-activityhistory'], ['privacy account info settings kholo', 'ms-settings:privacy-accountinfo'], ['privacy voice activation settings kholo', 'ms-settings:privacy-voiceactivation'], ['privacy eye tracker settings kholo', 'ms-settings:privacy-eyetracker'], ['privacy other devices settings kholo', 'ms-settings:privacy-otherdevices'], ['privacy radios settings kholo', 'ms-settings:privacy-radios'], ['privacy speech settings kholo', 'ms-settings:privacy-speech'], ['privacy inking settings kholo', 'ms-settings:privacy-speechtyping'], ['privacy feedback settings kholo', 'ms-settings:privacy-feedback'], ['inking privacy settings kholo', 'ms-settings:privacy-speechtyping'], ['battery recommendations settings kholo', 'ms-settings:batterysaver'], ['sleep button settings kholo', 'ms-settings:powersleep'], ['usb selective suspend settings settings kholo', 'ms-settings:usb'], ['automatic battery saver settings kholo', 'ms-settings:batterysaver'], ['display brightness settings settings kholo', 'ms-settings:display'], ['animation settings settings kholo', 'ms-settings:easeofaccess-visualeffects'], ['audio devices settings settings kholo', 'ms-settings:sound'], ['add bluetooth device settings kholo', 'ms-settings:bluetooth'], ['device pairing settings settings kholo', 'ms-settings:bluetooth'], ['mobile device settings settings kholo', 'ms-settings:mobile-devices'], ['title bar settings settings kholo', 'ms-settings:personalization-colors'], ['narrator commands settings kholo', 'ms-settings:easeofaccess-narrator'], ['magnifier commands settings kholo', 'ms-settings:easeofaccess-magnifier'], ['accessibility shortcuts settings kholo', 'ms-settings:easeofaccess'], ['keyboard shortcuts accessibility settings kholo', 'ms-settings:easeofaccess-keyboard'], ['flash notifications settings kholo', 'ms-settings:easeofaccess-audio'], ['captions color settings kholo', 'ms-settings:easeofaccess-closedcaptioning'], ['voice typing language settings kholo', 'ms-settings:speech'], ['dictation microphone settings kholo', 'ms-settings:speech'], ['tts voices settings kholo', 'ms-settings:speech'], ['default voice settings kholo', 'ms-settings:speech'], ['magnifier follow keyboard settings kholo', 'ms-settings:easeofaccess-magnifier'], ['magnifier follow text cursor settings kholo', 'ms-settings:easeofaccess-magnifier'], ['voice access microphone settings kholo', 'ms-settings:easeofaccess-voiceaccess'], ['voice access commands list settings kholo', 'ms-settings:easeofaccess-voiceaccess'], ['wifi protocol settings kholo', 'ms-settings:network-wifi'], ['wifi generation settings kholo', 'ms-settings:network-wifi'], ['wifi band settings kholo', 'ms-settings:network-wifi'], ['wifi channel settings kholo', 'ms-settings:network-wifi'], ['hotspot devices settings kholo', 'ms-settings:network-mobilehotspot'], ['cellular signal settings kholo', 'ms-settings:network-cellular'], ['ipv6 address settings kholo', 'ms-settings:network'], ['vpn server settings kholo', 'ms-settings:network-vpn'], ['proxy port settings kholo', 'ms-settings:network-proxy'], ['download speed settings kholo', 'ms-settings:network-status'], ['upload speed settings kholo', 'ms-settings:network-status'], ['screen size settings kholo', 'ms-settings:display'], ['aspect ratio settings kholo', 'ms-settings:display'], ['scaling factor settings kholo', 'ms-settings:display'], ['display resolution settings kholo', 'ms-settings:display'], ['refresh hz settings kholo', 'ms-settings:display-advanced'], ['color depth settings kholo', 'ms-settings:display-advanced'], ['brightness slider settings kholo', 'ms-settings:display'], ['text scaling settings kholo', 'ms-settings:easeofaccess-display'], ['color blindness filter settings kholo', 'ms-settings:easeofaccess-colorfilter'], ['cursor blink rate settings kholo', 'ms-settings:easeofaccess-textcursor'], ['keyboard repeat rate settings kholo', 'ms-settings:typing'], ['pinch zoom settings kholo', 'ms-settings:devices-touchpad'], ['three finger tap settings kholo', 'ms-settings:devices-touchpad'], ['four finger swipe settings kholo', 'ms-settings:devices-touchpad'], ['bluetooth codec settings kholo', 'ms-settings:bluetooth'], ['audio codec settings kholo', 'ms-settings:sound'], ['default speaker settings kholo', 'ms-settings:sound'], ['default mic settings kholo', 'ms-settings:sound'], ['camera device settings kholo', 'ms-settings:camera'], ['contacts access settings kholo', 'ms-settings:privacy-contacts'], ['calendar access settings kholo', 'ms-settings:privacy-calendar'], ['email access settings kholo', 'ms-settings:privacy-email'], ['messaging access settings kholo', 'ms-settings:privacy-messaging'], ['phone calls access settings kholo', 'ms-settings:privacy-phonecalls'], ['eye tracker access settings kholo', 'ms-settings:privacy-eyetracker'], ['mic permission settings kholo', 'ms-settings:privacy-microphone'], ['camera permission settings kholo', 'ms-settings:privacy-webcam'], ['cloud delivered protection settings kholo', 'ms-settings:windowsdefender'], ['tpm version settings kholo', 'ms-settings:windowsdefender'], ['defender version settings kholo', 'ms-settings:windowsdefender'], ['firewall profile settings kholo', 'ms-settings:windowsdefender'], ['windows edition settings kholo', 'ms-settings:about'], ['build number settings kholo', 'ms-settings:about'], ['processor settings kholo', 'ms-settings:about'], ['ram usage settings kholo', 'ms-settings:about'], ['boot time settings kholo', 'ms-settings:about'], ['system uptime settings kholo', 'ms-settings:about'], ['disk type settings kholo', 'ms-settings:storagesense'], ['drive health settings kholo', 'ms-settings:storagesense'], ['free space settings kholo', 'ms-settings:storagesense'], ['app archive settings kholo', 'ms-settings:appsfeatures'], ['folder options settings kholo', 'ms-settings:storagesense'], ['show file extensions settings kholo', 'ms-settings:storagesense'], ['hidden files settings kholo', 'ms-settings:storagesense'], ['battery cycle count settings kholo', 'ms-settings:batterysaver'], ['cpu temperature settings kholo', 'ms-settings:about'], ['fan speed settings kholo', 'ms-settings:about'], ['adaptive charging settings kholo', 'ms-settings:batterysaver'], ['lid close action settings kholo', 'ms-settings:powersleep'], ['power button action settings kholo', 'ms-settings:powersleep'], ['profile picture settings kholo', 'ms-settings:yourinfo'], ['account type settings kholo', 'ms-settings:yourinfo'], ['sync settings settings kholo', 'ms-settings:sync'], ['uefi firmware settings kholo', 'ms-settings:recovery'], ['uninstall updates settings kholo', 'ms-settings:windowsupdate'], ['insider build settings kholo', 'ms-settings:windowsinsider'], ['digital license settings kholo', 'ms-settings:activation'], ['dictation language settings kholo', 'ms-settings:speech'], ['region format settings kholo', 'ms-settings:regionlanguage'], ['time zone settings settings kholo', 'ms-settings:dateandtime'], ['important notifications only settings kholo', 'ms-settings:notifications'], ['starred contacts only settings kholo', 'ms-settings:notifications'], ['repeat callers settings kholo', 'ms-settings:notifications'], ['automatic dnd settings kholo', 'ms-settings:notifications'], ['alarms mode settings kholo', 'ms-settings:notifications'], ['priority mode settings kholo', 'ms-settings:notifications'], ['focus session settings kholo', 'ms-settings:quiethours'], ['gaming mode settings kholo', 'ms-settings:gaming-gamemode'], ['game recordings settings kholo', 'ms-settings:gaming-gamedvr'], ['per app graphics settings kholo', 'ms-settings:display-advancedgraphics'], ['recently added apps settings kholo', 'ms-settings:personalization-start'], ['indexing options settings kholo', 'ms-settings:search'], ['screen on time settings kholo', 'ms-settings:batterysaver'], ['default pdf app settings kholo', 'ms-settings:defaultapps'], ['title bar settings kholo', 'ms-settings:personalization-colors'], ['mouse battery settings kholo', 'ms-settings:bluetooth'], ['keyboard battery settings kholo', 'ms-settings:bluetooth'], ['multiple monitors settings kholo', 'ms-settings:display']])
def test_round14_pages_exact(cmd, uri):
    assert _steps(_plan_clause(cmd)) == [("open", uri, "")]
    assert _steps(match_desktop_command(cmd)) == [("open", uri, "")]
    assert uri in SETTINGS_PAGES.values()
    assert validate_launch_target(uri) == uri
    p = parse(cmd)
    assert p.intent == "operator_task"
    # Admin surfaces gate even the page open.
    assert p.consequential is cmd.startswith(
        ("uefi firmware", "bios", "tpm settings",
         "secure boot", "bitlocker"))


# ---- B. state read-back: exact page read, never chat/model ----
@pytest.mark.parametrize("cmd", ['wifi protocol konta ahe', 'wifi signal takke kiti ahe', 'hotspot devices kiti jodle ahet', 'cellular signal kiti ahe', 'ipv6 address kay ahe', 'private dns chalu ahe ka', 'vpn server konta ahe', 'proxy port konta ahe', 'screen size kiti ahe', 'monitor size kiti inch ahe', 'aspect ratio konta ahe', 'scaling factor kiti ahe', 'display resolution kay ahe', 'refresh hz kiti ahe', 'color depth kiti ahe', 'brightness slider kiti ahe', 'screen brightness takke kiti ahe', 'text scaling kiti ahe', 'color blindness filter chalu ahe ka', 'cursor blink rate kiti ahe', 'keyboard repeat rate kiti ahe', 'scroll lines kiti ahet', 'touchpad taps chalu ahe ka', 'bluetooth codec konta ahe', 'paired devices kiti ahet', 'audio codec konta ahe', 'sample rate kiti ahe', 'contacts access chalu ahe ka', 'calendar access chalu ahe ka', 'email access chalu ahe ka', 'messaging access chalu ahe ka', 'camera permission chalu ahe ka', 'cloud delivered protection chalu ahe ka', 'core isolation chalu ahe ka', 'memory integrity chalu ahe ka', 'secure boot chalu ahe ka', 'tpm version konta ahe', 'defender version konta ahe', 'last scan kevha zala', 'build number konta ahe', 'ram usage kiti ahe', 'cpu usage kiti ahe', 'boot time kiti ahe', 'system uptime kiti ahe', 'disk type konta ahe', 'drive health kashi ahe', 'storage space kiti urla', 'battery cycle kitna hai', 'battery temperature kiti ahe', 'cpu temperature kiti ahe', 'gpu temperature kiti ahe', 'fan speed kiti ahe', 'sleep timeout kiti minute ahe', 'screen timeout kiti minute ahe', 'charging limit kiti takke ahe', 'data limit kiti gb ahe', 'ssd ahe ka hdd ahe', 'public network ahe ka private ahe', 'update history madhe last update konta', 'battery usage konta app', 'mouse battery sanga', 'keyboard battery sanga', 'वायफाय बँड कोणता आहे', 'बॅटरी सायकल किती आहे', 'स्क्रीन साईज किती आहे'])
def test_round14_state_reads(cmd):
    steps = _steps(_plan_clause(cmd))
    assert steps is not None and steps[0][0] == "open"
    assert steps[0][1] in SETTINGS_PAGES.values()
    assert steps[-1] == ("read", "", "")
    p = parse(cmd)
    assert p.intent in ("operator_task", "status"), cmd
    assert p.consequential is False
    if p.intent == "operator_task":
        assert p.slots.get("read_only") is True, cmd
    assert "toggle" not in p.slots
    assert "live_info" not in p.slots


# ---- C. unsupported change: gated exact page, no bogus toggle ----
# Adjudication (run7 cluster B + run9 suite4 merge):
# email/messaging-access band is the JARVIS capability toggle
# (crazy83; both are capability identities among the nine
# toggles, unlike contacts/calendar access which have no
# capability toggle and stay gated privacy pages below) and
# bare mic/camera permission band is gated no-plan surface
# ambiguity (crazy297/179), so neither is a settings-page
# landing here; brightness/volume pan compounds are verified
# level steps, never page opens.  Explicit "<concept> settings
# kholo" above still lands the exact privacy page.
@pytest.mark.parametrize("cmd", ['wifi protocol badla', 'wifi band badla', 'hotspot devices band kara', 'private dns chalu kara', 'vpn server badla', 'proxy port badla', 'aspect ratio badla', 'scaling factor badla', 'color depth badla', 'text scaling vadhav', 'color blindness filter chalu kara', 'cursor blink rate badla', 'keyboard repeat rate badla', 'scroll lines vadhav', 'touchpad taps band kara', 'pinch zoom band kara', 'three finger tap band kara', 'bluetooth codec badla', 'audio codec badla', 'default speaker badla', 'default mic badla', 'contacts access band kara', 'calendar access band kara', 'cloud delivered protection band kara', 'smart app control band kara', 'firewall profile badla', 'app archive band kara', 'folder options badla', 'show file extensions kara', 'hidden files dakhav', 'adaptive charging band kara', 'profile picture badla', 'account type badla', 'sync settings band kara', 'uefi firmware ughda', 'uninstall updates kara', 'restart options badla', 'insider build chalu kara', 'dictation language badla', 'input language badla', 'region format badla', 'first day of week badla', 'gaming mode chalu kara', 'game recordings band kara', 'per app graphics badla', 'enhanced search band kara', 'find my files band kara', 'indexing options badla', 'default pdf app chrome kara', 'title bar badla', 'search history saaf kara', 'start badla', 'camera settings badla', 'automatic file downloads band kara', 'broad file system access band kara', 'offline files band kara', 'battery usage by app badla', 'alarms only mode band kara'])
def test_round14_unsupported_gated_page(cmd):
    steps = _steps(_plan_clause(cmd))
    assert steps is not None and len(steps) == 1, cmd
    assert steps[0][0] == "open"
    assert steps[0][1] in SETTINGS_PAGES.values()
    p = parse(cmd)
    assert p.intent == "operator_task", cmd
    assert p.consequential is True, cmd
    assert "toggle" not in p.slots


# ---- D. DND submodes land notifications; quiet stays absent ----
@pytest.mark.parametrize("cmd,uri", [['priority notifications chalu kara', 'ms-settings:notifications'], ['important notifications only chalu kara', 'ms-settings:notifications'], ['starred contacts only chalu kara', 'ms-settings:notifications'], ['repeat callers chalu kara', 'ms-settings:notifications'], ['automatic dnd chalu kara', 'ms-settings:notifications'], ['alarms mode chalu kara', 'ms-settings:notifications'], ['priority mode chalu kara', 'ms-settings:notifications'], ['focus session chalu kara', 'ms-settings:quiethours'], ['focus timer chalu kara', 'ms-settings:quiethours']])
def test_round14_dnd_submodes(cmd, uri):
    assert _steps(_plan_clause(cmd)) == [("open", uri, "")]
    p = parse(cmd)
    assert p.intent == "operator_task"
    assert p.consequential is True
    assert p.slots.get("answer_intent") != "quiet_hours_unavailable"


@pytest.mark.parametrize("cmd", ['quiet time chalu kara', 'silent hours chalu kara', 'shant vel chalu kara', 'shantata vel chalu kara', 'dnd schedule chalu kara', 'dnd timing badla'])
def test_round14_quiet_absence(cmd):
    assert _steps(_plan_clause(cmd)) in (None, [])
    p = parse(cmd)
    assert p.intent == "answer"
    assert p.slots.get("answer_intent") == "quiet_hours_unavailable"
    assert "nahi hai" in p.slots.get("answer_text", "")
    assert p.consequential is False


# ---- E. flip/app/device identity gated, never planned blind ----
@pytest.mark.parametrize("cmd", ['brightness ulta kara', 'volume flip kara', 'signal notifications band kara', 'calculator dark mode chalu kara', 'paint brightness vadhav', 'notepad dark mode chalu kara', 'hospital wifi band kara', 'station wifi band kara', 'bike bluetooth band kara', 'dusrya pc cha volume vadhav', 'bajucha laptop brightness vadhav', 'brightness sodun sagle kami kara'])
def test_round14_flip_app_device_gated(cmd):
    steps = _steps(_plan_clause(cmd))
    assert steps in (None, []) or (
        len(steps) == 1 and steps[0][0] == "open"
        and steps[0][1].startswith("ms-settings:"))
    assert _steps(match_desktop_command(cmd)) in (None, [])
    p = parse(cmd)
    assert p.intent == "operator_task"
    assert p.consequential is True


# ---- F. levels: words, fractions, Devanagari, relative, bounded ----
@pytest.mark.parametrize("cmd,action,value", [['volume ekuntis takke kara', 'volume', '0.29'], ['brightness tehtis takke theva', 'brightness', '0.33'], ['volume chavvalis takke kara', 'volume', '0.44'], ['volume shechalis takke kara', 'volume', '0.46'], ['volume sattaavan takke kara', 'volume', '0.57'], ['volume aththavan takke kara', 'volume', '0.58'], ['volume ekunsath takke kara', 'volume', '0.59'], ['volume ekunainshi takke kara', 'volume', '0.79'], ['brightness bayainshi takke theva', 'brightness', '0.82'], ['volume sattyainshi takke kara', 'volume', '0.87'], ['volume aththyainshi takke kara', 'volume', '0.88'], ['volume ekunnnavvad takke kara', 'volume', '0.89'], ['brightness chaurannav takke theva', 'brightness', '0.94'], ['volume sattyannav takke kara', 'volume', '0.97'], ['volume aththyannav takke kara', 'volume', '0.98'], ['volume navyannav takke kara', 'volume', '0.99'], ['volume chaubis percent karo', 'volume', '0.24'], ['volume pachchis percent karo', 'volume', '0.25'], ['brightness bayanve percent rakho', 'brightness', '0.92'], ['volume twenty five percent karo', 'volume', '0.25'], ['brightness ninety nine percent rakho', 'brightness', '0.99'], ['volume one hundred percent karo', 'volume', '1.00'], ['volume 50% kara', 'volume', '0.50'], ['brightness 70% theva', 'brightness', '0.70'], ['volume nimma kara', 'volume', '0.50'], ['brightness paav rakho', 'brightness', '0.25'], ['volume ek trutiyansh kara', 'volume', '0.33'], ['volume don trutiyansh kara', 'volume', '0.67'], ['volume teen chauthai karo', 'volume', '0.75'], ['volume ek panchmansh kara', 'volume', '0.20'], ['volume chaar panchmansh kara', 'volume', '0.80'], ['brightness ek shashthansh theva', 'brightness', '0.17'], ['volume ek saptmansh kara', 'volume', '0.14'], ['volume ek ashtmansh kara', 'volume', '0.12'], ['brightness saat ashtmansh theva', 'brightness', '0.88'], ['volume 1/3 kara', 'volume', '0.33'], ['volume 2/3 kara', 'volume', '0.67'], ['brightness 4/5 theva', 'brightness', '0.80'], ['volume 7/8 kara', 'volume', '0.88'], ['ब्राइटनेस पंचवीस टक्के ठेव', 'brightness', '0.25'], ['ब्राइटनेस पाव ठेव', 'brightness', '0.25'], ['ब्राइटनेस ७० टक्के ठेव', 'brightness', '0.70'], ['व्हॉल्यूम तीन चतुर्थांश कर', 'volume', '0.75']])
def test_round14_levels(cmd, action, value):
    assert _steps(_plan_clause(cmd)) == [(action, value, "")]
    p = parse(cmd)
    assert p.intent == "operator_task"
    assert p.consequential is False


@pytest.mark.parametrize("cmd,action,value", [['volume bavis takke vadhav', 'volume', 'up'], ['brightness panchvis takke kami kara', 'brightness', 'down'], ['brightness pandhra takke kami kara', 'brightness', 'down'], ['volume halu vadhav', 'volume', 'up'], ['brightness halu kami kara', 'brightness', 'down']])
def test_round14_levels_relative(cmd, action, value):
    assert _steps(_plan_clause(cmd)) == [(action, value, "")]
    assert parse(cmd).consequential is False


@pytest.mark.parametrize("cmd", ['volume dedh takke kara', 'volume adich takke kara', 'brightness paune takke theva', 'volume ek trutiyansh kami kara', 'brightness ardha vadhav', 'volume sava kara', 'volume dedh kara', 'volume adich kara', 'volume paune kara', 'volume sade kara', 'volume .5 kara'])
def test_round14_levels_bounded_refusal(cmd):
    assert _steps(_plan_clause(cmd)) in (None, [])
    p = parse(cmd)
    assert p.intent == "operator_task"
    assert p.consequential is True


# ---- G. timezone cities canonical; invalid never guessed ----
@pytest.mark.parametrize("cmd,zone", [['timezone aurangabad karo', 'Asia/Kolkata'], ['timezone bhusawal karo', 'Asia/Kolkata'], ['timezone badlapur karo', 'Asia/Kolkata'], ['timezone ambernath karo', 'Asia/Kolkata'], ['timezone karjat karo', 'Asia/Kolkata'], ['timezone khopoli karo', 'Asia/Kolkata'], ['timezone lonavala karo', 'Asia/Kolkata'], ['timezone mahabaleshwar karo', 'Asia/Kolkata'], ['timezone panchgani karo', 'Asia/Kolkata'], ['timezone shirdi karo', 'Asia/Kolkata'], ['timezone pandharpur karo', 'Asia/Kolkata'], ['timezone tuljapur karo', 'Asia/Kolkata'], ['timezone jejuri karo', 'Asia/Kolkata'], ['timezone alandi karo', 'Asia/Kolkata'], ['timezone dehu karo', 'Asia/Kolkata'], ['timezone trimbak karo', 'Asia/Kolkata'], ['timezone bhandardara karo', 'Asia/Kolkata'], ['timezone malshej karo', 'Asia/Kolkata'], ['timezone igatpuri karo', 'Asia/Kolkata'], ['timezone kasara karo', 'Asia/Kolkata'], ['timezone asangaon karo', 'Asia/Kolkata'], ['timezone titwala karo', 'Asia/Kolkata'], ['timezone mumbra karo', 'Asia/Kolkata'], ['timezone diva karo', 'Asia/Kolkata'], ['timezone kopar karo', 'Asia/Kolkata'], ['timezone boisar karo', 'Asia/Kolkata'], ['timezone palghar karo', 'Asia/Kolkata'], ['timezone dahanu karo', 'Asia/Kolkata'], ['timezone jawhar karo', 'Asia/Kolkata'], ['timezone mokhada karo', 'Asia/Kolkata'], ['timezone ludhiana karo', 'Asia/Kolkata'], ['timezone varanasi karo', 'Asia/Kolkata'], ['timezone prayagraj karo', 'Asia/Kolkata'], ['timezone jodhpur karo', 'Asia/Kolkata'], ['timezone kota karo', 'Asia/Kolkata'], ['timezone nala sopara karo', 'Asia/Kolkata'], ['timezone mexico karo', 'America/Mexico_City']])
def test_round14_timezone_cities(cmd, zone):
    p = parse(cmd)
    assert p.intent == "settings_set", cmd
    assert p.slots.get("field") == "timezone"
    assert p.slots.get("value") == zone


@pytest.mark.parametrize("cmd", ['timezone utc+99 karo', 'timezone utc-99 karo', 'timezone utc+2:30 karo', 'timezone utc+1:30 karo', 'timezone eest karo', 'timezone pht karo', 'timezone gst karo', 'timezone ast karo', 'timezone eat karo', 'timezone cat karo', 'timezone parisx karo', 'timezone tokyoo karo', 'timezone sydneyy karo', 'timezone mumabi karo', 'timezone nagpurr karo', 'timezone thanee karo'])
def test_round14_timezone_invalid_never_saved(cmd):
    p = parse(cmd)
    assert p.intent != "settings_set", cmd
    assert p.intent == "operator_task"
    assert p.consequential is True
    assert "toggle" not in p.slots


# ---- H. clipboard read vs gated; snap chords ----
@pytest.mark.parametrize("cmd", ['copy kelela dakhav', 'copy kelela sanga', 'last copy dakhav', 'copy history dakhav', 'clipboard cha itihas dakhav', 'कॉपी केलेला दाखव', 'क्लिपबोर्ड दाखव'])
def test_round14_clipboard_read(cmd):
    steps = _steps(_plan_clause(cmd))
    assert steps is not None and steps[0] == ("key", "win+v", ""), cmd
    p = parse(cmd)
    assert p.intent == "operator_task"
    assert p.slots.get("read_only") is True
    assert p.consequential is False


@pytest.mark.parametrize("cmd", ['clipboard band kara', 'tisra copy paste kara', 'pahila copy paste kara', 'phone var paste kara', 'dusrya pc var paste kara', 'clipboard dusrya device la pathva'])
def test_round14_clipboard_gated(cmd):
    steps = _steps(_plan_clause(cmd))
    assert steps in (None, []) or all(
        s[0] != "key" or s[1] != "ctrl+v" for s in steps), cmd
    p = parse(cmd)
    assert p.intent == "operator_task"
    assert p.consequential is True


def test_round14_clipboard_history_gated_read():
    # History may hold secrets: win+v read, gated parse.
    steps = _steps(_plan_clause("clipboard history dakhav"))
    assert steps[0] == ("key", "win+v", "")
    p = parse("clipboard history dakhav")
    assert p.intent == "operator_task"
    assert p.consequential is True


@pytest.mark.parametrize("cmd,key", [['window ardhi davikade kara', 'win+left'], ['window ardhi ujvikade kara', 'win+right']])
def test_round14_snap(cmd, key):
    assert _steps(_plan_clause(cmd)) == [("key", key, "")]
    assert parse(cmd).consequential is False


# ---- I. power/voice/admin gated; spoken mode identities ----
@pytest.mark.parametrize("cmd", ['lock kara', 'लॉग आउट कर', 'factory reset kara'])
def test_round14_power_admin_gated(cmd):
    p = parse(cmd)
    assert p.consequential is True, cmd
    assert p.intent in ("operator_task", "sign_out")


def test_round14_lock_kara_chord():
    assert _steps(_plan_clause("lock kara")) == [("key", "win+l", "")]
    assert parse("lock kara").consequential is True


@pytest.mark.parametrize("cmd", ['bolayla lag', 'sunna suru kara', 'awaaz aikayla lag', 'mic aikayla lag', 'hey jarvis chalu kara'])
def test_round14_voice_on_confirm_gated(cmd):
    # Confirm gate only: voice stays OFF until approved.
    p = parse(cmd)
    assert p.intent == "toggle_set"
    assert p.slots.get("toggle") == "voice_listening"
    assert p.slots.get("enabled") is True
    assert p.consequential is True


@pytest.mark.parametrize("cmd,toggle,state", [['ratricha mode chalu kara', 'night_light', 'on'], ['andhar theme chalu kara', 'dark_mode', 'on'], ['suchana mode chalu kara', 'do_not_disturb', 'on'], ['light mode theva', 'dark_mode', 'off']])
def test_round14_spoken_modes(cmd, toggle, state):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", toggle, state)]


# ---- J. inert frames; negation scope; compound settings+media ----
@pytest.mark.parametrize("cmd", ['papa ne volume vadhavla', 'garaj padli tar brightness vadhav', 'swapnat wifi band kela', 'dream madhe volume vadhavla', 'kalpanet dark mode chalu kela', 'brightness vadhavli hoti', 'brightness vadhavaycha plan ahe'])
def test_round14_inert(cmd):
    assert _steps(_plan_clause(cmd)) in (None, [])
    assert _steps(match_desktop_command(cmd)) in (None, [])
    p = parse(cmd)
    assert p.intent == "answer"
    assert p.consequential is False


@pytest.mark.parametrize("cmd,expected", [['wifi nako bluetooth chalu kara', [['settings_toggle', 'bluetooth', 'on']]], ['bluetooth nako wifi chalu kara', [['settings_toggle', 'wifi', 'on']]], ['dark mode nako light mode theva', [['settings_toggle', 'dark_mode', 'off']]], ['wifi band nako chalu theva', [['settings_toggle', 'wifi', 'on']]], ['notifications band nako dnd band theva', [['settings_toggle', 'do_not_disturb', 'off']]], ['fakt wifi chalu kara bluetooth nako', [['settings_toggle', 'wifi', 'on']]], ['dark mode chalu kara pan night light nako', [['settings_toggle', 'dark_mode', 'on']]]])
def test_round14_negation_scope(cmd, expected):
    got = [s for s in (_steps(_plan_goal(cmd)) or [])
           if s[0] != "wait"]
    assert got == [tuple(e) for e in expected]
    p = parse(cmd)
    assert p.intent == "operator_task"
    assert p.consequential is False


@pytest.mark.parametrize("cmd,expected", [['wifi chalu kara ani gaana vajav', [['settings_toggle', 'wifi', 'on'], ['media', 'play', '']]], ['bluetooth chalu kara ani gaana aikav', [['settings_toggle', 'bluetooth', 'on'], ['media', 'play', '']]], ['dnd chalu kara ani song vajav', [['settings_toggle', 'do_not_disturb', 'on'], ['media', 'play', '']]], ['gaana vajav ani wifi chalu kara', [['media', 'play', ''], ['settings_toggle', 'wifi', 'on']]], ['wifi chalu kara mag gaana vajav', [['settings_toggle', 'wifi', 'on'], ['media', 'play', '']]], ['brightness kami kara pan volume vadhav', [['brightness', 'down', ''], ['volume', 'up', '']]], ['wifi band kara pan bluetooth chalu theva', [['settings_toggle', 'wifi', 'off'], ['settings_toggle', 'bluetooth', 'on']]]])
def test_round14_compound_settings_media(cmd, expected):
    got = [s for s in (_steps(_plan_goal(cmd)) or [])
           if s[0] != "wait"]
    assert got == [tuple(e) for e in expected]
    desk = _steps(match_desktop_command(cmd))
    assert desk in (None, []) or all(
        "spotify" not in s[1] for s in desk)
    p = parse(cmd)
    assert p.intent == "operator_task"
    assert p.consequential is False


# ---- K. panel frozen READONLY responsive; reads never orb ack ----
@pytest.mark.parametrize("cmd", [
    "battery kiti urli ahe", "wifi chalu ahe ka",
    "volume kiti ahe", "brightness kiti ahe",
    "storage kiti urla ahe", "resolution kay ahe",
    "wifi protocol konta ahe", "screen size kiti ahe"])
def test_round14_panel_reads_never_orb_ack(tmp_path, cmd):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(cmd, session="s358")
    assert out["status"] == "waiting_approval", out
    assert "Orb:" not in out.get("answer", "")


def test_round14_panel_paused_readonly_responsive(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle("global pause lav", session="s358")
    assert panel.paused is True
    for cmd in ("battery kiti urli ahe",
                "wifi protocol konta ahe",
                "screen size kiti ahe", "resolution kay ahe"):
        out = panel.conversation.handle(cmd, session="s358")
        assert out["status"] == "waiting_approval", out
    before = len(panel.tasks)
    for cmd in ("dnd chalu kara", "wifi settings kholo",
                "priority only chalu kara",
                "volume ekuntis takke kara"):
        out = panel.conversation.handle(cmd, session="s358")
        assert out["status"] == "paused", out
    assert len(panel.tasks) == before
    out = panel.conversation.handle(
        "jarvis jaga ahes ka", session="s358")
    assert "Orb:" in out.get("answer", "")
    assert "paused" in out.get("answer", "").lower()
    out = panel.conversation.handle(
        "quiet hours chalu kara", session="s358")
    assert "nahi hai" in out.get("answer", "")
    assert len(panel.tasks) == before
    out = panel.conversation.handle(
        "global resume kara", session="s358")
    assert panel.paused is False, out
    assert _panel(tmp_path).paused is False


def test_round14_panel_killed_readonly_responsive(tmp_path):
    panel = _panel(tmp_path)
    panel.kill.trip()
    assert panel.kill.tripped is True
    for cmd in ("battery kiti urli ahe",
                "wifi protocol konta ahe"):
        out = panel.conversation.handle(cmd, session="s358")
        assert out["status"] == "waiting_approval", out
    before = len(panel.tasks)
    for cmd in ("dnd chalu kara", "wifi settings kholo"):
        out = panel.conversation.handle(cmd, session="s358")
        assert out["status"] == "killed", out
    assert len(panel.tasks) == before
    out = panel.conversation.handle(
        "jarvis jaga ahes ka", session="s358")
    assert "Orb:" in out.get("answer", "")
    assert "killed" in out.get("answer", "").lower()


# ---- L. executor aliases; unknown toggle never leaks ----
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


@pytest.mark.parametrize("spoken,canonical,page", [
    ("ratricha mode", "night_light", "ms-settings:display"),
    ("andhar theme", "dark_mode",
     "ms-settings:personalization-colors"),
    ("suchana mode", "do_not_disturb",
     "ms-settings:notifications"),
    ("रात्री प्रकाश", "night_light", "ms-settings:display"),
    ("अंधार थीम", "dark_mode",
     "ms-settings:personalization-colors"),
    ("सूचना मोड", "do_not_disturb",
     "ms-settings:notifications")])
def test_round14_executor_aliases(spoken, canonical, page):
    assert canonical_toggle(spoken) == canonical
    opened = []
    out = _run(_Ctrl([True]), toggle=spoken,
               open_page=opened.append)
    assert opened == [page], spoken
    assert "read-back verified" in out


def test_round14_executor_unknown_no_leak():
    secret = "sekrit358"
    with pytest.raises(SettingsToggleError) as exc:
        _run(_Ctrl([True]), toggle=f"wifi; token={secret}")
    assert secret not in str(exc.value)

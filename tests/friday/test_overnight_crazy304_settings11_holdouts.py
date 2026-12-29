"""Overnight crazy304 holdouts: settings round11.

Unseen shapes probed at base 2081bc94 with fakes/tmp only:
round11 pages (update-pause/restart/active-hours/metered,
device/driver-installation, app-aliases/default-terminal,
lock-widgets, theme-colors, pointer-size/trails/precision,
touchpad-scrolling/pinch, pen-button/pressure, ink,
voice-input, speaker/headphone-properties, equalizer,
orientation/rotation, battery-percentage/icon, cleanup,
pairing/paired, printer-queue/scanner/fax, wifi/ethernet
properties, ipv4/ipv6, hotspot-band, vpn-connection,
roaming, camera-roll, diagnostic-data, inking-typing,
narrator-voice/speed, captions-style, text-cursor-indicator,
sandbox/hypervisor/virtualization, insider/preview,
recommended-troubleshooters, activation-key, account-sync,
input-language, search-indexing, presence, fingerprint/
face/pin-sign-in, taskbar-icons, notification-center,
news/weather-widgets, virtual-desktop, gpu-scheduling,
emoji-panel, location-tracking, dnd) planned nothing;
Devanagari privacy/airplane/night/dark/focus/apps/device/
user/password/game-mode/captions/magnifier/narrator/
keyboard missed and dakhavna/kholo-zara/par-le-jao/
me-le-chalo frames missed. Status wifi-network/frequency,
ethernet-speed, storage-rikama, c-drive, cpu, build/device/
pc-name, serial, ipv4/subnet/gateway/dns-server, mic-volume,
speaker, language/layout, update/restart-pending, defender/
firewall/antivirus/bitlocker/mic-permission, Hindi signal/
battery and Devanagari storage answered chat or queued
consequential, never read on the exact page; dnd status
collapsed into quiet-hours absence (DND toggle is distinct:
notifications page, quiet hours is the reminder feature
JARVIS does not have). Bare toggle/ulta/switch/flip/
badlun/je-ahe-te was ungated or clarified; firefox volume
flipped system volume on desktop, fridge/modem/camera/
office/cafe/hotel/train wifi and Devanagari chrome dark
were ungated. Unsupported refresh/resolution/scale values,
mouse/pointer speed, cursor/text/font/captions size (size
motha claimed the shopping-payments toggle!), magnifier/
narrator/warmth, auto-hdr, gpu-scheduling (claimed the
proactive toggle!), game-bar/recording, filter/toggle-keys,
bitlocker/device-encryption, dynamic-lock, suggested/
autoplay/metered/proxy, password/profile-private, history-
saaf, advertising/tracking/tailored/speech/inking,
autocorrect/spellcheck/emoji/typing-insights, keyboard-
layout, pen-button, scroll-ulta, taskbar/tray-icons,
notification-center, quick-settings, start-layout/pinned/
recommended, lock-widgets, wallpaper/theme/accent,
timeout/lid/power-button, smart-charging had no exact-page
gated landing. Levels aththyanav, Devanagari shambhar/
pachahattar/chhiyahattar/panchyahattar, halka-ujad/andhar,
awaz-halka, paach-takke and 5-percent relative missed;
duppat (double of an unknown current level) must refuse
bounded, never plan a guessed level. Timezone round11
cities, Devanagari kolkata/delhi frames and utc+8:45/
utc-3:30/utc+12:45/utc-9:30/utc+10:30 offsets missed.
Clipboard shevatche/copy-kelele/win-v/photo-text-rikama
and Devanagari twins answered chat; dusrya-pc share was
ungated. Snap ujvikade/khali/lahani/purna/ardhi, dusrya-
monitor planner, saglya-windows-lapva/khali, show-desktop
(fake app open!), Devanagari var/khali and Hindi daayein/
upar desktop missed. Voice aikayala/bolayala/awaaz-aik/
bol-aik/sunna and Devanagari aik missed, aikne-band was
not voice-off. Admin mhanun/port/hosts fake-opened;
registry-badla, windows/optional-feature, sandbox-install
and advanced-startup were ungated. Inert video/chat-
madhe, vadhavla/keli-hoti past, nantar/sandhyakali future,
ghari-alo conditional, band-karna-tha/badhana-par-abhi-
nahi/band-karna-hai-kal and Devanagari karnaar-nahi/
vadhvaycha-nahi queued as operator work. Panel: global-
pause queued as operator work instead of pausing durably,
jarvis-status-kay-ahe/status-kay-ahe/tu-chalu-ahes-ka
went to a model instead of the read-only status lane
(also while paused/killed: frozen gate keeps READONLY
lanes responsive, settings work stays blocked, kill reset
is confirm-gated, global pause is durable across restart).
Executor Devanagari airplane/focus/night/dnd aliases
refused. Voice OFF, T21 gated. No PC/sends/quota.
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


def _panel(tmp_path, name="Asha304"):
    from friday.api.routes.panel import PanelState
    return PanelState(profile=Profile(user_name=name),
                      store=ProfileStore(tmp_path))


# ---- A. round11 pages: exact landing, never fake multi-open -
@pytest.mark.parametrize("cmd,uri", [
    ("windows update pause settings kholo",
     "ms-settings:windowsupdate"),
    ("update restart settings kholo",
     "ms-settings:windowsupdate"),
    ("restart options settings kholo",
     "ms-settings:windowsupdate"),
    ("active hours settings kholo",
     "ms-settings:windowsupdate"),
    ("update notifications settings kholo",
     "ms-settings:windowsupdate"),
    ("metered updates settings kholo",
     "ms-settings:windowsupdate"),
    ("delivery optimization download settings kholo",
     "ms-settings:delivery-optimization"),
    ("device installation settings kholo",
     "ms-settings:bluetooth"),
    ("driver installation settings kholo",
     "ms-settings:windowsupdate"),
    ("app execution settings kholo",
     "ms-settings:appsfeatures"),
    ("app aliases settings kholo", "ms-settings:appsfeatures"),
    ("default terminal settings kholo",
     "ms-settings:developers"),
    ("terminal settings kholo", "ms-settings:developers"),
    ("console settings kholo", "ms-settings:developers"),
    ("startup delay settings kholo",
     "ms-settings:startupapps"),
    ("lock screen widgets settings kholo",
     "ms-settings:personalization-lock"),
    ("lock screen notifications settings kholo",
     "ms-settings:personalization-lock"),
    ("desktop wallpaper settings kholo",
     "ms-settings:personalization-background"),
    ("theme colors settings kholo",
     "ms-settings:personalization-colors"),
    ("dark theme settings kholo",
     "ms-settings:personalization-colors"),
    ("light theme settings kholo",
     "ms-settings:personalization-colors"),
    ("mouse pointer size settings kholo",
     "ms-settings:easeofaccess-mousepointer"),
    ("pointer trails settings kholo",
     "ms-settings:mousetouchpad"),
    ("mouse precision settings kholo",
     "ms-settings:mousetouchpad"),
    ("touchpad scrolling settings kholo",
     "ms-settings:devices-touchpad"),
    ("touchpad pinch settings kholo",
     "ms-settings:devices-touchpad"),
    ("pen button settings kholo", "ms-settings:pen"),
    ("pen pressure settings kholo", "ms-settings:pen"),
    ("ink settings kholo", "ms-settings:pen"),
    ("handwriting panel settings kholo", "ms-settings:pen"),
    ("voice input settings kholo", "ms-settings:speech"),
    ("speaker properties settings kholo",
     "ms-settings:sound"),
    ("headphone properties settings kholo",
     "ms-settings:sound"),
    ("equalizer settings kholo", "ms-settings:sound"),
    ("display orientation settings kholo",
     "ms-settings:display"),
    ("display rotation settings kholo",
     "ms-settings:display"),
    ("brightness schedule settings kholo",
     "ms-settings:display"),
    ("battery percentage settings kholo",
     "ms-settings:batterysaver"),
    ("battery icon settings kholo",
     "ms-settings:batterysaver"),
    ("storage cleanup settings kholo",
     "ms-settings:storagesense"),
    ("temporary files cleanup settings kholo",
     "ms-settings:storagesense"),
    ("bluetooth pairing settings kholo",
     "ms-settings:bluetooth"),
    ("paired devices settings kholo",
     "ms-settings:bluetooth"),
    ("printer queue settings kholo", "ms-settings:printers"),
    ("scanner settings kholo", "ms-settings:printers"),
    ("fax settings kholo", "ms-settings:printers"),
    ("wifi properties settings kholo",
     "ms-settings:network-wifi"),
    ("ethernet properties settings kholo",
     "ms-settings:network-ethernet"),
    ("ipv4 settings kholo", "ms-settings:network"),
    ("ipv6 settings kholo", "ms-settings:network"),
    ("hotspot band settings kholo",
     "ms-settings:network-mobilehotspot"),
    ("vpn connection settings kholo",
     "ms-settings:network-vpn"),
    ("cellular roaming settings kholo",
     "ms-settings:network-cellular"),
    ("data roaming settings kholo",
     "ms-settings:network-cellular"),
    ("camera roll settings kholo", "ms-settings:camera"),
    ("diagnostic data settings kholo",
     "ms-settings:privacy-feedback"),
    ("inking typing settings kholo",
     "ms-settings:privacy-speechtyping"),
    ("narrator voice settings kholo",
     "ms-settings:easeofaccess-narrator"),
    ("narrator speed settings kholo",
     "ms-settings:easeofaccess-narrator"),
    ("captions style settings kholo",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("text cursor indicator settings kholo",
     "ms-settings:easeofaccess-textcursor"),
    ("sandbox settings kholo", "ms-settings:optionalfeatures"),
    ("hypervisor settings kholo",
     "ms-settings:optionalfeatures"),
    ("virtualization settings kholo",
     "ms-settings:optionalfeatures"),
    ("insider settings kholo", "ms-settings:windowsinsider"),
    ("preview builds settings kholo",
     "ms-settings:windowsinsider"),
    ("recommended troubleshooters settings kholo",
     "ms-settings:troubleshoot"),
    ("activation key settings kholo",
     "ms-settings:activation"),
    ("account sync settings kholo", "ms-settings:sync"),
    ("input language settings kholo",
     "ms-settings:regionlanguage"),
    ("search indexing settings kholo", "ms-settings:search"),
    ("presence settings kholo", "ms-settings:privacy"),
    ("fingerprint sign in settings kholo",
     "ms-settings:signinoptions"),
    ("face sign in settings kholo",
     "ms-settings:signinoptions"),
    ("pin sign in settings kholo",
     "ms-settings:signinoptions"),
    ("taskbar icons settings kholo", "ms-settings:taskbar"),
    ("notification center settings kholo",
     "ms-settings:notifications"),
    ("news widgets settings kholo", "ms-settings:taskbar"),
    ("weather widget settings kholo", "ms-settings:taskbar"),
    ("virtual desktop settings kholo",
     "ms-settings:multitasking"),
    ("gpu scheduling settings kholo",
     "ms-settings:display-advancedgraphics"),
    ("emoji panel settings kholo", "ms-settings:typing"),
    ("location tracking settings kholo",
     "ms-settings:privacy-location"),
    ("dnd settings kholo", "ms-settings:notifications"),
    ("quiet hours settings kholo", "ms-settings:quiethours"),
    ("प्रायव्हसी सेटिंग्ज उघडा", "ms-settings:privacy"),
    ("एअरप्लेन मोड सेटिंग्ज उघडा",
     "ms-settings:network-airplanemode"),
    ("नाईट लाईट सेटिंग्ज उघडा", "ms-settings:nightlight"),
    ("डार्क मोड सेटिंग्ज उघडा",
     "ms-settings:personalization-colors"),
    ("फोकस सेटिंग्ज उघडा", "ms-settings:quiethours"),
    ("अॅप्स सेटिंग्ज उघडा", "ms-settings:appsfeatures"),
    ("डिव्हाइस सेटिंग्ज उघडा", "ms-settings:bluetooth"),
    ("युजर सेटिंग्ज उघडा", "ms-settings:otherusers"),
    ("पासवर्ड सेटिंग्ज उघडा", "ms-settings:signinoptions"),
    ("गेम मोड सेटिंग्ज उघडा", "ms-settings:gaming-gamemode"),
    ("कॅप्शन्स सेटिंग्ज उघडा",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("मॅग्निफायर सेटिंग्ज उघडा",
     "ms-settings:easeofaccess-magnifier"),
    ("नरेटर सेटिंग्ज उघडा",
     "ms-settings:easeofaccess-narrator"),
    ("कीबोर्ड सेटिंग्ज उघडा", "ms-settings:typing"),
])
def test_settings_pages_round11_exact(cmd, uri):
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
    ("wifi settings dakhavna", "ms-settings:network-wifi"),
    ("wifi settings kholo zara", "ms-settings:network-wifi"),
    ("wifi settings par le jao", "ms-settings:network-wifi"),
    ("wifi settings me le chalo",
     "ms-settings:network-wifi"),
    ("wifi settings madhe gheun chal",
     "ms-settings:network-wifi"),
    ("वायफाय सेटिंग्ज दाखवना", "ms-settings:network-wifi"),
])
def test_page_frames_round11_exact(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    assert parse(cmd).consequential is False, cmd


# ---- B. state read-back: exact page read, never claimed -----
@pytest.mark.parametrize("cmd,uri", [
    ("wifi konta network la jodle ahe",
     "ms-settings:network-wifi"),
    ("wifi frequency kiti ahe", "ms-settings:network-wifi"),
    ("ethernet speed kiti ahe",
     "ms-settings:network-ethernet"),
    ("storage kiti rikama ahe", "ms-settings:storagesense"),
    ("c drive kiti bharla ahe", "ms-settings:storagesense"),
    ("cpu konta ahe", "ms-settings:about"),
    ("build number kay ahe", "ms-settings:about"),
    ("device name kay ahe", "ms-settings:about"),
    ("pc name kay ahe", "ms-settings:about"),
    ("serial number kay ahe", "ms-settings:about"),
    ("ipv4 kay ahe", "ms-settings:network-status"),
    ("subnet mask kay ahe", "ms-settings:network-status"),
    ("default gateway kay ahe", "ms-settings:network-status"),
    ("dns server konta ahe", "ms-settings:network-status"),
    ("mic volume kiti ahe", "ms-settings:sound"),
    ("speaker konta ahe", "ms-settings:sound"),
    ("language konta ahe", "ms-settings:regionlanguage"),
    ("keyboard layout konta ahe",
     "ms-settings:regionlanguage"),
    ("update pending ahe ka", "ms-settings:windowsupdate"),
    ("restart pending ahe ka", "ms-settings:windowsupdate"),
    ("defender chalu ahe ka", "ms-settings:windowsdefender"),
    ("firewall chalu ahe ka", "ms-settings:windowsdefender"),
    ("antivirus konta ahe", "ms-settings:windowsdefender"),
    ("bitlocker chalu ahe ka", "ms-settings:deviceencryption"),
    ("mic permission chalu ahe ka",
     "ms-settings:privacy-microphone"),
    ("dnd chalu ahe ka", "ms-settings:notifications"),
    ("wifi kitne signal hai", "ms-settings:network-wifi"),
    ("battery kitni bachi hai", "ms-settings:batterysaver"),
    ("स्टोरेज किती रिकामा आहे", "ms-settings:storagesense"),
    ("डीएनडी चालू आहे का", "ms-settings:notifications"),
])
def test_state_question_round11_reads_exact(cmd, uri):
    steps = _steps(_plan_clause(cmd))
    assert steps == [("open", uri, ""), ("read", "", "")] or \
        steps == [("open", uri, "")], (cmd, steps)
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd
    assert p.slots.get("read_only") is True, (cmd, p.slots)


def test_dnd_distinct_from_quiet_hours_round11():
    # DND is the Windows notifications toggle; quiet hours
    # is the reminder-suppression feature JARVIS does not
    # have. Neither may collapse into the other.
    p = parse("quiet hours chalu kara")
    assert p.intent == "answer", p.slots
    assert p.slots.get("answer_intent") == \
        "quiet_hours_unavailable", p.slots
    assert _steps(_plan_clause("dnd chalu kara")) == [
        ("settings_toggle", "do_not_disturb", "on")]
    assert _steps(_plan_clause("dnd band kara")) == [
        ("settings_toggle", "do_not_disturb", "off")]


# ---- C. bare flip / app-device identity gated ----------------
@pytest.mark.parametrize("cmd", [
    "wifi toggle kara", "bluetooth toggle kara",
    "dark mode toggle kara", "night light toggle kara",
    "airplane mode toggle kara", "dnd toggle kara",
    "wifi ulta kara", "bluetooth ulta kara",
    "wifi switch kara", "wifi flip kara",
    "wifi badlun taka", "wifi je ahe te badla",
    "वायफाय टॉगल कर", "ब्लूटूथ उलट कर",
    "chrome madhe dark mode chalu kara",
    "firefox volume vadhav", "spotify volume vadhav",
    "teams mic band kara", "zoom camera band kara",
    "whatsapp notifications band kara",
    "telegram dark mode chalu kara",
    "instagram notifications band kara",
    "youtube volume vadhav", "tv cha volume vadhav",
    "fridge cha wifi band kara", "router cha wifi band kara",
    "modem cha wifi band kara", "printer cha wifi band kara",
    "camera cha wifi band kara",
    "baba chya phone cha wifi band kara",
    "office cha wifi band kara", "cafe cha wifi band kara",
    "hotel cha wifi band kara", "train cha wifi band kara",
    "क्रोममध्ये डार्क मोड चालू कर",
])
def test_flip_and_app_device_round11_gated(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", (cmd, p.slots)
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("settings_toggle", "volume",
                      "brightness")
            for a, _t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd,uri", [
    ("refresh rate 144 kara", "ms-settings:display-advanced"),
    ("resolution 1920 kara", "ms-settings:display"),
    ("display scale 125 kara", "ms-settings:display"),
    ("mouse speed vadhav", "ms-settings:mousetouchpad"),
    ("pointer speed vadhav", "ms-settings:mousetouchpad"),
    ("cursor size motha kara",
     "ms-settings:easeofaccess-mousepointer"),
    ("text size motha kara",
     "ms-settings:easeofaccess-display"),
    ("font size motha kara", "ms-settings:fonts"),
    ("magnifier zoom vadhav",
     "ms-settings:easeofaccess-magnifier"),
    ("narrator speed vadhav",
     "ms-settings:easeofaccess-narrator"),
    ("captions size motha kara",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("night light warmth vadhav", "ms-settings:nightlight"),
    ("auto hdr chalu kara",
     "ms-settings:display-advancedgraphics"),
    ("gpu scheduling chalu kara",
     "ms-settings:display-advancedgraphics"),
    ("game bar band kara", "ms-settings:gaming-gamebar"),
    ("background recording band kara",
     "ms-settings:gaming-gamedvr"),
    ("filter keys chalu kara",
     "ms-settings:easeofaccess-keyboard"),
    ("toggle keys chalu kara",
     "ms-settings:easeofaccess-keyboard"),
    ("bitlocker chalu kara", "ms-settings:deviceencryption"),
    ("device encryption chalu kara",
     "ms-settings:deviceencryption"),
    ("dynamic lock chalu kara",
     "ms-settings:signinoptions-dynamiclock"),
    ("suggested actions band kara", "ms-settings:clipboard"),
    ("autoplay band kara", "ms-settings:autoplay"),
    ("metered connection chalu kara", "ms-settings:datausage"),
    ("proxy chalu kara", "ms-settings:network-proxy"),
    ("hotspot password badla",
     "ms-settings:network-mobilehotspot"),
    ("wifi password badla", "ms-settings:network-wifi"),
    ("network profile private kara",
     "ms-settings:network-status"),
    ("location history saaf kara",
     "ms-settings:privacy-location"),
    ("activity history saaf kara",
     "ms-settings:privacy-activityhistory"),
    ("advertising id band kara", "ms-settings:privacy-general"),
    ("app launch tracking band kara",
     "ms-settings:privacy-general"),
    ("tailored experiences band kara",
     "ms-settings:privacy-general"),
    ("speech privacy band kara", "ms-settings:privacy-speech"),
    ("inking typing band kara",
     "ms-settings:privacy-speechtyping"),
    ("autocorrect band kara", "ms-settings:typing"),
    ("spellcheck band kara", "ms-settings:typing"),
    ("emoji suggestions band kara", "ms-settings:typing"),
    ("typing insights band kara", "ms-settings:typing"),
    ("hardware keyboard layout badla",
     "ms-settings:regionlanguage"),
    ("pen button badla", "ms-settings:pen"),
    ("touchpad scrolling ulta kara",
     "ms-settings:devices-touchpad"),
    ("mouse scroll ulta kara", "ms-settings:mousetouchpad"),
    ("taskbar icons lapva", "ms-settings:taskbar"),
    ("system tray icons lapva", "ms-settings:taskbar"),
    ("notification center band kara",
     "ms-settings:notifications"),
    ("quick settings badla", "ms-settings:notifications"),
    ("start menu layout badla",
     "ms-settings:personalization-start"),
    ("pinned apps badla",
     "ms-settings:personalization-start"),
    ("recommended apps band kara",
     "ms-settings:personalization-start"),
    ("lock screen widgets band kara",
     "ms-settings:personalization-lock"),
    ("desktop wallpaper badla",
     "ms-settings:personalization-background"),
    ("theme badla", "ms-settings:themes"),
    ("accent color nila kara",
     "ms-settings:personalization-colors"),
    ("screensaver timeout badla", "ms-settings:themes"),
    ("sleep timeout badla", "ms-settings:powersleep"),
    ("screen timeout badla", "ms-settings:powersleep"),
    ("lid close action badla", "ms-settings:powersleep"),
    ("power button action badla", "ms-settings:powersleep"),
    ("smart charging chalu kara", "ms-settings:batterysaver"),
])
def test_unsupported_toggle_round11_gated(cmd, uri):
    assert _steps(_plan_clause(cmd)) == [("open", uri, "")], cmd
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", (cmd, p.slots)


# ---- D. brightness / volume levels and relative --------------
@pytest.mark.parametrize("cmd,action,target", [
    ("volume aththyanav takke kara", "volume", "0.98"),
    ("brightness aththyanav takke theva",
     "brightness", "0.98"),
    ("प्रकाश शंभर टक्के ठेवा", "brightness", "1.00"),
    ("आवाज शंभर टक्के कर", "volume", "1.00"),
    ("आवाज पचहत्तर प्रतिशत रखो", "volume", "0.75"),
    ("आवाज छियत्तर प्रतिशत रखो", "volume", "0.76"),
    ("प्रकाश पंच्याहत्तर टक्के ठेवा", "brightness", "0.75"),
    ("screen halka ujad kara", "brightness", "up"),
    ("screen halka andhar kara", "brightness", "down"),
    ("awaz halka vadhav", "volume", "up"),
    ("awaz halka kami kara", "volume", "down"),
    ("brightness paach takke kami kara",
     "brightness", "down"),
    ("volume paach takke vadhav", "volume", "up"),
    ("brightness 5% vadhav", "brightness", "up"),
    ("volume 5% kami kara", "volume", "down"),
    ("brightness 0 takke theva", "brightness", "0.00"),
    ("volume 100 takke kara", "volume", "1.00"),
])
def test_level_round11_planner(cmd, action, target):
    assert _steps(_plan_clause(cmd)) == [
        (action, target, "")], cmd


@pytest.mark.parametrize("cmd", [
    "brightness duppat kara", "volume duppat kara",
    "brightness 33.5 takke theva", "volume 33.5 takke kara",
    "brightness 100.5 takke theva", "volume -1 takke kara",
    "brightness 1000 takke theva", "volume ek hajar takke kara",
])
def test_level_bounded_round11_never_planned(cmd):
    # Double of an unknown current level and out-of-range /
    # decimal levels refuse bounded: no guessed plan.
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert parse(cmd).consequential is True, cmd


# ---- E. timezone identity: cities, offsets, invalid ----------
@pytest.mark.parametrize("cmd,value", [
    ("timezone guwahati karo", "Asia/Kolkata"),
    ("timezone patna karo", "Asia/Kolkata"),
    ("timezone bhopal karo", "Asia/Kolkata"),
    ("timezone vadodara karo", "Asia/Kolkata"),
    ("timezone rajkot karo", "Asia/Kolkata"),
    ("timezone coimbatore karo", "Asia/Kolkata"),
    ("timezone thiruvananthapuram karo", "Asia/Kolkata"),
    ("timezone mysuru karo", "Asia/Kolkata"),
    ("timezone visakhapatnam karo", "Asia/Kolkata"),
    ("timezone raipur karo", "Asia/Kolkata"),
    ("timezone ranchi karo", "Asia/Kolkata"),
    ("timezone bhubaneswar karo", "Asia/Kolkata"),
    ("timezone dehradun karo", "Asia/Kolkata"),
    ("timezone shimla karo", "Asia/Kolkata"),
    ("timezone chandigarh karo", "Asia/Kolkata"),
    ("timezone amritsar karo", "Asia/Kolkata"),
    ("timezone kanpur karo", "Asia/Kolkata"),
    ("timezone nashik karo", "Asia/Kolkata"),
    ("timezone kolhapur karo", "Asia/Kolkata"),
    ("timezone satara karo", "Asia/Kolkata"),
    ("timezone male karo", "Indian/Maldives"),
    ("timezone thimphu karo", "Asia/Thimphu"),
    ("timezone ulaanbaatar karo", "Asia/Ulaanbaatar"),
    ("timezone pyongyang karo", "Asia/Pyongyang"),
    ("timezone magadan karo", "Asia/Magadan"),
    ("timezone yakutsk karo", "Asia/Yakutsk"),
    ("timezone krasnoyarsk karo", "Asia/Krasnoyarsk"),
    ("timezone yekaterinburg karo", "Asia/Yekaterinburg"),
    ("timezone minsk karo", "Europe/Minsk"),
    ("timezone riga karo", "Europe/Riga"),
    ("timezone tallinn karo", "Europe/Tallinn"),
    ("timezone vilnius karo", "Europe/Vilnius"),
    ("timezone bucharest karo", "Europe/Bucharest"),
    ("timezone sofia karo", "Europe/Sofia"),
    ("timezone zagreb karo", "Europe/Zagreb"),
    ("timezone belgrade karo", "Europe/Belgrade"),
    ("timezone bratislava karo", "Europe/Bratislava"),
    ("timezone budapest karo", "Europe/Budapest"),
    ("timezone luxembourg karo", "Europe/Luxembourg"),
    ("timezone nicosia karo", "Asia/Nicosia"),
    ("timezone valletta karo", "Europe/Malta"),
    ("timezone gibraltar karo", "Europe/Gibraltar"),
    ("timezone cape town karo", "Africa/Johannesburg"),
    ("timezone durban karo", "Africa/Johannesburg"),
    ("timezone maputo karo", "Africa/Maputo"),
    ("timezone harare karo", "Africa/Harare"),
    ("timezone lusaka karo", "Africa/Lusaka"),
    ("timezone dar es salaam karo", "Africa/Dar_es_Salaam"),
    ("timezone kampala karo", "Africa/Kampala"),
    ("timezone kigali karo", "Africa/Kigali"),
    ("timezone khartoum karo", "Africa/Khartoum"),
    ("timezone tripoli karo", "Africa/Tripoli"),
    ("timezone rabat karo", "Africa/Casablanca"),
    ("timezone dakar karo", "Africa/Dakar"),
    ("timezone abidjan karo", "Africa/Abidjan"),
    ("timezone luanda karo", "Africa/Luanda"),
    ("timezone kinshasa karo", "Africa/Kinshasa"),
    ("timezone antananarivo karo", "Indian/Antananarivo"),
    ("timezone port louis karo", "Indian/Mauritius"),
    ("timezone juneau karo", "America/Juneau"),
    ("timezone edmonton karo", "America/Edmonton"),
    ("timezone calgary karo", "America/Edmonton"),
    ("timezone winnipeg karo", "America/Winnipeg"),
    ("timezone halifax karo", "America/Halifax"),
    ("timezone st johns karo", "America/St_Johns"),
    ("timezone regina karo", "America/Regina"),
    ("timezone whitehorse karo", "America/Whitehorse"),
    ("timezone havana karo", "America/Havana"),
    ("timezone kingston karo", "America/Jamaica"),
    ("timezone santo domingo karo", "America/Santo_Domingo"),
    ("timezone san juan karo", "America/Puerto_Rico"),
    ("timezone panama karo", "America/Panama"),
    ("timezone guatemala karo", "America/Guatemala"),
    ("timezone managua karo", "America/Managua"),
    ("timezone san salvador karo", "America/El_Salvador"),
    ("timezone san jose karo", "America/Costa_Rica"),
    ("timezone caracas karo", "America/Caracas"),
    ("timezone la paz karo", "America/La_Paz"),
    ("timezone asuncion karo", "America/Asuncion"),
    ("timezone montevideo karo", "America/Montevideo"),
    ("timezone quito karo", "America/Guayaquil"),
    ("timezone georgetown karo", "America/Guyana"),
    ("timezone fortaleza karo", "America/Fortaleza"),
    ("timezone recife karo", "America/Recife"),
    ("timezone brasilia karo", "America/Sao_Paulo"),
    ("timezone manaus karo", "America/Manaus"),
    ("timezone suva karo", "Pacific/Fiji"),
    ("timezone port moresby karo", "Pacific/Port_Moresby"),
    ("timezone noumea karo", "Pacific/Noumea"),
    ("timezone honiara karo", "Pacific/Guadalcanal"),
    ("timezone apia karo", "Pacific/Apia"),
    ("timezone tarawa karo", "Pacific/Tarawa"),
    ("timezone kiritimati karo", "Pacific/Kiritimati"),
    ("timezone eucla karo", "Australia/Eucla"),
    ("timezone alice springs karo", "Australia/Darwin"),
    ("timezone utc+8:45 karo", "Australia/Eucla"),
    ("timezone utc-3:30 karo", "America/St_Johns"),
    ("timezone utc+12:45 karo", "Pacific/Chatham"),
    ("timezone utc-9:30 karo", "Pacific/Marquesas"),
    ("timezone utc+10:30 karo", "Australia/Lord_Howe"),
    ("timezone utc 8 45 karo", "Australia/Eucla"),
    ("टाइमझोन कोलकाता कर", "Asia/Kolkata"),
    ("वेळ क्षेत्र दिल्ली ठेवा", "Asia/Kolkata"),
    ("समय क्षेत्र दिल्ली रखो", "Asia/Kolkata"),
])
def test_timezone_round11_canonical(cmd, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots.get("field") == "timezone", (cmd, p.slots)
    assert p.slots.get("value") == value, (cmd, p.slots)


@pytest.mark.parametrize("cmd", [
    "timezone kolkataa karo", "timezone mumbaai karo",
    "timezone utc+5:31 karo", "timezone utc+8:46 karo",
    "timezone utc-3:31 karo", "timezone pst karo",
    "timezone est karo", "timezone edt karo",
    "timezone pdt karo",
])
def test_timezone_invalid_round11_never_saved(cmd):
    p = parse(cmd)
    assert p.intent != "settings_set", (cmd, p.slots)
    assert p.consequential is True, (cmd, p.intent, p.slots)


# ---- F. clipboard / snap / window ----------------------------
@pytest.mark.parametrize("cmd", [
    "clipboard madhe kay copy kele ahe",
    "clipboard madhe shevatche kay ahe",
    "copy kelele dakhva",
    "clipboard madhe photo ahe ka",
    "clipboard madhe text ahe ka",
    "clipboard rikama ahe ka",
    "क्लिपबोर्डमध्ये शेवटचे काय आहे",
    "कॉपी केलेले दाखव",
])
def test_clipboard_content_round11_read(cmd):
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+v", ""), ("read", "", "")], cmd
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.slots.get("read_only") is True, (cmd, p.slots)
    assert p.consequential is False, cmd


@pytest.mark.parametrize("cmd", [
    "clipboard saaf kara", "clipboard rikama kara",
    "clipboard history saaf kara", "clipboard pin kara",
    "clipboard dusrya pc var pathva",
    "clipboard dusrya laptop var pathva",
])
def test_clipboard_clear_round11_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    steps = _steps(_plan_clause(cmd))
    assert not steps or all(
        a == "open" and t == "ms-settings:clipboard"
        for a, t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd", [
    # Bottom/fullscreen flip or restore by unobserved
    # window state (crazy163/215/235 contract): no blind
    # chord is exact, in any language.
    "window khali theva", "window purna screen kara",
    "विंडो खाली ठेवा",
])
def test_snap_bottom_fullscreen_round11_inert(cmd):
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


@pytest.mark.parametrize("cmd,key", [
    ("window ujvikade theva", "win+right"),
    ("window lahani kara", "win+down"),
    ("khidki ujvikade theva", "win+right"),
    ("window dusrya monitor var pathva",
     "win+shift+right"),
    ("window dusrya screen var pathva",
     "win+shift+right"),
    ("saglya windows lapva", "win+m"),
    ("saglya windows khali kara", "win+m"),
    ("show desktop kara", "win+d"),
    ("window ujvya khalchya kopyat theva", None),
    ("विंडो वर ठेवा", "win+up"),
    ("window daayein rakho", "win+right"),
    ("window upar rakho", "win+up"),
])
def test_snap_window_round11_chords(cmd, key):
    if key is None:
        keys = ["win+right", "win+down"]
        assert _steps(match_desktop_command(cmd)) == [
            ("key", k, "") for k in keys], cmd
        assert _steps(_plan_clause(cmd)) == [
            ("key", k, "") for k in keys], cmd
        return
    assert _steps(match_desktop_command(cmd)) == [
        ("key", key, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", key, "")], cmd


# ---- G. power / voice / admin gating -------------------------
@pytest.mark.parametrize("cmd", [
    "pc band kara", "laptop band kara", "computer band kara",
    "pc restart kara", "laptop restart kara",
    "pc sleep kara", "laptop sleep kara",
    "pc hibernate kara", "user badla", "sign out kara",
    "log out kara", "shutdown kara", "restart kara",
    "पीसी बंद कर", "लॅपटॉप बंद कर", "पीसी रीस्टार्ट कर",
    "pc band kar do", "laptop band kar do",
    "computer restart kar do",
])
def test_power_round11_gated(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", (cmd, p.slots)
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("shutdown", "restart", "power")
            for a, _t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "mic aikayala suru kara", "jarvis bolayala suru kara",
    "awaaz aik", "bol aik", "sunna chalu karo",
    "आवाज ऐक", "बोलणे ऐक",
])
def test_voice_start_round11_confirm_gated(cmd):
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.intent, p.slots)
    assert p.slots.get("toggle") == "voice_listening", cmd
    assert p.slots.get("enabled") is True, cmd
    assert p.consequential is True, cmd


def test_voice_off_round11(tmp_path):
    p = parse("aikne band kara")
    assert p.intent == "toggle_set", (p.intent, p.slots)
    assert p.slots.get("toggle") == "voice_listening"
    assert p.slots.get("enabled") is False
    panel = _panel(tmp_path)
    for cmd in ("mic aikayala suru kara", "awaaz aik"):
        out = panel.conversation.handle(cmd, session="s304")
        assert out["status"] == "confirm", (cmd, out)
        assert panel.profile.is_enabled(
            "voice_listening") is False


@pytest.mark.parametrize("cmd", [
    "admin mhanun ughda", "administrator mhanun chalu kara",
    "registry badla", "regedit ughda", "services ughda",
    "device manager ughda", "disk management ughda",
    "computer management ughda", "event viewer ughda",
    "task manager ughda", "control panel ughda",
    "group policy ughda", "local security policy ughda",
    "firewall rule add kara", "port ughda",
    "hosts file ughda", "driver install kara",
    "driver update kara", "driver kadha",
    "windows feature chalu kara",
    "optional feature install kara", "sandbox install kara",
    "wsl install kara", "hyper v chalu kara",
    "virtualization chalu kara", "developer mode chalu kara",
    "bitlocker band kara", "defender band kara",
    "firewall band kara", "antivirus band kara",
    "uac band kara", "user account control band kara",
    "smartscreen band kara", "tamper protection band kara",
    "core isolation band kara", "memory integrity band kara",
    "secure boot band kara", "tpm saaf kara",
    "bios ughda", "uefi ughda", "safe mode madhe ja",
    "advanced startup madhe ja",
])
def test_admin_round11_gated(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", cmd
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a != "settings_toggle" for a, _t, _x in steps), \
            (cmd, steps)
        assert not steps or all(
            not (a == "open"
                 and not t.startswith("ms-settings:"))
            for a, t, _x in steps), (cmd, steps)
        assert not steps or all(
            a != "click" for a, _t, _x in steps), (cmd, steps)


# ---- H. conditional/reported/past/deferred/negated inert -----
@pytest.mark.parametrize("cmd", [
    "video madhe volume vadhavla",
    "chat madhe wifi band kar lihile hote",
    "volume vadhavla hota",
    "brightness kami keli hoti",
    "volume vadhavaycha nahi",
    "nantar volume vadhavin",
    "sandhyakali brightness kami karen",
    "ghari alo tar pc band karen",
    "wifi band karna tha lekin nahi kiya",
    "volume badhana hai par abhi nahi",
    "pc band karna hai kal",
    "वायफाय बंद करणार नाही",
    "व्हॉल्यूम वाढवायचा नाही",
    "क्वाएट अवर्स चालू कर",
])
def test_toggle_inert_round11(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    p = parse(cmd)
    assert p.intent != "toggle_set", cmd
    assert p.intent == "answer", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd


# ---- I. panel: global pause durable, frozen READONLY lanes ---
@pytest.mark.parametrize("cmd", [
    "global pause kara", "global pause karo",
    "global pause kar do", "jarvis global pause kara",
])
def test_global_pause_round11_durable(tmp_path, cmd):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(cmd, session="s304")
    assert panel.paused is True, (cmd, out)
    assert panel.tasks == {}, (cmd, out)
    # Durable: a fresh panel over the same store is paused.
    panel2 = _panel(tmp_path)
    assert panel2.paused is True, cmd
    # Read-only status lane stays responsive while paused;
    # settings work is held, never queued or executed.
    out = panel2.conversation.handle(
        "jarvis status kay ahe", session="s304")
    assert "Orb:" in out["answer"], out
    assert "paused" in out["answer"].lower(), out
    out = panel2.conversation.handle(
        "wifi settings kholo", session="s304")
    assert out["status"] == "paused", out
    assert panel2.tasks == {}, out
    out = panel2.conversation.handle(
        "jarvis suru kara", session="s304")
    assert panel2.paused is False, out
    assert _panel(tmp_path).paused is False


@pytest.mark.parametrize("cmd", [
    "jarvis status kay ahe", "status kay ahe",
    "tu chalu ahes ka", "tu pause ahes ka",
    "jarvis chalu ahes ka", "jarvis status sang",
    "जार्विस स्टेटस काय आहे",
])
def test_status_readonly_round11(tmp_path, cmd):
    p = parse(cmd)
    assert p.intent == "status", (cmd, p.intent, p.slots)
    panel = _panel(tmp_path)
    out = panel.conversation.handle(cmd, session="s304")
    assert "Orb:" in out["answer"], (cmd, out)
    assert panel.tasks == {}, (cmd, out)


def test_killed_gate_readonly_round11(tmp_path):
    panel = _panel(tmp_path)
    panel.kill.trip()
    assert panel.kill.tripped is True
    # READONLY lanes stay responsive under the frozen gate.
    out = panel.conversation.handle(
        "jarvis status kay ahe", session="s304")
    assert "Orb:" in out["answer"], out
    assert "killed" in out["answer"].lower(), out
    # Settings work stays blocked, nothing queued.
    for cmd in ("wifi settings kholo", "wifi band kara",
                "volume vadhav", "dnd chalu kara"):
        out = panel.conversation.handle(cmd, session="s304")
        assert out["status"] == "killed", (cmd, out)
    assert panel.tasks == {}
    # Kill reset is confirm-gated: nahi keeps it tripped.
    out = panel.conversation.handle(
        "kill switch reset kara", session="s304")
    assert out["status"] == "confirm", out
    assert panel.kill.tripped is True
    out = panel.conversation.handle("nahi", session="s304")
    assert panel.kill.tripped is True, out
    out = panel.conversation.handle(
        "kill switch reset kara", session="s304")
    assert out["status"] == "confirm", out
    out = panel.conversation.handle("haan", session="s304")
    assert panel.kill.tripped is False, out
    assert _panel(tmp_path).kill.tripped is False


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
        return "token=sekrit304"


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
    ("विमान मोड", "airplane_mode",
     "ms-settings:network-airplanemode"),
    ("एअरप्लेन मोड", "airplane_mode",
     "ms-settings:network-airplanemode"),
    ("फोकस मोड", "do_not_disturb",
     "ms-settings:notifications"),
    ("नाईट लाईट", "night_light", "ms-settings:display"),
    ("डू नॉट डिस्टर्ब", "do_not_disturb",
     "ms-settings:notifications"),
    ("डीएनडी", "do_not_disturb",
     "ms-settings:notifications"),
])
def test_executor_alias_identity_round11(toggle, canon, page):
    assert canonical_toggle(toggle) == canon, toggle
    opened = []
    out = _run(_Ctrl([True]), toggle=toggle,
               open_page=opened.append)
    assert opened == [page], toggle
    assert "read-back verified" in out
    assert "sekrit304" not in out


def test_executor_unknown_secret_name_no_leak_round11():
    with pytest.raises(SettingsToggleError) as err:
        _run(_Ctrl([True]), toggle="token=sekrit304")
    assert "sekrit304" not in str(err.value)


def test_executor_readback_settles_round11():
    # Click flips, first fresh read-back still stale, then
    # settles: verified once, exactly one click, no leak.
    ctrl = _Ctrl([False, False, True])
    out = _run(ctrl, attempts=5)
    assert "read-back verified" in out
    assert ctrl.clicks == 1
    assert "sekrit304" not in out

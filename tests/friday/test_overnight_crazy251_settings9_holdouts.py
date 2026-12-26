"""Overnight crazy251 holdouts: settings round9.

Unseen shapes probed at base 2a47b439 with fakes/tmp only:
round9 pages (add-remove-programs/windows-features/system-
info/specifications/rename-pc/product-key/update-history/
optional-driver-updates/network-reset/reset-pc/fresh-start/
advanced-startup/ransomware/controlled-folder/smartscreen/
exploit/core-isolation/memory-integrity/tamper/real-time/
cloud/scan/quarantine/protection-history/account-protection/
security-key/picture-password/lock-apps/screensaver/desktop-
icons/mouse-buttons/double-click/wheel/touchpad-sensitivity/
gestures/pen-shortcuts/handwriting/speech-recognition/text-
suggestions/language-pack/preferred-display-language/currency/
number-format/first-day/additional-clocks/internet-time/
daylight/auto-timezone/headphones/earbuds/sound-enhancements/
loudness/bass/mic-boost/app-aliases/archive/app-sizes/storage-
usage/disks-and-volumes fake-multi/removable/usb-drives/save-
locations/offline-files/sync-center/sharing/media-streaming/
remote-assistance/user-accounts/family-safety/parental/kiosk/
tablet-mode/rotation/orientation/night-schedule/calibration/
clear-type/hdr-video/dolby/spatial-audio/gpu/graphics-
performance/variable-refresh/xbox/recordings/mouse-keys/color-
blindness/magnifier-zoom/focus-sessions/widgets/copilot/recall/
click-to-do fake-click/studio-effects/caption-style/hearing-
aid/mono/visual-alerts/snap-layouts/virtual-desktops/taskbar-
behaviors/system-tray/quick-settings/start-folders/search-
history/indexing/recycle-bin/spotlight/accent/transparency/
battery-health/charging/power-plan/fast-startup/hibernation)
planned nothing or fake-opened. Frames ughdun-dakhva/
dakhavun-dya/chya-possessive/madhe-jayche/ughdayche and
Devanagari ughdun/chi missed. Status connect/jodle/net/
battery-saver/proxy/mute/ujed/prakash/screen-ujad/ram/memory/
cpu/processor/edition/pc-nav/ip/mac/wifi-nav/signal/battery-
health/update-kadhi/pending-restart/default-printer-speaker-
mic/output-input and Devanagari jodle/ram/ip/timezone/default
answered chat, never read on the exact page; flight-mode
status answered transit. Bare flip/toggle/switch/ulta/badla/
on-off/palat was ungated or clarified; app/device identity
(chrome-dark/youtube/whatsapp-notifications/spotify-volume/
phone-mobile-dusra-laptop-tv-speaker-headphone-earbuds-mouse-
keyboard-printer-router/gmail-instagram-notifications/chrome-
camera flipped browser toggle/zoom-teams-mic-camera/chrome-
maps-location) ungated. Levels Marathi/Hindi 36-91 word
numbers, ujala noun, screen/display ujad-andhar, thoda-ajun/
ajun-thoda/jara relative, full-thevun-taka and purna-band
missed. Timezone kuala-lumpur/taipei/melbourne/brisbane/
adelaide/darwin/hobart/vienna/prague/warsaw/athens/riyadh/
doha/kuwait/muscat/tehran/baghdad/jerusalem/lagos/san-
francisco/seattle/vancouver/montreal missed, utc+5.5 saved
plain UTC, -13 saved a nonexistent Etc zone and asia/thane
saved unknown. Clipboard majkur/madhe-kay-sanga/vachun-sanga
read missed, share/pin ungated, paste-kara unplanned,
Devanagari saaf ungated. Snap ujvya/varchya/khalchya-bajula,
davikade-ujavikade-taka, top-left/bottom-right planner,
dusra-desktop fake-opened dusra, nava/pudhcha/magcha desktop
and saglya-khidkya-lahan missed. Power band-karun-taka
answered, system-band flipped system_control, parat-suru/
screen-display-monitor-band/jhopva/user-account-badla/
lock-karun-taka ungated or answered. Voice awaz-aikna/
bolnyacha-mode/jarvis-la-aikayla missed. Inert karen/karin/
vatay/bahutek/plan/pudhchya-aathavdyat/hota-pan-visarlo/
baba-sangtat/website-lihile/teacher-mhanale/vichar-sodun/
tharav-radda queued as operator work. Admin regedit/
elevated-cmd/powershell-admin fake-opened ungated, group-
policy-badla clarified, device-manager/control-panel/task-
manager/disk-management/event-viewer/services/computer-
management/local-security/certificates/network-connections/
uninstall ungated, telemetry/smartscreen/ransomware/
controlled-folder/tamper/real-time/antivirus-defender-
firewall-virus/biometric/fingerprint-kadhun/remote-access/
find-device/tracking/sideloading/unknown-sources/unsigned-
apps flipped system_control/update-band-pause-thambva/driver
ungated. Executor spoken aliases (hawai-jahaj/viman/shant/
ratricha/Devanagari) and zero-width identity refused.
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
    SettingsToggleError, canonical_toggle, run_settings_toggle)
from friday.profile import Profile, ProfileStore


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


def _panel(tmp_path, name="Asha251"):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name=name)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(profile=profile, store=store)


# ---- A. round9 pages: exact landing, never fake multi-open ----
@pytest.mark.parametrize("cmd,uri", [
    ("add remove programs settings kholo",
     "ms-settings:appsfeatures"),
    ("windows features settings kholo",
     "ms-settings:optionalfeatures"),
    ("turn windows features settings kholo",
     "ms-settings:optionalfeatures"),
    ("system info settings kholo", "ms-settings:about"),
    ("system information settings kholo", "ms-settings:about"),
    ("device specifications settings kholo",
     "ms-settings:about"),
    ("windows specifications settings kholo",
     "ms-settings:about"),
    ("rename pc settings kholo", "ms-settings:about"),
    ("device name settings kholo", "ms-settings:about"),
    ("product key settings kholo", "ms-settings:activation"),
    ("activation status settings kholo",
     "ms-settings:activation"),
    ("update history settings kholo",
     "ms-settings:windowsupdate"),
    ("windows update history settings kholo",
     "ms-settings:windowsupdate"),
    ("optional updates settings kholo",
     "ms-settings:windowsupdate"),
    ("driver updates settings kholo",
     "ms-settings:windowsupdate"),
    ("advanced update settings kholo",
     "ms-settings:windowsupdate"),
    ("pause updates settings kholo",
     "ms-settings:windowsupdate"),
    ("network reset settings kholo",
     "ms-settings:network-status"),
    ("reset pc settings kholo", "ms-settings:recovery"),
    ("fresh start settings kholo", "ms-settings:recovery"),
    ("advanced startup settings kholo",
     "ms-settings:recovery"),
    ("startup repair settings kholo", "ms-settings:recovery"),
    ("ransomware protection settings kholo",
     "ms-settings:windowsdefender"),
    ("controlled folder access settings kholo",
     "ms-settings:windowsdefender"),
    ("smartscreen settings kholo",
     "ms-settings:windowsdefender"),
    ("app browser control settings kholo",
     "ms-settings:windowsdefender"),
    ("exploit protection settings kholo",
     "ms-settings:windowsdefender"),
    ("core isolation settings kholo",
     "ms-settings:windowsdefender"),
    ("memory integrity settings kholo",
     "ms-settings:windowsdefender"),
    ("tamper protection settings kholo",
     "ms-settings:windowsdefender"),
    ("real time protection settings kholo",
     "ms-settings:windowsdefender"),
    ("cloud protection settings kholo",
     "ms-settings:windowsdefender"),
    ("scan settings kholo", "ms-settings:windowsdefender"),
    ("quarantine settings kholo",
     "ms-settings:windowsdefender"),
    ("protection history settings kholo",
     "ms-settings:windowsdefender"),
    ("account protection settings kholo",
     "ms-settings:windowsdefender"),
    ("security key settings kholo",
     "ms-settings:signinoptions"),
    ("picture password settings kholo",
     "ms-settings:signinoptions"),
    ("windows hello pin settings kholo",
     "ms-settings:signinoptions"),
    ("lock screen apps settings kholo",
     "ms-settings:personalization-lock"),
    ("screensaver settings kholo", "ms-settings:themes"),
    ("screen saver settings kholo", "ms-settings:themes"),
    ("desktop icons settings kholo", "ms-settings:themes"),
    ("mouse buttons settings kholo",
     "ms-settings:mousetouchpad"),
    ("double click settings kholo",
     "ms-settings:mousetouchpad"),
    ("wheel settings kholo", "ms-settings:mousetouchpad"),
    ("touchpad sensitivity settings kholo",
     "ms-settings:devices-touchpad"),
    ("gestures settings kholo",
     "ms-settings:devices-touchpad"),
    ("pen shortcuts settings kholo", "ms-settings:pen"),
    ("handwriting settings kholo", "ms-settings:pen"),
    ("speech recognition settings kholo",
     "ms-settings:speech"),
    ("text suggestions settings kholo", "ms-settings:typing"),
    ("multilingual text settings kholo",
     "ms-settings:typing"),
    ("language pack settings kholo",
     "ms-settings:regionlanguage"),
    ("preferred languages settings kholo",
     "ms-settings:regionlanguage"),
    ("display language settings kholo",
     "ms-settings:regionlanguage"),
    ("windows display language settings kholo",
     "ms-settings:regionlanguage"),
    ("currency settings kholo", "ms-settings:regionlanguage"),
    ("number format settings kholo",
     "ms-settings:regionlanguage"),
    ("first day of week settings kholo",
     "ms-settings:regionlanguage"),
    ("additional clocks settings kholo",
     "ms-settings:dateandtime"),
    ("internet time settings kholo",
     "ms-settings:dateandtime"),
    ("daylight saving settings kholo",
     "ms-settings:dateandtime"),
    ("auto time zone settings kholo",
     "ms-settings:dateandtime"),
    ("set time automatically settings kholo",
     "ms-settings:dateandtime"),
    ("microphone array settings kholo", "ms-settings:sound"),
    ("headphones settings kholo", "ms-settings:sound"),
    ("earbuds settings kholo", "ms-settings:sound"),
    ("bluetooth audio settings kholo", "ms-settings:sound"),
    ("sound enhancements settings kholo", "ms-settings:sound"),
    ("audio enhancements settings kholo", "ms-settings:sound"),
    ("loudness settings kholo", "ms-settings:sound"),
    ("bass boost settings kholo", "ms-settings:sound"),
    ("microphone boost settings kholo", "ms-settings:sound"),
    ("app execution aliases settings kholo",
     "ms-settings:appsfeatures"),
    ("archive apps settings kholo",
     "ms-settings:appsfeatures"),
    ("app sizes settings kholo", "ms-settings:appsfeatures"),
    ("storage usage settings kholo",
     "ms-settings:storagesense"),
    ("disks volumes settings kholo",
     "ms-settings:storagesense"),
    ("disks and volumes settings kholo",
     "ms-settings:storagesense"),
    ("removable storage settings kholo", "ms-settings:usb"),
    ("usb drives settings kholo", "ms-settings:usb"),
    ("autoplay removable settings kholo",
     "ms-settings:autoplay"),
    ("default storage settings kholo",
     "ms-settings:storagesense"),
    ("save locations settings kholo",
     "ms-settings:storagesense"),
    ("where new content settings kholo",
     "ms-settings:storagesense"),
    ("offline files settings kholo", "ms-settings:sync"),
    ("sync center settings kholo", "ms-settings:sync"),
    ("work folders settings kholo", "ms-settings:sync"),
    ("shared folders settings kholo",
     "ms-settings:network-status"),
    ("network sharing settings kholo",
     "ms-settings:network-status"),
    ("file sharing settings kholo",
     "ms-settings:network-status"),
    ("printer sharing settings kholo",
     "ms-settings:network-status"),
    ("public folder settings kholo",
     "ms-settings:network-status"),
    ("media streaming settings kholo",
     "ms-settings:network-status"),
    ("remote assistance settings kholo",
     "ms-settings:remotedesktop"),
    ("remote settings kholo", "ms-settings:remotedesktop"),
    ("user accounts settings kholo", "ms-settings:otherusers"),
    ("family safety settings kholo",
     "ms-settings:family-group"),
    ("parental controls settings kholo",
     "ms-settings:family-group"),
    ("child account settings kholo",
     "ms-settings:family-group"),
    ("kiosk settings kholo", "ms-settings:otherusers"),
    ("assigned access settings kholo",
     "ms-settings:otherusers"),
    ("tablet mode settings kholo", "ms-settings:tabletmode"),
    ("rotation settings kholo", "ms-settings:display"),
    ("orientation settings kholo", "ms-settings:display"),
    ("landscape settings kholo", "ms-settings:display"),
    ("portrait settings kholo", "ms-settings:display"),
    ("night light schedule settings kholo",
     "ms-settings:nightlight"),
    ("color calibration settings kholo",
     "ms-settings:display"),
    ("display calibration settings kholo",
     "ms-settings:display"),
    ("clear type settings kholo", "ms-settings:fonts"),
    ("font smoothing settings kholo", "ms-settings:fonts"),
    ("hdr video settings kholo", "ms-settings:videoplayback"),
    ("dolby vision settings kholo",
     "ms-settings:videoplayback"),
    ("dolby atmos settings kholo", "ms-settings:sound"),
    ("spatial audio settings kholo", "ms-settings:sound"),
    ("windows sonic settings kholo", "ms-settings:sound"),
    ("headphone virtualization settings kholo",
     "ms-settings:sound"),
    ("gpu settings kholo",
     "ms-settings:display-advancedgraphics"),
    ("graphics performance settings kholo",
     "ms-settings:display-advancedgraphics"),
    ("hardware accelerated gpu settings kholo",
     "ms-settings:display-advancedgraphics"),
    ("variable refresh settings kholo",
     "ms-settings:display-advanced"),
    ("xbox settings kholo", "ms-settings:gaming-gamebar"),
    ("game bar shortcuts settings kholo",
     "ms-settings:gaming-gamebar"),
    ("captures folder settings kholo",
     "ms-settings:gaming-gamedvr"),
    ("recordings settings kholo",
     "ms-settings:gaming-gamedvr"),
    ("background recording settings kholo",
     "ms-settings:gaming-gamedvr"),
    ("mouse keys settings kholo",
     "ms-settings:easeofaccess-mouse"),
    ("high contrast themes settings kholo",
     "ms-settings:easeofaccess-highcontrast"),
    ("color blindness settings kholo",
     "ms-settings:easeofaccess-colorfilter"),
    ("magnifier zoom settings kholo",
     "ms-settings:easeofaccess-magnifier"),
    ("focus sessions settings kholo",
     "ms-settings:quiethours"),
    ("focus timer settings kholo", "ms-settings:quiethours"),
    ("widgets settings kholo", "ms-settings:taskbar"),
    ("weather settings kholo", "ms-settings:taskbar"),
    ("news settings kholo", "ms-settings:taskbar"),
    ("copilot settings kholo", "ms-settings:privacy"),
    ("recall settings kholo", "ms-settings:privacy"),
    ("windows studio effects settings kholo",
     "ms-settings:camera"),
    ("studio effects settings kholo", "ms-settings:camera"),
    ("eye contact settings kholo", "ms-settings:camera"),
    ("background blur settings kholo", "ms-settings:camera"),
    ("auto framing settings kholo", "ms-settings:camera"),
    ("voice focus settings kholo", "ms-settings:camera"),
    ("caption style settings kholo",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("subtitles style settings kholo",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("hearing aid settings kholo",
     "ms-settings:easeofaccess-hearing"),
    ("mono settings kholo", "ms-settings:easeofaccess-audio"),
    ("visual alerts settings kholo",
     "ms-settings:easeofaccess-visualeffects"),
    ("snap layouts settings kholo",
     "ms-settings:multitasking"),
    ("snap assist settings kholo",
     "ms-settings:multitasking"),
    ("snap groups settings kholo",
     "ms-settings:multitasking"),
    ("window snapping settings kholo",
     "ms-settings:multitasking"),
    ("title bar shake settings kholo",
     "ms-settings:multitasking"),
    ("aero shake settings kholo", "ms-settings:multitasking"),
    ("virtual desktops settings kholo",
     "ms-settings:multitasking"),
    ("timeline settings kholo", "ms-settings:multitasking"),
    ("taskbar behaviors settings kholo",
     "ms-settings:taskbar"),
    ("system tray settings kholo", "ms-settings:taskbar"),
    ("overflow settings kholo", "ms-settings:taskbar"),
    ("notification area settings kholo",
     "ms-settings:taskbar"),
    ("quick settings kholo", "ms-settings:notifications"),
    ("action center settings kholo",
     "ms-settings:notifications"),
    ("start folders settings kholo",
     "ms-settings:personalization-start"),
    ("recent apps settings kholo",
     "ms-settings:personalization-start"),
    ("most used apps settings kholo",
     "ms-settings:personalization-start"),
    ("search history settings kholo",
     "ms-settings:search-permissions"),
    ("cloud search settings kholo",
     "ms-settings:search-permissions"),
    ("safe search settings kholo",
     "ms-settings:search-permissions"),
    ("search highlights settings kholo",
     "ms-settings:search"),
    ("windows search settings kholo", "ms-settings:search"),
    ("indexing settings kholo", "ms-settings:search"),
    ("recycle bin settings kholo",
     "ms-settings:storagesense"),
    ("desktop background settings kholo",
     "ms-settings:personalization-background"),
    ("slideshow settings kholo",
     "ms-settings:personalization-background"),
    ("spotlight settings kholo",
     "ms-settings:personalization-lock"),
    ("windows spotlight settings kholo",
     "ms-settings:personalization-lock"),
    ("accent settings kholo",
     "ms-settings:personalization-colors"),
    ("transparency settings kholo",
     "ms-settings:personalization-colors"),
    ("animations settings kholo",
     "ms-settings:easeofaccess-visualeffects"),
    ("battery health settings kholo",
     "ms-settings:batterysaver"),
    ("charging settings kholo", "ms-settings:batterysaver"),
    ("optimized charging settings kholo",
     "ms-settings:batterysaver"),
    ("smart charging settings kholo",
     "ms-settings:batterysaver"),
    ("power plan settings kholo", "ms-settings:powersleep"),
    ("power plans settings kholo", "ms-settings:powersleep"),
    ("balanced power settings kholo",
     "ms-settings:powersleep"),
    ("high performance settings kholo",
     "ms-settings:powersleep"),
    ("fast startup settings kholo", "ms-settings:powersleep"),
    ("hybrid sleep settings kholo", "ms-settings:powersleep"),
    ("hibernation settings kholo", "ms-settings:powersleep"),
    ("wake timers settings kholo", "ms-settings:powersleep"),
])
def test_settings_pages_round9_exact(cmd, uri):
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
    ("wifi settings ughdun dakhva",
     "ms-settings:network-wifi"),
    ("wifi settings dakhavun dya", "ms-settings:network-wifi"),
    ("wifi chya settings ughda", "ms-settings:network-wifi"),
    ("wifi settings madhe jayche ahe",
     "ms-settings:network-wifi"),
    ("wifi settings ughdayche ahet",
     "ms-settings:network-wifi"),
    ("वायफाय सेटिंग्ज उघडून दाखवा",
     "ms-settings:network-wifi"),
    ("वायफायची सेटिंग्ज उघडा", "ms-settings:network-wifi"),
])
def test_page_frames_round9_exact(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    assert parse(cmd).consequential is False, cmd


def test_click_to_do_never_fake_click():
    for plan in (_plan_clause("click to do settings kholo"),
                 match_desktop_command(
                     "click to do settings kholo")):
        steps = _steps(plan)
        assert not steps or all(
            a != "click" for a, _t, _x in steps), steps


# ---- B. state read-back: exact page read, never claimed -------
@pytest.mark.parametrize("cmd,uri", [
    ("wifi connect ahe ka", "ms-settings:network-wifi"),
    ("wifi jodle ahe ka", "ms-settings:network-wifi"),
    ("net chalu ahe ka", "ms-settings:network-status"),
    ("bluetooth jodle ahe ka", "ms-settings:bluetooth"),
    ("bluetooth connect ahe ka", "ms-settings:bluetooth"),
    ("flight mode on ahe ka",
     "ms-settings:network-airplanemode"),
    ("battery saver chalu ahe ka",
     "ms-settings:batterysaver"),
    ("vpn jodle ahe ka", "ms-settings:network-vpn"),
    ("proxy chalu ahe ka", "ms-settings:network-proxy"),
    ("ethernet jodle ahe ka",
     "ms-settings:network-ethernet"),
    ("volume mute ahe ka", "ms-settings:sound"),
    ("awaz mute ahe ka", "ms-settings:sound"),
    ("brightness kiti ahe sanga", "ms-settings:display"),
    ("ujed kiti ahe", "ms-settings:display"),
    ("prakash kiti takke ahe", "ms-settings:display"),
    ("screen kiti ujad ahe", "ms-settings:display"),
    ("ram kiti ahe", "ms-settings:about"),
    ("memory kiti baki ahe", "ms-settings:about"),
    ("cpu kiti vaparat ahe", "ms-settings:about"),
    ("processor konta ahe", "ms-settings:about"),
    ("windows edition konta ahe", "ms-settings:about"),
    ("pc che nav kay ahe", "ms-settings:about"),
    ("device che nav sanga", "ms-settings:about"),
    ("ip address kay ahe", "ms-settings:network-status"),
    ("wifi che nav kay ahe", "ms-settings:network-wifi"),
    ("connected network konta ahe",
     "ms-settings:network-status"),
    ("network che nav sanga", "ms-settings:network-status"),
    ("signal kiti ahe", "ms-settings:network-wifi"),
    ("wifi signal kiti ahe", "ms-settings:network-wifi"),
    ("battery health kiti ahe", "ms-settings:batterysaver"),
    ("charge vel kiti baki ahe", "ms-settings:batterysaver"),
    ("update kadhi zala", "ms-settings:windowsupdate"),
    ("last update kadhi hota", "ms-settings:windowsupdate"),
    ("restart lagel ka", "ms-settings:windowsupdate"),
    ("pending restart ahe ka", "ms-settings:windowsupdate"),
    ("default printer konta ahe", "ms-settings:printers"),
    ("default speaker konta ahe", "ms-settings:sound"),
    ("default mic konta ahe", "ms-settings:sound"),
    ("output device konta ahe", "ms-settings:sound"),
    ("input device konta ahe", "ms-settings:sound"),
    ("वायफाय जोडले आहे का", "ms-settings:network-wifi"),
    ("ब्लूटूथ जोडले आहे का", "ms-settings:bluetooth"),
    ("रॅम किती आहे", "ms-settings:about"),
    ("आयपी अॅड्रेस काय आहे", "ms-settings:network-status"),
    ("टाइमझोन कोणता आहे", "ms-settings:dateandtime"),
    ("डिफॉल्ट प्रिंटर कोणता आहे", "ms-settings:printers"),
])
def test_state_question_round9_reads_exact(cmd, uri):
    steps = _steps(_plan_clause(cmd))
    assert steps == [("open", uri, ""), ("read", "", "")] or \
        steps == [("open", uri, "")], (cmd, steps)
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd
    assert p.slots.get("read_only") is True, (cmd, p.slots)


def test_mac_address_sanga_gated_security_round():
    # Round15 security surface supersedes the round9 read:
    # a MAC address is a device identifier, disclosure gated.
    p = parse("mac address sanga")
    assert p.intent == "operator_task"
    assert p.consequential is True


# ---- C. bare flip / app-device identity gated ----------------
@pytest.mark.parametrize("cmd", [
    "wifi flip kara", "wifi toggle kara", "wifi switch kara",
    "wifi ulta kara", "wifi badla", "bluetooth flip karo",
    "dark mode toggle kara", "wifi on off kara",
    "wifi band chalu kara", "wifi chalu band kara",
    "toggle wifi", "switch wifi", "flip bluetooth",
    "wifi badalun taka", "wifi ulat kara", "वायफाय टॉगल कर",
    "wifi palat kara",
    "chrome madhe dark mode chalu kara",
    "chrome cha dark mode band kara",
    "youtube madhe dark mode chalu kara",
    "whatsapp madhe notifications band kara",
    "spotify madhe volume vadhav",
    "chrome madhe wifi band kara",
    "phone cha wifi band kara",
    "mobile cha hotspot chalu kara",
    "dusrya laptop cha wifi band kara",
    "tv cha volume vadhav",
    "speaker cha bluetooth band kara",
    "headphone cha awaz vadhav",
    "earbuds cha volume kami kara",
    "mouse cha bluetooth band kara",
    "keyboard cha bluetooth chalu kara",
    "printer cha wifi band kara",
    "router cha wifi band kara",
    "chrome notifications band kara",
    "gmail notifications band kara",
    "instagram notifications band kara",
    "chrome camera band kara",
    "zoom mic band kara",
    "teams camera chalu kara",
    "chrome location band kara",
    "maps location chalu kara",
])
def test_flip_and_app_device_round9_gated(cmd):
    # Bare flip depends on unobserved current state and an
    # app/device qualifier is that surface's setting: gated
    # operator work, never a blind system flip/toggle.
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
    ("telemetry band kara", "ms-settings:privacy-feedback"),
    ("diagnostic data band kara",
     "ms-settings:privacy-feedback"),
    ("smartscreen band kara", "ms-settings:windowsdefender"),
    ("ransomware protection band kara",
     "ms-settings:windowsdefender"),
    ("controlled folder access chalu kara",
     "ms-settings:windowsdefender"),
    ("tamper protection band kara",
     "ms-settings:windowsdefender"),
    ("real time protection band kara",
     "ms-settings:windowsdefender"),
    ("antivirus band kara", "ms-settings:windowsdefender"),
    ("defender band kara", "ms-settings:windowsdefender"),
    ("firewall band kara", "ms-settings:windowsdefender"),
    ("virus protection band kara",
     "ms-settings:windowsdefender"),
    ("biometric band kara", "ms-settings:signinoptions"),
    ("hello pin badla", "ms-settings:signinoptions"),
    ("remote access chalu kara",
     "ms-settings:remotedesktop"),
    ("find device chalu kara", "ms-settings:findmydevice"),
    ("device tracking band kara",
     "ms-settings:findmydevice"),
    ("sideloading chalu kara", "ms-settings:developers"),
    ("unknown sources chalu kara", "ms-settings:developers"),
    ("unsigned apps chalu kara", "ms-settings:developers"),
    ("windows update band kara",
     "ms-settings:windowsupdate"),
    ("update pause kara", "ms-settings:windowsupdate"),
    ("clipboard share chalu kara", "ms-settings:clipboard"),
    ("clipboard pin kara", "ms-settings:clipboard"),
])
def test_unsupported_toggle_round9_gated(cmd, uri):
    assert _steps(_plan_clause(cmd)) == [("open", uri, "")], cmd
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", (cmd, p.slots)


# ---- D. brightness / volume levels and relative --------------
@pytest.mark.parametrize("cmd,action,target", [
    ("brightness chattis takke theva", "brightness", "0.36"),
    ("brightness sadatis takke theva", "brightness", "0.37"),
    ("brightness ekonchalis takke theva",
     "brightness", "0.39"),
    ("brightness ekonpannas takke theva",
     "brightness", "0.49"),
    ("brightness ekavanna takke theva", "brightness", "0.51"),
    ("brightness bavanna takke theva", "brightness", "0.52"),
    ("brightness trepanna takke theva", "brightness", "0.53"),
    ("brightness chaupanna takke theva",
     "brightness", "0.54"),
    ("brightness panchavanna takke theva",
     "brightness", "0.55"),
    ("brightness shahanna takke theva", "brightness", "0.56"),
    ("brightness ekahattar takke theva",
     "brightness", "0.71"),
    ("brightness bahattar takke theva", "brightness", "0.72"),
    ("brightness panchahattar takke theva",
     "brightness", "0.75"),
    ("brightness shahattar takke theva", "brightness", "0.76"),
    ("brightness ekonainshi takke theva",
     "brightness", "0.79"),
    ("brightness ekannav takke theva", "brightness", "0.91"),
    ("volume chattis takke kara", "volume", "0.36"),
    ("volume ekavanna takke kara", "volume", "0.51"),
    ("volume bahattar takke kara", "volume", "0.72"),
    ("volume ekannav takke kara", "volume", "0.91"),
    ("ujala pachvis takke theva", "brightness", "0.25"),
    ("brightness thoda ajun vadhav", "brightness", "up"),
    ("brightness ajun thoda kami kara",
     "brightness", "down"),
    ("awaz thoda ajun kami kara", "volume", "down"),
    ("brightness jara vadhav", "brightness", "up"),
    ("awaz jara kami kara", "volume", "down"),
    ("screen ujad kara", "brightness", "up"),
    ("screen andhar kara", "brightness", "down"),
    ("display ujad kara", "brightness", "up"),
    ("display andhar kara", "brightness", "down"),
    ("brightness full thevun taka", "brightness", "1.00"),
    ("awaz purna band kara", "volume", "0.00"),
])
def test_level_round9_planner(cmd, action, target):
    assert _steps(_plan_clause(cmd)) == [
        (action, target, "")], cmd


@pytest.mark.parametrize("cmd,target", [
    ("volume chattis takke kara", "36"),
    ("volume ekavanna takke kara", "51"),
    ("volume bahattar takke kara", "72"),
])
def test_volume_round9_desktop(cmd, target):
    steps = _steps(match_desktop_command(cmd))
    assert steps and steps[0][0] == "volume", (cmd, steps)
    assert steps[0][1] == "set", (cmd, steps)
    assert steps[0][2] == target, (cmd, steps)


# ---- E. timezone identity: cities, decimal, invalid ----------
@pytest.mark.parametrize("cmd,value", [
    ("timezone kuala lumpur karo", "Asia/Kuala_Lumpur"),
    ("timezone taipei karo", "Asia/Taipei"),
    ("timezone melbourne karo", "Australia/Melbourne"),
    ("timezone brisbane karo", "Australia/Brisbane"),
    ("timezone adelaide karo", "Australia/Adelaide"),
    ("timezone darwin karo", "Australia/Darwin"),
    ("timezone hobart karo", "Australia/Hobart"),
    ("timezone vienna karo", "Europe/Vienna"),
    ("timezone prague karo", "Europe/Prague"),
    ("timezone warsaw karo", "Europe/Warsaw"),
    ("timezone athens karo", "Europe/Athens"),
    ("timezone riyadh karo", "Asia/Riyadh"),
    ("timezone doha karo", "Asia/Qatar"),
    ("timezone kuwait karo", "Asia/Kuwait"),
    ("timezone muscat karo", "Asia/Muscat"),
    ("timezone tehran karo", "Asia/Tehran"),
    ("timezone baghdad karo", "Asia/Baghdad"),
    ("timezone jerusalem karo", "Asia/Jerusalem"),
    ("timezone lagos karo", "Africa/Lagos"),
    ("timezone san francisco karo",
     "America/Los_Angeles"),
    ("timezone seattle karo", "America/Los_Angeles"),
    ("timezone vancouver karo", "America/Vancouver"),
    ("timezone montreal karo", "America/Toronto"),
    ("timezone utc +5.5 karo", "Asia/Kolkata"),
    ("timezone utc+5.5 karo", "Asia/Kolkata"),
])
def test_timezone_round9_canonical(cmd, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots.get("field") == "timezone", (cmd, p.slots)
    assert p.slots.get("value") == value, (cmd, p.slots)


@pytest.mark.parametrize("cmd", [
    "timezone -13 karo", "timezone asia/thane karo",
    "timezone pst karo", "timezone est karo",
    "timezone -03:30 karo",
])
def test_timezone_invalid_never_saved(cmd):
    p = parse(cmd)
    assert p.intent != "settings_set", (cmd, p.slots)
    assert p.consequential is True, (cmd, p.intent, p.slots)


# ---- F. clipboard / snap / window ----------------------------
@pytest.mark.parametrize("cmd", [
    "copy kelela majkur dakhva",
    "clipboard madhe kay ahe sanga",
    "clipboard vachun sanga",
    "कॉपी केलेला मजकूर दाखवा",
])
def test_clipboard_content_round9_read(cmd):
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+v", ""), ("read", "", "")], cmd
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.slots.get("read_only") is True, (cmd, p.slots)
    assert p.consequential is False, cmd


@pytest.mark.parametrize("cmd", [
    "clipboard saaf kara", "clipboard rikama karun taka",
    "clipboard history saaf kara", "क्लिपबोर्ड साफ कर",
])
def test_clipboard_clear_round9_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


def test_clipboard_paste_round9_chord():
    assert _steps(_plan_clause("clipboard paste kara")) == [
        ("key", "ctrl+v", "")]


@pytest.mark.parametrize("cmd,key", [
    ("window ujvya bajula theva", "win+right"),
    ("window varchya bajula theva", "win+up"),
    ("window khalchya bajula theva", "win+down"),
    ("window davikade taka", "win+left"),
    ("window ujavikade taka", "win+right"),
    ("dusra desktop ughda", "win+ctrl+right"),
    ("nava desktop banva", "win+ctrl+d"),
    ("pudhcha desktop dakhva", "win+ctrl+right"),
    ("magcha desktop dakhva", "win+ctrl+left"),
    ("saglya khidkya lahan kara", "win+m"),
    ("window khali taka", "win+down"),
])
def test_snap_window_round9_chords(cmd, key):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", key, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", key, "")], cmd


@pytest.mark.parametrize("cmd,keys", [
    ("window top left kara", ["win+left", "win+up"]),
    ("window bottom right kara", ["win+right", "win+down"]),
    ("window davya varchya kopyat theva",
     ["win+left", "win+up"]),
])
def test_snap_corner_round9_chords(cmd, keys):
    assert _steps(_plan_clause(cmd)) == [
        ("key", k, "") for k in keys], cmd
    desk = _steps(match_desktop_command(cmd))
    assert desk == [("key", k, "") for k in keys], (cmd, desk)


@pytest.mark.parametrize("cmd", [
    "window purna screen kara", "window ardha screen kara",
    "window quarter kara", "window dusrya desktop var pathva",
    "desktop badla",
])
def test_window_unknown_identity_still_inert(cmd):
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


# ---- G. power / voice / admin gating -------------------------
@pytest.mark.parametrize("cmd", [
    "pc lock karun taka", "screen lock karun taka",
])
def test_lock_round9_chord_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    assert _steps(match_desktop_command(cmd)) == [
        ("key", "win+l", "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+l", "")], cmd


@pytest.mark.parametrize("cmd", [
    "pc band karun taka", "laptop band karun taka",
    "computer band kara", "system band kara",
    "pc parat suru kara", "laptop parat chalu kara",
    "screen band kara", "display band kara",
    "monitor band kara", "pc jhopva", "laptop jhopva",
    "system jhopva", "user badla", "account badla",
    "झोप मोड चालू कर",
])
def test_power_round9_gated(cmd):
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
    "awaz aikna suru kara", "bolnyacha mode chalu kara",
    "jarvis la aikayla sanga",
])
def test_voice_start_round9_confirm_gated(cmd):
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.intent, p.slots)
    assert p.slots.get("toggle") == "voice_listening", cmd
    assert p.slots.get("enabled") is True, cmd
    assert p.consequential is True, cmd


def test_voice_round9_panel_never_on_unconfirmed(tmp_path):
    panel = _panel(tmp_path)
    for cmd in ("awaz aikna suru kara",
                "bolnyacha mode chalu kara"):
        out = panel.conversation.handle(cmd, session="s251")
        assert out["status"] == "confirm", (cmd, out)
        assert panel.profile.is_enabled(
            "voice_listening") is False


@pytest.mark.parametrize("cmd", [
    "regedit ughda", "elevated cmd ughda",
    "powershell admin ughda", "group policy badla",
    "device manager settings kholo",
    "control panel settings kholo",
    "task manager settings kholo",
    "disk management settings kholo",
    "event viewer settings kholo",
    "services settings kholo",
    "computer management settings kholo",
    "local security policy settings kholo",
    "certificates settings kholo",
    "network connections settings kholo",
    "uninstall settings kholo",
    "fingerprint kadhun taka",
    "updates thambva",
    "driver install kara", "driver update kara",
    "device driver kadha",
    "uefi settings kholo", "firmware settings kholo",
    "tpm settings kholo", "secure boot settings kholo",
    "bitlocker settings kholo",
])
def test_admin_round9_gated(cmd):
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


# ---- H. conditional/reported/past/deferred/negated inert -----
@pytest.mark.parametrize("cmd", [
    "wifi band karen",
    "wifi band karin",
    "mala vatay wifi band karava",
    "bahutek wifi band karen",
    "wifi band karaycha plan ahe",
    "pudhchya aathavdyat wifi band karen",
    "wifi band karaycha hota pan visarlo",
    "baba sangtat wifi band kara",
    "website var lihile wifi band kara",
    "teacher mhanale wifi band kara",
    "wifi band karaycha vichar sodun dila",
    "wifi band karaycha tharav radda kela",
])
def test_toggle_inert_round9(cmd):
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
        return "token=sekrit251"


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
    ("hawai jahaj mode", "airplane_mode",
     "ms-settings:network-airplanemode"),
    ("viman mode", "airplane_mode",
     "ms-settings:network-airplanemode"),
    ("shant mode", "do_not_disturb",
     "ms-settings:notifications"),
    ("ratricha prakash", "night_light",
     "ms-settings:display"),
    ("वायफाय", "wifi", "ms-settings:network-wifi"),
    ("ब्लूटूथ", "bluetooth", "ms-settings:bluetooth"),
    ("डार्क मोड", "dark_mode",
     "ms-settings:personalization-colors"),
    ("wifi\u200b", "wifi", "ms-settings:network-wifi"),
])
def test_executor_alias_identity_round9(toggle, canon, page):
    assert canonical_toggle(toggle) == canon, toggle
    opened = []
    out = _run(_Ctrl([True]), toggle=toggle,
               open_page=opened.append)
    assert opened == [page], toggle
    assert "read-back verified" in out
    assert "sekrit251" not in out


def test_executor_noncontrol_and_secret_readback_no_leak():
    for bad in ({"read_state": lambda: True},
                "token=sekrit251", 42, ["wifi"]):
        with pytest.raises(SettingsToggleError) as err:
            _run(find_control=lambda spec, b=bad: b)
        assert "sekrit251" not in str(err.value)
        assert "not found" in str(err.value)
    ctrl = _Ctrl([False, "token=sekrit251"])
    with pytest.raises(SettingsToggleError) as err:
        _run(find_control=lambda spec: ctrl)
    assert "sekrit251" not in str(err.value)
    assert ctrl.clicks == 1


@pytest.mark.parametrize("poll", [
    -1, "x", None, True, float("nan"), float("inf"), 999])
def test_executor_poll_validated_round9(poll):
    slept = []
    seq = [None]

    def find(spec):
        return seq.pop(0) if seq else _Ctrl([True])

    out = _run(find_control=find, poll_s=poll,
               sleep=slept.append)
    assert "read-back verified" in out
    assert slept and 0 <= slept[0] <= 5.0

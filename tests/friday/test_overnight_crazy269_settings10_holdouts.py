"""Overnight crazy269 holdouts: settings round10.

Unseen shapes probed at base 507309e7 with fakes/tmp only:
round10 pages (installed/feature/quality-updates, store,
signin/require-sign-in, priority/automatic-rules, taskbar
corner/pen-menu/touch-keyboard, start-layout/pinned/
recommended, choose/app/windows-mode, background/lock
picture, mouse-button/scroll/inactive-scroll, touchpad
taps/finger-gestures, typing-insights/hardware-keyboard/
onscreen-keyboard, pen-feedback, audio in/out, mic/speaker
volume, stereo-mix/line-in, night-strength, color/icc
profile, hdr-display, auto-color, saver-threshold, power/
energy usage, storage-spaces/disk-cleanup, backup/restore,
connected/add-device/printer, random-hardware-addresses,
metered/data-limit, proxy-script, network-profile/public/
private, cellular-data/esim/sim-pin, location-default/
geofencing, feedback-frequency/tailored, speech-voices,
magnifier-lens, keyboard/mouse accessibility, sandbox/
hyper-v/vm-platform/wsl/containers, developer-mode,
insider-builds, delivery-advanced, troubleshoot-network/
audio, activation-troubleshoot, account-picture, calendar/
contacts accounts, sync-your-settings, family-members/
other-people, passwordless, language-options/speech-pack,
measurement/calendar-format/week-starts, time-sync/clock/
server, enhanced/classic search, find-my-files, presence/
wake-approach/lock-leave, adaptive/content brightness,
usb-notifications, autoplay-defaults, default-by-file-type,
offline-maps-download/maps-updates, cross-device/resume,
miracast/cast, suggested-actions, voice-access-commands,
captions-language, hello-face/fingerprint, fido,
screensaver-timeout, desktop-icon, taskbar search-box/
alignment/badges, start-recommended, widgets-board,
notification banners/sounds, app-notifications, energy-
threshold, display/pc sleep, network-discovery, remote-
users, smart-app/reputation/pua/attack-surface, defender
offline/full/quick/custom scan, firewall in/out/domain/
private/public, protection-updates, driver-blocklist,
kernel-stack/lsa) planned nothing; Devanagari touchpad/
pen/gaming/account/pin/fingerprint/sleep/wallpaper/start/
search/backup/recovery/volume/security/defender missed and
dakhavshil/gheun-ja/paryant/la-ja/kade-ja/open-karun-
dakhva/kholke frames missed. Status speed/ping/data/
hotspot-devices/bluetooth-device/printer-ready/charging/
charger/auto-brightness/focus/mic-app/activated/disk-
bharla/ram-vapara/gpu/resolution/refresh/scale/default-
pdf/startup-apps/vpn-ip/proxy-address/dns/gateway/
hostname/username/account-type/admin/time-barobar/mic-
mute/headphone/speaker and Hindi/Devanagari twins answered
chat, never read on the exact page. Bare reverse/opposite/
je-ulta/palatun/conditional-flip was arithmetic/ungated;
app/device edge/vlc (desktop flipped system volume!)/meet/
discord/obs/photos/tablet/watch/car/ac/aai-laptop/school/
gharcha/jio ungated. Unsupported variable-refresh/night-
schedule/focus-sessions/widgets/copilot/recall/studio/
color-filters/mouse-keys/onscreen/voice-access (flipped
JARVIS voice_listening!)/voice-typing/eye-control/
transparency/animations/accent/taskbar-alignment/search-
box (fake Google search!)/search-highlights/cloud-search/
indexing/spotlight/slideshow/charging/fast-startup/hybrid/
wake-timers/usb-notifications/shared/phone-link/projecting/
remote-assistance/family/kiosk/orientation/clear-type/
dolby/spatial/loudness/bass/mic-boost/archive/screensaver/
desktop-icons/mouse-buttons/double-click/touchpad-sensitivity/
gestures/speech-recognition/text-suggestions/currency/
number-format/first-day/additional-clock/internet-time/
daylight had no exact-page gated landing. Levels roman
adatis/ekonachalis/sechalis/sattechalis/chhatis/athavan,
Devanagari Marathi/Hindi word numbers and pratishat/feesdi,
payri/notch and takke-relative, thoda-phir/aur-thoda,
ajun-ujad-andhar, andhar-kami, motha/tez volume missed.
Timezone ho-chi-minh/hanoi/tashkent/almaty/novosibirsk/
vladivostok/wellington/phoenix/dallas/houston/atlanta/
miami/boston/bogota/lima/santiago/buenos-aires/reykjavik/
lisbon/dublin/brussels/stockholm/oslo/copenhagen/helsinki/
kyiv/accra/casablanca/algiers/tunis/addis-ababa/beirut/
amman/abu-dhabi/baku/tbilisi/yerevan/kabul/osaka missed,
utc-5-30-space saved plain UTC and utc+13:45 gated,
Devanagari tokyo/vel-kshetra missed. Clipboard dusra-kay/
photo/madhun-paste/dusrya-device-pathva/Hindi-me-kya/copy-
kiya/Devanagari-madhe-kay/majkur-vach missed. Snap ardhyat,
pudhchya/magchya monitor, task-view-dakhva planner,
window-badla, saglya-lapva, top-right/bottom-left and
kopyat planner, Hindi baayein/daayein/neeche and
Devanagari window/khidki/sarva missed. Power zopavun/
nidra/sleep-mode-madhe/hibernate-karun/off-karun/shutdown-
karun/user-switch/screen-display-off/band-kar-do and
Devanagari jhopva ungated. Voice mic-aik/aikaycha/
bolaycha/jarvis-aik/sunna and Devanagari aikne/bolnyacha/
jarvis-aik missed. Admin cmd/terminal/powershell-admin/
group-policy/secpol/gpedit/services-msc/diskpart/msconfig/
system-configuration/task-scheduler/performance/resource/
reliability/memory-diagnostic/credential/certificate/
uninstall-program/system-restore fake-opened ungated;
tpm-saaf planned click+select-all+backspace, file/public-
folder sharing flipped the profile files toggle, sandbox/
wsl/driver-signature/test-signing/kernel/firewall-rule/
port/inbound/hosts/ip-release/adapter/usb/autorun/admin-
account/hello/telnet/ftp/ssh/smb/network-discovery
ungated. Inert baba-ni-sangitle/mitra-mhanala/news-video-
chat-reported/aadhich-band/rahila/visarlo/vichar-nahi/
asel-tar-conditional/lekin-abhi-nahi/Devanagari-karen-
karayche-kela-hota and udya volume/brightness/pc/clipboard
queued as operator work. Executor Devanagari multiword
aliases and ujed/shantata refused.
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


def _panel(tmp_path, name="Asha269"):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name=name)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(profile=profile, store=store)


# ---- A. round10 pages: exact landing, never fake multi-open --
@pytest.mark.parametrize("cmd,uri", [
    ("installed updates settings kholo",
     "ms-settings:windowsupdate"),
    ("feature update settings kholo",
     "ms-settings:windowsupdate"),
    ("quality update settings kholo",
     "ms-settings:windowsupdate"),
    ("microsoft store settings kholo",
     "ms-settings:appsfeatures"),
    ("store apps settings kholo", "ms-settings:appsfeatures"),
    ("app updates settings kholo", "ms-settings:appsfeatures"),
    ("signin options settings kholo",
     "ms-settings:signinoptions"),
    ("require sign in settings kholo",
     "ms-settings:signinoptions"),
    ("priority notifications settings kholo",
     "ms-settings:notifications"),
    ("automatic rules settings kholo",
     "ms-settings:quiethours"),
    ("taskbar corner icons settings kholo",
     "ms-settings:taskbar"),
    ("taskbar corner overflow settings kholo",
     "ms-settings:taskbar"),
    ("pen menu settings kholo", "ms-settings:pen"),
    ("touch keyboard settings kholo", "ms-settings:typing"),
    ("virtual touchpad settings kholo",
     "ms-settings:devices-touchpad"),
    ("start layout settings kholo",
     "ms-settings:personalization-start"),
    ("pinned apps settings kholo",
     "ms-settings:personalization-start"),
    ("recommended section settings kholo",
     "ms-settings:personalization-start"),
    ("choose your mode settings kholo",
     "ms-settings:personalization-colors"),
    ("app mode settings kholo",
     "ms-settings:personalization-colors"),
    ("windows mode settings kholo",
     "ms-settings:personalization-colors"),
    ("background picture settings kholo",
     "ms-settings:personalization-background"),
    ("lock screen status settings kholo",
     "ms-settings:personalization-lock"),
    ("lock screen picture settings kholo",
     "ms-settings:personalization-lock"),
    ("mouse primary button settings kholo",
     "ms-settings:mousetouchpad"),
    ("scroll lines settings kholo",
     "ms-settings:mousetouchpad"),
    ("inactive windows scroll settings kholo",
     "ms-settings:mousetouchpad"),
    ("touchpad taps settings kholo",
     "ms-settings:devices-touchpad"),
    ("three finger gestures settings kholo",
     "ms-settings:devices-touchpad"),
    ("four finger gestures settings kholo",
     "ms-settings:devices-touchpad"),
    ("typing insights settings kholo", "ms-settings:typing"),
    ("hardware keyboard settings kholo",
     "ms-settings:typing"),
    ("onscreen keyboard settings kholo",
     "ms-settings:easeofaccess-keyboard"),
    ("pen feedback settings kholo", "ms-settings:pen"),
    ("audio output settings kholo", "ms-settings:sound"),
    ("audio input settings kholo", "ms-settings:sound"),
    ("microphone volume settings kholo",
     "ms-settings:sound"),
    ("speaker volume settings kholo", "ms-settings:sound"),
    ("stereo mix settings kholo", "ms-settings:sound"),
    ("line in settings kholo", "ms-settings:sound"),
    ("night light strength settings kholo",
     "ms-settings:nightlight"),
    ("color profile settings kholo", "ms-settings:display"),
    ("icc profile settings kholo", "ms-settings:display"),
    ("hdr display settings kholo", "ms-settings:display"),
    ("auto color management settings kholo",
     "ms-settings:display"),
    ("battery saver threshold settings kholo",
     "ms-settings:batterysaver"),
    ("power usage settings kholo",
     "ms-settings:batterysaver"),
    ("energy usage settings kholo",
     "ms-settings:batterysaver"),
    ("storage spaces settings kholo",
     "ms-settings:storagesense"),
    ("disk cleanup settings kholo",
     "ms-settings:storagesense"),
    ("backup options settings kholo", "ms-settings:backup"),
    ("restore files settings kholo", "ms-settings:backup"),
    ("system restore point settings kholo",
     "ms-settings:recovery"),
    ("connected devices settings kholo",
     "ms-settings:bluetooth"),
    ("add device settings kholo", "ms-settings:bluetooth"),
    ("add printer settings kholo", "ms-settings:printers"),
    ("printer properties settings kholo",
     "ms-settings:printers"),
    ("bluetooth discoverable settings kholo",
     "ms-settings:bluetooth"),
    ("random hardware addresses settings kholo",
     "ms-settings:network-wifi"),
    ("metered connection settings kholo",
     "ms-settings:datausage"),
    ("data limit settings kholo", "ms-settings:datausage"),
    ("proxy setup script settings kholo",
     "ms-settings:network-proxy"),
    ("automatic proxy settings kholo",
     "ms-settings:network-proxy"),
    ("network profile settings kholo",
     "ms-settings:network-status"),
    ("public network settings kholo",
     "ms-settings:network-status"),
    ("private network settings kholo",
     "ms-settings:network-status"),
    ("cellular data settings kholo",
     "ms-settings:network-cellular"),
    ("esim settings kholo", "ms-settings:network-cellular"),
    ("sim pin settings kholo",
     "ms-settings:network-cellular"),
    ("location default settings kholo",
     "ms-settings:privacy-location"),
    ("geofencing settings kholo",
     "ms-settings:privacy-location"),
    ("feedback frequency settings kholo",
     "ms-settings:privacy-feedback"),
    ("tailored experiences settings kholo",
     "ms-settings:privacy-general"),
    ("speech voices settings kholo", "ms-settings:speech"),
    ("text to speech settings kholo", "ms-settings:speech"),
    ("magnifier lens settings kholo",
     "ms-settings:easeofaccess-magnifier"),
    ("keyboard accessibility settings kholo",
     "ms-settings:easeofaccess-keyboard"),
    ("mouse accessibility settings kholo",
     "ms-settings:easeofaccess-mouse"),
    ("windows sandbox settings kholo",
     "ms-settings:optionalfeatures"),
    ("hyper v settings kholo",
     "ms-settings:optionalfeatures"),
    ("virtual machine platform settings kholo",
     "ms-settings:optionalfeatures"),
    ("wsl settings kholo", "ms-settings:optionalfeatures"),
    ("windows subsystem linux settings kholo",
     "ms-settings:optionalfeatures"),
    ("containers settings kholo",
     "ms-settings:optionalfeatures"),
    ("developer mode settings kholo",
     "ms-settings:developers"),
    ("insider preview builds settings kholo",
     "ms-settings:windowsinsider"),
    ("delivery optimization advanced settings kholo",
     "ms-settings:delivery-optimization"),
    ("troubleshoot network settings kholo",
     "ms-settings:troubleshoot"),
    ("troubleshoot audio settings kholo",
     "ms-settings:troubleshoot"),
    ("activation troubleshoot settings kholo",
     "ms-settings:activation"),
    ("account picture settings kholo",
     "ms-settings:yourinfo"),
    ("calendar accounts settings kholo",
     "ms-settings:emailandaccounts"),
    ("contacts accounts settings kholo",
     "ms-settings:emailandaccounts"),
    ("sync your settings kholo", "ms-settings:sync"),
    ("family members settings kholo",
     "ms-settings:family-group"),
    ("other people settings kholo",
     "ms-settings:otherusers"),
    ("passwordless settings kholo",
     "ms-settings:signinoptions"),
    ("language options settings kholo",
     "ms-settings:regionlanguage"),
    ("speech pack settings kholo", "ms-settings:speech"),
    ("measurement system settings kholo",
     "ms-settings:regionlanguage"),
    ("calendar format settings kholo",
     "ms-settings:regionlanguage"),
    ("week starts settings kholo",
     "ms-settings:regionlanguage"),
    ("time sync settings kholo",
     "ms-settings:dateandtime"),
    ("sync clock settings kholo",
     "ms-settings:dateandtime"),
    ("time server settings kholo",
     "ms-settings:dateandtime"),
    ("enhanced search settings kholo", "ms-settings:search"),
    ("classic search settings kholo", "ms-settings:search"),
    ("find my files settings kholo", "ms-settings:search"),
    ("presence sensing settings kholo",
     "ms-settings:privacy"),
    ("wake on approach settings kholo",
     "ms-settings:privacy"),
    ("lock on leave settings kholo", "ms-settings:privacy"),
    ("adaptive brightness settings kholo",
     "ms-settings:display"),
    ("content adaptive brightness settings kholo",
     "ms-settings:display"),
    ("usb notifications settings kholo", "ms-settings:usb"),
    ("autoplay defaults settings kholo",
     "ms-settings:autoplay"),
    ("default apps by file type settings kholo",
     "ms-settings:defaultapps"),
    ("offline maps download settings kholo",
     "ms-settings:maps"),
    ("maps updates settings kholo", "ms-settings:maps"),
    ("cross device copy paste settings kholo",
     "ms-settings:crossdevice"),
    ("resume apps settings kholo",
     "ms-settings:crossdevice"),
    ("miracast settings kholo", "ms-settings:project"),
    ("cast settings kholo", "ms-settings:project"),
    ("suggested actions settings kholo",
     "ms-settings:clipboard"),
    ("voice access commands settings kholo",
     "ms-settings:easeofaccess-voiceaccess"),
    ("live captions language settings kholo",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("windows hello face settings kholo",
     "ms-settings:signinoptions"),
    ("hello fingerprint settings kholo",
     "ms-settings:signinoptions"),
    ("fido key settings kholo",
     "ms-settings:signinoptions"),
    ("screensaver timeout settings kholo",
     "ms-settings:themes"),
    ("desktop icon settings kholo", "ms-settings:themes"),
    ("taskbar search box settings kholo",
     "ms-settings:taskbar"),
    ("taskbar alignment settings kholo",
     "ms-settings:taskbar"),
    ("taskbar badges settings kholo",
     "ms-settings:taskbar"),
    ("start recommended settings kholo",
     "ms-settings:personalization-start"),
    ("widgets board settings kholo",
     "ms-settings:taskbar"),
    ("notification banners settings kholo",
     "ms-settings:notifications"),
    ("notification sounds settings kholo",
     "ms-settings:notifications"),
    ("app notifications settings kholo",
     "ms-settings:notifications"),
    ("energy saver threshold settings kholo",
     "ms-settings:batterysaver"),
    ("display sleep settings kholo",
     "ms-settings:powersleep"),
    ("pc sleep settings kholo", "ms-settings:powersleep"),
    ("network discovery settings kholo",
     "ms-settings:network-status"),
    ("remote desktop users settings kholo",
     "ms-settings:remotedesktop"),
    ("smart app control settings kholo",
     "ms-settings:windowsdefender"),
    ("reputation based protection settings kholo",
     "ms-settings:windowsdefender"),
    ("potentially unwanted apps settings kholo",
     "ms-settings:windowsdefender"),
    ("attack surface reduction settings kholo",
     "ms-settings:windowsdefender"),
    ("defender offline scan settings kholo",
     "ms-settings:windowsdefender"),
    ("full scan settings kholo",
     "ms-settings:windowsdefender"),
    ("quick scan settings kholo",
     "ms-settings:windowsdefender"),
    ("custom scan settings kholo",
     "ms-settings:windowsdefender"),
    ("firewall inbound settings kholo",
     "ms-settings:windowsdefender"),
    ("firewall outbound settings kholo",
     "ms-settings:windowsdefender"),
    ("domain firewall settings kholo",
     "ms-settings:windowsdefender"),
    ("private firewall settings kholo",
     "ms-settings:windowsdefender"),
    ("public firewall settings kholo",
     "ms-settings:windowsdefender"),
    ("protection updates settings kholo",
     "ms-settings:windowsdefender"),
    ("vulnerable driver blocklist settings kholo",
     "ms-settings:windowsdefender"),
    ("kernel stack protection settings kholo",
     "ms-settings:windowsdefender"),
    ("lsa protection settings kholo",
     "ms-settings:windowsdefender"),
    ("टचपॅड सेटिंग्ज उघडा",
     "ms-settings:devices-touchpad"),
    ("पेन सेटिंग्ज उघडा", "ms-settings:pen"),
    ("गेमिंग सेटिंग्ज उघडा", "ms-settings:gaming-gamebar"),
    ("अकाउंट सेटिंग्ज उघडा",
     "ms-settings:emailandaccounts"),
    ("पिन सेटिंग्ज उघडा", "ms-settings:signinoptions"),
    ("फिंगरप्रिंट सेटिंग्ज उघडा",
     "ms-settings:signinoptions"),
    ("स्लीप सेटिंग्ज उघडा", "ms-settings:powersleep"),
    ("वॉलपेपर सेटिंग्ज उघडा",
     "ms-settings:personalization-background"),
    ("स्टार्ट सेटिंग्ज उघडा",
     "ms-settings:personalization-start"),
    ("सर्च सेटिंग्ज उघडा", "ms-settings:search"),
    ("बॅकअप सेटिंग्ज उघडा", "ms-settings:backup"),
    ("रिकव्हरी सेटिंग्ज उघडा", "ms-settings:recovery"),
    ("व्हॉल्यूम सेटिंग्ज उघडा", "ms-settings:sound"),
    ("सिक्युरिटी सेटिंग्ज उघडा",
     "ms-settings:windowsdefender"),
    ("डिफेंडर सेटिंग्ज उघडा",
     "ms-settings:windowsdefender"),
])
def test_settings_pages_round10_exact(cmd, uri):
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
    ("wifi settings dakhavshil ka",
     "ms-settings:network-wifi"),
    ("wifi settings madhe gheun ja",
     "ms-settings:network-wifi"),
    ("wifi settings paryant gheun ja",
     "ms-settings:network-wifi"),
    ("wifi settings la ja", "ms-settings:network-wifi"),
    ("wifi settings kade ja", "ms-settings:network-wifi"),
    ("wifi settings open karun dakhva",
     "ms-settings:network-wifi"),
    ("wifi settings kholke dikhao",
     "ms-settings:network-wifi"),
    ("वायफाय सेटिंग्जमध्ये घेऊन जा",
     "ms-settings:network-wifi"),
])
def test_page_frames_round10_exact(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    assert parse(cmd).consequential is False, cmd


# ---- B. state read-back: exact page read, never claimed -------
@pytest.mark.parametrize("cmd,uri", [
    ("wifi speed kiti ahe", "ms-settings:network-wifi"),
    ("download speed kiti ahe",
     "ms-settings:network-status"),
    ("upload speed kiti ahe", "ms-settings:network-status"),
    ("ping kiti ahe", "ms-settings:network-status"),
    ("data kiti vaprala", "ms-settings:datausage"),
    ("data usage kiti ahe", "ms-settings:datausage"),
    ("hotspot la kiti devices jodle ahet",
     "ms-settings:network-mobilehotspot"),
    ("bluetooth la konta device jodle ahe",
     "ms-settings:bluetooth"),
    ("printer ready ahe ka", "ms-settings:printers"),
    ("battery charging ahe ka", "ms-settings:batterysaver"),
    ("charger jodle ahe ka", "ms-settings:batterysaver"),
    ("brightness auto ahe ka", "ms-settings:display"),
    ("focus chalu ahe ka", "ms-settings:quiethours"),
    ("mic permission konta app la ahe",
     "ms-settings:privacy-microphone"),
    ("windows activated ahe ka", "ms-settings:activation"),
    ("activation zale ahe ka", "ms-settings:activation"),
    ("disk kiti bharla ahe", "ms-settings:storagesense"),
    ("ram vapara kiti ahe", "ms-settings:about"),
    ("gpu konta ahe",
     "ms-settings:display-advancedgraphics"),
    ("graphics card konta ahe",
     "ms-settings:display-advancedgraphics"),
    ("screen resolution kay ahe", "ms-settings:display"),
    ("refresh rate kiti ahe",
     "ms-settings:display-advanced"),
    ("display scale kiti ahe", "ms-settings:display"),
    ("default pdf app konta ahe",
     "ms-settings:defaultapps"),
    ("startup la konte apps ahet",
     "ms-settings:startupapps"),
    ("vpn ip kay ahe", "ms-settings:network-vpn"),
    ("proxy address kay ahe", "ms-settings:network-proxy"),
    ("dns konta ahe", "ms-settings:network-status"),
    ("gateway kay ahe", "ms-settings:network-status"),
    ("hostname kay ahe", "ms-settings:about"),
    ("username kay ahe", "ms-settings:yourinfo"),
    ("account type konta ahe", "ms-settings:yourinfo"),
    ("admin account ahe ka", "ms-settings:yourinfo"),
    ("time barobar ahe ka", "ms-settings:dateandtime"),
    ("mic mute ahe ka", "ms-settings:sound"),
    ("headphone jodle ahe ka", "ms-settings:sound"),
    ("speaker jodle ahe ka", "ms-settings:sound"),
    ("wifi speed kitni hai", "ms-settings:network-wifi"),
    ("battery charging ho rahi hai kya",
     "ms-settings:batterysaver"),
    ("ram kitni hai", "ms-settings:about"),
    ("processor kaun sa hai", "ms-settings:about"),
    ("windows version kaun sa hai", "ms-settings:about"),
    ("ip address kya hai", "ms-settings:network-status"),
    ("बॅटरी चार्जिंग आहे का", "ms-settings:batterysaver"),
    ("प्रोसेसर कोणता आहे", "ms-settings:about"),
    ("विंडोज व्हर्जन कोणते आहे", "ms-settings:about"),
    ("वायफाय स्पीड किती आहे",
     "ms-settings:network-wifi"),
])
def test_state_question_round10_reads_exact(cmd, uri):
    steps = _steps(_plan_clause(cmd))
    assert steps == [("open", uri, ""), ("read", "", "")] or \
        steps == [("open", uri, "")], (cmd, steps)
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd
    assert p.slots.get("read_only") is True, (cmd, p.slots)


# ---- C. bare flip / app-device identity gated ----------------
@pytest.mark.parametrize("cmd", [
    "wifi reverse kara", "wifi opposite kara",
    "wifi je ahe tyachya ulta kara",
    "bluetooth palatun taka",
    "wifi on asel tar band band asel tar on kara",
    "वायफाय उलट कर",
    "edge madhe dark mode chalu kara",
    "vlc volume vadhav",
    "meet mic band kara", "discord mic band kara",
    "obs camera band kara",
    "photos app madhe dark mode chalu kara",
    "tablet cha wifi band kara",
    "watch cha bluetooth band kara",
    "car cha bluetooth band kara",
    "ac cha wifi band kara",
    "aai chya laptop cha volume vadhav",
    "school cha wifi band kara",
    "gharcha wifi band kara",
    "jio wifi band kara",
])
def test_flip_and_app_device_round10_gated(cmd):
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
    ("variable refresh chalu kara",
     "ms-settings:display-advanced"),
    ("night light schedule chalu kara",
     "ms-settings:nightlight"),
    ("focus sessions chalu kara", "ms-settings:quiethours"),
    ("widgets band kara", "ms-settings:taskbar"),
    ("copilot band kara", "ms-settings:privacy"),
    ("recall band kara", "ms-settings:privacy"),
    ("background blur chalu kara", "ms-settings:camera"),
    ("eye contact chalu kara", "ms-settings:camera"),
    ("color filters chalu kara",
     "ms-settings:easeofaccess-colorfilter"),
    ("mouse keys chalu kara",
     "ms-settings:easeofaccess-mouse"),
    ("on screen keyboard chalu kara",
     "ms-settings:easeofaccess-keyboard"),
    ("voice access chalu kara",
     "ms-settings:easeofaccess-voiceaccess"),
    ("voice typing chalu kara", "ms-settings:speech"),
    ("dictation chalu kara", "ms-settings:speech"),
    ("eye control chalu kara",
     "ms-settings:easeofaccess-eyecontrol"),
    ("transparency band kara",
     "ms-settings:personalization-colors"),
    ("animations band kara",
     "ms-settings:easeofaccess-visualeffects"),
    ("accent color badla",
     "ms-settings:personalization-colors"),
    ("taskbar alignment center kara",
     "ms-settings:taskbar"),
    ("search box lapva", "ms-settings:taskbar"),
    ("widgets lapva", "ms-settings:taskbar"),
    ("snap layouts band kara",
     "ms-settings:multitasking"),
    ("search highlights band kara", "ms-settings:search"),
    ("cloud search band kara",
     "ms-settings:search-permissions"),
    ("indexing band kara", "ms-settings:search"),
    ("spotlight band kara",
     "ms-settings:personalization-lock"),
    ("slideshow chalu kara",
     "ms-settings:personalization-background"),
    ("optimized charging band kara",
     "ms-settings:batterysaver"),
    ("fast startup chalu kara", "ms-settings:powersleep"),
    ("hybrid sleep band kara", "ms-settings:powersleep"),
    ("wake timers band kara", "ms-settings:powersleep"),
    ("usb notifications band kara", "ms-settings:usb"),
    ("shared experiences band kara",
     "ms-settings:crossdevice"),
    ("phone link band kara", "ms-settings:mobile-devices"),
    ("projecting band kara", "ms-settings:project"),
    ("remote assistance band kara",
     "ms-settings:remotedesktop"),
    ("family safety band kara",
     "ms-settings:family-group"),
    ("kiosk band kara", "ms-settings:otherusers"),
    ("orientation portrait kara", "ms-settings:display"),
    ("clear type chalu kara", "ms-settings:fonts"),
    ("dolby atmos chalu kara", "ms-settings:sound"),
    ("spatial audio chalu kara", "ms-settings:sound"),
    ("loudness equalization chalu kara",
     "ms-settings:sound"),
    ("bass boost chalu kara", "ms-settings:sound"),
    ("mic boost vadhav", "ms-settings:sound"),
    ("archive apps band kara", "ms-settings:appsfeatures"),
    ("screensaver chalu kara", "ms-settings:themes"),
    ("desktop icons lapva", "ms-settings:themes"),
    ("mouse buttons swap kara",
     "ms-settings:mousetouchpad"),
    ("double click speed vadhav",
     "ms-settings:mousetouchpad"),
    ("touchpad sensitivity vadhav",
     "ms-settings:devices-touchpad"),
    ("gestures band kara",
     "ms-settings:devices-touchpad"),
    ("speech recognition chalu kara",
     "ms-settings:speech"),
    ("text suggestions band kara", "ms-settings:typing"),
    ("currency rupees kara",
     "ms-settings:regionlanguage"),
    ("number format badla", "ms-settings:regionlanguage"),
    ("first day monday kara",
     "ms-settings:regionlanguage"),
    ("additional clock add kara",
     "ms-settings:dateandtime"),
    ("internet time sync kara",
     "ms-settings:dateandtime"),
    ("daylight saving band kara",
     "ms-settings:dateandtime"),
])
def test_unsupported_toggle_round10_gated(cmd, uri):
    assert _steps(_plan_clause(cmd)) == [("open", uri, "")], cmd
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", (cmd, p.slots)


# ---- D. brightness / volume levels and relative --------------
@pytest.mark.parametrize("cmd,action,target", [
    ("brightness adatis takke theva", "brightness", "0.38"),
    ("brightness ekonachalis takke theva",
     "brightness", "0.39"),
    ("brightness sechalis takke theva",
     "brightness", "0.46"),
    ("brightness sattechalis takke theva",
     "brightness", "0.47"),
    ("volume chhatis takke kara", "volume", "0.36"),
    ("volume athavan takke kara", "volume", "0.58"),
    ("प्रकाश अडतीस टक्के ठेवा", "brightness", "0.38"),
    ("प्रकाश एकोणचाळीस टक्के ठेवा", "brightness", "0.39"),
    ("प्रकाश सत्तेचाळीस टक्के ठेवा", "brightness", "0.47"),
    ("प्रकाश अठ्ठेचाळीस टक्के ठेवा", "brightness", "0.48"),
    ("प्रकाश एकोणसाठ टक्के ठेवा", "brightness", "0.59"),
    ("प्रकाश सदुसष्ट टक्के ठेवा", "brightness", "0.67"),
    ("प्रकाश अडुसष्ट टक्के ठेवा", "brightness", "0.68"),
    ("प्रकाश सत्याहत्तर टक्के ठेवा", "brightness", "0.77"),
    ("प्रकाश अठ्ठ्याहत्तर टक्के ठेवा", "brightness", "0.78"),
    ("प्रकाश ब्याऐंशी टक्के ठेवा", "brightness", "0.82"),
    ("प्रकाश त्र्याऐंशी टक्के ठेवा", "brightness", "0.83"),
    ("प्रकाश सत्याऐंशी टक्के ठेवा", "brightness", "0.87"),
    ("प्रकाश अठ्ठ्याऐंशी टक्के ठेवा", "brightness", "0.88"),
    ("प्रकाश ब्याण्णव टक्के ठेवा", "brightness", "0.92"),
    ("प्रकाश त्र्याण्णव टक्के ठेवा", "brightness", "0.93"),
    ("प्रकाश सत्याण्णव टक्के ठेवा", "brightness", "0.97"),
    ("प्रकाश अठ्ठ्याण्णव टक्के ठेवा", "brightness", "0.98"),
    ("प्रकाश नव्व्याण्णव टक्के ठेवा", "brightness", "0.99"),
    ("आवाज सैंतीस प्रतिशत रखो", "volume", "0.37"),
    ("आवाज अड़तीस प्रतिशत रखो", "volume", "0.38"),
    ("आवाज उनतालीस प्रतिशत रखो", "volume", "0.39"),
    ("आवाज सैंतालीस प्रतिशत रखो", "volume", "0.47"),
    ("आवाज अड़तालीस प्रतिशत रखो", "volume", "0.48"),
    ("आवाज उनचास प्रतिशत रखो", "volume", "0.49"),
    ("आवाज सत्तावन प्रतिशत रखो", "volume", "0.57"),
    ("आवाज अट्ठावन प्रतिशत रखो", "volume", "0.58"),
    ("आवाज उनसठ प्रतिशत रखो", "volume", "0.59"),
    ("आवाज सरसठ प्रतिशत रखो", "volume", "0.67"),
    ("आवाज अड़सठ प्रतिशत रखो", "volume", "0.68"),
    ("आवाज उनहत्तर प्रतिशत रखो", "volume", "0.69"),
    ("आवाज सतहत्तर प्रतिशत रखो", "volume", "0.77"),
    ("आवाज अठहत्तर प्रतिशत रखो", "volume", "0.78"),
    ("आवाज उनासी प्रतिशत रखो", "volume", "0.79"),
    ("आवाज इक्यासी प्रतिशत रखो", "volume", "0.81"),
    ("आवाज बयासी प्रतिशत रखो", "volume", "0.82"),
    ("आवाज तिरासी प्रतिशत रखो", "volume", "0.83"),
    ("आवाज सत्तासी प्रतिशत रखो", "volume", "0.87"),
    ("आवाज अट्ठासी प्रतिशत रखो", "volume", "0.88"),
    ("आवाज नवासी प्रतिशत रखो", "volume", "0.89"),
    ("आवाज इक्यानवे प्रतिशत रखो", "volume", "0.91"),
    ("आवाज पचास फीसदी रखो", "volume", "0.50"),
    ("brightness ek payri vadhav", "brightness", "up"),
    ("volume ek notch vadhav", "volume", "up"),
    ("awaz don payrya kami kara", "volume", "down"),
    ("brightness pach takke vadhav", "brightness", "up"),
    ("volume das takke kami kara", "volume", "down"),
    ("brightness 10 takke ne vadhav", "brightness", "up"),
    ("awaz 20 takke vadhav", "volume", "up"),
    ("brightness thoda phir badhao", "brightness", "up"),
    ("awaz aur thoda kam karo", "volume", "down"),
    ("screen ajun ujad kara", "brightness", "up"),
    ("screen ajun andhar kara", "brightness", "down"),
    ("andhar kami kara", "brightness", "up"),
    ("awaz motha kara", "volume", "up"),
    ("sound motha kara", "volume", "up"),
    ("आवाज मोठा कर", "volume", "up"),
    ("प्रकाश अजून वाढव", "brightness", "up"),
    ("स्क्रीन उजाड कर", "brightness", "up"),
])
def test_level_round10_planner(cmd, action, target):
    assert _steps(_plan_clause(cmd)) == [
        (action, target, "")], cmd


@pytest.mark.parametrize("cmd,target", [
    ("volume chhatis takke kara", "36"),
    ("volume athavan takke kara", "58"),
    ("volume adatis takke kara", "38"),
])
def test_volume_round10_desktop(cmd, target):
    steps = _steps(match_desktop_command(cmd))
    assert steps and steps[0][0] == "volume", (cmd, steps)
    assert steps[0][1] == "set", (cmd, steps)
    assert steps[0][2] == target, (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "brightness ekashevis takke theva",
    "volume donashe takke kara",
    "volume minus pach takke kara",
    "brightness -5 takke theva",
    "volume 101 takke kara",
])
def test_level_out_of_range_round10_never_planned(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd


# ---- E. timezone identity: cities, space offset, invalid -----
@pytest.mark.parametrize("cmd,value", [
    ("timezone ho chi minh karo", "Asia/Ho_Chi_Minh"),
    ("timezone hanoi karo", "Asia/Ho_Chi_Minh"),
    ("timezone tashkent karo", "Asia/Tashkent"),
    ("timezone almaty karo", "Asia/Almaty"),
    ("timezone novosibirsk karo", "Asia/Novosibirsk"),
    ("timezone vladivostok karo", "Asia/Vladivostok"),
    ("timezone wellington karo", "Pacific/Auckland"),
    ("timezone phoenix karo", "America/Phoenix"),
    ("timezone dallas karo", "America/Chicago"),
    ("timezone houston karo", "America/Chicago"),
    ("timezone atlanta karo", "America/New_York"),
    ("timezone miami karo", "America/New_York"),
    ("timezone boston karo", "America/New_York"),
    ("timezone bogota karo", "America/Bogota"),
    ("timezone lima karo", "America/Lima"),
    ("timezone santiago karo", "America/Santiago"),
    ("timezone buenos aires karo",
     "America/Argentina/Buenos_Aires"),
    ("timezone reykjavik karo", "Atlantic/Reykjavik"),
    ("timezone lisbon karo", "Europe/Lisbon"),
    ("timezone dublin karo", "Europe/Dublin"),
    ("timezone brussels karo", "Europe/Brussels"),
    ("timezone stockholm karo", "Europe/Stockholm"),
    ("timezone oslo karo", "Europe/Oslo"),
    ("timezone copenhagen karo", "Europe/Copenhagen"),
    ("timezone helsinki karo", "Europe/Helsinki"),
    ("timezone kyiv karo", "Europe/Kyiv"),
    ("timezone accra karo", "Africa/Accra"),
    ("timezone casablanca karo", "Africa/Casablanca"),
    ("timezone algiers karo", "Africa/Algiers"),
    ("timezone tunis karo", "Africa/Tunis"),
    ("timezone addis ababa karo", "Africa/Addis_Ababa"),
    ("timezone beirut karo", "Asia/Beirut"),
    ("timezone amman karo", "Asia/Amman"),
    ("timezone abu dhabi karo", "Asia/Dubai"),
    ("timezone baku karo", "Asia/Baku"),
    ("timezone tbilisi karo", "Asia/Tbilisi"),
    ("timezone yerevan karo", "Asia/Yerevan"),
    ("timezone kabul karo", "Asia/Kabul"),
    ("timezone osaka karo", "Asia/Tokyo"),
    ("timezone utc+13:45 karo", "Pacific/Chatham"),
    ("timezone utc 5 30 karo", "Asia/Kolkata"),
    ("टाइमझोन टोकियो कर", "Asia/Tokyo"),
    ("वेळ क्षेत्र टोकियो ठेवा", "Asia/Tokyo"),
])
def test_timezone_round10_canonical(cmd, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots.get("field") == "timezone", (cmd, p.slots)
    assert p.slots.get("value") == value, (cmd, p.slots)


@pytest.mark.parametrize("cmd", [
    "timezone utc+15 karo", "timezone utc+14:30 karo",
    "timezone utc+5:15 karo", "timezone gmt+25 karo",
    "timezone asia/kolkataa karo",
    "timezone america/new_yorkk karo",
    "timezone europe/londonn karo",
    "timezone mars/olympus karo",
    "timezone cst karo", "timezone mst karo",
    "timezone hst karo", "timezone akst karo",
    "timezone aest karo", "timezone nzst karo",
    "timezone bst karo", "timezone cet karo",
    "timezone jst karo", "timezone kst karo",
    "timezone sgt karo", "timezone hkt karo",
    "timezone utc 5 15 karo",
])
def test_timezone_invalid_round10_never_saved(cmd):
    p = parse(cmd)
    assert p.intent != "settings_set", (cmd, p.slots)
    assert p.consequential is True, (cmd, p.intent, p.slots)


# ---- F. clipboard / snap / window ----------------------------
@pytest.mark.parametrize("cmd", [
    "clipboard madhe dusra kay ahe",
    "copy kelela photo dakhva",
    "clipboard cha photo dakhva",
    "clipboard me kya hai batao",
    "copy kiya hua text dikhao",
    "क्लिपबोर्डमध्ये काय आहे",
    "कॉपी केलेला मजकूर वाच",
])
def test_clipboard_content_round10_read(cmd):
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+v", ""), ("read", "", "")], cmd
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.slots.get("read_only") is True, (cmd, p.slots)
    assert p.consequential is False, cmd


@pytest.mark.parametrize("cmd", [
    "clipboard madhle sagle delete kara",
    "clipboard history delete kara",
    "clipboard pin kadha",
    "clipboard dusrya device var pathva",
    "clipboard saaf kar do",
    "क्लिपबोर्ड साफ करून टाक",
])
def test_clipboard_clear_round10_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


def test_clipboard_paste_round10_chord():
    assert _steps(_plan_clause(
        "clipboard madhun paste kara")) == [
        ("key", "ctrl+v", "")]


@pytest.mark.parametrize("cmd,key", [
    ("window davya ardhyat theva", "win+left"),
    ("window ujvya ardhyat theva", "win+right"),
    ("window varchya ardhyat theva", "win+up"),
    ("window khalchya ardhyat theva", "win+down"),
    ("window pudhchya monitor var pathva",
     "win+shift+right"),
    ("window magchya monitor var pathva",
     "win+shift+left"),
    ("task view dakhva", "win+tab"),
    ("window badla", "alt+tab"),
    ("khidki badla", "alt+tab"),
    ("saglya khidkya lapva", "win+m"),
    ("window baayein taraf rakho", "win+left"),
    ("window daayein taraf rakho", "win+right"),
    ("window neeche rakho", "win+down"),
    ("khidki baayein karo", "win+left"),
    ("विंडो डावीकडे ठेवा", "win+left"),
    ("विंडो उजवीकडे ठेवा", "win+right"),
    ("खिडकी मोठी कर", "win+up"),
    ("खिडकी लहान कर", "win+down"),
    ("सर्व खिडक्या लहान कर", "win+m"),
])
def test_snap_window_round10_chords(cmd, key):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", key, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", key, "")], cmd


@pytest.mark.parametrize("cmd,keys", [
    ("window top right kara", ["win+right", "win+up"]),
    ("window bottom left kara", ["win+left", "win+down"]),
    ("window davya khalchya kopyat theva",
     ["win+left", "win+down"]),
    ("window ujvya varchya kopyat theva",
     ["win+right", "win+up"]),
])
def test_snap_corner_round10_chords(cmd, keys):
    assert _steps(_plan_clause(cmd)) == [
        ("key", k, "") for k in keys], cmd
    desk = _steps(match_desktop_command(cmd))
    assert desk == [("key", k, "") for k in keys], (cmd, desk)


# ---- G. power / voice / admin gating -------------------------
@pytest.mark.parametrize("cmd", [
    "laptop zopavun taka", "pc nidra mode madhe taka",
    "sleep mode madhe taka", "hibernate karun taka",
    "pc off karun taka", "laptop off kara",
    "shutdown karun taka", "user switch karun taka",
    "screen off karun taka", "display off kara",
    "screen band kar do", "पीसी झोपव",
])
def test_power_round10_gated(cmd):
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
    "mic chalu karun aik", "aikaycha mode suru kara",
    "bolaycha mode chalu kara", "jarvis aik",
    "awaaz sunna shuru karo", "bolna sunna chalu karo",
    "आवाज ऐकणे सुरू कर", "बोलण्याचा मोड चालू कर",
    "जार्विस ऐक",
])
def test_voice_start_round10_confirm_gated(cmd):
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.intent, p.slots)
    assert p.slots.get("toggle") == "voice_listening", cmd
    assert p.slots.get("enabled") is True, cmd
    assert p.consequential is True, cmd


def test_voice_round10_panel_never_on_unconfirmed(tmp_path):
    panel = _panel(tmp_path)
    for cmd in ("aikaycha mode suru kara",
                "bolaycha mode chalu kara"):
        out = panel.conversation.handle(cmd, session="s269")
        assert out["status"] == "confirm", (cmd, out)
        assert panel.profile.is_enabled(
            "voice_listening") is False


@pytest.mark.parametrize("cmd", [
    "cmd admin madhe ughda", "terminal admin ughda",
    "powershell administrator mhanun ughda",
    "registry editor ughda", "group policy editor ughda",
    "local group policy ughda", "secpol ughda",
    "gpedit ughda", "services msc ughda",
    "diskpart ughda", "msconfig ughda",
    "system configuration ughda",
    "task scheduler ughda", "performance monitor ughda",
    "resource monitor ughda", "reliability monitor ughda",
    "windows memory diagnostic ughda",
    "credential manager ughda", "certificate manager ughda",
    "uninstall program ughda", "system restore ughda",
    "tpm saaf kara", "windows sandbox chalu kara",
    "wsl install kara", "driver signature band kara",
    "test signing chalu kara", "kernel debugging chalu kara",
    "firewall rule banva", "port ughda 8080",
    "inbound rule add kara", "hosts file badla",
    "ip release kara", "network adapter disable kara",
    "wifi adapter band kara", "ethernet adapter band kara",
    "bluetooth adapter band kara", "camera driver band kara",
    "mic driver band kara", "usb port band kara",
    "usb storage band kara", "autorun chalu kara",
    "admin account chalu kara", "hello band kara",
    "telnet chalu kara", "ftp server chalu kara",
    "ssh server chalu kara", "smb chalu kara",
    "file sharing chalu kara", "network discovery chalu kara",
    "public folder sharing chalu kara",
])
def test_admin_round10_gated(cmd):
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
    "baba ni sangitle wifi band karayala",
    "mitra mhanala wifi band kar",
    "news madhe sangitle wifi band kara",
    "video madhe dakhavle wifi band kara",
    "chat madhe lihile wifi band kara",
    "wifi aadhich band ahe",
    "wifi band karaycha rahila",
    "wifi band karayla visarlo",
    "wifi band karnyacha vichar nahi",
    "battery kami asel tar wifi band kara",
    "wifi slow asel tar band kara",
    "ghari nasel tar wifi band kara",
    "wifi band karna hai lekin abhi nahi",
    "वायफाय उद्या बंद करेन",
    "वायफाय बंद करायचे नाही",
    "वायफाय बंद केला होता",
    "volume udya vadhav",
    "brightness nantar kami karen",
    "pc udya band karen",
    "clipboard udya saaf karen",
])
def test_toggle_inert_round10(cmd):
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
        return "token=sekrit269"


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
    ("हवाई जहाज मोड", "airplane_mode",
     "ms-settings:network-airplanemode"),
    ("शांत मोड", "do_not_disturb",
     "ms-settings:notifications"),
    ("रात्रीचा प्रकाश", "night_light",
     "ms-settings:display"),
    ("अंधार मोड", "dark_mode",
     "ms-settings:personalization-colors"),
    ("shantata mode", "do_not_disturb",
     "ms-settings:notifications"),
])
def test_executor_alias_identity_round10(toggle, canon, page):
    assert canonical_toggle(toggle) == canon, toggle
    opened = []
    out = _run(_Ctrl([True]), toggle=toggle,
               open_page=opened.append)
    assert opened == [page], toggle
    assert "read-back verified" in out
    assert "sekrit269" not in out


def test_executor_raising_adapters_no_leak_round10():
    def raiser(*_a, **_k):
        raise RuntimeError("token=sekrit269")

    class BadRead:
        def read_state(self):
            raise RuntimeError("token=sekrit269")

        def click(self):
            return None

    class BadClick:
        def read_state(self):
            return False

        def click(self):
            raise RuntimeError("token=sekrit269")

    for kw in ({"open_page": raiser},
               {"find_control": raiser},
               {"find_control": lambda spec: BadRead()},
               {"find_control": lambda spec: BadClick()}):
        with pytest.raises(SettingsToggleError) as err:
            _run(_Ctrl([True]), **kw)
        assert "sekrit269" not in str(err.value)
        assert "not verified" in str(err.value)


@pytest.mark.parametrize("attempts", [
    0, -1, "x", None, True, 999, 2.5,
    float("nan"), float("inf")])
def test_executor_attempts_bounded_round10(attempts):
    calls = [0]

    def find(spec):
        calls[0] += 1
        return None

    with pytest.raises(SettingsToggleError) as err:
        _run(find_control=find, attempts=attempts)
    assert "not found" in str(err.value)
    assert 1 <= calls[0] <= 100


@pytest.mark.parametrize("want", ["yes", 1, None, "on"])
def test_executor_want_validated_round10(want):
    ctrl = _Ctrl([True])
    with pytest.raises(SettingsToggleError):
        _run(ctrl, want=want)
    assert ctrl.clicks == 0


@pytest.mark.parametrize("val", [
    1, 0, "true", "on", [], {"token": "sekrit269"}, None])
def test_executor_readback_nonbool_no_leak_round10(val):
    ctrl = _Ctrl([val])
    with pytest.raises(SettingsToggleError) as err:
        _run(ctrl)
    assert "sekrit269" not in str(err.value)
    assert ctrl.clicks == 0

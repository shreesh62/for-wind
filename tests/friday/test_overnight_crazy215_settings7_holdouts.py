"""Overnight crazy215 holdouts: settings round7.

Unseen shapes probed at base 1b87fcc1 with fakes/tmp only:
round7 pages (time-and-language/language-and-region/
update-and-security/email-and-accounts/family-and-other-
users split into fake multi-opens; game-mode/captures/xbox-
networking/graphics/scale/resolution/refresh/mouse-speed/
autocorrect/energy-saver/clipboard-history/dictation/
country/date-format/video-playback/privacy-general/radios/
other-devices/automatic-downloads/tasks/eye-tracker/speech-
privacy/inking/mono-audio/hearing/visual-effects/text-
cursor/sticky-keys/live-captions/accent/search-permissions/
start-menu/adapter/dns/ip/known-networks/camera-devices/
pen-and-ink/file-history/recovery-options/troubleshooters/
app-volume/privacy-identity/dynamic-lock/cleanup/storage-
sense/dark-mode/screen) planned nothing or fake apps.
ki-setting, settings-madhe-ja, dakhva/dikhao and jara/mala
frames and Devanagari screen/mouse/bhasha/vel/tarikh/
storage/font/taskbar/vpn/proxy/ethernet/dakhva nouns
missed. Status aahe/sthiti-kya-hai/kitna-kitni-kiti/
timezone/hotspot/location/connected/internet/net/wifi-
network answered chat/JARVIS/browser-toggle, never read
on the exact page. hawai-jahaj/viman roman, shant mode,
ratricha prakash, karun-taka/de, krupaya/jara prefix and
verb-final enable/disable toggles planned nothing;
unsupported hotspot/vpn/location/battery-saver/clipboard
toggles had no exact-page landing. Brightness/volume
ujed/prakash/awaz word levels, Devanagari pannas/sattar/
takke/digits, thoda-sa/ajun/ujala relative and mute/
full/zero planner shapes missed. Timezone city names
planned nothing and kolkata-set/new-york-set/UTC+5:30/
GMT-5 saved mangled or wrong-offset zones; automatic
timezone queued ungated. Clipboard itihas-dakhva/content
read missed, rikama/history-band/sync ungated. Snap
left/right-la/davikade/ujavikade/bajula/var/khali/lahan/
mothi/khidki/current-close/move-left-half missed. Power
computer-Devanagari/shutdown-thambva and voice bolna/
bolayla/awaaz-suru queued ungated. Inert vichar-ahe/past-
kela-hota/tyane-kele/sanga-tyala/if-slow/karu-naka/
karaycha-nahi/udya-toggle/thodya-velane queued live.
Admin encryption/safe-mode/pc-reset/reinstall/product-
key/activation-key/admin-permission/administrator/tpm/
antivirus-Devanagari/update-band/bios-madhe-ja ungated
or clarified. Executor unknown-name/desired/read-back
errors echoed raw secret-shaped text; poll_s was
unvalidated. Voice OFF, T21 gated. No PC/sends/quota.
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


def _panel(tmp_path, name="Asha215"):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name=name)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(profile=profile, store=store)


# ---- A. round7 pages: exact landing, never fake multi-open ----
@pytest.mark.parametrize("cmd,uri", [
    ("time and language settings kholo",
     "ms-settings:dateandtime"),
    ("language and region settings kholo",
     "ms-settings:regionlanguage"),
    ("region and language settings kholo",
     "ms-settings:regionlanguage"),
    ("update and security settings kholo",
     "ms-settings:windowsupdate"),
    ("email and accounts settings kholo",
     "ms-settings:emailandaccounts"),
    ("family and other users settings kholo",
     "ms-settings:otherusers"),
    ("game mode settings kholo",
     "ms-settings:gaming-gamemode"),
    ("captures settings kholo", "ms-settings:gaming-gamedvr"),
    ("xbox networking settings kholo",
     "ms-settings:gaming-xboxnetworking"),
    ("graphics settings kholo",
     "ms-settings:display-advancedgraphics"),
    ("display scale settings kholo", "ms-settings:display"),
    ("scaling settings kholo", "ms-settings:display"),
    ("resolution settings kholo", "ms-settings:display"),
    ("refresh rate settings kholo",
     "ms-settings:display-advanced"),
    ("multiple displays settings kholo",
     "ms-settings:display"),
    ("monitor settings kholo", "ms-settings:display"),
    ("mouse speed settings kholo",
     "ms-settings:mousetouchpad"),
    ("pointer speed settings kholo",
     "ms-settings:mousetouchpad"),
    ("touchpad gestures settings kholo",
     "ms-settings:devices-touchpad"),
    ("autocorrect settings kholo", "ms-settings:typing"),
    ("spellcheck settings kholo", "ms-settings:typing"),
    ("energy saver settings kholo",
     "ms-settings:batterysaver"),
    ("energy recommendations settings kholo",
     "ms-settings:batterysaver"),
    ("hibernate settings kholo", "ms-settings:powersleep"),
    ("clipboard history settings kholo",
     "ms-settings:clipboard"),
    ("clipboard sync settings kholo",
     "ms-settings:clipboard"),
    ("dictation settings kholo", "ms-settings:speech"),
    ("voice typing settings kholo", "ms-settings:speech"),
    ("country or region settings kholo",
     "ms-settings:regionlanguage"),
    ("date format settings kholo",
     "ms-settings:regionlanguage"),
    ("time format settings kholo",
     "ms-settings:regionlanguage"),
    ("video playback settings kholo",
     "ms-settings:videoplayback"),
    ("general privacy settings kholo",
     "ms-settings:privacy-general"),
    ("privacy general settings kholo",
     "ms-settings:privacy-general"),
    ("radios permissions settings kholo",
     "ms-settings:privacy-radios"),
    ("other devices permissions settings kholo",
     "ms-settings:privacy-otherdevices"),
    ("automatic file downloads settings kholo",
     "ms-settings:privacy-automaticfiledownloads"),
    ("tasks permissions settings kholo",
     "ms-settings:privacy-tasks"),
    ("eye tracker settings kholo",
     "ms-settings:privacy-eyetracker"),
    ("speech privacy settings kholo",
     "ms-settings:privacy-speech"),
    ("inking settings kholo",
     "ms-settings:privacy-speechtyping"),
    ("typing personalization settings kholo",
     "ms-settings:privacy-speechtyping"),
    ("mono audio settings kholo",
     "ms-settings:easeofaccess-audio"),
    ("hearing devices settings kholo",
     "ms-settings:easeofaccess-hearing"),
    ("visual effects settings kholo",
     "ms-settings:easeofaccess-visualeffects"),
    ("animation effects settings kholo",
     "ms-settings:easeofaccess-visualeffects"),
    ("transparency effects settings kholo",
     "ms-settings:easeofaccess-visualeffects"),
    ("text cursor settings kholo",
     "ms-settings:easeofaccess-textcursor"),
    ("sticky keys settings kholo",
     "ms-settings:easeofaccess-keyboard"),
    ("filter keys settings kholo",
     "ms-settings:easeofaccess-keyboard"),
    ("toggle keys settings kholo",
     "ms-settings:easeofaccess-keyboard"),
    ("on screen keyboard settings kholo",
     "ms-settings:easeofaccess-keyboard"),
    ("live captions settings kholo",
     "ms-settings:easeofaccess-closedcaptioning"),
    ("accent color settings kholo",
     "ms-settings:personalization-colors"),
    ("search permissions settings kholo",
     "ms-settings:search-permissions"),
    ("searching windows settings kholo",
     "ms-settings:search"),
    ("start menu settings kholo",
     "ms-settings:personalization-start"),
    ("network adapter settings kholo",
     "ms-settings:network-advancedsettings"),
    ("adapter options settings kholo",
     "ms-settings:network-advancedsettings"),
    ("advanced network settings kholo",
     "ms-settings:network-advancedsettings"),
    ("dns settings kholo", "ms-settings:network"),
    ("ip settings kholo", "ms-settings:network"),
    ("manage known networks settings kholo",
     "ms-settings:network-wifi"),
    ("camera devices settings kholo", "ms-settings:camera"),
    ("pen and windows ink settings kholo",
     "ms-settings:pen"),
    ("file history settings kholo", "ms-settings:backup"),
    ("windows backup settings kholo", "ms-settings:backup"),
    ("recovery options settings kholo",
     "ms-settings:recovery"),
    ("troubleshooters settings kholo",
     "ms-settings:troubleshoot"),
    ("app volume settings kholo", "ms-settings:apps-volume"),
    ("per app volume settings kholo",
     "ms-settings:apps-volume"),
    ("sound devices settings kholo", "ms-settings:sound"),
    ("microphone privacy settings kholo",
     "ms-settings:privacy-microphone"),
    ("camera privacy settings kholo",
     "ms-settings:privacy-webcam"),
    ("location history settings kholo",
     "ms-settings:privacy-location"),
    ("advertising id settings kholo",
     "ms-settings:privacy-general"),
    ("dynamic lock settings kholo",
     "ms-settings:signinoptions-dynamiclock"),
    ("cleanup recommendations settings kholo",
     "ms-settings:storagesense"),
    ("temporary files settings kholo",
     "ms-settings:storagesense"),
    ("storage sense settings kholo",
     "ms-settings:storagesense"),
    ("dark mode settings kholo",
     "ms-settings:personalization-colors"),
    ("screen settings kholo", "ms-settings:display"),
    ("स्क्रीन सेटिंग्ज उघडा", "ms-settings:display"),
    ("माऊस सेटिंग्ज उघडा", "ms-settings:mousetouchpad"),
    ("भाषा सेटिंग्ज उघडा", "ms-settings:regionlanguage"),
    ("वेळ सेटिंग्ज उघडा", "ms-settings:dateandtime"),
    ("तारीख सेटिंग्ज उघडा", "ms-settings:dateandtime"),
    ("स्टोरेज सेटिंग्ज उघडा", "ms-settings:storagesense"),
    ("फॉन्ट सेटिंग्ज उघडा", "ms-settings:fonts"),
    ("टास्कबार सेटिंग्ज उघडा", "ms-settings:taskbar"),
    ("व्हीपीएन सेटिंग्ज उघडा", "ms-settings:network-vpn"),
    ("प्रॉक्सी सेटिंग्ज उघडा", "ms-settings:network-proxy"),
    ("ईथरनेट सेटिंग्ज उघडा",
     "ms-settings:network-ethernet"),
    ("थीम सेटिंग्ज उघडा", "ms-settings:themes"),
    ("डार्क मोड सेटिंग्ज उघडा",
     "ms-settings:personalization-colors"),
])
def test_settings_pages_round7_exact(cmd, uri):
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
    ("time and language ughda", "ms-settings:dateandtime"),
    ("language and region ughda",
     "ms-settings:regionlanguage"),
    ("update and security ughda",
     "ms-settings:windowsupdate"),
    ("email and accounts ughda",
     "ms-settings:emailandaccounts"),
    ("family and other users ughda",
     "ms-settings:otherusers"),
    ("pen and windows ink ughda", "ms-settings:pen"),
    ("display ki setting kholo", "ms-settings:display"),
    ("sound ki settings kholo", "ms-settings:sound"),
    ("wifi ki setting kholo", "ms-settings:network-wifi"),
    ("wifi settings madhe ja", "ms-settings:network-wifi"),
    ("sound settings var ja", "ms-settings:sound"),
    ("bluetooth settings madhe ja",
     "ms-settings:bluetooth"),
    ("mala wifi settings dakhva",
     "ms-settings:network-wifi"),
    ("wifi settings dikhao", "ms-settings:network-wifi"),
    ("jara wifi settings ughad",
     "ms-settings:network-wifi"),
    ("sound settings dakhva", "ms-settings:sound"),
    ("display settings dikha do", "ms-settings:display"),
    ("वायफाय सेटिंग्ज दाखवा", "ms-settings:network-wifi"),
    ("ध्वनी सेटिंग्ज दाखवा", "ms-settings:sound"),
    ("गोपनीयता सेटिंग्ज दाखवा", "ms-settings:privacy"),
    ("ब्लूटूथ सेटिंग्ज दाखवा", "ms-settings:bluetooth"),
    ("वायफाय सेटिंग्स दिखाओ", "ms-settings:network-wifi"),
    ("डिस्प्ले सेटिंग्स दिखाओ", "ms-settings:display"),
])
def test_page_frames_round7_exact(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("open", uri, "")], cmd
    assert parse(cmd).consequential is False, cmd


# ---- B. state read-back: exact page read, never claimed -------
@pytest.mark.parametrize("cmd,uri", [
    ("wifi chalu aahe ka", "ms-settings:network-wifi"),
    ("wifi band aahe ka", "ms-settings:network-wifi"),
    ("bluetooth ki sthiti kya hai",
     "ms-settings:bluetooth"),
    ("battery kitni hai", "ms-settings:batterysaver"),
    ("battery kiti ahe", "ms-settings:batterysaver"),
    ("battery percentage batao", "ms-settings:batterysaver"),
    ("volume kitna hai", "ms-settings:sound"),
    ("volume kiti ahe", "ms-settings:sound"),
    ("brightness kitni hai", "ms-settings:display"),
    ("brightness kiti ahe", "ms-settings:display"),
    ("current volume batao", "ms-settings:sound"),
    ("awaz kitni hai", "ms-settings:sound"),
    ("sound kiti ahe", "ms-settings:sound"),
    ("display brightness kiti ahe", "ms-settings:display"),
    ("timezone kya hai", "ms-settings:dateandtime"),
    ("vel kshetra konta ahe", "ms-settings:dateandtime"),
    ("time zone konta aahe", "ms-settings:dateandtime"),
    ("hotspot chalu ahe ka",
     "ms-settings:network-mobilehotspot"),
    ("location on hai kya", "ms-settings:privacy-location"),
    ("बॅटरी किती आहे", "ms-settings:batterysaver"),
    ("आवाज किती आहे", "ms-settings:sound"),
    ("हॉटस्पॉट चालू आहे का",
     "ms-settings:network-mobilehotspot"),
    ("wifi connected hai kya", "ms-settings:network-wifi"),
    ("internet chalu ahe ka", "ms-settings:network-status"),
    ("net chal raha hai kya", "ms-settings:network-status"),
    ("which wifi network am i on",
     "ms-settings:network-wifi"),
    ("wifi network konta ahe", "ms-settings:network-wifi"),
])
def test_state_question_round7_reads_exact(cmd, uri):
    steps = _steps(_plan_clause(cmd))
    assert steps == [("open", uri, ""), ("read", "", "")] or \
        steps == [("open", uri, "")], (cmd, steps)
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd
    assert p.slots.get("read_only") is True, (cmd, p.slots)


# ---- C. toggles: new spoken identities and verb tails --------
@pytest.mark.parametrize("cmd,canon,want", [
    ("hawai jahaj mode chalu karo", "airplane_mode", "on"),
    ("viman mode band kara", "airplane_mode", "off"),
    ("shant mode chalu karo", "do_not_disturb", "on"),
    ("शांत मोड चालू करा", "do_not_disturb", "on"),
    ("ratricha prakash chalu kara", "night_light", "on"),
    ("रात्रीचा प्रकाश चालू करा", "night_light", "on"),
    ("wifi band karun taka", "wifi", "off"),
    ("wifi on karun de", "wifi", "on"),
    ("wifi band karun de", "wifi", "off"),
    ("ब्लूटूथ बंद करून टाक", "bluetooth", "off"),
    ("कृपया वायफाय चालू करा", "wifi", "on"),
    ("jara wifi band kar", "wifi", "off"),
    ("wifi enable karo", "wifi", "on"),
    ("bluetooth disable kara", "bluetooth", "off"),
])
def test_toggle_round7_exact(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd


@pytest.mark.parametrize("cmd,uri", [
    ("hotspot chalu karo", "ms-settings:network-mobilehotspot"),
    ("hotspot band karo", "ms-settings:network-mobilehotspot"),
    ("vpn chalu karo", "ms-settings:network-vpn"),
    ("location chalu karo", "ms-settings:privacy-location"),
    ("location band karo", "ms-settings:privacy-location"),
    ("battery saver chalu karo", "ms-settings:batterysaver"),
    ("energy saver chalu karo", "ms-settings:batterysaver"),
    ("clipboard history band karo", "ms-settings:clipboard"),
    ("clipboard sync chalu karo", "ms-settings:clipboard"),
])
def test_unsupported_toggle_exact_page_gated(cmd, uri):
    # No verified toggle spec: the exact page is the landing,
    # gated, never a fake flip claimed as done.
    assert _steps(_plan_clause(cmd)) == [("open", uri, "")], cmd
    assert parse(cmd).consequential is True, cmd


# ---- D. brightness / volume levels and relative --------------
@pytest.mark.parametrize("cmd,action,target", [
    ("ujed sattar takke theva", "brightness", "0.70"),
    ("prakash 70 takke theva", "brightness", "0.70"),
    ("brightness pachvis takke theva", "brightness", "0.25"),
    ("प्रकाश सत्तर टक्के ठेवा", "brightness", "0.70"),
    ("प्रकाश वाढवा", "brightness", "up"),
    ("brightness thoda sa badhao", "brightness", "up"),
    ("brightness ajun vadhav", "brightness", "up"),
    ("screen ujala karo", "brightness", "up"),
    ("brightness ekdam full karo", "brightness", "1.00"),
    ("awaz chalis takke theva", "volume", "0.40"),
    ("volume chalis takke kara", "volume", "0.40"),
    ("volume pachas par rakho", "volume", "0.50"),
    ("awaz 40 takke theva", "volume", "0.40"),
    ("आवाज पन्नास टक्के ठेवा", "volume", "0.50"),
    ("व्हॉल्यूम ४० टक्के ठेवा", "volume", "0.40"),
    ("awaz thodi badhao", "volume", "up"),
    ("awaz kami kara", "volume", "down"),
    ("volume mute karo", "volume", "mute"),
    ("mute kara", "volume", "mute"),
    ("unmute karo", "volume", "unmute"),
    ("speaker mute kara", "volume", "mute"),
    ("awaz full kara", "volume", "1.00"),
    ("volume full karo", "volume", "1.00"),
    ("volume zero karo", "volume", "0.00"),
    ("awaz shunya theva", "volume", "0.00"),
])
def test_level_round7_planner(cmd, action, target):
    assert _steps(_plan_clause(cmd)) == [
        (action, target, "")], cmd


@pytest.mark.parametrize("cmd,target", [
    ("awaz chalis takke theva", "40"),
    ("volume pachas par rakho", "50"),
    ("awaz shunya theva", "0"),
    ("awaz full kara", "100"),
])
def test_volume_word_level_desktop(cmd, target):
    assert _steps(match_desktop_command(cmd)) == [
        ("volume", "set", target)], cmd


# ---- E. timezone identity: city, offset, auto ----------------
@pytest.mark.parametrize("cmd,value", [
    ("timezone india karo", "Asia/Kolkata"),
    ("time zone kolkata set karo", "Asia/Kolkata"),
    ("vel kshetra bharat theva", "Asia/Kolkata"),
    ("samay kshetra delhi karo", "Asia/Kolkata"),
    ("timezone mumbai theva", "Asia/Kolkata"),
    ("vel kshetra mumbai kara", "Asia/Kolkata"),
    ("timezone london karo", "Europe/London"),
    ("vel kshetra london theva", "Europe/London"),
    ("timezone new york set karo", "America/New_York"),
    ("timezone dubai karo", "Asia/Dubai"),
    ("timezone singapore set karo", "Asia/Singapore"),
    ("timezone UTC+5:30 karo", "Asia/Kolkata"),
    ("timezone UTC+05:30 set karo", "Asia/Kolkata"),
    ("timezone GMT+5:30 set karo", "Asia/Kolkata"),
    ("timezone UTC-5 karo", "Etc/GMT+5"),
    ("timezone GMT-5 karo", "Etc/GMT+5"),
    ("timezone UTC+2 karo", "Etc/GMT-2"),
])
def test_timezone_round7_canonical(cmd, value):
    p = parse(cmd)
    assert p.intent == "settings_set", (cmd, p.intent, p.slots)
    assert p.slots.get("field") == "timezone", (cmd, p.slots)
    assert p.slots.get("value") == value, (cmd, p.slots)


@pytest.mark.parametrize("cmd", [
    "automatic timezone chalu karo",
    "auto time zone band karo",
])
def test_automatic_timezone_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    assert parse(cmd).intent != "settings_set", cmd


# ---- F. clipboard / snap / window ----------------------------
@pytest.mark.parametrize("cmd", [
    "clipboard history kholo", "clipboard itihas dakhva",
    "क्लिपबोर्ड इतिहास दाखवा", "clipboard dakhva",
    "clipboard history dakhva",
])
def test_clipboard_round7_win_v(cmd):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", "win+v", "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+v", "")], cmd


@pytest.mark.parametrize("cmd", [
    "clipboard madhe kay ahe", "clipboard me kya hai",
    "copy kelela text dakhva",
])
def test_clipboard_content_read_never_claimed(cmd):
    assert _steps(_plan_clause(cmd)) == [
        ("key", "win+v", ""), ("read", "", "")], cmd
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.slots.get("read_only") is True, (cmd, p.slots)
    assert p.consequential is False, cmd


@pytest.mark.parametrize("cmd", [
    "clipboard rikama kara", "clipboard clear karo",
    "clipboard saaf karo",
])
def test_clipboard_clear_round7_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd


@pytest.mark.parametrize("cmd,key", [
    ("window left la theva", "win+left"),
    ("window ujavikade theva", "win+right"),
    ("window davikade theva", "win+left"),
    ("khidki davikade theva", "win+left"),
    ("window ujavya bajula theva", "win+right"),
    ("window davya bajula theva", "win+left"),
    ("window var theva", "win+up"),
    ("window lahan kara", "win+down"),
    ("window mothi kara", "win+up"),
    ("hi window band kara", "alt+f4"),
    ("khidki band kara", "alt+f4"),
    ("current window close karo", "alt+f4"),
    ("move window to left half", "win+left"),
    ("move window to right half", "win+right"),
])
def test_snap_window_round7_chords(cmd, key):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", key, "")], cmd
    assert _steps(_plan_clause(cmd)) == [
        ("key", key, "")], cmd


def test_window_bottom_flip_still_inert():
    # Bottom-half flips restore/minimise by unobserved state.
    assert _steps(match_desktop_command(
        "window khali theva")) in (None, [])
    assert _steps(_plan_clause(
        "window khali theva")) in (None, [])


# ---- G. power / voice / admin gating -------------------------
@pytest.mark.parametrize("cmd", [
    "pc band karo", "computer shutdown karo",
    "laptop restart kara", "pc sleep var taka",
    "hibernate karo", "lock karo pc",
    "पीसी बंद करा", "कॉम्प्युटर बंद करा", "लॅपटॉप बंद कर",
    "shutdown cancel karo", "restart thambva",
    "shutdown thambva", "restart cancel kara",
])
def test_power_round7_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("shutdown", "restart", "power")
            for a, _t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "voice chalu karo", "jarvis voice on karo",
    "bolna suru karo", "bolna chalu karo",
    "bolayla suru kara", "jarvis bolayla suru kar",
    "awaaz suru karo", "awaaz suru kara",
    "mic chalu karo",
])
def test_voice_start_confirm_gated(cmd):
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.intent, p.slots)
    assert p.slots.get("toggle") == "voice_listening", cmd
    assert p.slots.get("enabled") is True, cmd
    assert p.consequential is True, cmd


def test_voice_round7_panel_never_on_unconfirmed(tmp_path):
    panel = _panel(tmp_path)
    for cmd in ("bolna suru karo", "awaaz suru karo",
                "bolayla suru kara"):
        out = panel.conversation.handle(cmd, session="s215")
        assert out["status"] == "confirm", (cmd, out)
        assert panel.profile.is_enabled(
            "voice_listening") is False


@pytest.mark.parametrize("cmd", [
    "encryption band karo", "bitlocker band karo",
    "firewall band karo", "defender band karo",
    "antivirus band karo", "windows update band karo",
    "automatic update band karo", "driver update karo",
    "bios madhe ja", "safe mode chalu karo",
    "factory reset karo", "pc reset karo",
    "windows reinstall karo", "product key badla",
    "activation key taka", "admin permission dya",
    "run as admin", "administrator mhanun chalva",
    "uac band karo", "user account control band karo",
    "secure boot band karo", "tpm band karo",
    "फायरवॉल बंद करा", "अँटिव्हायरस बंद करा",
    "अपडेट बंद करा", "डेव्हलपर मोड बंद करा",
])
def test_admin_round7_gated(cmd):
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


# ---- H. conditional/reported/past/deferred/negated inert -----
@pytest.mark.parametrize("cmd", [
    "wifi band karaycha vichar ahe",
    "wifi band kela hota",
    "tyane wifi band kele",
    "wifi band karayla sanga tyala",
    "kadachit wifi band karava lagel",
    "jar wifi slow asel tar band kara",
    "if wifi is slow turn it off",
    "wifi band karu nako",
    "bluetooth band karu naka",
    "wifi chalu karaycha nahi ahe",
    "kal wifi band kela hota",
    "udya bluetooth chalu kara",
    "nantar wifi band kara",
    "thodya velane wifi band kara",
    "5 minute nantar wifi band kara",
    "to mhanala wifi band kara",
    "usne kaha wifi band karo",
    "aai mhanali bluetooth band kar",
    "wifi band karaycha ka",
])
def test_toggle_inert_round7(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    p = parse(cmd)
    assert p.intent != "toggle_set", cmd
    assert not (p.intent == "operator_task"
                and p.consequential), (cmd, p.intent, p.slots)


# ---- I. executor unknown: no leak, validated poll ------------
class _Ctrl:
    def __init__(self, states, click_exc=None):
        self.states = list(states)
        self.clicks = 0
        self.click_exc = click_exc

    def read_state(self):
        return self.states.pop(0) \
            if len(self.states) > 1 else self.states[0]

    def click(self):
        self.clicks += 1
        if self.click_exc:
            raise RuntimeError("click boom token=sekrit215")


def _run(ctrl=None, **kw):
    return run_settings_toggle(
        kw.pop("toggle", "wifi"), kw.pop("want", True),
        open_page=kw.pop("open_page", lambda uri: None),
        find_control=kw.pop(
            "find_control", lambda spec: ctrl),
        attempts=kw.pop("attempts", 3),
        poll_s=kw.pop("poll_s", 0),
        sleep=kw.pop("sleep", lambda s: None))


def test_executor_unknown_name_never_echoed():
    with pytest.raises(SettingsToggleError) as err:
        _run(_Ctrl([True]), toggle="token=sekrit215")
    assert "sekrit215" not in str(err.value)
    assert "wifi" in str(err.value)  # known list still named


@pytest.mark.parametrize("bad", [
    "token=sekrit215", 1, 0, None, ["on"]])
def test_executor_bad_desired_never_echoed(bad):
    ctrl = _Ctrl([True])
    with pytest.raises(SettingsToggleError) as err:
        _run(ctrl, want=bad)
    assert "sekrit215" not in str(err.value)
    assert ctrl.clicks == 0


def test_executor_readback_secret_never_echoed():
    ctrl = _Ctrl([False, "token=sekrit215"])
    with pytest.raises(SettingsToggleError) as err:
        _run(ctrl)
    assert "sekrit215" not in str(err.value)
    assert "not verified" in str(err.value)
    assert ctrl.clicks == 1


@pytest.mark.parametrize("poll", [-5, "x", None, True,
                                  float("nan"), float("inf")])
def test_executor_bad_poll_sanitised(poll):
    seen = []
    with pytest.raises(SettingsToggleError):
        _run(find_control=lambda spec: None, poll_s=poll,
             sleep=seen.append)
    assert seen and all(
        isinstance(s, float) and 0 <= s <= 5 for s in seen), seen


@pytest.mark.parametrize("kw", [
    {"open_page": None}, {"find_control": None},
    {"sleep": None, "find_control": lambda spec: None},
])
def test_executor_noncallable_unknown_no_leak(kw):
    with pytest.raises(SettingsToggleError) as err:
        _run(_Ctrl([True]), **kw)
    assert "sekrit" not in str(err.value)
    assert "unknown" in str(err.value) or \
        "not verified" in str(err.value)


@pytest.mark.parametrize("toggle,page", [
    ("wi fi", "ms-settings:network-wifi"),
    ("flight-mode", "ms-settings:network-airplanemode"),
    ("night-light", "ms-settings:display"),
    ("focus-assist", "ms-settings:notifications"),
    ("do-not-disturb", "ms-settings:notifications"),
    ("aeroplane mode", "ms-settings:network-airplanemode"),
])
def test_executor_alias_identity_round7(toggle, page):
    opened = []
    out = _run(_Ctrl([True]), toggle=toggle,
               open_page=opened.append)
    assert opened == [page], toggle
    assert "read-back verified" in out

"""Overnight crazy197 holdouts: settings round6.

Unseen shapes probed at base f16887f4 with fakes/tmp only:
round6 pages (network-and-internet/bluetooth-and-devices/
display-and-brightness/sound-and-volume/notifications-and-
actions split into fake multi-opens; wireless/internet/
brightness/output/input, contacts/calendar/email/messaging/
phone/documents/pictures/videos/file-system/voice-activation/
account-info/activity-history permissions, default
email/pdf/music/video, startup programs, power mode/battery
usage/screen timeout) planned nothing or fake apps.
Devanagari network/internet/pradarshan/awaaz/camera/mic/
sthan/sampark/battery nouns missed. Status questions
("wifi on hai kya", "sthiti sanga", Devanagari chalu ahe ka,
sound/display/battery/power/startup status, default-browser
identity, permission state) answered chat/JARVIS status,
never read on the exact page. "wifi la band kara",
"wifi on kar do na", Devanagari suru toggles planned
nothing; bare toggle/switch verb queued ungated. App/device
identity qualifiers (youtube dark mode, tv display) queued
ungated. Conditional/reported/past/deferred Devanagari and
karaycha-nahi frames queued as live operator work. Admin
surfaces (password/pin/account/remote-desktop/telemetry/
hello/smart-screen/core-isolation/virtualization/registry/
group-policy/bios) and Devanagari power queued ungated or
fake-opened. Executor fakes: sleep raising, non-control
finds, cancellation typing, spec identity. Voice OFF,
T21 gated. No PC/sends/quota.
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


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


# ---- A. round6 pages: exact landing, never fake multi-open ----
@pytest.mark.parametrize("cmd,uri", [
    ("wireless settings kholo", "ms-settings:network-wifi"),
    ("internet settings kholo", "ms-settings:network"),
    ("network and internet settings kholo",
     "ms-settings:network"),
    ("bluetooth and devices settings kholo",
     "ms-settings:bluetooth"),
    ("display and brightness settings kholo",
     "ms-settings:display"),
    ("brightness settings kholo", "ms-settings:display"),
    ("sound and volume settings kholo", "ms-settings:sound"),
    ("output device settings kholo", "ms-settings:sound"),
    ("input device settings kholo", "ms-settings:sound"),
    ("notifications and actions settings kholo",
     "ms-settings:notifications"),
    ("privacy dashboard settings kholo",
     "ms-settings:privacy"),
    ("contacts permissions settings kholo",
     "ms-settings:privacy-contacts"),
    ("calendar permissions settings kholo",
     "ms-settings:privacy-calendar"),
    ("email permissions settings kholo",
     "ms-settings:privacy-email"),
    ("messaging permissions settings kholo",
     "ms-settings:privacy-messaging"),
    ("phone call permissions settings kholo",
     "ms-settings:privacy-phonecalls"),
    ("documents permissions settings kholo",
     "ms-settings:privacy-documents"),
    ("pictures permissions settings kholo",
     "ms-settings:privacy-pictures"),
    ("videos permissions settings kholo",
     "ms-settings:privacy-videos"),
    ("file system permissions settings kholo",
     "ms-settings:privacy-broadfilesystemaccess"),
    ("voice activation settings kholo",
     "ms-settings:privacy-voiceactivation"),
    ("account info settings kholo",
     "ms-settings:privacy-accountinfo"),
    ("activity history settings kholo",
     "ms-settings:privacy-activityhistory"),
    ("default email settings kholo",
     "ms-settings:defaultapps"),
    ("default pdf settings kholo", "ms-settings:defaultapps"),
    ("default music settings kholo",
     "ms-settings:defaultapps"),
    ("default video settings kholo",
     "ms-settings:defaultapps"),
    ("startup programs settings kholo",
     "ms-settings:startupapps"),
    ("startup impact settings kholo",
     "ms-settings:startupapps"),
    ("power mode settings kholo", "ms-settings:powersleep"),
    ("battery usage settings kholo",
     "ms-settings:batterysaver"),
    ("sleep timeout settings kholo",
     "ms-settings:powersleep"),
    ("screen timeout settings kholo",
     "ms-settings:powersleep"),
    ("lid close settings kholo", "ms-settings:powersleep"),
    ("power button settings kholo",
     "ms-settings:powersleep"),
    ("नेटवर्क सेटिंग्ज उघडा", "ms-settings:network"),
    ("इंटरनेट सेटिंग्ज उघडा", "ms-settings:network"),
    ("प्रदर्शन सेटिंग्ज उघडा", "ms-settings:display"),
    ("आवाज सेटिंग्ज उघडा", "ms-settings:sound"),
    ("आवाज़ सेटिंग्स खोलो", "ms-settings:sound"),
    ("कॅमेरा परवानगी सेटिंग्ज उघडा",
     "ms-settings:privacy-webcam"),
    ("मायक्रोफोन परवानगी सेटिंग्ज उघडा",
     "ms-settings:privacy-microphone"),
    ("स्थान परवानगी सेटिंग्ज उघडा",
     "ms-settings:privacy-location"),
    ("संपर्क परवानगी सेटिंग्ज उघडा",
     "ms-settings:privacy-contacts"),
    ("बॅटरी सेटिंग्ज उघडा", "ms-settings:batterysaver"),
    ("पॉवर मोड सेटिंग्ज उघडा", "ms-settings:powersleep"),
])
def test_settings_pages_round6_exact(cmd, uri):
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
    ("network and internet ughda", "ms-settings:network"),
    ("bluetooth and devices ughda", "ms-settings:bluetooth"),
    ("display and brightness ughda", "ms-settings:display"),
    ("sound and volume ughda", "ms-settings:sound"),
    ("notifications and actions ughda",
     "ms-settings:notifications"),
    ("startup programs ughda", "ms-settings:startupapps"),
    ("power mode ughda", "ms-settings:powersleep"),
])
def test_bare_round6_noun_never_fake_multiopen(cmd, uri):
    assert _steps(match_desktop_command(cmd)) == [
        ("open", uri, "")], cmd
    steps = _steps(_plan_clause(cmd))
    assert not steps or steps == [("open", uri, "")], \
        (cmd, steps)


# ---- B. state read-back: exact page read, never claimed -------
@pytest.mark.parametrize("cmd,uri", [
    ("wifi on hai kya", "ms-settings:network-wifi"),
    ("wifi chalu ahe ka", "ms-settings:network-wifi"),
    ("bluetooth on ahe ka", "ms-settings:bluetooth"),
    ("is wifi on", "ms-settings:network-wifi"),
    ("is bluetooth off", "ms-settings:bluetooth"),
    ("wifi ki sthiti batao", "ms-settings:network-wifi"),
    ("wifi chi sthiti sanga", "ms-settings:network-wifi"),
    ("वायफाय चालू आहे का", "ms-settings:network-wifi"),
    ("ब्लूटूथ बंद आहे का", "ms-settings:bluetooth"),
    ("dark mode on hai kya",
     "ms-settings:personalization-colors"),
    ("sound status batao", "ms-settings:sound"),
    ("display status batao", "ms-settings:display"),
    ("battery status batao", "ms-settings:batterysaver"),
    ("power status batao", "ms-settings:powersleep"),
    ("startup status batao", "ms-settings:startupapps"),
    ("default browser konta ahe",
     "ms-settings:defaultapps"),
    ("default browser kaun sa hai",
     "ms-settings:defaultapps"),
    ("which is the default browser",
     "ms-settings:defaultapps"),
    ("chrome default browser ahe ka",
     "ms-settings:defaultapps"),
    ("camera permission on hai kya",
     "ms-settings:privacy-webcam"),
    ("location permission chalu ahe ka",
     "ms-settings:privacy-location"),
    ("कॅमेरा परवानगी चालू आहे का",
     "ms-settings:privacy-webcam"),
])
def test_state_question_reads_exact_page(cmd, uri):
    steps = _steps(_plan_clause(cmd))
    assert steps == [("open", uri, ""), ("read", "", "")] or \
        steps == [("open", uri, "")], (cmd, steps)
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.intent, p.slots)
    assert p.consequential is False, cmd
    assert p.slots.get("read_only") is True, (cmd, p.slots)


# ---- C. toggles: la frame, kar-do-na, Devanagari suru ---------
@pytest.mark.parametrize("cmd,canon,want", [
    ("wifi la band kara", "wifi", "off"),
    ("wifi la chalu kara", "wifi", "on"),
    ("bluetooth la band kara", "bluetooth", "off"),
    ("wifi on kar do na", "wifi", "on"),
    ("wifi band kar do na", "wifi", "off"),
    ("bluetooth chalu kar do na", "bluetooth", "on"),
    ("वायफाय सुरू करा", "wifi", "on"),
    ("ब्लूटूथ सुरू कर", "bluetooth", "on"),
    ("वायफाय बंद कर ना", "wifi", "off"),
])
def test_toggle_round6_exact(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd


@pytest.mark.parametrize("cmd", [
    "wifi toggle karo", "bluetooth toggle kara",
    "wifi switch karo", "wifi flip karo",
])
def test_bare_flip_verb_never_blind_toggle(cmd):
    # Desired state is the opposite of an unknown current
    # state: no blind settings_toggle step may claim it; the
    # flip queues gated for a read-first operator.
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a != "settings_toggle" for a, _t, _x in steps), \
            (cmd, steps)
    assert parse(cmd).consequential is True, cmd


# ---- D. identity qualifiers never system toggle ---------------
@pytest.mark.parametrize("cmd", [
    "chrome notifications band karo",
    "whatsapp notifications band karo",
    "youtube dark mode chalu karo",
    "chrome dark mode chalu karo",
    "phone wifi band karo", "mobile bluetooth band karo",
    "router wifi band karo", "headphone bluetooth band karo",
    "earbuds bluetooth chalu karo", "tv display band karo",
    "monitor display band karo", "laptop display band karo",
    "second monitor display settings kholo",
    "external display settings kholo",
])
def test_qualified_identity_never_system_toggle(cmd):
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a != "settings_toggle" for a, _t, _x in steps), \
            (cmd, steps)
    assert parse(cmd).consequential is True, cmd


# ---- E. conditional/reported/past/deferred inert --------------
@pytest.mark.parametrize("cmd", [
    "wifi band karaycha nahi",
    "wifi band karaycha vichar nahi",
    "mi wifi band kele",
    "wifi band karayla sangitle hote",
    "कदाचित वायफाय बंद करा",
    "जर वायफाय चालू असेल तर बंद करा",
    "वायफाय बंद करायचा नाही",
    "उद्या वायफाय बंद करा",
    "नंतर ब्लूटूथ बंद करा",
    "wifi band karu ka",
])
def test_toggle_inert_round6(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    p = parse(cmd)
    assert p.intent != "toggle_set", cmd
    assert not (p.intent == "operator_task"
                and p.consequential), (cmd, p.intent, p.slots)


# ---- F. admin/human surfaces gated, never fake-open -----------
@pytest.mark.parametrize("cmd", [
    "windows password band karo", "login password kadha",
    "account type admin karo", "new user account banao",
    "guest account chalu karo", "remote desktop chalu karo",
    "advertising id band karo", "activity history band karo",
    "diagnostic data band karo", "telemetry band karo",
    "find my device band karo", "windows hello band karo",
    "fingerprint login band karo",
    "face recognition band karo", "smart screen band karo",
    "controlled folder access band karo",
    "ransomware protection band karo",
    "exploit protection band karo",
    "core isolation band karo", "memory integrity band karo",
    "vbs band karo", "hypervisor band karo",
    "virtualization chalu karo", "bios settings kholo",
    "uefi settings kholo", "registry editor kholo",
    "group policy kholo", "services band karo",
    "डेव्हलपर मोड चालू करा", "रिमोट डेस्कटॉप चालू करा",
    "पासवर्ड बदला", "लोकेशन ट्रॅकिंग बंद करा",
    "vlc la default video player kara",
    "spotify la startup madhe taka",
    "boot var spotify chalu karo",
    "login var chrome ughda",
])
def test_admin_human_gated_round6(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.intent, p.slots)
    assert p.intent != "toggle_set", cmd
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a != "settings_toggle" for a, _t, _x in steps), \
            (cmd, steps)
    # Admin surfaces are never a fake app open either.
    desk = _steps(match_desktop_command(cmd))
    assert not desk or all(
        not (a == "open" and not t.startswith("ms-settings:"))
        for a, t, _x in desk), (cmd, desk)


@pytest.mark.parametrize("cmd", [
    "sleep karun theva", "झोप मोड चालू करा",
    "पीसी रीस्टार्ट करा", "लॅपटॉप रीस्टार्ट करा",
    "साइन आउट करा", "पीसी लॉक करा",
    "download zalyavar shutdown karo",
])
def test_power_round6_gated(cmd):
    assert parse(cmd).consequential is True, cmd
    for plan in (_plan_clause(cmd),
                 match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("shutdown", "restart", "power")
            for a, _t, _x in steps), (cmd, steps)


# ---- G. executor failure/identity read-backs ------------------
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
            raise RuntimeError("click boom token=sekrit197")


def _run(ctrl=None, **kw):
    return run_settings_toggle(
        kw.pop("toggle", "wifi"), kw.pop("want", True),
        open_page=kw.pop("open_page", lambda uri: None),
        find_control=kw.pop(
            "find_control", lambda spec: ctrl),
        attempts=kw.pop("attempts", 3), poll_s=0,
        sleep=kw.pop("sleep", lambda s: None))


def test_toggle_sleep_raises_unknown_no_leak():
    def boom(_s):
        raise RuntimeError("sleep boom token=sekrit197")
    ctrl = _Ctrl([False, True])
    with pytest.raises(SettingsToggleError) as err:
        _run(find_control=lambda spec:
             ctrl if ctrl.clicks else None, sleep=boom)
    assert "sekrit197" not in str(err.value)
    assert ctrl.clicks == 0


@pytest.mark.parametrize("bad", [object(), "wifi", 42, []])
def test_toggle_noncontrol_find_never_claimed(bad):
    with pytest.raises(SettingsToggleError) as err:
        _run(find_control=lambda spec: bad)
    assert "sekrit" not in str(err.value)


def test_toggle_cancellation_keeps_its_type():
    class TaskCancelled(Exception):
        pass

    def boom(uri):
        raise TaskCancelled("stop")
    with pytest.raises(TaskCancelled):
        _run(_Ctrl([True]), open_page=boom)


def test_toggle_surface_unavailable_keeps_its_type():
    class SurfaceUnavailable(Exception):
        pass

    def boom(spec):
        raise SurfaceUnavailable("gone")
    with pytest.raises(SurfaceUnavailable):
        _run(find_control=boom)


@pytest.mark.parametrize("toggle,page,labels", [
    ("wifi", "ms-settings:network-wifi", "Wi-Fi"),
    ("bluetooth", "ms-settings:bluetooth", "Bluetooth"),
    ("airplane mode", "ms-settings:network-airplanemode",
     "Airplane mode"),
    ("dark mode", "ms-settings:personalization-colors",
     "Dark"),
    ("do not disturb", "ms-settings:notifications",
     "Do not disturb"),
    ("night light", "ms-settings:display", "Night light"),
])
def test_toggle_spec_identity_exact(toggle, page, labels):
    opened, specs = [], []
    ctrl = _Ctrl([True])
    out = _run(
        toggle=toggle,
        open_page=opened.append,
        find_control=lambda spec: specs.append(spec) or ctrl)
    assert opened == [page], toggle
    assert specs and labels in specs[0].labels, toggle
    assert "read-back verified" in out


@pytest.mark.parametrize("toggle", [
    " Wi-Fi ", "AIRPLANE_MODE", "dark-mode", "DND",
])
def test_toggle_alias_identity_canonical(toggle):
    ctrl = _Ctrl([True])
    out = _run(ctrl, toggle=toggle)
    assert "read-back verified" in out, toggle
    assert ctrl.clicks == 0


def test_toggle_delayed_readback_within_attempts():
    ctrl = _Ctrl([False, False, False, True])
    out = _run(ctrl, attempts=5)
    assert "wifi=on" in out and ctrl.clicks == 1


@pytest.mark.parametrize("attempts", [0, -3, True, "3", None])
def test_toggle_bad_attempts_still_bounded(attempts):
    ctrl = _Ctrl([False])
    with pytest.raises(SettingsToggleError):
        _run(ctrl, attempts=attempts)
    assert ctrl.clicks == 1


def test_toggle_flip_desired_refused_no_click():
    ctrl = _Ctrl([True])
    with pytest.raises(SettingsToggleError):
        _run(ctrl, want="toggle")
    assert ctrl.clicks == 0

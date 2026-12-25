"""Overnight crazy76 holdouts: settings/profile round 2.

Unseen shapes probed with fakes only: Marathi toggle polarity
(theva/karaycha ahe/rakho/keep), settings-page landing identity
(bare page nouns, madhe/chi/khola shapes, new exact pages,
unknown settings phrases never fake apps, Settings home is not
the Display page), relative volume/brightness Marathi verbs,
per-app/privacy/default-app/startup/reset/power/accessibility
shapes never blind-planned as system toggles, conflicting radio
state is indeterminate (never first-wins), and every registered
profile setting has a real consumer outside the registry.
"""
from __future__ import annotations

import types
from pathlib import Path

import pytest

from friday.brain.planner import _plan_clause
from friday.human.desktop_routines import match_desktop_command
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


# ------------------------------------------ 1 toggle polarity MR/HI/EN
@pytest.mark.parametrize("cmd,canon,want", [
    ("bluetooth chalu theva", "bluetooth", "on"),
    ("wifi band theva", "wifi", "off"),
    ("wifi chalu karaycha ahe", "wifi", "on"),
    ("bluetooth band karaycha ahe", "bluetooth", "off"),
    ("dark mode chalu karaycha ahe", "dark_mode", "on"),
    ("wifi on rakho", "wifi", "on"),
    ("bluetooth band rakho", "bluetooth", "off"),
    ("keep wifi on", "wifi", "on"),
    ("keep bluetooth off", "bluetooth", "off"),
    ("night light on rakho", "night_light", "on"),
])
def test_toggle_keep_want_polarity_plans(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd


@pytest.mark.parametrize("cmd", [
    "wifi chalu karaycha nahi",
    "bluetooth band karaycha nahi ahe",
    "wifi on rakhu nako",
    "keep wifi on nahi",
    "wifi chalu thevaycha nahi",
    "bluetooth band thevu nako",
])
def test_toggle_keep_want_negation_never_plans(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd


# --------------------------------- 2 settings landing identity
@pytest.mark.parametrize("cmd", [
    "open settings", "settings kholo", "settings ughda",
    "windows settings kholo",
])
def test_settings_home_is_not_display_page(cmd):
    for plan in (_plan_clause(cmd), match_desktop_command(cmd)):
        steps = _steps(plan)
        assert steps, cmd
        assert steps[0][1] in ("ms-settings:", "settings"), (cmd, steps)


@pytest.mark.parametrize("cmd,uri", [
    ("wifi ughda", "ms-settings:network-wifi"),
    ("wifi kholo", "ms-settings:network-wifi"),
    ("bluetooth ughda", "ms-settings:bluetooth"),
    ("display kholo", "ms-settings:display"),
    ("sound ughda", "ms-settings:sound"),
    ("privacy kholo", "ms-settings:privacy"),
    ("network settings kholo", "ms-settings:network"),
    ("open network settings", "ms-settings:network"),
    ("notifications settings kholo", "ms-settings:notifications"),
    ("hotspot settings kholo", "ms-settings:network-mobilehotspot"),
    ("camera settings kholo", "ms-settings:privacy-webcam"),
    ("mic settings kholo", "ms-settings:privacy-microphone"),
    ("microphone settings ughda", "ms-settings:privacy-microphone"),
    ("location settings kholo", "ms-settings:privacy-location"),
    ("default apps settings kholo", "ms-settings:defaultapps"),
    ("startup settings kholo", "ms-settings:startupapps"),
    ("power settings kholo", "ms-settings:powersleep"),
    ("accessibility settings kholo", "ms-settings:easeofaccess"),
    ("language settings kholo", "ms-settings:regionlanguage"),
    ("time settings kholo", "ms-settings:dateandtime"),
    ("date settings ughda", "ms-settings:dateandtime"),
    ("bluetooth settings khola", "ms-settings:bluetooth"),
    ("wifi settings khola", "ms-settings:network-wifi"),
    ("bluetooth chi settings ughda", "ms-settings:bluetooth"),
    ("wifi chi settings kholo", "ms-settings:network-wifi"),
    ("settings madhe bluetooth ughda", "ms-settings:bluetooth"),
    ("settings madhe wifi kholo", "ms-settings:network-wifi"),
    ("settings me bluetooth kholo", "ms-settings:bluetooth"),
    ("bluetooth wali settings kholo", "ms-settings:bluetooth"),
])
def test_settings_page_lands_exact(cmd, uri):
    steps = _steps(match_desktop_command(cmd))
    assert steps == [("open", uri, "")], (cmd, steps)


@pytest.mark.parametrize("cmd,uri", [
    ("network settings kholo", "ms-settings:network"),
    ("notifications settings kholo", "ms-settings:notifications"),
    ("default apps settings kholo", "ms-settings:defaultapps"),
    ("startup settings kholo", "ms-settings:startupapps"),
    ("wifi ughda", "ms-settings:network-wifi"),
    ("bluetooth ughda", "ms-settings:bluetooth"),
])
def test_settings_page_planner_lands_exact(cmd, uri):
    steps = _steps(_plan_clause(cmd))
    assert steps and steps[0][1] == uri, (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "fridge settings kholo", "spotify settings kholo",
    "open spotify settings", "chrome settings kholo",
    "whatsapp settings ughda", "game settings kholo",
])
def test_unknown_settings_phrase_never_fake_app(cmd):
    # In-app/unknown settings are operator-lane navigation,
    # never an OS app literally named "<x> settings".
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    steps = _steps(_plan_clause(cmd))
    assert not steps or "settings" not in steps[0][1] \
        or steps[0][1].startswith("ms-settings:"), (cmd, steps)


def test_every_desktop_settings_uri_is_allowlisted():
    from friday.human.desktop_routines import _SETTINGS_PAGES
    from friday.windows.shell import SETTINGS_PAGES
    allowed = set(SETTINGS_PAGES.values()) | {"ms-settings:"}
    for name, uri in _SETTINGS_PAGES.items():
        assert uri in allowed, (name, uri)


def test_canonical_app_settings_identity():
    from friday.human.fast_steps import canonical_app
    assert canonical_app("settings")[0] == "ms-settings:"
    assert canonical_app("wifi settings")[0] == \
        "ms-settings:network-wifi"
    assert canonical_app("notifications settings")[0] == \
        "ms-settings:notifications"
    assert canonical_app("network settings")[0] == \
        "ms-settings:network"


# --------------------------------- 3 relative adjustments MR
@pytest.mark.parametrize("cmd,action,dirn", [
    ("brightness kami kara", "brightness", "down"),
    ("brightness kam kara", "brightness", "down"),
    ("brightness kami karo", "brightness", "down"),
    ("brightness thodi kami kara", "brightness", "down"),
    ("brightness vadha", "brightness", "up"),
    ("volume kami kara", "volume", "down"),
    ("volume vadha", "volume", "up"),
    ("awaz kami kara", "volume", "down"),
])
def test_relative_marathi_plans(cmd, action, dirn):
    steps = _steps(_plan_clause(cmd)) or \
        _steps(match_desktop_command(cmd))
    assert steps and steps[0][0] == action \
        and steps[0][1] == dirn, (cmd, steps)


@pytest.mark.parametrize("cmd", [
    "brightness kami kara nako", "volume vadha nako",
    "brightness vadha nahi",
])
def test_relative_negation_never_plans(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd


# ----------------------- 4 consequential / per-app never blind
@pytest.mark.parametrize("cmd", [
    # per-app scope is not the system toggle
    "whatsapp che notifications band kara",
    "spotify che notifications band kara",
    "chrome notifications band karo",
    # privacy grants: per-app identity, never silent
    "chrome ko camera permission do",
    "whatsapp ko mic permission do",
    "chrome la camera permission deu nako",
    "location on karo", "camera on karo", "microphone band karo",
    "turn on location", "allow camera for chrome",
    # default app / startup / reset / power / display / input
    "chrome ko default browser banao",
    "make chrome my default browser",
    "spotify ko startup me add karo",
    "add spotify to startup",
    "settings reset karo", "reset all settings",
    "factory reset karo",
    "power plan performance karo",
    "sleep timeout 10 minute karo",
    "display scaling 125 percent karo",
    "keyboard layout hindi karo",
    "language marathi karo",
    "time format 24 hour karo",
    "sound output headphones karo",
    "output device change karo",
    "magnifier on karo", "narrator on karo",
    "hotspot on karo", "vpn on karo", "ethernet band karo",
    # profile switch identity: guest is never primary
    "guest profile me switch karo",
    "switch to guest profile",
])
def test_consequential_or_scoped_never_blind_planned(cmd):
    for plan in (_plan_clause(cmd), match_desktop_command(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            a not in ("settings_toggle",) for a, _t, _x in steps), \
            (cmd, steps)
        # And never a fake app open named after the phrase.
        assert not steps or steps[0][0] != "open" \
            or steps[0][1].startswith(("ms-settings:", "http")), \
            (cmd, steps)


# ----------------------- 5 conflicting radio state read-back
class _Info:
    def __init__(self, name):
        self.name = name
        self.control_type = "RadioButton"
        self.enabled = True


class _Sel:
    def __init__(self, selected):
        self.CurrentIsSelected = selected


class _RadioCtrl:
    def __init__(self, name, selected):
        self.element_info = _Info(name)
        self.iface_selection_item = _Sel(selected)
        self.clicks = 0

    def click_input(self):
        self.clicks += 1


def _surface_with(ctrls):
    surface = DesktopSurface.__new__(DesktopSurface)
    win = types.SimpleNamespace(descendants=lambda: list(ctrls))
    surface._win = lambda: win
    surface.open = lambda uri: "opened"
    return surface


def test_both_radios_selected_is_indeterminate_no_click(monkeypatch):
    # Conflicting read-back (Dark AND Light selected) is not
    # "on": clicking based on first-wins could flip a state
    # that was never proven.
    import friday.human.os_actions as oa
    monkeypatch.setattr(oa, "run_settings_toggle",
                        oa.run_settings_toggle)
    dark = _RadioCtrl("Dark", True)
    light = _RadioCtrl("Light", True)
    surface = _surface_with([dark, light])
    # Shorten polling: indeterminate must refuse, not claim.
    orig = oa.run_settings_toggle
    monkeypatch.setattr(
        "friday.human.os_actions.run_settings_toggle",
        lambda *a, **k: orig(*a, attempts=2,
                             sleep=lambda s: None, **k))
    with pytest.raises(SurfaceUnavailable):
        surface.settings_toggle("dark_mode", "on")
    assert dark.clicks == light.clicks == 0


def test_neither_radio_selected_is_indeterminate_no_click(monkeypatch):
    import friday.human.os_actions as oa
    dark = _RadioCtrl("Dark", False)
    light = _RadioCtrl("Light", False)
    surface = _surface_with([dark, light])
    orig = oa.run_settings_toggle
    monkeypatch.setattr(
        "friday.human.os_actions.run_settings_toggle",
        lambda *a, **k: orig(*a, attempts=2,
                             sleep=lambda s: None, **k))
    with pytest.raises(SurfaceUnavailable):
        surface.settings_toggle("dark_mode", "off")
    assert dark.clicks == light.clicks == 0


# ----------------------- 6 every profile setting consumed
def test_every_registered_setting_has_a_consumer():
    from friday.profile.registry import core_registry
    root = Path(__file__).resolve().parents[2]
    corpus = ""
    for base in ("friday", "shell", "jarvis"):
        for path in (root / base).rglob("*"):
            if path.suffix in (".py", ".rs", ".js", ".ts", ".tsx") \
                    and "profile/registry.py" not in str(path):
                corpus += path.read_text(
                    encoding="utf-8", errors="ignore")
    missing = []
    for key in core_registry().keys():
        if key in corpus:
            continue
        # Dynamic per-provider keys: router.allow_personal_<id>
        if key.startswith("router.allow_personal_") \
                and "router.allow_personal_" in corpus:
            continue
        missing.append(key)
    assert missing == [], f"inert/unconsumed settings: {missing}"


def test_guest_profile_never_primary_or_selected():
    from friday.actions.chrome_profiles import ChromeProfile
    guest = ChromeProfile(directory="Guest Profile",
                          display_name="Guest",
                          user_data_dir="/tmp/ud", is_primary=True)
    assert guest.directory == ""


@pytest.mark.parametrize("cmd", [
    "notifications kholo", "camera kholo", "open camera",
])
def test_bare_panel_or_app_noun_not_settings_page(cmd):
    steps = _steps(match_desktop_command(cmd)) or \
        _steps(_plan_clause(cmd))
    assert not steps or not str(steps[0][1]).startswith(
        "ms-settings:"), (cmd, steps)

"""Overnight crazy43 holdouts: settings/system/desktop round 2.

Probed with unseen Hinglish shapes and fake surfaces:
already-correct mute/toggle must not flip, duplicate same-label
settings controls are ambiguous identity, brightness read-back
that disagrees is not success, bare "restart karo" is not a
media restart (power is gated, never faked), clipboard history
is Win+V not a fake app, secret/non-text clipboard is never
transported/destroyed, snap/notification-panel shapes exist,
restore/always-on-top/power stay unplanned rather than blind.
"""
from __future__ import annotations

import sys
import types

import pytest

from friday.brain.planner import _plan_clause
from friday.human.desktop_routines import match_desktop_command
from friday.human.os_actions import (
    SettingsToggleError, canonical_toggle, run_settings_toggle)
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


# ------------------------------------------ 1 settings toggles
@pytest.mark.parametrize("cmd,canon,want", [
    ("wifi ko on karo", "wifi", "on"),
    ("bluetooth ko band kar do", "bluetooth", "off"),
    ("wifi on karna", "wifi", "on"),
    ("bluetooth band karna hai", "bluetooth", "off"),
    ("aeroplane mode on karo", "airplane_mode", "on"),
    ("nightlight on karo", "night_light", "on"),
    ("darkmode band karo", "dark_mode", "off"),
    ("wi fi band karo", "wifi", "off"),
    ("do not disturb on karo", "do_not_disturb", "on"),
    ("focus assist band karo", "do_not_disturb", "off"),
    ("turn on do not disturb", "do_not_disturb", "on"),
])
def test_toggle_hinglish_variants_plan(cmd, canon, want):
    assert _steps(_plan_clause(cmd)) == [
        ("settings_toggle", canon, want)], cmd


@pytest.mark.parametrize("cmd", [
    "wifi on mat karo", "wifi band mat karo",
    "wifi toggle karo", "bluetooth toggle kar do",
    "wifi on hai kya", "dark mode kaisa lag raha hai",
])
def test_toggle_negation_or_stateless_never_plans(cmd):
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


def test_do_not_disturb_is_allowlisted_everywhere():
    assert canonical_toggle("do not disturb") == "do_not_disturb"
    assert canonical_toggle("focus assist") == "do_not_disturb"
    from friday.human.os_actions import SETTINGS_TOGGLES
    from friday.windows.shell import SETTINGS_PAGES
    page = SETTINGS_TOGGLES["do_not_disturb"].page
    assert page in SETTINGS_PAGES.values()


class _Ctrl:
    def __init__(self, state):
        self.state = state
        self.clicks = 0

    def read_state(self):
        return self.state

    def click(self):
        self.clicks += 1
        if isinstance(self.state, bool):
            self.state = not self.state


def test_already_on_toggle_never_clicked():
    ctrl = _Ctrl(True)
    out = run_settings_toggle(
        "wifi", True, open_page=lambda uri: None,
        find_control=lambda spec: ctrl, sleep=lambda s: None)
    assert ctrl.clicks == 0 and "already set" in out


@pytest.mark.parametrize("state", [1, 0, "on", "true", None])
def test_non_bool_toggle_state_refused_without_click(state):
    ctrl = _Ctrl(state)
    with pytest.raises(SettingsToggleError):
        run_settings_toggle(
            "night light", True, open_page=lambda uri: None,
            find_control=lambda spec: ctrl,
            sleep=lambda s: None)
    assert ctrl.clicks == 0


# Settings-page identity: duplicate same-label controls.
class _Info:
    def __init__(self, name, role="Button"):
        self.name = name
        self.control_type = role
        self.enabled = True


class _ToggleIface:
    def __init__(self, state):
        self.CurrentToggleState = state


class _FakeCtrl:
    def __init__(self, name, state=None, role="Button"):
        self.element_info = _Info(name, role)
        self.iface_toggle = (_ToggleIface(state)
                             if state is not None else None)
        self.clicks = 0

    def toggle(self):
        self.clicks += 1
        self.iface_toggle.CurrentToggleState ^= 1

    def click_input(self):
        self.toggle()


def _surface_with(ctrls):
    surface = DesktopSurface.__new__(DesktopSurface)
    win = types.SimpleNamespace(descendants=lambda: list(ctrls))
    surface._win = lambda: win
    surface.open = lambda uri: "opened"
    return surface


def test_duplicate_same_label_toggles_are_ambiguous():
    # Search-result row + real switch, both toggle-patterned,
    # opposite states: clicking the first flips who-knows-what.
    a = _FakeCtrl("Wi-Fi", 1)
    b = _FakeCtrl("Wi-Fi", 0)
    surface = _surface_with([a, b])
    with pytest.raises(SurfaceUnavailable):
        surface.settings_toggle("wifi", "on")
    assert a.clicks == b.clicks == 0


def test_label_without_toggle_pattern_is_skipped_for_switch():
    heading = _FakeCtrl("Wi-Fi", None, role="Text")
    switch = _FakeCtrl("Wi-Fi", 0)
    surface = _surface_with([heading, switch])
    out = surface.settings_toggle("wifi", "on")
    assert "wifi=on" in out and switch.clicks == 1


def test_state_suffixed_label_still_identified():
    switch = _FakeCtrl("Night light, Off", 0)
    surface = _surface_with([switch])
    out = surface.settings_toggle("night_light", "on")
    assert "night_light=on" in out and switch.clicks == 1


# --------------------------------- 2 volume / brightness truth
class _Endpoint:
    def __init__(self, level=0.5, muted=False):
        self.level = level
        self.muted = muted

    def is_muted(self):
        return self.muted

    def get_volume(self):
        return self.level


def _volume_surface(monkeypatch, endpoint, key_effect):
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._audio = object()  # no volume_control: fallback lane
    keys = []

    def press_key(key):
        keys.append(key)
        key_effect(endpoint, key)
        return f"key {key} sent"

    surface.press_key = press_key
    adapter = types.SimpleNamespace(_real=lambda: endpoint)
    import friday.windows.audio as audio
    monkeypatch.setattr(audio, "AudioAdapter",
                        lambda *a, **k: adapter)
    return surface, keys


def test_unmute_when_already_unmuted_never_toggles(monkeypatch):
    ep = _Endpoint(muted=False)
    surface, keys = _volume_surface(
        monkeypatch, ep,
        lambda e, k: setattr(e, "muted", not e.muted))
    out = surface.set_volume("unmute")
    assert keys == [] and ep.muted is False
    assert "unmuted" in out and "read-back" in out


def test_mute_when_already_muted_never_toggles(monkeypatch):
    ep = _Endpoint(muted=True)
    surface, keys = _volume_surface(
        monkeypatch, ep,
        lambda e, k: setattr(e, "muted", not e.muted))
    out = surface.set_volume("mute")
    assert keys == [] and ep.muted is True
    assert "muted" in out and "unmuted" not in out


def test_mute_flip_verified_by_readback(monkeypatch):
    ep = _Endpoint(muted=False)
    surface, keys = _volume_surface(
        monkeypatch, ep,
        lambda e, k: setattr(e, "muted", not e.muted))
    out = surface.set_volume("mute")
    assert keys == ["volume_mute"] and ep.muted is True
    assert "muted" in out


def test_volume_up_that_does_not_move_is_not_success(monkeypatch):
    ep = _Endpoint(level=0.5)
    surface, _keys = _volume_surface(
        monkeypatch, ep, lambda e, k: None)
    with pytest.raises(SurfaceUnavailable):
        surface.set_volume("up")


def test_volume_up_at_max_is_verified_noop(monkeypatch):
    ep = _Endpoint(level=1.0)
    surface, keys = _volume_surface(
        monkeypatch, ep, lambda e, k: None)
    out = surface.set_volume("up")
    assert "read-back" in out and keys == []


class _BrightnessRow:
    def __init__(self, level):
        self.CurrentBrightness = level


class _BrightnessMethod:
    def __init__(self, row, land=True):
        self.row = row
        self.land = land
        self.sets = []

    def WmiSetBrightness(self, _timeout, level):
        self.sets.append(level)
        if self.land:
            self.row.CurrentBrightness = level


def _brightness_surface(monkeypatch, rows, methods):
    surface = DesktopSurface.__new__(DesktopSurface)
    wmi = types.SimpleNamespace(
        ExecQuery=lambda q: list(
            rows if q.endswith("WmiMonitorBrightness")
            else methods))
    client = types.SimpleNamespace(GetObject=lambda path: wmi)
    pkg = types.ModuleType("win32com")
    pkg.client = client
    monkeypatch.setitem(sys.modules, "win32com", pkg)
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    return surface


def test_brightness_readback_mismatch_is_failure(monkeypatch):
    row = _BrightnessRow(80)
    method = _BrightnessMethod(row, land=False)
    surface = _brightness_surface(monkeypatch, [row], [method])
    with pytest.raises(SurfaceUnavailable):
        surface.set_brightness("0.40")


def test_brightness_no_readback_is_failure(monkeypatch):
    method = _BrightnessMethod(_BrightnessRow(0))
    surface = _brightness_surface(monkeypatch, [], [method])
    with pytest.raises(SurfaceUnavailable):
        surface.set_brightness("0.40")


def test_brightness_relative_steps_each_display(monkeypatch):
    rows = [_BrightnessRow(30), _BrightnessRow(70)]
    methods = [_BrightnessMethod(r) for r in rows]
    surface = _brightness_surface(monkeypatch, rows, methods)
    out = surface.set_brightness("up")
    assert [r.CurrentBrightness for r in rows] == [40, 80]
    assert "read-back" in out


@pytest.mark.parametrize("cmd", [
    "screen brightness badhao", "brightness thoda badhao",
    "brightness thodi kam karo",
])
def test_brightness_hinglish_relative_plans(cmd):
    steps = _steps(_plan_clause(cmd))
    assert steps and steps[0][0] == "brightness", cmd
    assert steps[0][1] in ("up", "down")


# --------------------------------------- 3 window management
@pytest.mark.parametrize("cmd,key", [
    ("snap window left", "win+left"),
    ("snap the window to the right", "win+right"),
    ("window ko left snap karo", "win+left"),
    ("window right side snap kar do", "win+right"),
    ("minimize this window", "win+down"),
    ("window minimize karo", "win+down"),
    ("maximize karo", "win+up"),
    ("window maximize kar do", "win+up"),
])
def test_window_shapes_plan(cmd, key):
    assert _steps(match_desktop_command(cmd)) == [
        ("key", key, "")], cmd


@pytest.mark.parametrize("key", ["win+left", "win+right",
                                 "win+v", "win+n"])
def test_window_chords_allowlisted(key):
    assert tuple(key.split("+")) in DesktopSurface._CHORDS


@pytest.mark.parametrize("cmd", [
    "restore the window", "window restore karo",
    "always on top karo", "window hamesha upar rakho",
])
def test_state_dependent_window_ops_not_blind(cmd):
    # Restore/always-on-top depend on unobserved window state /
    # a non-native feature: no blind chord is planned.
    assert _steps(match_desktop_command(cmd)) in (None, [])


# --------------------------------------------- 4 clipboard
def test_clipboard_history_is_win_v_not_fake_app():
    assert _steps(match_desktop_command(
        "clipboard history kholo")) == [("key", "win+v", "")]
    assert _steps(match_desktop_command(
        "open clipboard history")) == [("key", "win+v", "")]


def test_notification_panel_is_win_n():
    assert _steps(match_desktop_command(
        "notifications kholo")) == [("key", "win+n", "")]
    assert _steps(match_desktop_command(
        "open notification panel")) == [("key", "win+n", "")]


# ------------------------------- 5 notifications never blind
def test_toast_action_buttons_never_auto_clicked():
    from friday.human.dialogs import DialogSnapshot, classify_dialog
    snap = DialogSnapshot(
        title="Messages", texts=["New message from a contact"],
        buttons=["Reply", "Delete", "Dismiss"])
    verdict = classify_dialog(snap)
    # Dismissing the toast itself is fine; its action buttons
    # (Reply/Delete) are never blind-clicked.
    assert verdict.button not in ("reply", "delete")


# ------------------------------------------------ 6 power gated
@pytest.mark.parametrize("cmd", [
    "restart karo", "laptop restart karo", "pc restart kar do",
    "shutdown karo", "laptop band karo", "sleep karo",
    "laptop sleep karo", "hibernate karo",
    "battery kitni hai", "battery percentage batao",
])
def test_power_and_battery_never_faked(cmd):
    assert _steps(match_desktop_command(cmd)) in (None, []), cmd
    assert _steps(_plan_clause(cmd)) in (None, []), cmd


def test_media_restart_with_song_context_still_plans():
    steps = _steps(match_desktop_command("song restart karo"))
    assert steps and steps[0][0] == "media"


# Clipboard transport with fakes: secret / non-text preservation.
def _clipboard_adapter(monkeypatch, original, nontext):
    import friday.actions.adapters.desktop as desk
    copies = []
    state = {"value": original}
    def _copy(text):
        copies.append(text)
        state["value"] = text
    fake_clip = types.SimpleNamespace(
        paste=lambda: state["value"], copy=_copy)
    monkeypatch.setitem(sys.modules, "pyperclip", fake_clip)
    monkeypatch.setattr(desk, "_clipboard_has_nontext",
                        lambda: nontext)
    monkeypatch.setattr(desk, "pyautogui", types.SimpleNamespace(
        hotkey=lambda *a: copies.append(("hotkey", a)),
        write=lambda *a, **k: None,
        click=lambda *a, **k: None))
    return desk.DesktopAdapter(), copies


def test_secret_text_never_rides_clipboard(monkeypatch):
    import asyncio
    adapter, copies = _clipboard_adapter(
        monkeypatch, "user text", False)
    result = asyncio.run(adapter.type_text(
        "token sk-live-1234567890abcdef1234567890 \u0939\u093f\u0928\u094d\u0926\u0940"))
    assert not result.is_success
    assert copies == []


def test_nontext_clipboard_never_overwritten(monkeypatch):
    import asyncio
    adapter, copies = _clipboard_adapter(monkeypatch, "", True)
    result = asyncio.run(adapter.type_text(
        "\u0928\u092e\u0938\u094d\u0924\u0947 \u0926\u0941\u0928\u093f\u092f\u093e"))
    assert not result.is_success
    assert copies == []


def test_unicode_paste_restores_user_clipboard(monkeypatch):
    import asyncio
    adapter, copies = _clipboard_adapter(
        monkeypatch, "user text", False)
    result = asyncio.run(adapter.type_text(
        "\u0928\u092e\u0938\u094d\u0924\u0947 \u0926\u0941\u0928\u093f\u092f\u093e"))
    assert result.is_success
    assert copies[-1] == "user text"

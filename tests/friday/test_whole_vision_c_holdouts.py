"""Whole-vision lane C holdouts (unseen variations).

Scope: presence tri-state / meeting-fullscreen deferral,
OS toast honesty, RustyFiles-not-Explorer, real Chrome
primary-profile identity. Fakes only: no PC, no voice,
no real API calls, no credential values.
"""
from types import SimpleNamespace

import pytest

from friday.presence import PresenceSnapshot, probe_presence
from friday.router.buddy import Presence, background_decision
from friday.toast import ToastLane


def _raw(**kw):
    base = dict(user_input_age_s=999.0, fullscreen=False,
                mic_in_use=False, camera_in_use=False,
                title_meeting_hint=False,
                notification_state="accepts")
    base.update(kw)
    return lambda: base


def _decision(snap):
    return background_decision(snap.to_presence(
        user_cpu_percent=1.0, on_battery=False,
        plugged_in=True))


# ------------------------------------------- OS quiet deferral
@pytest.mark.parametrize("state", [
    "busy", "presentation", "quiet_time"])
def test_os_quiet_state_defers_background_even_when_clear(state):
    # Windowed presentation / OS busy: mic off, geometry not
    # fullscreen, input idle -- still not a moment for heavy
    # background work. The OS state used to be dropped in
    # PresenceSnapshot.to_presence, so this ran anyway.
    snap = probe_presence(_raw(notification_state=state))
    assert snap.quiet is True
    decision = _decision(snap)
    assert decision.defer is True
    assert any(state in r for r in decision.reasons)


def test_fullscreen_d3d_positive_os_evidence_wins():
    # Geometry said False; OS says D3D fullscreen. Positive
    # evidence wins in the snapshot itself, not only in the
    # Windows backend.
    snap = probe_presence(
        _raw(notification_state="fullscreen_d3d",
             fullscreen=False))
    assert snap.fullscreen is True
    assert _decision(snap).defer is True
    direct = PresenceSnapshot(
        fullscreen=False, mic_in_use=False,
        camera_in_use=False, user_input_age_s=999.0,
        notification_state="fullscreen_d3d")
    assert direct.fullscreen is True


@pytest.mark.parametrize("state", ["accepts", "not_present",
                                   "app"])
def test_non_quiet_os_states_do_not_defer(state):
    snap = probe_presence(_raw(notification_state=state))
    assert _decision(snap).defer is False


def test_unknown_os_state_gates_unless_unavailable():
    # Windows read failed (unknown, no unavailable label):
    # gates like every other unknown signal.
    snap = probe_presence(_raw(notification_state="bogus"))
    assert snap.notification_state == "unknown"
    assert _decision(snap).defer is True
    # No platform source at all: labelled unavailable,
    # non-gating, and the absence stays visible as a note.
    snap = probe_presence(platform="linux")
    assert "notification" in snap.unavailable
    decision = _decision(snap)
    assert not any("notification" in r
                   for r in decision.reasons)
    assert any("notification" in n
               for n in decision.to_dict()["notes"])
    # Corrupt spelling beside an unavailable claim gates.
    presence = Presence(
        notification_state="busy-ish",
        unavailable=frozenset({"notification"}))
    assert background_decision(presence).defer is True
    # Mutated snapshot state is corrupt, never all-clear.
    snap = probe_presence(_raw())
    snap.notification_state = "presentation-ish"
    assert _decision(snap).defer is True


def test_thermal_unavailable_labelled_never_fabricated():
    snap = probe_presence(_raw())
    presence = snap.to_presence(
        user_cpu_percent=1.0, on_battery=False,
        plugged_in=True)
    assert presence.thermal_throttling is None
    assert "thermal" in presence.unavailable
    decision = background_decision(presence)
    assert decision.defer is False
    assert any("thermal" in n
               for n in decision.to_dict()["notes"])
    assert presence.to_dict()["notification_state"] == "accepts"
    assert Presence.unknown().to_dict()[
        "notification_state"] == "unknown"
    corrupt = Presence(notification_state=123)
    assert corrupt.to_dict()["notification_state"] == "unknown"
    assert background_decision(corrupt).defer is True


def test_meeting_evidence_tiers_still_hold():
    # Weak title hint alone: no meeting claim, no deferral
    # when every strong signal is provably clear.
    snap = probe_presence(_raw(title_meeting_hint=True))
    assert snap.meeting_or_mic is False
    assert snap.meeting_likely is None
    assert _decision(snap).defer is False
    # Mic in use defers even with a clear OS state.
    snap = probe_presence(_raw(mic_in_use=True))
    assert _decision(snap).defer is True
    # Mic unknown beside a title hint: unknown gates.
    snap = probe_presence(_raw(mic_in_use=None,
                               title_meeting_hint=True))
    assert snap.meeting_or_mic is None
    assert _decision(snap).defer is True


# ------------------------------------------------------- toast
def _lane(calls, **kw):
    def backend(title, body, app_id):
        calls.append((title, body, app_id))
        return True, "handed to Windows notification manager"
    defaults = dict(enabled_fn=lambda: True,
                    kill_fn=lambda: False,
                    backend=backend, platform="win32")
    defaults.update(kw)
    return ToastLane(**defaults)


def test_toast_text_strips_bidi_and_invisible_spoofing():
    calls = []
    lane = _lane(calls)
    result = lane.send(
        "Done\u202egnp.exe\u200b",
        "see\u2066 report\u2069\ufeff now")
    assert result.status == "submitted"
    title, body, _app = calls[0]
    for ch in "\u202e\u200b\u2066\u2069\ufeff":
        assert ch not in title and ch not in body
    assert "Done" in title and "report" in body


def test_toast_app_id_spoof_or_secret_falls_back():
    for bad in ("evil\u202eapp", "app\nid",
                "password=hunter2example"):
        calls = []
        lane = _lane(calls, app_id_fn=lambda bad=bad: bad)
        assert lane.send("hi", "there").status == "submitted"
        assert "powershell.exe" in calls[0][2].lower()
        assert bad not in calls[0][2]
    # A clean registered id is honoured as-is.
    calls = []
    lane = _lane(
        calls,
        app_id_fn=lambda: "Contoso.Jarvis_abc123!App")
    lane.send("hi", "there")
    assert calls[0][2] == "Contoso.Jarvis_abc123!App"


def test_toast_quiet_presence_still_suppresses():
    calls = []
    busy = probe_presence(
        _raw(notification_state="presentation"))
    lane = _lane(calls, presence_fn=lambda: busy)
    # Residuals-C: quiet/presentation defers, not loses.
    assert lane.send("hi", "there").status == "deferred"
    assert lane.deferred_count == 1
    assert calls == []


# ------------------------------------- RustyFiles / Explorer
def _surface(pref_result, manager="RustyFiles"):
    from friday.human.surfaces import DesktopSurface
    from friday.windows.app_launch import LaunchSpec
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._file_manager = manager
    surface.preferred_apps = (
        {"file_manager": manager} if manager else {})

    def resolver(name):
        if name == "explorer":
            return LaunchSpec(
                "File Explorer", "explorer.exe", "exe",
                ("explorer.exe",))
        return pref_result
    surface._app_resolver = resolver
    return surface


@pytest.mark.parametrize("pref_kind", [None, "protocol",
                                       "folder", "path"])
def test_preferred_manager_missing_refuses_not_explorer(
        pref_kind):
    from friday.errors import SurfaceUnavailable
    from friday.windows.app_launch import LaunchSpec
    pref = None if pref_kind is None else LaunchSpec(
        "RustyFiles", "rustyfiles:", pref_kind, ())
    surface = _surface(pref)
    for spec in (
            LaunchSpec("Downloads", "~/Downloads", "folder"),
            LaunchSpec("File Explorer", "explorer.exe",
                       "exe", ("explorer.exe",))):
        with pytest.raises(SurfaceUnavailable) as caught:
            surface._launch_plan(spec, "")
        assert "refusing to substitute" in str(caught.value)
        assert caught.value.retryable is False


def test_preferred_manager_launchable_and_no_pref_paths():
    from friday.windows.app_launch import LaunchSpec
    surface = _surface(LaunchSpec(
        "RustyFiles", "rustyfiles.exe", "exe",
        ("rustyfiles.exe",)))
    plan = surface._launch_plan(
        LaunchSpec("Downloads", "~/Downloads", "folder"), "")
    assert plan[1] == "rustyfiles.exe"
    # Explicit Explorer identity still wins over the profile
    # preference, even when the preferred app is missing.
    surface = _surface(None)
    plan = surface._launch_plan(
        LaunchSpec("Downloads", "~/Downloads", "folder"),
        "open-with:explorer")
    assert plan[1] == "explorer.exe"
    # No preference configured: OS/Explorer behaviour stands.
    surface = _surface(None, manager="")
    plan = surface._launch_plan(
        LaunchSpec("Downloads", "~/Downloads", "folder"), "")
    assert plan[1] == "explorer.exe"


# -------------------------------------- Chrome primary profile
def _chrome_surface(profiles, configured=""):
    from friday.human.surfaces import DesktopSurface
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._chrome_profile_directory = configured
    surface._chrome_profile_discoverer = lambda: profiles
    return surface


def _chrome_plan(surface, requested):
    from friday.windows.app_launch import LaunchSpec
    return surface._launch_plan(
        LaunchSpec("Google Chrome", "chrome.exe", "exe",
                   ("chrome.exe",)),
        f"--profile-directory={requested}")


@pytest.mark.parametrize("profiles,requested", [
    # None marked primary: first profile is not a guess
    # JARVIS may operate.
    ([SimpleNamespace(directory="Profile 2",
                      is_primary=False)], "Profile 2"),
    # Duplicate primary identity is ambiguous.
    ([SimpleNamespace(directory="Profile 1",
                      is_primary=True),
      SimpleNamespace(directory="Profile 2",
                      is_primary=True)], "Profile 1"),
    # Corrupt marker spellings are not primary evidence.
    ([SimpleNamespace(directory="Profile 1",
                      is_primary="true")], "Profile 1"),
    ([SimpleNamespace(directory="Profile 1",
                      is_primary=1)], "Profile 1"),
    # Non-list discovery is corrupt, not an inventory.
    ("Profile 1", "Profile 1"),
    ([], "Profile 1"),
])
def test_chrome_primary_identity_strict(profiles, requested):
    from friday.errors import SurfaceUnavailable
    surface = _chrome_surface(profiles)
    with pytest.raises(SurfaceUnavailable):
        _chrome_plan(surface, requested)


def test_chrome_primary_and_configured_profile_1():
    profiles = [
        SimpleNamespace(directory="Profile 1",
                        is_primary=True),
        SimpleNamespace(directory="Profile 2",
                        is_primary=False)]
    surface = _chrome_surface(profiles)
    assert _chrome_plan(surface, "Profile 1")[2] == \
        "--profile-directory=Profile 1"
    from friday.errors import SurfaceUnavailable
    with pytest.raises(SurfaceUnavailable):
        _chrome_plan(surface, "Profile 2")
    # Configured (selected) Profile 1 wins without discovery.
    surface = _chrome_surface([], configured="Profile 1")
    assert _chrome_plan(surface, "Profile 1")[2] == \
        "--profile-directory=Profile 1"
    with pytest.raises(SurfaceUnavailable):
        _chrome_plan(surface, "Default")

"""Presence probe + OS toast lane holdouts (fake platform).

Unknown must stay unknown, tick wrap must not explode,
meeting evidence is tiered, toast is governed and honest.
"""
import base64

import pytest

from friday.presence import (
    PresenceSnapshot, probe_presence, sample_presence,
    tick_age_ms)
from friday.router.buddy import Presence, background_decision
from friday.toast import ToastLane, build_powershell_script

SECRET = "nvapi-" + "x" * 24


def raw(**kw):
    base = dict(user_input_age_s=999.0, fullscreen=False,
                mic_in_use=False, camera_in_use=False,
                title_meeting_hint=False,
                notification_state="accepts")
    base.update(kw)
    return lambda: base


# ---------------------------------------------------------- ticks
def test_tick_age_plain_and_wrap():
    assert tick_age_ms(10_000, 4_000) == 6_000
    assert tick_age_ms(5_000, 5_000) == 0
    # Wrap: last input 3s before 2**32, now 2s after it.
    assert tick_age_ms(2_000, 2**32 - 3_000) == 5_000
    # Long uptime past one wrap still measures small ages.
    assert tick_age_ms(60_000, 59_000) == 1_000


def test_tick_age_implausible_or_corrupt_is_unknown():
    # dwTime in the future (different source/corrupt).
    assert tick_age_ms(1_000, 60_000) is None
    assert tick_age_ms(None, 1) is None
    assert tick_age_ms(1, "x") is None
    assert tick_age_ms(True, 1) is None
    assert tick_age_ms(1.5, 1) is None


# ------------------------------------------------------- unknown
def test_non_windows_unknown_labelled_unavailable():
    snap = probe_presence(platform="linux")
    assert snap.activity == "unknown"
    assert snap.fullscreen is None
    assert snap.meeting_or_mic is None
    assert snap.meeting_likely is None
    assert snap.quiet is None
    assert "fullscreen" in snap.unavailable
    view = snap.to_dict()
    assert view["user_input_age_s"] is None
    assert view["evidence"] == []


def test_backend_failure_and_malformed_are_unknown():
    def boom():
        raise RuntimeError("probe down")
    snap = probe_presence(boom)
    assert snap.fullscreen is None and snap.degraded
    assert snap.unavailable == ()
    snap = probe_presence(lambda: "idle, trust me")
    assert snap.meeting_or_mic is None and snap.degraded
    # Corrupt signal spellings are not evidence.
    snap = probe_presence(raw(fullscreen="false",
                              mic_in_use=0,
                              user_input_age_s="recent"))
    assert snap.fullscreen is None
    assert snap.mic_in_use is None
    assert snap.user_input_age_s is None


def test_unknown_windows_signals_gate_background():
    snap = probe_presence(lambda: {
        "degraded": ["GetLastInputInfo failed"]})
    presence = snap.to_presence(
        user_cpu_percent=1.0, on_battery=False,
        plugged_in=True)
    decision = background_decision(presence)
    assert decision.defer is True
    assert any("fullscreen" in r for r in decision.reasons)
    assert any("meeting" in r for r in decision.reasons)
    assert any("input" in r for r in decision.reasons)
    # Thermal alone is labelled unavailable, not a reason.
    assert not any("thermal" in r for r in decision.reasons)
    assert any("thermal" in n
               for n in decision.to_dict()["notes"])


def test_unavailable_only_beside_explicit_none():
    # Corrupt thermal beside an unavailable claim still gates.
    presence = Presence(
        thermal_throttling="true",
        unavailable=frozenset({"thermal"}))
    assert background_decision(presence).defer is True
    presence = Presence(
        thermal_throttling=True,
        unavailable=frozenset({"thermal"}))
    assert background_decision(presence).defer is True
    # Explicit unknown presence defers across the board.
    assert background_decision(Presence.unknown()).defer
    # Pinned all-clear value still clears.
    assert background_decision(Presence()).defer is False


def test_idle_clear_sample_does_not_defer():
    snap = probe_presence(raw())
    presence = snap.to_presence(
        user_cpu_percent=2.0, on_battery=False,
        plugged_in=True)
    assert background_decision(presence).defer is False
    assert snap.activity == "idle"
    assert snap.quiet is False


# ---------------------------------------------------- fullscreen
@pytest.mark.parametrize("value,expected", [
    (True, True), (False, False), (None, None)])
def test_fullscreen_tri_state(value, expected):
    snap = probe_presence(raw(fullscreen=value))
    assert snap.fullscreen is expected
    if value is True:
        assert snap.quiet is True
        presence = snap.to_presence(
            user_cpu_percent=1.0, on_battery=False,
            plugged_in=True)
        assert background_decision(presence).defer is True


def test_recent_input_gates_and_activity():
    snap = probe_presence(raw(user_input_age_s=5.0))
    assert snap.activity == "active"
    presence = snap.to_presence(
        user_cpu_percent=1.0, on_battery=False,
        plugged_in=True)
    decision = background_decision(presence)
    assert decision.defer is True
    assert any("input" in r for r in decision.reasons)


# ------------------------------------------------------- meeting
def test_meeting_evidence_tiers():
    # Strong only: busy proven, meeting not proven.
    snap = probe_presence(raw(mic_in_use=True))
    assert snap.meeting_or_mic is True
    assert snap.meeting_likely is None
    assert any(e.startswith("strong") for e in snap.evidence)
    assert snap.quiet is True
    # Strong + weak agree: likely.
    snap = probe_presence(raw(camera_in_use=True,
                              title_meeting_hint=True))
    assert snap.meeting_likely is True
    # Weak alone never proves meeting or busy.
    snap = probe_presence(raw(title_meeting_hint=True))
    assert snap.meeting_or_mic is False
    assert snap.meeting_likely is None
    assert any(e.startswith("weak") for e in snap.evidence)
    # Weak alone with mic unknown: unknown, gates.
    snap = probe_presence(raw(mic_in_use=None,
                              title_meeting_hint=True))
    assert snap.meeting_or_mic is None
    # Both provably off: not busy; meeting absence unclaimed.
    snap = probe_presence(raw())
    assert snap.meeting_or_mic is False
    assert snap.meeting_likely is None


def test_os_quiet_states_suppress():
    for state in ("busy", "presentation", "quiet_time",
                  "fullscreen_d3d"):
        snap = probe_presence(raw(notification_state=state))
        assert snap.quiet is True, state
    snap = probe_presence(raw(notification_state="bogus"))
    assert snap.notification_state == "unknown"
    assert snap.quiet is None


def test_sample_presence_battery_cpu_honesty():
    class Batt:
        power_plugged = False
        percent = 10

    class FakePsutil:
        @staticmethod
        def sensors_battery():
            return Batt()

        @staticmethod
        def cpu_percent(interval=None):
            return 3.0

    presence, _snap = sample_presence(
        raw(), psutil_module=FakePsutil)
    assert presence.on_battery is True
    assert presence.battery_percent == 10
    assert background_decision(presence).defer is True

    class NoBatt:
        @staticmethod
        def sensors_battery():
            return None

        @staticmethod
        def cpu_percent(interval=None):
            return 3.0

    presence, _snap = sample_presence(
        raw(), psutil_module=NoBatt)
    assert presence.plugged_in is None  # not fabricated
    decision = background_decision(presence)
    assert decision.defer is False
    assert any("power" in n
               for n in decision.to_dict()["notes"])

    class Broken:
        @staticmethod
        def sensors_battery():
            raise RuntimeError("nope")

        @staticmethod
        def cpu_percent(interval=None):
            raise RuntimeError("nope")

    presence, _snap = sample_presence(
        raw(), psutil_module=Broken)
    assert presence.user_cpu_percent is None
    assert background_decision(presence).defer is True


# --------------------------------------------------------- toast
def lane(backend=None, **kw):
    calls = []

    def fake(title, body, app_id):
        calls.append((title, body, app_id))
        return True, "handed to Windows notification manager"

    defaults = dict(enabled_fn=lambda: True,
                    kill_fn=lambda: False,
                    backend=backend or fake,
                    platform="win32")
    defaults.update(kw)
    return ToastLane(**defaults), calls


def test_toast_submitted_not_shown():
    toast, calls = lane()
    result = toast.send("Job done", "details")
    assert result.status == "submitted"
    assert calls and calls[0][0] == "Job done"
    assert toast.last_result is result


def test_toast_toggle_off_and_corrupt():
    for enabled in (lambda: False, lambda: "yes",
                    lambda: None):
        toast, calls = lane(enabled_fn=enabled)
        assert toast.send("t").status == "disabled"
        assert calls == []

    def boom():
        raise RuntimeError("settings down")
    toast, calls = lane(enabled_fn=boom)
    assert toast.send("t").status == "disabled"
    assert calls == []


def test_toast_kill_blocked_and_unknown_blocked():
    # Residuals-C product decision: killed/unknown holds a
    # non-urgent toast deferred for resume, not blocked
    # and lost. It is still never shown while killed.
    for kill in (lambda: True, lambda: None, lambda: 1):
        toast, calls = lane(kill_fn=kill)
        assert toast.send("t").status == "deferred"
        assert toast.deferred_count == 1
        assert calls == []


def test_toast_quiet_suppressed_unknown_labelled():
    busy = PresenceSnapshot(fullscreen=True)
    toast, calls = lane(presence_fn=lambda: busy)
    # Quiet defers (held for quiet-end), never shows.
    assert toast.send("t").status == "deferred"
    assert toast.deferred_count == 1
    assert calls == []
    unknown = PresenceSnapshot()
    toast, calls = lane(presence_fn=lambda: unknown)
    result = toast.send("t")
    assert result.status == "submitted"
    assert "presence unknown" in result.detail


def test_toast_failure_honest():
    toast, _ = lane(backend=lambda t, b, a: (False, "exit 1"))
    assert toast.send("t").status == "failed"
    toast, _ = lane(backend=lambda t, b, a: (True, "error: nope"))
    assert toast.send("t").status == "failed"
    toast, _ = lane(backend=lambda t, b, a: (True, ""))
    assert toast.send("t").status == "failed"
    toast, _ = lane(backend=lambda t, b, a: "ok")
    assert toast.send("t").status == "failed"

    def boom(t, b, a):
        raise RuntimeError("powershell missing")
    toast, _ = lane(backend=boom)
    result = toast.send("t")
    assert result.status == "failed"
    assert "RuntimeError" in result.detail


def test_toast_non_windows_unavailable():
    toast = ToastLane(enabled_fn=lambda: True,
                      kill_fn=lambda: False,
                      platform="linux")
    result = toast.send("t", "b")
    assert result.status == "unavailable"
    assert "linux" in result.detail


def test_toast_no_secret_and_caps():
    toast, calls = lane()
    result = toast.send(f"key {SECRET}", "x" * 5000)
    assert result.status == "submitted"
    title, body, _app = calls[0]
    assert SECRET not in title and SECRET not in body
    assert "x" * 301 not in body
    assert len(body) <= 300 and len(title) <= 120


def test_toast_script_escaping():
    evil_title = "'; Remove-Item C:\\ -Recurse; '"
    evil_body = '</text><script>alert(1)</script>"&\'`$()'
    script = build_powershell_script(
        evil_title, evil_body, "app';evil")
    # Raw payloads never appear; only base64 transport.
    assert evil_title not in script
    assert evil_body not in script
    assert "Remove-Item" not in script
    assert "<script>" not in script
    for payload in (evil_title, evil_body, "app';evil"):
        encoded = base64.b64encode(
            payload.encode()).decode()
        assert encoded in script
    assert "InnerText" in script


# -------------------------------------------------------- wiring
def test_scheduler_notification_reaches_toast(tmp_path):
    from friday.brain.scheduler import Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    seen = []
    toast, calls = lane()
    scheduler = Scheduler(
        tmp_path, ProfileGate(Profile()),
        notify=lambda title, body: seen.append(
            toast.send(title, body).status))
    ref = scheduler.add_notification("Done", "job finished")
    assert ref
    assert seen == ["submitted"]
    assert calls[0][0] == "Done"
    rows = scheduler.notifications()
    assert rows and rows[0]["title"] == "Done"


def test_daemon_unknown_probe_defers_not_fabricates(tmp_path):
    from types import SimpleNamespace
    from friday.daemon.core import JarvisDaemon
    from friday.router.buddy import BuddyBudgets
    panel = SimpleNamespace(
        profile_dir=str(tmp_path), paused=False,
        kill=SimpleNamespace(tripped=False),
        router_service=SimpleNamespace(budgets=BuddyBudgets()))
    daemon = JarvisDaemon(panel, state_dir=tmp_path / "d",
                          presence_probe=lambda: None)
    decision = daemon._idle_decision()
    assert decision["defer"] is True
    assert decision["reasons"]
    # Snapshot probe converts with unknowns intact.
    daemon.presence_probe = lambda: PresenceSnapshot(
        fullscreen=True, user_input_age_s=999.0,
        mic_in_use=False, camera_in_use=False)
    decision = daemon._idle_decision()
    assert decision["defer"] is True
    assert any("fullscreen" in r for r in decision["reasons"])


def test_buddy_view_without_sample_is_unknown(tmp_path):
    from friday.profile.credentials import CredentialBroker
    from friday.profile.model import Profile
    from friday.router.service import RouterService
    svc = RouterService(Profile(settings={}),
                        CredentialBroker(Profile()), tmp_path,
                        transport=lambda *a: None)
    view = svc.buddy_view()
    assert view["background"]["defer"] is True
    assert view["presence"]["fullscreen_app"] is None
    assert view["presence"]["user_input_recent_s"] is None

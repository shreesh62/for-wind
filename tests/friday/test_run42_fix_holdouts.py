"""run42 fix holdouts: Windows toast restart/resume.

Run42 shard4 failed exactly one new test:
test_panel_held_toast_survives_restart_and_resume got
calls == [] after resume + join(timeout=10) on Windows,
while Linux passed. Reproduced generally: (1) a quiet
real presence correctly keeps holding after resume, so
the test was reading the runner's desktop state; (2) a
slow real presence sample (Windows thermal PowerShell
reads ride the full sample) outlasts the join; (3) boot
flush and resume flush spawned racing threads, so
_toast_thread/_toast_pending did not describe the flush
actually in flight.

Fix: toast quiet decision uses a light presence probe
(no thermal/battery/CPU), presence cache TTL runs from
probe completion, and all toast work queues in order on
one worker (urgent jumps the pending queue). Synthetic
data only; no PC/voice/sends/secrets.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from friday.presence import PresenceSnapshot, probe_presence

CLEAR = PresenceSnapshot(
    fullscreen=False, mic_in_use=False,
    camera_in_use=False, notification_state="accepts")
QUIET = PresenceSnapshot(
    fullscreen=True, mic_in_use=False,
    camera_in_use=False, notification_state="busy")


def _panel_double(lane):
    from friday.api.routes.panel import PanelState
    panel = PanelState.__new__(PanelState)
    panel.toast_lane = lane
    panel._toast_pending = False
    return panel


def _lane(state, calls, queue_path=None):
    from friday.toast import ToastLane

    def backend(title, body, app_id):
        calls.append(title)
        return True, "handed to Windows notification manager"

    return ToastLane(
        enabled_fn=lambda: True,
        kill_fn=lambda: False,
        paused_fn=lambda: state.get("paused", False),
        presence_fn=lambda: QUIET if state.get("quiet")
        else CLEAR,
        backend=backend, platform="win32",
        queue_path=queue_path)


def test_boot_and_resume_flush_ordered_exactly_once(tmp_path):
    # Boot flush queued while paused, resume flush queued
    # after it while the boot flush is still in flight:
    # one worker, in order, exactly once, pending
    # truthful throughout. The boot flush is gated in
    # flight (suite41): ungated, it is trivial while held
    # and can drain before the resume enqueue under load,
    # in which case the resume flush correctly respawns
    # a worker and thread identity alone proves nothing.
    # That drained interleaving is pinned separately in
    # test_suite41_fix_c_holdouts.
    state = {"paused": True}
    calls = []
    lane = _lane(state, calls, tmp_path / "q.json")
    assert lane.send("held one").status == "deferred"
    entered = threading.Event()
    release = threading.Event()
    checks = {"n": 0}

    def gated_paused():
        checks["n"] += 1
        if checks["n"] == 1:
            # Boot flush deciding while still paused.
            entered.set()
            release.wait(timeout=10)
            return True
        return state["paused"]

    lane.paused_fn = gated_paused
    panel = _panel_double(lane)
    panel._flush_deferred_toasts_async()  # boot, still held
    boot_thread = panel._toast_thread
    try:
        assert entered.wait(timeout=10)
        assert panel._toast_pending is True
        assert calls == []
        state["paused"] = False
        panel._flush_deferred_toasts_async()  # resume
        assert panel._toast_thread is boot_thread
        assert panel._toast_pending is True
    finally:
        release.set()
    panel._toast_thread.join(timeout=10)
    assert not panel._toast_thread.is_alive()
    assert calls == ["held one"]
    assert lane.deferred_count == 0
    assert panel._toast_pending is False
    # A later flush on the same panel respawns cleanly
    # and shows nothing again.
    panel._flush_deferred_toasts_async()
    panel._toast_thread.join(timeout=10)
    assert not panel._toast_thread.is_alive()
    assert calls == ["held one"]


def test_flush_queued_behind_deferring_send(tmp_path):
    # Flush called while the send ahead of it has not yet
    # deferred: the flush must run after the send, not
    # early-return on a momentary zero count.
    calls = []
    lane = _lane({}, calls, tmp_path / "q.json")
    # Paused for the send's decision, clear by the time
    # the queued flush decides: resume landing between
    # the two queued jobs, without thread-timing races.
    paused_checks = {"n": 0}

    def paused_fn():
        paused_checks["n"] += 1
        return paused_checks["n"] == 1

    lane.paused_fn = paused_fn
    panel = _panel_double(lane)
    gate = threading.Event()
    real_send = lane.send

    def slow_send(title, body="", *, urgent=False):
        gate.wait(timeout=10)
        return real_send(title, body, urgent=urgent)

    lane.send = slow_send
    panel._send_toast_async("queued held", "")
    # Deferred count is still zero here; the flush must
    # queue behind the send regardless.
    panel._flush_deferred_toasts_async()
    assert panel._toast_pending is True
    gate.set()
    panel._toast_thread.join(timeout=10)
    assert not panel._toast_thread.is_alive()
    assert calls == ["queued held"]
    assert lane.deferred_count == 0


def test_urgent_jumps_pending_queue_not_running_job():
    order = []
    gate = threading.Event()

    class Lane:
        def send(self, title, body="", *, urgent=False):
            if title == "first":
                gate.wait(timeout=10)
            order.append(title)
            return SimpleNamespace(status="submitted")

        def flush_deferred(self):
            order.append("flush")
            return []

    panel = _panel_double(Lane())
    panel._send_toast_async("first", "")
    panel._send_toast_async("normal", "")
    panel._flush_deferred_toasts_async()
    panel._send_toast_async("urgent", "", urgent=True)
    assert panel._toast_pending is True
    gate.set()
    panel._toast_thread.join(timeout=10)
    assert not panel._toast_thread.is_alive()
    assert order == ["first", "urgent", "normal", "flush"]
    assert panel._toast_pending is False


def test_light_probe_skips_thermal_backend():
    thermal_calls = []

    def thermal():
        thermal_calls.append(1)
        return {"thermal_throttling": True,
                "thermal_celsius": 91.0,
                "unavailable": (), "degraded": []}

    raw = lambda: {  # noqa: E731
        "fullscreen": False, "mic_in_use": False,
        "camera_in_use": False,
        "notification_state": "accepts"}
    light = probe_presence(
        raw, thermal_backend=thermal, include_thermal=False)
    assert thermal_calls == []
    assert light.quiet is False
    assert light.thermal_celsius is None
    assert "thermal" in light.unavailable
    # Corrupt include_thermal is not consent to sample.
    probe_presence(raw, thermal_backend=thermal,
                   include_thermal="yes")
    assert thermal_calls == []
    full = probe_presence(raw, thermal_backend=thermal)
    assert thermal_calls == [1]
    assert full.thermal_celsius == 91.0


def test_toast_presence_snapshot_light_and_cached(
        monkeypatch):
    import friday.presence as presence
    seen = []

    def fake_probe(**kwargs):
        seen.append(kwargs)
        return CLEAR

    monkeypatch.setattr(presence, "probe_presence", fake_probe)
    panel = _panel_double(SimpleNamespace())
    panel._cache_clock = time.monotonic
    assert panel._toast_presence_snapshot() is CLEAR
    assert panel._toast_presence_snapshot() is CLEAR
    assert seen == [{"include_thermal": False}]


def test_presence_cache_ttl_runs_from_completion(monkeypatch):
    import friday.presence as presence
    clock = {"now": 1000.0}
    samples = []

    def slow_sample():
        samples.append(1)
        clock["now"] += 10.0  # probe itself takes 10s
        return None, CLEAR

    monkeypatch.setattr(presence, "sample_presence",
                        slow_sample)
    panel = _panel_double(SimpleNamespace())
    panel._cache_clock = lambda: clock["now"]  # noqa: E731
    panel._presence_sample_cache = None
    panel._presence_sample_lock = threading.Lock()
    assert panel._presence_sample()[1] is CLEAR
    # 4s after completion: still cached, no re-probe even
    # though 14s passed since the probe started.
    clock["now"] += 4.0
    assert panel._presence_sample()[1] is CLEAR
    assert len(samples) == 1
    clock["now"] += 2.0
    assert panel._presence_sample()[1] is CLEAR
    assert len(samples) == 2

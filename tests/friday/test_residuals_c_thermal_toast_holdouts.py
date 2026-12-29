"""Residuals lane C holdouts (unseen variations).

(1) Thermal: real OS source where exposed (Linux thermal
zones, Windows WMI/perf counter) behind the presence
contract; honest unavailable on no sensor / permission /
implausible-only readings; never fabricated.
(2) Toast-while-paused: non-urgent toasts defer while
paused/killed/quiet and surface exactly once on resume;
urgent safety/kill confirmations still show; the settings
toggle governs everything.

Fixtures/fakes only: no PC, no voice, no sends, no secrets.
"""
import json

import pytest

from friday.presence import (
    PresenceSnapshot, parse_windows_perf_thermal_json,
    parse_windows_thermal_json, probe_presence,
    read_linux_thermal, read_windows_thermal,
    sample_presence)
from friday.router.buddy import background_decision
from friday.toast import ToastLane

SECRET = "nvapi-" + "x" * 24


def _clear_raw(**kw):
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


def _zone(root, name, temp, trips=()):
    zone = root / name
    zone.mkdir(parents=True)
    (zone / "temp").write_text(str(temp), encoding="utf-8")
    (zone / "type").write_text("cpu-thermal", encoding="utf-8")
    for index, (trip_temp, trip_type) in enumerate(trips):
        (zone / f"trip_point_{index}_temp").write_text(
            str(trip_temp), encoding="utf-8")
        (zone / f"trip_point_{index}_type").write_text(
            trip_type, encoding="utf-8")
    return zone


# ------------------------------------------------------- thermal
def test_linux_zones_hottest_and_passive_trip(tmp_path):
    _zone(tmp_path, "thermal_zone0", 45000)
    # 86C is below the 90C default, but the machine's own
    # passive trip at 85C is its earlier warning: pressure.
    _zone(tmp_path, "thermal_zone1", 86000,
          trips=[(85000, "passive"), (105000, "critical")])
    result = read_linux_thermal(tmp_path)
    assert result["thermal_throttling"] is True
    assert result["thermal_celsius"] == 86.0
    assert result["unavailable"] == ()


def test_linux_clear_zone_is_measured_false(tmp_path):
    _zone(tmp_path, "thermal_zone0", 52300)
    result = read_linux_thermal(tmp_path)
    assert result["thermal_throttling"] is False
    assert result["thermal_celsius"] == 52.3
    snap = probe_presence(
        _clear_raw(), thermal_backend=lambda: result)
    assert snap.thermal_throttling is False
    assert "thermal" not in snap.unavailable
    assert _decision(snap).defer is False
    assert any("52.3" in e for e in snap.evidence)
    assert snap.to_dict()["thermal_celsius"] == 52.3


def test_linux_hot_defers_background(tmp_path):
    _zone(tmp_path, "thermal_zone0", 97000)
    snap = probe_presence(
        platform="linux", thermal_root=tmp_path)
    assert snap.thermal_throttling is True
    assert snap.thermal_celsius == 97.0
    # Other Linux signals stay unavailable-labelled; the
    # thermal reason alone defers.
    presence = snap.to_presence(
        user_cpu_percent=1.0, on_battery=False,
        plugged_in=True)
    decision = background_decision(presence)
    assert decision.defer is True
    assert any("thermal" in r for r in decision.reasons)


@pytest.mark.parametrize("temps", [
    ["0"], ["450000"], ["45"], ["hot"], ["-60000"],
    ["126000"], ["", "0"]])
def test_linux_implausible_only_is_unavailable(tmp_path, temps):
    for index, temp in enumerate(temps):
        _zone(tmp_path, f"thermal_zone{index}", temp)
    result = read_linux_thermal(tmp_path)
    assert result["thermal_throttling"] is None
    assert result["thermal_celsius"] is None
    assert result["unavailable"] == ("thermal",)
    assert result["degraded"]


def test_linux_no_zones_and_missing_root_unavailable(tmp_path):
    (tmp_path / "cooling_device0").mkdir()
    for root in (tmp_path, tmp_path / "does-not-exist"):
        result = read_linux_thermal(root)
        assert result["thermal_throttling"] is None
        assert result["unavailable"] == ("thermal",)
        assert any("thermal" in d for d in result["degraded"])


def test_linux_partial_zone_still_measured(tmp_path):
    _zone(tmp_path, "thermal_zone0", "garbage")
    _zone(tmp_path, "thermal_zone1", 61000)
    result = read_linux_thermal(tmp_path)
    assert result["thermal_throttling"] is False
    assert result["thermal_celsius"] == 61.0
    assert result["degraded"]  # partial read is labelled


def test_linux_unreadable_zone_is_unavailable(tmp_path):
    zone = tmp_path / "thermal_zone0"
    (zone / "temp").mkdir(parents=True)  # open() -> OSError
    result = read_linux_thermal(tmp_path)
    assert result["thermal_throttling"] is None
    assert result["unavailable"] == ("thermal",)


def test_windows_wmi_parse_variants():
    # Single instance serialises as one object; tenths K.
    hot = parse_windows_thermal_json(json.dumps(
        {"CurrentTemperature": 3682,
         "PassiveTripPoint": 0, "CriticalTripPoint": 3782}))
    assert hot["thermal_throttling"] is True
    assert hot["thermal_celsius"] == pytest.approx(95.1, abs=0.2)
    # List: hottest wins; passive trip lowers threshold.
    rows = parse_windows_thermal_json(json.dumps([
        {"CurrentTemperature": 3202},
        {"CurrentTemperature": 3592,
         "PassiveTripPoint": 3582}]))
    assert rows["thermal_throttling"] is True  # 86C >= 85C trip
    clear = parse_windows_thermal_json(json.dumps(
        [{"CurrentTemperature": 3102}]))
    assert clear["thermal_throttling"] is False
    assert clear["thermal_celsius"] == pytest.approx(37.1, abs=0.2)


@pytest.mark.parametrize("text", [
    "", "null", "[]", "not json", "{}",
    "Get-CimInstance : Access is denied",
    "Invalid class", '{"CurrentTemperature": 0}',
    '{"CurrentTemperature": 65535}',
    '{"CurrentTemperature": "3682"}',
    '{"CurrentTemperature": true}',
    '[{"CurrentTemperature": null}]',
])
def test_windows_wmi_unavailable_never_fabricated(text):
    result = parse_windows_thermal_json(text)
    assert result["thermal_throttling"] is None
    assert result["thermal_celsius"] is None
    assert result["unavailable"] == ("thermal",)
    assert result["degraded"]


def test_windows_perf_counter_parse():
    hot = parse_windows_perf_thermal_json(json.dumps(
        [{"InstanceName": "_TZ.TZ0", "CookedValue": 365.15}]))
    assert hot["thermal_throttling"] is True
    assert hot["thermal_celsius"] == pytest.approx(92.0, abs=0.2)
    for text in ("", "[]", "counter does not exist",
                 '[{"CookedValue": 0}]',
                 '[{"CookedValue": "365"}]'):
        result = parse_windows_perf_thermal_json(text)
        assert result["thermal_throttling"] is None
        assert result["unavailable"] == ("thermal",)


def test_windows_reader_falls_back_to_perf_counter():
    calls = []

    def runner(script):
        calls.append(script)
        if "MSAcpi" in script:
            return 1, "", "Access is denied"
        return 0, json.dumps(
            [{"CookedValue": 330.15}]), ""

    result = read_windows_thermal(runner=runner)
    assert result["thermal_throttling"] is False
    assert result["thermal_celsius"] == pytest.approx(57.0, abs=0.2)
    assert len(calls) == 2


def test_windows_reader_both_denied_unavailable():
    result = read_windows_thermal(
        runner=lambda script: (1, "", "Access is denied"))
    assert result["thermal_throttling"] is None
    assert result["unavailable"] == ("thermal",)
    assert len(result["degraded"]) >= 2

    def boom(script):
        raise OSError("powershell missing")

    result = read_windows_thermal(runner=boom)
    assert result["thermal_throttling"] is None
    assert result["unavailable"] == ("thermal",)
    result = read_windows_thermal(runner=lambda script: "junk")
    assert result["thermal_throttling"] is None
    assert result["unavailable"] == ("thermal",)


def test_thermal_snapshot_contract_strictness():
    # Explicit measured values flow through.
    snap = probe_presence(_clear_raw(
        thermal_throttling=True, thermal_celsius=93.0))
    assert _decision(snap).defer is True
    # Celsius alone derives pressure; hot evidence wins
    # over a contradictory clear flag.
    snap = probe_presence(_clear_raw(thermal_celsius=91.0))
    assert snap.thermal_throttling is True
    snap = PresenceSnapshot(
        thermal_throttling=False, thermal_celsius=95.0)
    assert snap.thermal_throttling is True
    # Corrupt spelling beside an unavailable claim gates.
    snap = probe_presence(_clear_raw(
        thermal_throttling="true",
        unavailable=("thermal",)))
    assert snap.thermal_throttling is None
    assert "thermal" not in snap.unavailable
    assert _decision(snap).defer is True
    # Explicit unknown with no unavailable label gates.
    snap = probe_presence(_clear_raw(
        thermal_throttling=None, thermal_celsius=None))
    assert _decision(snap).defer is True
    # Omission (legacy injected backend, no thermal source)
    # is labelled unavailable and non-gating.
    snap = probe_presence(_clear_raw())
    assert snap.thermal_throttling is None
    assert "thermal" in snap.unavailable
    decision = _decision(snap)
    assert decision.defer is False
    assert any("thermal" in n
               for n in decision.to_dict()["notes"])
    # Implausible degrees are corrupt, not a reading.
    snap = probe_presence(_clear_raw(thermal_celsius=900.0))
    assert snap.thermal_celsius is None
    assert _decision(snap).defer is True


def test_thermal_unavailable_platform_and_reader_failure():
    snap = probe_presence(platform="darwin")
    assert snap.thermal_throttling is None
    assert "thermal" in snap.unavailable
    assert any("thermal" in d for d in snap.degraded)

    def boom():
        raise RuntimeError("sensor bus down")

    snap = probe_presence(_clear_raw(), thermal_backend=boom)
    assert snap.thermal_throttling is None
    assert "thermal" not in snap.unavailable
    assert _decision(snap).defer is True


def test_sample_presence_thermal_defers():
    class FakePsutil:
        @staticmethod
        def sensors_battery():
            return None

        @staticmethod
        def cpu_percent(interval=None):
            return 1.0

    presence, snap = sample_presence(
        _clear_raw(), psutil_module=FakePsutil,
        thermal_backend=lambda: {
            "thermal_throttling": True,
            "thermal_celsius": 94.0,
            "unavailable": (), "degraded": []})
    assert snap.thermal_celsius == 94.0
    assert presence.thermal_throttling is True
    assert background_decision(presence).defer is True


# --------------------------------------------------------- toast
def _lane(state=None, calls=None, **kw):
    state = state if state is not None else {}
    calls = calls if calls is not None else []

    def backend(title, body, app_id):
        calls.append((title, body))
        return True, "handed to Windows notification manager"

    defaults = dict(
        enabled_fn=lambda: state.get("enabled", True),
        kill_fn=lambda: state.get("kill", False),
        paused_fn=lambda: state.get("paused", False),
        presence_fn=lambda: PresenceSnapshot(
            fullscreen=state.get("quiet", False),
            mic_in_use=False, camera_in_use=False,
            notification_state=state.get(
                "notification_state", "accepts")),
        backend=backend, platform="win32")
    defaults.update(kw)
    return ToastLane(**defaults), state, calls


def test_paused_defers_then_resume_flushes_exactly_once():
    lane, state, calls = _lane({"paused": True})
    assert lane.send("first").status == "deferred"
    assert lane.send("second", "body").status == "deferred"
    assert calls == [] and lane.deferred_count == 2
    # Flush while still paused: queue stands, nothing shown.
    assert [r.status for r in lane.flush_deferred()] == [
        "deferred"]
    assert calls == [] and lane.deferred_count == 2
    state["paused"] = False
    results = lane.flush_deferred()
    assert [r.status for r in results] == [
        "submitted", "submitted"]
    assert [t for t, _b in calls] == ["first", "second"]
    # Exactly once: a second flush shows nothing again.
    assert lane.flush_deferred() == []
    assert len(calls) == 2 and lane.deferred_count == 0


def test_killed_defers_urgent_kill_confirmation_shows():
    lane, state, calls = _lane({"kill": True, "paused": True})
    assert lane.send("job done").status == "deferred"
    result = lane.send(
        "JARVIS killed", "kill switch tripped", urgent=True)
    assert result.status == "submitted"
    assert [t for t, _b in calls] == ["JARVIS killed"]
    assert lane.deferred_count == 1
    state.update(kill=False, paused=False)
    assert [r.status for r in lane.flush_deferred()] == [
        "submitted"]
    assert [t for t, _b in calls] == [
        "JARVIS killed", "job done"]


@pytest.mark.parametrize("state", [
    {"quiet": True},
    {"notification_state": "presentation"},
    {"notification_state": "busy"},
    {"notification_state": "quiet_time"},
    {"notification_state": "fullscreen_d3d"},
])
def test_quiet_presentation_defers_until_quiet_ends(state):
    lane, state, calls = _lane(state)
    assert lane.send("notice").status == "deferred"
    assert calls == []
    assert lane.flush_deferred()[0].status == "deferred"
    state.update(quiet=False, notification_state="accepts")
    assert lane.flush_deferred()[0].status == "submitted"
    assert [t for t, _b in calls] == ["notice"]


def test_urgent_bypasses_quiet_but_not_toggle():
    lane, state, calls = _lane({"quiet": True})
    assert lane.send("safety", urgent=True).status == \
        "submitted"
    state["enabled"] = False
    assert lane.send("safety", urgent=True).status == \
        "disabled"
    assert lane.send("plain").status == "disabled"
    assert lane.deferred_count == 0  # toggle-off never queues
    assert [t for t, _b in calls] == ["safety"]


def test_corrupt_urgent_and_unknown_governors_defer():
    lane, state, calls = _lane({"paused": True})
    # Only a real True is urgent.
    for urgent in ("yes", 1, None):
        assert lane.send(
            f"n{urgent}", urgent=urgent).status == "deferred"
    assert calls == []
    lane, state, calls = _lane({"paused": None})
    assert lane.send("x").status == "deferred"
    lane, state, calls = _lane({"kill": "false"})
    assert lane.send("x").status == "deferred"

    def boom():
        raise RuntimeError("state down")

    lane, _state, calls = _lane(paused_fn=boom)
    assert lane.send("x").status == "deferred"
    assert calls == []


def test_unknown_presence_still_submits_labelled():
    lane, _state, calls = _lane(
        presence_fn=lambda: PresenceSnapshot())
    result = lane.send("notice")
    assert result.status == "submitted"
    assert "presence unknown" in result.detail
    assert calls


def test_deferred_dedup_overflow_summary_and_secret():
    lane, state, calls = _lane(
        {"paused": True}, max_deferred=2)
    lane.send("a")
    assert lane.send("a").status == "deferred"
    lane.send("b")
    lane.send(f"key {SECRET}")
    lane.send("d")
    assert lane.deferred_count == 4  # a, b + 2 coalesced
    state["paused"] = False
    results = lane.flush_deferred()
    assert [r.status for r in results] == ["submitted"] * 3
    titles = [t for t, _b in calls]
    assert titles[:2] == ["a", "b"]
    assert "2 more" in calls[2][1]
    assert SECRET not in repr(calls)
    assert lane.flush_deferred() == []


def test_toggle_off_at_flush_drops_queue_not_shown_later():
    lane, state, calls = _lane({"paused": True})
    lane.send("held")
    state.update(paused=False, enabled=False)
    assert [r.status for r in lane.flush_deferred()] == [
        "disabled"]
    assert lane.deferred_count == 0 and calls == []
    state["enabled"] = True
    assert lane.flush_deferred() == []
    assert calls == []


def test_flush_backend_failure_attempted_once():
    state = {"paused": True}
    attempts = []

    def backend(title, body, app_id):
        attempts.append(title)
        return False, "exit 1"

    lane, state, _calls = _lane(state, backend=backend)
    lane.send("held")
    state["paused"] = False
    assert [r.status for r in lane.flush_deferred()] == [
        "failed"]
    assert attempts == ["held"]
    assert lane.flush_deferred() == []
    assert attempts == ["held"]  # no retry into a duplicate


def test_mid_flush_repause_requeues_remainder():
    state = {"paused": True}
    calls = []

    def backend(title, body, app_id):
        calls.append(title)
        state["paused"] = True  # re-pause after first toast
        return True, "handed to Windows notification manager"

    lane, state, _calls = _lane(state, backend=backend)
    lane.send("one")
    lane.send("two")
    state["paused"] = False
    results = lane.flush_deferred()
    assert [r.status for r in results] == [
        "submitted", "deferred"]
    assert calls == ["one"]
    assert lane.deferred_count == 1
    state["paused"] = False
    # Backend re-pauses again, but only after showing "two".
    assert lane.flush_deferred()[0].status == "submitted"
    assert calls == ["one", "two"]
    assert lane.deferred_count == 0


def test_clear_send_flushes_held_first_in_order():
    lane, state, calls = _lane({"paused": True})
    lane.send("held")
    state["paused"] = False
    assert lane.send("fresh").status == "submitted"
    assert [t for t, _b in calls] == ["held", "fresh"]


def test_panel_resume_flush_and_presence_view():
    from friday.api.routes.panel import PanelState
    panel = PanelState.__new__(PanelState)
    panel._paused_value = True
    lane, state, calls = _lane({"paused": True})
    panel.toast_lane = lane
    panel._toast_pending = False
    assert lane.send("held").status == "deferred"
    # presence_view needs a presence sample; stub it.
    panel._presence_sample = lambda: (
        None, PresenceSnapshot())
    view = panel.presence_view()
    assert view["toast"]["status"] == "deferred"
    assert view["toast"]["deferred"] == 1
    state["paused"] = False
    panel.paused = False  # resume converges on the setter
    panel._toast_thread.join(timeout=5)
    assert [t for t, _b in calls] == ["held"]
    assert lane.deferred_count == 0
    # A second resume shows nothing again.
    panel._paused_value = True
    panel.paused = False
    assert [t for t, _b in calls] == ["held"]

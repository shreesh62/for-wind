"""Real presence probe: last input, fullscreen, meeting/mic.

Truth rules (the whole point of this module):

- Every signal is tri-state: True / False / None (unknown).
  Unknown is never upgraded to present/absent/fullscreen/
  meeting, and a failed read is unknown, not "idle".
- "Unavailable" is distinct from "unknown": the platform has
  no usable source for that signal (e.g. fullscreen on a
  non-Windows host, or thermal where the OS exposes no
  sensor / denies permission / returns only implausible
  values). Unavailable signals are labelled as such and do
  not block background work forever; a read that *fails* on
  a signal with a source is unknown and does gate (see
  router.buddy.background_decision).
- Thermal is read where the OS exposes it generally:
  Windows MSAcpi_ThermalZoneTemperature (WMI, tenths of a
  kelvin) with the Thermal Zone Information performance
  counter as fallback, Linux /sys/class/thermal zones
  (millidegrees C). ``thermal_throttling`` means thermal
  *pressure*: the hottest plausible sensor is at/above the
  pressure threshold (90C, or a lower passive trip point
  the OS itself declares). It is not proof the CPU has
  throttled, and no value is ever fabricated: no sensor,
  no permission, or only implausible readings (0K, 200C,
  unscaled junk) read unavailable with a degraded note.
- Meeting evidence is tiered. Microphone/camera in use (the
  generic Windows CapabilityAccessManager consent store, no
  app list) is strong evidence the human is busy, but it is
  not proof of a meeting -- it could be a voice note. A
  foreground-title heuristic ("video call", "screen sharing",
  ...) is weak evidence only and never proves a meeting on
  its own. The foreground title text itself is never stored
  or returned.
- No new dependencies: ctypes/winreg stdlib on Windows,
  psutil (already used by the daemon) for battery/CPU.

The platform layer is injectable (``backend`` callable
returning a raw-signal dict) so tests exercise every tier
with fakes; the real backend only runs on Windows.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

# GetLastInputInfo dwTime and GetTickCount are both 32-bit
# millisecond ticks wrapping every ~49.7 days. An age beyond
# this is either a future dwTime (different tick source /
# corruption) or idle longer than the wrap can distinguish:
# either way it is unknown, not a fabricated timestamp.
_MAX_PLAUSIBLE_INPUT_AGE_MS = 30 * 86_400_000

# Input younger than this reads "active", older reads "idle".
# This is input recency only; it never claims the human is
# physically present or absent (they may be reading/watching).
_ACTIVE_INPUT_S = 300.0

_NOTIFICATION_STATES = frozenset((
    "not_present", "busy", "fullscreen_d3d", "presentation",
    "accepts", "quiet_time", "app", "unknown"))

# Generic meeting vocabulary, deliberately no app/brand list:
# a title match is weak evidence whoever produced the window.
_TITLE_HINT_RE = re.compile(
    r"\b(?:meeting|video\s*call|voice\s*call|conference\s*call|"
    r"screen\s*shar(?:e|ing)|webinar|call\s+with|in\s+a\s+call|"
    r"join(?:ing)?\s+(?:the\s+)?(?:meeting|call))\b",
    re.IGNORECASE)


def tick_age_ms(now_tick: Any, last_input_tick: Any
                ) -> Optional[int]:
    """Age of last input from 32-bit ticks, wrap-safe.

    ``(now - last) mod 2**32`` is correct across the 49.7-day
    wrap (the old panel code subtracted the 32-bit dwTime
    from GetTickCount64, so after 49.7 days of uptime -- or
    any wrap -- the age exploded and input read unknown/0).
    Corrupt inputs and implausible ages are None (unknown).
    """
    for value in (now_tick, last_input_tick):
        if isinstance(value, bool) \
                or not isinstance(value, int):
            return None
    age = (int(now_tick) - int(last_input_tick)) & 0xFFFFFFFF
    if age > _MAX_PLAUSIBLE_INPUT_AGE_MS:
        return None
    return age


def _tri(value: Any) -> Optional[bool]:
    """Strict tri-state: only real bools are evidence."""
    return value if isinstance(value, bool) else None


def _age(value: Any) -> Optional[float]:
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0 \
            or number > _MAX_PLAUSIBLE_INPUT_AGE_MS / 1000.0:
        return None
    return number


# ---------------------------------------------------------- thermal
# Plausible sensor window. Below -20C / above 125C is a broken
# or unscaled reading (0K, 65535, degrees fed as millidegrees),
# never evidence. Pressure threshold: hottest sensor at/above
# 90C defers background work; an OS-declared passive trip
# point below that is the machine's own earlier warning and
# wins. A passive trip above 95C does not raise the bar.
_THERMAL_MIN_C = -20.0
_THERMAL_MAX_C = 125.0
_THERMAL_PRESSURE_C = 90.0
_THERMAL_CACHE_TTL_S = 60.0
_thermal_cache: Dict[str, Any] = {}
_thermal_cache_lock = threading.Lock()
_thermal_producer_lock = threading.Lock()


def _plausible_celsius(value: Any) -> Optional[float]:
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) \
            or number < _THERMAL_MIN_C \
            or number > _THERMAL_MAX_C \
            or round(number, 1) == 0.0:
        # Exactly 0C is the classic no-sensor sentinel, not
        # a measurement of a running machine.
        return None
    return round(number, 1)


def _thermal_result(values_c, thresholds_c, degraded):
    """Raw thermal dict from plausible readings, or the
    honest unavailable form when there are none."""
    plausible = [c for c in (_plausible_celsius(v)
                             for v in values_c)
                 if c is not None]
    if not plausible:
        return {"thermal_throttling": None,
                "thermal_celsius": None,
                "unavailable": ("thermal",),
                "degraded": list(degraded)}
    threshold = _THERMAL_PRESSURE_C
    for trip in thresholds_c or ():
        trip_c = _plausible_celsius(trip)
        if trip_c is not None and 60.0 <= trip_c <= 95.0:
            threshold = min(threshold, trip_c)
    hottest = max(plausible)
    return {"thermal_throttling": hottest >= threshold,
            "thermal_celsius": hottest,
            "unavailable": (),
            "degraded": list(degraded)}


def _thermal_unavailable(reason: str):
    return {"thermal_throttling": None,
            "thermal_celsius": None,
            "unavailable": ("thermal",),
            "degraded": [reason]}


def _tenths_kelvin_to_celsius(value: Any) -> Optional[float]:
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    return _plausible_celsius(float(value) / 10.0 - 273.15)


def _json_rows(text: Any):
    """PowerShell ConvertTo-Json output -> list of dicts.

    A single instance serialises as one object, several as a
    list, none as empty/null. Anything else is malformed.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list) and all(
            isinstance(row, dict) for row in data):
        return data[:64]
    return None


def _row_value(row: dict, name: str) -> Any:
    for key, value in row.items():
        if isinstance(key, str) and key.lower() == name.lower():
            return value
    return None


def parse_windows_thermal_json(text: Any):
    """MSAcpi_ThermalZoneTemperature JSON -> raw thermal.

    CurrentTemperature / PassiveTripPoint are tenths of a
    kelvin. No instances, an access-denied / unsupported
    class error, or only implausible values all read
    unavailable (labelled, with the reason), never a
    fabricated cool/hot claim.
    """
    if isinstance(text, str) and re.search(
            r"access (?:is )?denied|permission|not supported|"
            r"invalid (?:class|namespace)|no such",
            text, re.IGNORECASE):
        return _thermal_unavailable(
            "thermal sensor unavailable: WMI thermal zone "
            "denied or unsupported on this machine")
    rows = _json_rows(text)
    if rows is None:
        return _thermal_unavailable(
            "thermal sensor unavailable: WMI thermal zone "
            "returned no usable reading")
    if not rows:
        return _thermal_unavailable(
            "thermal sensor unavailable: no WMI thermal zone "
            "on this machine")
    values, thresholds, degraded = [], [], []
    for row in rows:
        celsius = _tenths_kelvin_to_celsius(
            _row_value(row, "CurrentTemperature"))
        if celsius is None:
            degraded.append(
                "thermal sensor reading implausible; ignored")
        else:
            values.append(celsius)
        passive = _tenths_kelvin_to_celsius(
            _row_value(row, "PassiveTripPoint"))
        if passive is not None:
            thresholds.append(passive)
    if not values:
        return _thermal_unavailable(
            "thermal sensor unavailable: WMI thermal zone "
            "readings implausible")
    return _thermal_result(values, thresholds, degraded)


def parse_windows_perf_thermal_json(text: Any):
    """Thermal Zone Information counter JSON -> raw thermal.

    CookedValue for the Temperature counter is kelvin.
    """
    if isinstance(text, str) and re.search(
            r"access (?:is )?denied|permission|not supported|"
            r"does not exist|invalid",
            text, re.IGNORECASE):
        return _thermal_unavailable(
            "thermal sensor unavailable: thermal performance "
            "counter denied or unsupported on this machine")
    rows = _json_rows(text)
    if not rows:
        return _thermal_unavailable(
            "thermal sensor unavailable: no thermal "
            "performance counter on this machine")
    values, degraded = [], []
    for row in rows:
        cooked = _row_value(row, "CookedValue")
        celsius = _plausible_celsius(
            float(cooked) - 273.15) if isinstance(
                cooked, (int, float)) and not isinstance(
                    cooked, bool) else None
        if celsius is None:
            degraded.append(
                "thermal counter reading implausible; ignored")
        else:
            values.append(celsius)
    if not values:
        return _thermal_unavailable(
            "thermal sensor unavailable: thermal counter "
            "readings implausible")
    return _thermal_result(values, (), degraded)


def _read_small(path: Path) -> Optional[str]:
    try:
        with path.open("r", encoding="utf-8",
                       errors="replace") as handle:
            return handle.read(128).strip()
    except OSError:
        return None


def read_linux_thermal(root: Any = "/sys/class/thermal"):
    """Linux thermal zones -> raw thermal dict.

    Each thermal_zone*/temp is millidegrees C; passive trip
    points (trip_point_*_temp beside a "passive" type) lower
    the pressure threshold. No zones, unreadable zones
    (permission), unparseable or implausible-only values
    read unavailable with a degraded note. A value like
    "45" is 0.045C here -- unscaled junk is rejected, not
    guessed into degrees.
    """
    base = Path(root) if isinstance(
        root, (str, Path)) else Path("/sys/class/thermal")
    try:
        zones = sorted(base.glob("thermal_zone*"))[:64]
    except OSError as exc:
        return _thermal_unavailable(
            "thermal sensor unavailable: thermal zones "
            f"unreadable ({type(exc).__name__})")
    zones = [zone for zone in zones if zone.is_dir()]
    if not zones:
        return _thermal_unavailable(
            "thermal sensor unavailable: no thermal zone "
            "on this machine")
    values, thresholds, degraded = [], [], []
    for zone in zones:
        text = _read_small(zone / "temp")
        celsius = None
        if text is not None:
            try:
                millidegrees = int(text)
                # |value| < 1000 is unscaled degrees or the
                # zero sentinel, not millidegrees: reject
                # rather than guess the scale.
                celsius = _plausible_celsius(
                    millidegrees / 1000.0) \
                    if abs(millidegrees) >= 1000 else None
            except ValueError:
                celsius = None
        if celsius is None:
            degraded.append(
                "thermal zone unreadable or implausible; "
                "ignored")
            continue
        values.append(celsius)
        for trip_temp in sorted(
                zone.glob("trip_point_*_temp"))[:16]:
            trip_type = _read_small(
                Path(str(trip_temp)[:-len("_temp")] + "_type"))
            if trip_type != "passive":
                continue
            trip_text = _read_small(trip_temp)
            if trip_text is None:
                continue
            try:
                trip_milli = int(trip_text)
                trip_c = _plausible_celsius(
                    trip_milli / 1000.0) \
                    if abs(trip_milli) >= 1000 else None
            except ValueError:
                continue
            if trip_c is not None:
                thresholds.append(trip_c)
    if not values:
        return _thermal_unavailable(
            "thermal sensor unavailable: thermal zones "
            "unreadable or implausible")
    return _thermal_result(values, thresholds, degraded)


_WINDOWS_THERMAL_WMI_SCRIPT = (
    "$ErrorActionPreference='Stop';"
    "Get-CimInstance -Namespace root/wmi "
    "-ClassName MSAcpi_ThermalZoneTemperature | "
    "Select-Object CurrentTemperature,PassiveTripPoint,"
    "CriticalTripPoint | ConvertTo-Json -Compress")
_WINDOWS_THERMAL_PERF_SCRIPT = (
    "$ErrorActionPreference='Stop';"
    "(Get-Counter '\\Thermal Zone Information(*)\\Temperature')"
    ".CounterSamples | Select-Object InstanceName,CookedValue "
    "| ConvertTo-Json -Compress")


def _powershell_text(script: str, runner, timeout_s: float):
    """(stdout, stderr) from a fixed PowerShell script, or
    ("", reason). The script is a constant; no user data."""
    if runner is not None:
        try:
            outcome = runner(script)
        except OSError as exc:
            return "", f"powershell unavailable: {type(exc).__name__}"
        if isinstance(outcome, tuple) and len(outcome) == 3:
            _rc, out, err = outcome
            return (out if isinstance(out, str) else "",
                    err if isinstance(err, str) else "")
        return "", "thermal runner returned malformed result"
    try:
        from friday.bounded_subprocess import run_bounded
        proc = run_bounded(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", "-"],
            input_text=script, timeout_s=timeout_s,
            max_stdout_chars=262144, max_stderr_chars=65536,
            stderr_tail=True, eof_grace_s=0.1)
    except OSError as exc:
        return "", f"powershell unavailable: {type(exc).__name__}"
    if proc.timed_out:
        return "", "thermal probe timed out"
    return proc.stdout or "", proc.stderr or ""


def read_windows_thermal(runner=None, timeout_s: float = 5.0):
    """Windows thermal: WMI first, perf counter fallback.

    MSAcpi zones need ACPI support and often elevation; the
    perf counter is the generally-available fallback. Both
    absent/denied/implausible reads unavailable, labelled.
    """
    out, err = _powershell_text(
        _WINDOWS_THERMAL_WMI_SCRIPT, runner, timeout_s)
    result = parse_windows_thermal_json(out or err)
    if result["thermal_throttling"] is not None:
        return result
    out, err = _powershell_text(
        _WINDOWS_THERMAL_PERF_SCRIPT, runner, timeout_s)
    fallback = parse_windows_perf_thermal_json(out or err)
    if fallback["thermal_throttling"] is not None:
        return fallback
    notes = list(result["degraded"]) + [
        note for note in fallback["degraded"]
        if note not in result["degraded"]]
    return {"thermal_throttling": None,
            "thermal_celsius": None,
            "unavailable": ("thermal",),
            "degraded": notes[:4]}


def _cached_thermal(key: str, producer) -> Dict[str, Any]:
    """60s cache: thermal moves slowly and the Windows read
    spawns PowerShell; the 5s presence poll must not."""
    now = time.monotonic()
    with _thermal_cache_lock:
        hit = _thermal_cache.get(key)
        if hit is not None and now - hit[0] < _THERMAL_CACHE_TTL_S:
            cached = hit[1]
            return {**cached,
                    "degraded": list(cached["degraded"])}
    # Single-flight: concurrent presence polls share one
    # PowerShell thermal read instead of stampeding it.
    with _thermal_producer_lock:
        now = time.monotonic()
        with _thermal_cache_lock:
            hit = _thermal_cache.get(key)
            if hit is not None and now - hit[0] < _THERMAL_CACHE_TTL_S:
                cached = hit[1]
                return {**cached,
                        "degraded": list(cached["degraded"])}
        result = producer()
        with _thermal_cache_lock:
            _thermal_cache[key] = (now, {
                **result, "degraded": list(result["degraded"])})
        return result


@dataclass
class PresenceSnapshot:
    """One presence sample. None always means unknown."""

    user_input_age_s: Optional[float] = None
    fullscreen: Optional[bool] = None
    mic_in_use: Optional[bool] = None
    camera_in_use: Optional[bool] = None
    # Weak title heuristic; True is a hint, never proof.
    title_meeting_hint: Optional[bool] = None
    # Thermal pressure (hottest sensor at/above threshold),
    # tri-state; thermal_celsius is that hottest plausible
    # reading. Both None + "thermal" in unavailable when the
    # OS exposes no usable sensor -- never fabricated.
    thermal_throttling: Optional[bool] = None
    thermal_celsius: Optional[float] = None
    # SHQueryUserNotificationState, normalised; "unknown"
    # when unreadable. Never invented.
    notification_state: str = "unknown"
    # Signals with no source on this platform (labelled, see
    # module docstring) vs degraded (source exists, read
    # failed -> unknown and gating).
    unavailable: Tuple[str, ...] = ()
    degraded: Tuple[str, ...] = ()
    source: str = "unknown"
    sampled_at: float = 0.0

    def __post_init__(self) -> None:
        self.user_input_age_s = _age(self.user_input_age_s)
        self.fullscreen = _tri(self.fullscreen)
        self.mic_in_use = _tri(self.mic_in_use)
        self.camera_in_use = _tri(self.camera_in_use)
        self.title_meeting_hint = _tri(self.title_meeting_hint)
        self.thermal_throttling = _tri(self.thermal_throttling)
        self.thermal_celsius = _plausible_celsius(
            self.thermal_celsius)
        if self.thermal_celsius is not None and (
                self.thermal_throttling is None
                or self.thermal_celsius >= _THERMAL_PRESSURE_C):
            # A plausible reading derives pressure when the
            # flag is absent, and positive hot evidence wins
            # over a contradictory clear flag. A True flag
            # beside a cool reading stands (another sensor /
            # pressure already latched).
            self.thermal_throttling = (
                self.thermal_celsius >= _THERMAL_PRESSURE_C
                or self.thermal_throttling is True)
        if self.notification_state not in _NOTIFICATION_STATES:
            self.notification_state = "unknown"
        if self.notification_state == "fullscreen_d3d":
            # Positive OS evidence wins over a geometry read
            # that said False/unknown (the Windows backend
            # already forced this; an injected/other backend
            # must not lose it in conversion to deferral).
            self.fullscreen = True
        known = {"thermal", "fullscreen", "meeting", "input",
                 "cpu", "power", "mic", "camera",
                 "notification"}
        self.unavailable = tuple(sorted({
            name for name in (self.unavailable or ())
            if isinstance(name, str) and name in known}))
        if self.thermal_throttling is not None:
            self.unavailable = tuple(
                name for name in self.unavailable
                if name != "thermal")
        self.degraded = tuple(
            str(item)[:120] for item in (self.degraded or ())
            if isinstance(item, str) and item.strip())[:12]
        if not isinstance(self.source, str) or not self.source:
            self.source = "unknown"
        self.source = self.source[:40]
        if isinstance(self.sampled_at, bool) \
                or not isinstance(self.sampled_at, (int, float)) \
                or not math.isfinite(float(self.sampled_at)):
            self.sampled_at = 0.0

    @property
    def activity(self) -> str:
        """Input recency only: active / idle / unknown."""
        if self.user_input_age_s is None:
            return "unknown"
        return "active" if self.user_input_age_s \
            <= _ACTIVE_INPUT_S else "idle"

    @property
    def meeting_or_mic(self) -> Optional[bool]:
        """Busy-with-mic/camera, tri-state.

        True: mic or camera provably in use (strong busy
        evidence). False: both provably not in use. Anything
        else -- including a weak title hint alone -- unknown.
        """
        if self.mic_in_use is True \
                or self.camera_in_use is True:
            return True
        if self.mic_in_use is False \
                and self.camera_in_use is False:
            return False
        return None

    @property
    def meeting_likely(self) -> Optional[bool]:
        """True only when strong + weak evidence agree.

        Mic/camera alone could be recording; a title alone
        could be a calendar page. Absence is never claimed:
        a muted, camera-off meeting is invisible here, so
        this is True or unknown, never False.
        """
        if self.meeting_or_mic is True \
                and self.title_meeting_hint is True:
            return True
        return None

    @property
    def evidence(self) -> List[str]:
        out: List[str] = []
        if self.mic_in_use is True:
            out.append("strong: microphone in use")
        if self.camera_in_use is True:
            out.append("strong: camera in use")
        if self.meeting_or_mic is False:
            out.append("microphone and camera not in use")
        if self.title_meeting_hint is True:
            out.append("weak: foreground title suggests a call")
        if self.fullscreen is True:
            out.append("foreground window covers its monitor"
                       if self.notification_state
                       != "fullscreen_d3d"
                       else "OS reports fullscreen (D3D) app")
        if self.notification_state in (
                "busy", "presentation", "quiet_time"):
            out.append(
                f"OS notification state: {self.notification_state}")
        if self.thermal_celsius is not None:
            out.append(
                "thermal pressure: hottest sensor "
                f"{self.thermal_celsius:.1f}C"
                if self.thermal_throttling is True else
                f"thermal: hottest sensor "
                f"{self.thermal_celsius:.1f}C")
        elif self.thermal_throttling is True:
            out.append("thermal pressure reported")
        return out

    @property
    def quiet(self) -> Optional[bool]:
        """Should interruptive output (toast) be suppressed?

        True on positive busy evidence (fullscreen, mic/
        camera, OS busy/presentation/quiet-time). False only
        when the OS says notifications are accepted and no
        busy evidence exists. Otherwise unknown -- callers
        decide; the OS Focus Assist remains the backstop.
        """
        if self.fullscreen is True \
                or self.meeting_or_mic is True \
                or self.notification_state in (
                    "busy", "presentation", "quiet_time",
                    "fullscreen_d3d"):
            return True
        if self.notification_state == "accepts" \
                and self.fullscreen is False \
                and self.meeting_or_mic is False:
            return False
        return None

    def to_dict(self) -> dict:
        return {
            "activity": self.activity,
            "user_input_age_s": self.user_input_age_s,
            "fullscreen": self.fullscreen,
            "mic_in_use": self.mic_in_use,
            "camera_in_use": self.camera_in_use,
            "meeting_or_mic": self.meeting_or_mic,
            "meeting_likely": self.meeting_likely,
            "title_meeting_hint": self.title_meeting_hint,
            "notification_state": self.notification_state,
            "thermal_throttling": self.thermal_throttling,
            "thermal_celsius": self.thermal_celsius,
            "quiet": self.quiet,
            "evidence": self.evidence,
            "unavailable": list(self.unavailable),
            "degraded": list(self.degraded),
            "source": self.source,
            "sampled_at": self.sampled_at,
        }

    def to_presence(self, *, user_cpu_percent: Any = None,
                    on_battery: Any = None,
                    plugged_in: Any = None,
                    battery_percent: Any = None,
                    power_unavailable: bool = False,
                    cpu_unavailable: bool = False):
        """Buddy Presence for background deferral.

        Unknown stays None (gating); only signals with no
        usable platform source are marked unavailable
        (labelled, non-gating). Thermal carries its measured
        pressure flag; it is unavailable only when the probe
        labelled it so (no sensor/permission/implausible),
        never fabricated False.
        """
        from friday.router.buddy import Presence
        unavailable = set(self.unavailable)
        if self.thermal_throttling is not None:
            unavailable.discard("thermal")
        if self.fullscreen is not None:
            unavailable.discard("fullscreen")
        if self.meeting_or_mic is not None:
            unavailable.discard("meeting")
        if self.user_input_age_s is not None:
            unavailable.discard("input")
        if self.notification_state != "unknown":
            unavailable.discard("notification")
        if power_unavailable:
            unavailable.add("power")
        if cpu_unavailable:
            unavailable.add("cpu")
        cpu = user_cpu_percent
        if isinstance(cpu, bool) \
                or not isinstance(cpu, (int, float)) \
                or not math.isfinite(float(cpu)) \
                or float(cpu) < 0:
            cpu = None
        return Presence(
            on_battery=_tri(on_battery),
            battery_percent=battery_percent
            if isinstance(battery_percent, (int, float))
            and not isinstance(battery_percent, bool)
            and math.isfinite(float(battery_percent)) else None,
            thermal_throttling=self.thermal_throttling,
            fullscreen_app=self.fullscreen,
            meeting_or_mic=self.meeting_or_mic,
            user_cpu_percent=cpu,
            user_input_recent_s=self.user_input_age_s,
            plugged_in=_tri(plugged_in),
            notification_state=self.notification_state,
            unavailable=frozenset(unavailable))


def _snapshot_from_raw(raw: Any, *, source: str,
                       sampled_at: float) -> PresenceSnapshot:
    if not isinstance(raw, dict):
        return PresenceSnapshot(
            degraded=("presence backend returned malformed "
                      "result",), source=source,
            sampled_at=sampled_at)
    degraded = list(raw.get("degraded") or ()) \
        if isinstance(raw.get("degraded"), (list, tuple)) \
        else []
    unavailable = set(raw.get("unavailable")) \
        if isinstance(raw.get("unavailable"),
                      (list, tuple, set, frozenset)) else set()
    # Thermal: an injected backend that omits it has no
    # thermal source (labelled unavailable, the legacy
    # contract). Explicit keys are honoured strictly: a
    # corrupt spelling ("true"/1/implausible degrees) is
    # unknown and gating, never laundered into unavailable
    # or a fabricated clear; explicit None beside an
    # unavailable label is the no-sensor form.
    thermal = raw.get("thermal_throttling")
    celsius = raw.get("thermal_celsius")
    if "thermal_throttling" not in raw \
            and "thermal_celsius" not in raw:
        unavailable.add("thermal")
        thermal = celsius = None
    elif (thermal is not None
            and not isinstance(thermal, bool)) or (
            celsius is not None
            and _plausible_celsius(celsius) is None):
        degraded.append("thermal reading corrupt; unknown")
        unavailable.discard("thermal")
        thermal = celsius = None
    return PresenceSnapshot(
        user_input_age_s=raw.get("user_input_age_s"),
        fullscreen=raw.get("fullscreen"),
        mic_in_use=raw.get("mic_in_use"),
        camera_in_use=raw.get("camera_in_use"),
        title_meeting_hint=raw.get("title_meeting_hint"),
        thermal_throttling=thermal,
        thermal_celsius=celsius,
        notification_state=raw.get("notification_state")
        if isinstance(raw.get("notification_state"), str)
        else "unknown",
        unavailable=tuple(unavailable),
        degraded=tuple(degraded),
        source=source, sampled_at=sampled_at)


def _merge_thermal(raw: Dict[str, Any],
                   thermal: Any) -> Dict[str, Any]:
    """Fold a thermal-reader dict into a raw presence dict."""
    if not isinstance(thermal, dict):
        raw["thermal_throttling"] = None
        raw["thermal_celsius"] = None
        degraded = list(raw.get("degraded") or ())
        degraded.append("thermal reader returned malformed "
                        "result; unknown")
        raw["degraded"] = degraded
        return raw
    raw["thermal_throttling"] = thermal.get(
        "thermal_throttling")
    raw["thermal_celsius"] = thermal.get("thermal_celsius")
    unavailable = set(raw.get("unavailable") or ())
    unavailable.update(thermal.get("unavailable") or ())
    if raw["thermal_throttling"] is not None:
        unavailable.discard("thermal")
    raw["unavailable"] = tuple(unavailable)
    degraded = list(raw.get("degraded") or ())
    degraded.extend(thermal.get("degraded") or ())
    raw["degraded"] = degraded
    return raw


def probe_presence(backend: Optional[Callable[[], Any]] = None,
                   *, platform: Optional[str] = None,
                   clock: Callable[[], float] = time.time,
                   thermal_backend: Optional[
                       Callable[[], Any]] = None,
                   thermal_root: Any = None,
                   include_thermal: Any = True
                   ) -> PresenceSnapshot:
    """Sample presence once. Never raises, never fabricates.

    Thermal is sampled from the OS where exposed (Windows
    WMI/perf counter, Linux thermal zones) unless an
    injected backend supplies/omits it; ``thermal_backend``
    / ``thermal_root`` inject the thermal source for tests.
    ``include_thermal`` only counts when it is a real True:
    the light probe (toast quiet decision) must not spawn
    the Windows thermal PowerShell reads, which can take
    seconds and say nothing about whether to interrupt.
    Thermal then reads unavailable, never fabricated.
    """
    if include_thermal is not True:
        thermal_backend = lambda: _thermal_unavailable(  # noqa: E731
            "thermal not sampled (light presence probe)")
    try:
        sampled_at = float(clock())
    except Exception:
        sampled_at = 0.0
    plat = platform if isinstance(platform, str) else sys.platform
    if backend is not None:
        try:
            raw = backend()
        except Exception as exc:
            return PresenceSnapshot(
                degraded=(f"presence backend failed: "
                          f"{type(exc).__name__}",),
                source="injected", sampled_at=sampled_at)
        if thermal_backend is not None \
                and isinstance(raw, dict):
            try:
                raw = _merge_thermal(
                    dict(raw), thermal_backend())
            except Exception as exc:
                raw = _merge_thermal(dict(raw), {
                    "thermal_throttling": None,
                    "thermal_celsius": None,
                    "unavailable": (),
                    "degraded": [
                        "thermal reader failed: "
                        f"{type(exc).__name__}; unknown"]})
        return _snapshot_from_raw(
            raw, source="injected", sampled_at=sampled_at)
    if plat != "win32":
        # No presence source on this platform: labelled
        # unavailable, values unknown. Not "idle", not
        # "absent". Thermal is the exception on Linux,
        # where thermal zones are generally exposed.
        raw: Dict[str, Any] = {
            "unavailable": ("input", "fullscreen", "meeting",
                            "mic", "camera", "notification")}
        if thermal_backend is not None:
            try:
                raw = _merge_thermal(raw, thermal_backend())
            except Exception as exc:
                raw = _merge_thermal(raw, {
                    "thermal_throttling": None,
                    "thermal_celsius": None,
                    "unavailable": (),
                    "degraded": [
                        "thermal reader failed: "
                        f"{type(exc).__name__}; unknown"]})
        elif plat.startswith("linux"):
            root = thermal_root if thermal_root is not None \
                else "/sys/class/thermal"
            raw = _merge_thermal(raw, _cached_thermal(
                f"linux:{root}",
                lambda: read_linux_thermal(root)))
        else:
            raw = _merge_thermal(raw, _thermal_unavailable(
                "thermal sensor unavailable: no thermal "
                f"source on {plat}"))
        return _snapshot_from_raw(
            raw, source=f"unavailable:{plat}"[:40],
            sampled_at=sampled_at)
    try:
        raw = _windows_raw(thermal_backend=thermal_backend)
    except Exception as exc:
        return PresenceSnapshot(
            degraded=(f"windows presence probe failed: "
                      f"{type(exc).__name__}",),
            source="windows", sampled_at=sampled_at)
    return _snapshot_from_raw(
        raw, source="windows", sampled_at=sampled_at)


def sample_presence(backend: Optional[Callable[[], Any]] = None,
                    *, platform: Optional[str] = None,
                    clock: Callable[[], float] = time.time,
                    psutil_module: Any = None,
                    thermal_backend: Optional[
                        Callable[[], Any]] = None,
                    thermal_root: Any = None
                    ) -> Tuple[Any, PresenceSnapshot]:
    """(buddy Presence, snapshot) incl. battery/CPU.

    Battery/CPU read failures are unknown (gating), except a
    machine with no battery sensor at all, which is labelled
    power-unavailable instead of fabricated plugged-in.
    """
    snapshot = probe_presence(
        backend, platform=platform, clock=clock,
        thermal_backend=thermal_backend,
        thermal_root=thermal_root)
    cpu = None
    on_battery = plugged_in = battery_percent = None
    power_unavailable = False
    psutil = psutil_module
    if psutil is None:
        try:
            import psutil as psutil  # type: ignore
        except Exception:
            psutil = None
    if psutil is not None:
        # Battery and CPU fail independently (run60-a): one
        # shared try meant a battery-probe failure also
        # discarded the CPU sample, so background work
        # deferred on a fabricated "user CPU unknown" even
        # though the CPU read was fine (and vice versa the
        # asymmetry hid which signal was actually lost).
        # Unknown signals gate; nothing is invented here.
        try:
            batt = psutil.sensors_battery()
            if batt is None:
                power_unavailable = True
            else:
                plugged = getattr(batt, "power_plugged", None)
                if isinstance(plugged, bool):
                    plugged_in = plugged
                    on_battery = not plugged
                percent = getattr(batt, "percent", None)
                if isinstance(percent, (int, float)) \
                        and not isinstance(percent, bool) \
                        and math.isfinite(float(percent)):
                    battery_percent = max(
                        0.0, min(100.0, float(percent)))
        except Exception:
            pass
        try:
            value = psutil.cpu_percent(interval=0.1)
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool) \
                    and math.isfinite(float(value)) \
                    and float(value) >= 0:
                cpu = float(value)
        except Exception:
            cpu = None
    presence = snapshot.to_presence(
        user_cpu_percent=cpu, on_battery=on_battery,
        plugged_in=plugged_in, battery_percent=battery_percent,
        power_unavailable=power_unavailable)
    return presence, snapshot


# ------------------------------------------------------- Windows
def _windows_raw(thermal_backend=None) -> Dict[str, Any]:
    """Real Windows signals via ctypes/winreg. Each signal
    fails independently to unknown + a degraded note."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    # 64-bit HANDLEs must not truncate through ctypes' int.
    for _fn in ("GetForegroundWindow", "GetShellWindow",
                "MonitorFromWindow"):
        getattr(user32, _fn).restype = ctypes.c_void_p
    kernel32.GetTickCount.restype = wintypes.DWORD
    degraded: List[str] = []
    raw: Dict[str, Any] = {}

    # -- last input (wrap-safe 32-bit ticks) -------------------
    try:
        class _Lii(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT),
                        ("dwTime", wintypes.DWORD)]
        lii = _Lii()
        lii.cbSize = ctypes.sizeof(_Lii)
        if user32.GetLastInputInfo(ctypes.byref(lii)):
            age_ms = tick_age_ms(
                int(kernel32.GetTickCount()), int(lii.dwTime))
            if age_ms is None:
                degraded.append("last-input tick implausible")
            else:
                raw["user_input_age_s"] = age_ms / 1000.0
        else:
            degraded.append("GetLastInputInfo failed")
    except Exception as exc:
        degraded.append(
            f"last-input unreadable: {type(exc).__name__}")

    # -- OS notification state ---------------------------------
    quns = None
    try:
        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        state = ctypes.c_int(0)
        # SHQueryUserNotificationState -> HRESULT
        hr = shell32.SHQueryUserNotificationState(
            ctypes.byref(state))
        names = {1: "not_present", 2: "busy",
                 3: "fullscreen_d3d", 4: "presentation",
                 5: "accepts", 6: "quiet_time", 7: "app"}
        if int(hr) == 0 and int(state.value) in names:
            quns = names[int(state.value)]
            raw["notification_state"] = quns
        else:
            degraded.append("notification state unreadable")
    except Exception as exc:
        degraded.append(
            f"notification state unreadable: "
            f"{type(exc).__name__}")

    # -- foreground window: fullscreen + title hint ------------
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            # Locked / login / no foreground: unknown, and
            # definitely not "not fullscreen".
            degraded.append("no foreground window")
        else:
            raw["title_meeting_hint"] = _title_hint(
                user32, hwnd, degraded)
            raw["fullscreen"] = _fullscreen(
                user32, hwnd, quns, degraded)
    except Exception as exc:
        degraded.append(
            f"foreground unreadable: {type(exc).__name__}")
    if quns == "fullscreen_d3d":
        raw["fullscreen"] = True

    # -- mic / camera in use (generic consent store) -----------
    raw["mic_in_use"] = _consent_in_use("microphone", degraded)
    raw["camera_in_use"] = _consent_in_use("webcam", degraded)

    raw["degraded"] = degraded
    # Thermal: WMI/perf-counter source, cached (PowerShell
    # spawn must not ride the 5s presence poll). Failure of
    # the reader itself is unknown; no sensor/permission is
    # labelled unavailable by the reader.
    if thermal_backend is not None:
        try:
            return _merge_thermal(raw, thermal_backend())
        except Exception as exc:
            return _merge_thermal(raw, {
                "thermal_throttling": None,
                "thermal_celsius": None,
                "unavailable": (),
                "degraded": ["thermal reader failed: "
                             f"{type(exc).__name__}; unknown"]})
    return _merge_thermal(raw, _cached_thermal(
        "windows", read_windows_thermal))


def _title_hint(user32: Any, hwnd: Any,
                degraded: List[str]) -> Optional[bool]:
    import ctypes
    try:
        length = int(user32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return False  # readable window, no title: no hint
        buffer = ctypes.create_unicode_buffer(
            min(length, 512) + 1)
        copied = int(user32.GetWindowTextW(
            hwnd, buffer, len(buffer)))
        if copied <= 0:
            degraded.append("foreground title unreadable")
            return None
        # Title text is matched and discarded, never stored.
        return bool(_TITLE_HINT_RE.search(buffer.value))
    except Exception as exc:
        degraded.append(
            f"foreground title unreadable: {type(exc).__name__}")
        return None


def _fullscreen(user32: Any, hwnd: Any, quns: Optional[str],
                degraded: List[str]) -> Optional[bool]:
    """Foreground rect vs its monitor, shell excluded.

    True: rect covers the monitor (2px tolerance) or the OS
    reports a D3D fullscreen app. False: rect read cleanly
    and does not cover. Anything unreadable: unknown.
    """
    import ctypes
    from ctypes import wintypes
    if quns == "fullscreen_d3d":
        return True
    try:
        if int(hwnd) == int(user32.GetShellWindow() or 0):
            return False  # desktop itself covers the monitor
        if user32.IsIconic(hwnd):
            return False

        class _Rect(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG),
                        ("top", wintypes.LONG),
                        ("right", wintypes.LONG),
                        ("bottom", wintypes.LONG)]

        class _MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD),
                        ("rcMonitor", _Rect),
                        ("rcWork", _Rect),
                        ("dwFlags", wintypes.DWORD)]

        rect = _Rect()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            degraded.append("foreground rect unreadable")
            return None
        # MONITOR_DEFAULTTONEAREST = 2
        monitor = user32.MonitorFromWindow(hwnd, 2)
        if not monitor:
            degraded.append("foreground monitor unknown")
            return None
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(_MonitorInfo)
        if not user32.GetMonitorInfoW(
                monitor, ctypes.byref(info)):
            degraded.append("monitor info unreadable")
            return None
        mon = info.rcMonitor
        if mon.right <= mon.left or mon.bottom <= mon.top:
            degraded.append("monitor rect implausible")
            return None
        tol = 2
        return bool(
            rect.left <= mon.left + tol
            and rect.top <= mon.top + tol
            and rect.right >= mon.right - tol
            and rect.bottom >= mon.bottom - tol)
    except Exception as exc:
        degraded.append(
            f"fullscreen unreadable: {type(exc).__name__}")
        return None


def _consent_in_use(capability: str,
                    degraded: List[str]) -> Optional[bool]:
    """Mic/camera in use via CapabilityAccessManager.

    Each app subkey carries LastUsedTimeStart/Stop (FILETIME);
    start set + stop zero means in use right now. Generic:
    no app names are read into evidence. Missing store ->
    unknown; partial enumeration error -> unknown unless a
    positive was already proven.
    """
    try:
        import winreg  # type: ignore[import-not-found]
    except Exception:
        degraded.append(f"{capability} consent store unavailable")
        return None
    base = (r"Software\Microsoft\Windows\CurrentVersion"
            r"\CapabilityAccessManager\ConsentStore"
            "\\" + capability)
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, base)
    except OSError:
        degraded.append(f"{capability} consent store missing")
        return None
    errors = 0
    seen = 0
    opened = [root]
    try:
        stack = [root]
        while stack and seen < 512:
            key = stack.pop()
            try:
                _sub, _values, _mtime = winreg.QueryInfoKey(key)
                start = stop = None
                for name in ("LastUsedTimeStart",
                             "LastUsedTimeStop"):
                    try:
                        value, _kind = winreg.QueryValueEx(
                            key, name)
                        if isinstance(value, int) \
                                and not isinstance(value, bool):
                            if name.endswith("Start"):
                                start = value
                            else:
                                stop = value
                    except OSError:
                        pass
                if start and not stop:
                    return True
                index = 0
                while seen < 512:
                    try:
                        child_name = winreg.EnumKey(key, index)
                    except OSError:
                        break
                    index += 1
                    seen += 1
                    try:
                        child = winreg.OpenKey(key, child_name)
                        opened.append(child)
                        stack.append(child)
                    except OSError:
                        errors += 1
            except OSError:
                errors += 1
            finally:
                pass
    finally:
        for key in opened:
            try:
                winreg.CloseKey(key)
            except OSError:
                pass
    if errors or seen >= 512:
        degraded.append(
            f"{capability} consent store partially unreadable")
        return None
    return False


__all__ = [
    "PresenceSnapshot", "probe_presence", "sample_presence",
    "tick_age_ms", "read_linux_thermal",
    "read_windows_thermal", "parse_windows_thermal_json",
    "parse_windows_perf_thermal_json",
]

"""Buddy budgets: JARVIS never makes the PC feel slower.

Idle orb only: <1-5% of one core, <=300MB, no LLM resident.
Active cloud task: <10% of one core sustained. Active local
model: threads = physical cores/2 max, below-normal priority,
EcoQoS on background/inference threads, one LLM resident, VRAM
reserve for display/Chrome, unload after a few idle minutes.
Background/nightly (canary, consolidation, catalogue poll):
EcoQoS + Job Object CPU-rate cap, deferred on battery, thermal
pressure, fullscreen app, meeting, or sustained user CPU load.

Windows mechanisms are official surfaces only:
SetProcessInformation/SetThreadInformation ProcessPowerThrottling
(EcoQoS) and Job Objects (CPU rate + memory caps), via ctypes
stdlib, Windows-guarded. Off Windows they report honestly
unavailable; a fake backend exercises the same decisions in tests.
No new dependencies.
"""

from __future__ import annotations

import math
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple


def _finite(value: Any, default: float,
            lo: Optional[float] = None,
            hi: Optional[float] = None) -> float:
    """Finite, clamped number or a safe default.

    Buddy values come from hardware probes and settings; a
    NaN/inf/bool/string must neither crash cap computation
    nor silently disable a budget (NaN comparisons are all
    False, so a NaN unload timer would keep a model resident
    forever and a NaN CPU signal would never defer)."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number):
        return default
    if lo is not None:
        number = max(lo, number)
    if hi is not None:
        number = min(hi, number)
    return number


def _clock(value: Optional[float]) -> float:
    """A usable wall-clock reading: invalid injected times
    fall back to the real clock instead of poisoning
    residency arithmetic."""
    if value is None:
        return time.time()
    return _finite(value, time.time())


def is_windows() -> bool:
    return sys.platform == "win32"


@dataclass
class BuddyBudgets:
    idle_cpu_percent_one_core: float = 5.0
    idle_ram_mb: int = 300
    active_cpu_percent_one_core: float = 10.0
    active_ram_mb: int = 500
    background_cpu_rate_percent: int = 25   # Job Object cap
    local_idle_unload_s: float = 180.0
    vram_reserve_mb: int = 1536
    battery_defer_below_percent: int = 30
    user_cpu_defer_percent: float = 70.0

    def __post_init__(self) -> None:
        self._sanitize()

    def _sanitize(self) -> None:
        """Clamp every budget to a sane range; invalid values
        fall back to the shipped defaults.  Called at use
        sites too, since the dataclass is mutable."""
        self.idle_cpu_percent_one_core = _finite(
            self.idle_cpu_percent_one_core, 5.0, 0.0, 100.0)
        self.idle_ram_mb = int(_finite(
            self.idle_ram_mb, 300, 0, 1_000_000))
        self.active_cpu_percent_one_core = _finite(
            self.active_cpu_percent_one_core, 10.0, 0.0, 100.0)
        self.active_ram_mb = int(_finite(
            self.active_ram_mb, 500, 0, 1_000_000))
        self.background_cpu_rate_percent = int(_finite(
            self.background_cpu_rate_percent, 25, 1, 100))
        # A negative/NaN unload timer thrashes or never
        # unloads, so it defaults; 0 is an explicit
        # unload-when-idle choice and is honoured.
        unload = _finite(self.local_idle_unload_s, -1.0)
        self.local_idle_unload_s = min(unload, 86400.0) \
            if unload >= 0 else 180.0
        # A negative reserve would hand the display's VRAM
        # to the model; invalid reserves default instead.
        reserve = _finite(self.vram_reserve_mb, -1.0)
        self.vram_reserve_mb = int(min(reserve, 1_000_000)) \
            if reserve >= 0 else 1536
        self.battery_defer_below_percent = int(_finite(
            self.battery_defer_below_percent, 30, 0, 100))
        self.user_cpu_defer_percent = _finite(
            self.user_cpu_defer_percent, 70.0, 0.0, 100.0)

    @staticmethod
    def _within(cpu_percent: float, ram_mb: float,
                cpu_cap: float, ram_cap: float) -> bool:
        cpu = _finite(cpu_percent, -1.0)
        ram = _finite(ram_mb, -1.0)
        return 0.0 <= cpu <= cpu_cap and 0.0 <= ram <= ram_cap

    def check_idle(self, cpu_percent: float, ram_mb: float) -> bool:
        self._sanitize()
        return self._within(cpu_percent, ram_mb,
                            self.idle_cpu_percent_one_core,
                            self.idle_ram_mb)

    def check_active(self, cpu_percent: float, ram_mb: float) -> bool:
        self._sanitize()
        return self._within(cpu_percent, ram_mb,
                            self.active_cpu_percent_one_core,
                            self.active_ram_mb)

    def to_dict(self) -> dict:
        self._sanitize()
        return vars(self).copy()


@dataclass
class Presence:
    """Signals that say 'the human is busy / machine is loaded'.

    Bare ``Presence()`` is an explicit all-clear value (pinned
    semantics for callers/tests that construct it knowingly);
    it is NOT a measurement. Production sampling goes through
    friday.presence, which leaves unread signals None
    (unknown, gating) and names platform-absent signals in
    ``unavailable`` (labelled, non-gating) instead of
    fabricating idle values.
    """
    on_battery: Optional[bool] = False
    battery_percent: Optional[float] = None
    thermal_throttling: Optional[bool] = False
    fullscreen_app: Optional[bool] = False
    meeting_or_mic: Optional[bool] = False
    user_cpu_percent: Optional[float] = 0.0
    user_input_recent_s: Optional[float] = 999.0
    plugged_in: Optional[bool] = True
    # Signal names with no source on this platform
    # (thermal/fullscreen/meeting/input/cpu/power/
    # notification). Only
    # honoured beside an explicit None value: a corrupt or
    # True value still gates exactly as before.
    unavailable: frozenset = frozenset()
    # OS notification state (SHQueryUserNotificationState,
    # normalised by friday.presence). Bare Presence() is the
    # pinned all-clear, hence "accepts"; a sampled unknown
    # gates unless labelled unavailable (no platform source),
    # and busy/presentation/quiet/fullscreen-D3D defer even
    # when mic/fullscreen geometry read clear -- a windowed
    # presentation is still a presentation.
    notification_state: str = "accepts"

    @classmethod
    def unknown(cls) -> "Presence":
        """Every signal unknown: defers, never reads idle."""
        return cls(on_battery=None, battery_percent=None,
                   thermal_throttling=None, fullscreen_app=None,
                   meeting_or_mic=None, user_cpu_percent=None,
                   user_input_recent_s=None, plugged_in=None,
                   notification_state="unknown")

    def to_dict(self) -> dict:
        def tri(value):
            return value if isinstance(value, bool) else None
        def num(value):
            return float(value) if isinstance(
                value, (int, float)) and not isinstance(
                value, bool) and math.isfinite(float(value)) \
                else None
        return {
            "on_battery": tri(self.on_battery),
            "battery_percent": num(self.battery_percent),
            "thermal_throttling": tri(self.thermal_throttling),
            "fullscreen_app": tri(self.fullscreen_app),
            "meeting_or_mic": tri(self.meeting_or_mic),
            "user_cpu_percent": num(self.user_cpu_percent),
            "user_input_recent_s": num(
                self.user_input_recent_s),
            "plugged_in": tri(self.plugged_in),
            "notification_state": self.notification_state
            if self.notification_state in (
                "not_present", "busy", "fullscreen_d3d",
                "presentation", "accepts", "quiet_time",
                "app", "unknown") else "unknown",
            "unavailable": sorted(
                name for name in self.unavailable
                if isinstance(name, str))
            if isinstance(self.unavailable,
                          (set, frozenset, list, tuple))
            else [],
        }


def _signal(value: Any) -> Optional[bool]:
    """Tri-state presence signal.

    Recognised spellings ("false"/0, "true"/1) parse as the
    bool they name; anything else present-but-corrupt
    (None, "yes-ish" junk, containers) is unknown, never
    silently idle. Background work defers on unknown.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        import unicodedata as _ud
        word = "".join(
            ch for ch in _ud.normalize("NFKC", value)
            if _ud.category(ch) != "Cf").strip().lower()
        if word in ("true", "yes", "on", "1"):
            return True
        if word in ("false", "no", "off", "0"):
            return False
    return None


@dataclass
class DeferDecision:
    defer: bool
    reasons: List[str] = field(default_factory=list)
    # Labelled non-gating notes (e.g. signal unavailable on
    # this platform). Notes never defer and never clear a
    # defer; they keep the absence of evidence visible.
    notes: List[str] = field(default_factory=list)

    def __post_init__(self):
        if isinstance(self.reasons, str):
            raw = []  # pinned: bare string is corrupt, not a reason
        elif isinstance(self.reasons, (list, tuple)):
            raw = self.reasons
        elif self.reasons is None:
            raw = []
        else:
            # A generator/other iterable of reasons is evidence,
            # not an empty list: materialise bounded, or defer
            # unknown when it cannot be read.
            try:
                import itertools as _it
                raw = list(_it.islice(iter(self.reasons), 10001))
            except TypeError:
                raw = ["background deferred (reason unknown)"]
        # Duplicate reasons are one piece of evidence, and a
        # reasons list beside defer=False is contradictory:
        # the reasons win, never a fabricated "run now". Scan
        # past blank/corrupt heads (a real reason at index 17
        # is still evidence) within a hard bound; an over-long
        # list is unknown, so it defers rather than truncating
        # to a clean run-now. Redact a wider window than shown.
        from friday.secrets_text import redact as _redact
        cleaned = []
        for reason in raw[:10000]:
            if isinstance(reason, str) and reason.strip():
                text = _redact(reason[:20000])[:200]
                if text not in cleaned:
                    cleaned.append(text)
                if len(cleaned) >= 16:
                    break
        self.reasons = cleaned
        notes = []
        if isinstance(self.notes, (list, tuple)):
            for note in self.notes[:100]:
                if isinstance(note, str) and note.strip():
                    text = _redact(note[:20000])[:200]
                    if text not in notes:
                        notes.append(text)
                if len(notes) >= 16:
                    break
        self.notes = notes
        self.defer = self.defer is True or bool(self.reasons) \
            or len(raw) > 10000
        if self.defer and not self.reasons:
            self.reasons = ["background deferred (reason unknown)"]

    def __repr__(self) -> str:
        self.__post_init__()
        return (f"DeferDecision(defer={self.defer!r}, "
                f"reasons={self.reasons!r})")

    def to_dict(self) -> dict:
        self.__post_init__()
        out = {"defer": self.defer,
               "reasons": list(self.reasons)}
        if self.notes:
            out["notes"] = list(self.notes)
        return out


def background_decision(presence: Presence,
                        budgets: Optional[BuddyBudgets] = None
                        ) -> DeferDecision:
    """Should background work (canary/consolidation/poll) wait?"""
    b = budgets if isinstance(budgets, BuddyBudgets) \
        else BuddyBudgets()
    b._sanitize()
    if not isinstance(presence, Presence):
        return DeferDecision(
            defer=True, reasons=["presence unknown"])
    reasons: List[str] = []
    notes: List[str] = []
    # Unavailable = no source on this platform (labelled,
    # non-gating, only beside an explicit None). Unknown =
    # source exists but the read failed/corrupt (gating).
    _unavail = {name for name in (presence.unavailable or ())
                if isinstance(name, str)} \
        if isinstance(presence.unavailable,
                      (set, frozenset, list, tuple)) else set()

    def _unknown(name, value, reason):
        if value is None and name in _unavail:
            notes.append(f"{name} signal unavailable on "
                         "this platform")
        else:
            reasons.append(reason)

    # Recognised "false"/0 signals are clear (pinned), but a
    # corrupt/unknown signal ("true" read by identity checks
    # as not-True, 1, None) is not evidence the human is
    # idle: it defers exactly like an unknown CPU probe.
    # Explicit not-plugged-in is a real signal even when a
    # probe left on_battery at its False default.
    on_battery = _signal(presence.on_battery)
    plugged_in = _signal(presence.plugged_in)
    # The two are complements of one physical fact (the
    # sampler derives on_battery = not plugged_in): a known
    # one beside an explicitly absent (None) other decides
    # the power state, instead of deferring forever on
    # "power source unknown" when e.g. only plugged_in was
    # read. A present-but-corrupt value is not absent and
    # still gates below; a contradictory known pair keeps
    # the deferring reading via the battery check.
    if on_battery is None and plugged_in is not None \
            and presence.on_battery is None:
        on_battery = not plugged_in
    if plugged_in is None and on_battery is not None \
            and presence.plugged_in is None:
        plugged_in = not on_battery
    if on_battery is None or plugged_in is None:
        if presence.on_battery is None \
                and presence.plugged_in is None:
            _unknown("power", None, "power source unknown")
        else:
            reasons.append("power source unknown")
    if on_battery is True or plugged_in is False:
        # Unknown level on battery defers: None is not a
        # full battery.
        # Over-100 clamps to full (pinned router21 semantics).
        battery = _finite(presence.battery_percent, -1.0,
                          0.0, 100.0)
        if battery < 0:
            reasons.append("battery level unknown on battery")
        elif battery < b.battery_defer_below_percent:
            # One decimal, trimmed: 29.9% must not read as
            # "battery 30% below 30%".
            level = f"{battery:.1f}".rstrip("0").rstrip(".")
            reasons.append(
                f"battery {level}% below "
                f"{b.battery_defer_below_percent}%")
    for name, value, label, unknown in (
            ("thermal", presence.thermal_throttling,
             "thermal throttling", "thermal state unknown"),
            ("fullscreen", presence.fullscreen_app,
             "fullscreen app in use", "fullscreen state unknown"),
            ("meeting", presence.meeting_or_mic,
             "meeting/microphone in use",
             "meeting/microphone state unknown")):
        signal = _signal(value)
        if signal is True:
            reasons.append(label)
        elif signal is None:
            _unknown(name, value, unknown)
    _notif = presence.notification_state
    if _notif in ("busy", "presentation", "quiet_time",
                  "fullscreen_d3d"):
        reasons.append(
            f"OS notification state: {_notif}")
    elif _notif not in ("accepts", "not_present", "app"):
        # Unknown gates unless the platform has no source
        # (labelled unavailable beside the explicit unknown);
        # a corrupt spelling beside an unavailable claim
        # still gates, like every other signal here.
        _unknown("notification",
                 None if _notif == "unknown" else _notif,
                 "OS notification state unknown")
    recent = _finite(presence.user_input_recent_s, -1.0)
    if recent < 0:
        _unknown("input", presence.user_input_recent_s,
                 "recent user input unknown")
    elif recent < 30.0:
        reasons.append("user input in the last 30s")
    cpu = _finite(presence.user_cpu_percent, -1.0)
    if cpu < 0:
        # A broken CPU probe is not evidence the machine is
        # idle; background work waits.
        _unknown("cpu", presence.user_cpu_percent,
                 "user CPU unknown")
    elif cpu > b.user_cpu_defer_percent:
        reasons.append(f"user CPU {cpu:.0f}% sustained")
    return DeferDecision(defer=bool(reasons), reasons=reasons,
                         notes=notes)


@dataclass
class LocalModelCaps:
    threads: int
    max_ram_mb: int
    max_vram_mb: int
    context_tokens: int
    idle_unload_s: float
    parallel: int = 1
    max_loaded: int = 1

    def __post_init__(self) -> None:
        self._sanitize()

    def _sanitize(self) -> None:
        """Caps handed to llama.cpp/Ollama must be real,
        positive and bounded: a negative thread count, a NaN
        unload timer or max_loaded=0 either crashes the
        runtime or silently breaks the one-resident rule."""
        self.threads = int(_finite(self.threads, 1, 1, 1024))
        self.max_ram_mb = int(_finite(
            self.max_ram_mb, 0, 0, 10_000_000))
        self.max_vram_mb = int(_finite(
            self.max_vram_mb, 0, 0, 10_000_000))
        self.context_tokens = int(_finite(
            self.context_tokens, 8192, 1, 2 ** 24))
        unload = _finite(self.idle_unload_s, -1.0)
        self.idle_unload_s = min(unload, 86400.0) \
            if unload >= 0 else 180.0
        self.parallel = int(_finite(self.parallel, 1, 1, 64))
        # One LLM resident is the buddy rule, not a default
        # a corrupt cap may raise.
        self.max_loaded = 1

    def llama_cpp_args(self) -> List[str]:
        self._sanitize()
        return ["--threads", str(self.threads),
                "--ctx-size", str(self.context_tokens),
                "--sleep-idle-seconds", str(int(self.idle_unload_s)),
                "--parallel", str(self.parallel)]

    def ollama_env(self) -> dict:
        self._sanitize()
        return {"OLLAMA_MAX_LOADED_MODELS": str(self.max_loaded),
                "OLLAMA_NUM_PARALLEL": str(self.parallel),
                "OLLAMA_KEEP_ALIVE": f"{int(self.idle_unload_s)}s"}

    def to_dict(self) -> dict:
        self._sanitize()
        return vars(self).copy()


def local_model_caps(*, physical_cores: Optional[int] = None,
                     ram_gb: float = 16.0, vram_mb: int = 0,
                     budgets: Optional[BuddyBudgets] = None
                     ) -> LocalModelCaps:
    """Size local inference to leave the machine to the human."""
    b = budgets if isinstance(budgets, BuddyBudgets) \
        else BuddyBudgets()
    b._sanitize()
    cores_value = _finite(physical_cores, -1.0)
    cores = int(cores_value) if cores_value >= 1 \
        else (os.cpu_count() or 4)
    threads = max(1, cores // 2)
    # Unknown/invalid RAM sizes conservatively (small tier):
    # overcommitting a small machine is the harmful direction.
    ram = _finite(ram_gb, -1.0)
    if ram <= 0:
        ram = 8.0
    ram = min(ram, 1_000_000.0)  # huge finite RAM overflowed int(inf)
    if ram <= 8:
        ram_fraction, context = 0.50, 8192
    elif ram <= 16:
        ram_fraction, context = 0.60, 16384
    else:
        ram_fraction, context = 0.70, 32768
    max_ram = int(ram * 1024 * ram_fraction)
    vram = _finite(vram_mb, 0.0, 0.0, 10_000_000)
    max_vram = max(0, int(vram) - b.vram_reserve_mb) \
        if vram else 0
    unload = b.local_idle_unload_s if ram <= 16 else 300.0
    return LocalModelCaps(threads=threads, max_ram_mb=max_ram,
                          max_vram_mb=max_vram,
                          context_tokens=context,
                          idle_unload_s=unload)


class WindowsQoS:
    """EcoQoS + Job Object wrappers, Windows-guarded.

    ``backend`` is injectable for tests; the real backend uses
    ctypes against kernel32 documented APIs. Off Windows every
    call returns (False, reason) instead of pretending.
    """

    def __init__(self, backend=None) -> None:
        self._backend = backend

    def _call(self, name: str, *args) -> Tuple[bool, str]:
        if self._backend is not None:
            try:
                result = self._backend(name, *args)
            except Exception as exc:
                return False, f"{name} failed: {type(exc).__name__}"
            if isinstance(result, tuple) and len(result) == 2 \
                    and isinstance(result[0], bool) \
                    and isinstance(result[1], str):
                from friday.secrets_text import redact
                detail = redact(result[1][:20000])[:300]
                # An error/failure detail beside ok=True is a
                # failed call, not a fabricated QoS success.
                import re as _re
                import unicodedata as _ud
                lowered = "".join(
                    ch for ch in _ud.normalize("NFKC", detail)
                    if _ud.category(ch) != "Cf").strip().lower()
                # Benign negations are success evidence, not
                # failure: error_free / no error / not failed.
                benign = _re.sub(
                    r"\b(?:error|failure)[-_ ]?free\b|"
                    r"\bno[-_ ]?(?:error|failure)s?\b|"
                    r"\bnot[-_ ]?(?:failed|failure|error)\b|"
                    r"\bwithout[-_ ]?(?:error|failure)s?\b",
                    " ", lowered)
                if result[0] and (
                        not lowered
                        or _re.search(
                            r"\b(?:error|failed|failure|unknown|"
                            r"partial(?:ly)?|no[-_ ]?op|noop|"
                            r"unavailable|denied|timeout|timed out|"
                            r"skipped|refused|blocked|incomplete|"
                            r"pending|cancelled|canceled|killed|"
                            r"not[-_ ]?(?:yet[-_ ]?)?(?:applied|completed|done)|"
                            r"with[-_ ]?warnings?|"
                            r"in[-_ ]?progress|needs[-_ ]?approval|"
                            r"landed[-_ ]?unknown)\b", benign)):
                    return False, detail or (
                        f"{name} backend gave no evidence")
                return result[0], detail
            return False, f"{name} backend returned malformed result"
        if not is_windows():
            return False, f"not Windows ({sys.platform}); QoS is a no-op"
        try:
            return _ctypes_qos(name, *args)
        except Exception as exc:  # honest failure, never crash task
            return False, f"{name} failed: {type(exc).__name__}"

    def set_background_ecoqos(self) -> Tuple[bool, str]:
        """Current thread -> EcoQoS (efficient cores/frequency).
        For background/inference threads only, never foreground UX."""
        return self._call("thread_ecoqos", True)

    def set_foreground_highqos(self) -> Tuple[bool, str]:
        return self._call("thread_ecoqos", False)

    def job_cpu_rate_cap(self, percent: int) -> Tuple[bool, str]:
        value = _finite(percent, -1.0)
        if value < 0:
            return False, "invalid cpu rate cap"
        return self._call(
            "job_cpu_rate", int(max(1, min(100, value))))

    def job_memory_cap(self, mb: int) -> Tuple[bool, str]:
        value = _finite(mb, -1.0)
        if value < 0:
            return False, "invalid memory cap"
        return self._call(
            "job_memory", int(max(64, min(10_000_000, value))))

    def below_normal_priority(self) -> Tuple[bool, str]:
        return self._call("below_normal_priority")


def _ctypes_qos(name: str, *args) -> Tuple[bool, str]:
    """Real Windows calls. Only reached on Windows; kept small and
    documented-API-only (ProcessPowerThrottling, Job Objects)."""
    if name in ("job_cpu_rate", "job_memory"):
        # Job object creation/assignment is owned by the process
        # supervisor that spawns sandbox/inference children; here we
        # only validate the cap values are sane for that call.
        # Honest False: no cap was applied by this call, and a
        # fabricated True let callers believe it was.
        return False, (f"{name} cap {args[0]} validated only; "
                       "supervisor must apply it")
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    if name == "thread_ecoqos":
        eco = bool(args[0])

        class PowerThrottling(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG),
                        ("ControlMask", wintypes.ULONG),
                        ("StateMask", wintypes.ULONG)]

        state = PowerThrottling(1, 0x1, 0x1 if eco else 0)
        # ThreadPowerThrottling = 3
        ok = kernel32.SetThreadInformation(
            kernel32.GetCurrentThread(), 3,
            ctypes.byref(state), ctypes.sizeof(state))
        return bool(ok), "EcoQoS on" if eco and ok else \
            ("HighQoS" if ok else "SetThreadInformation failed")
    if name == "below_normal_priority":
        # BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
        ok = kernel32.SetPriorityClass(
            kernel32.GetCurrentProcess(), 0x00004000)
        return bool(ok), "below-normal priority" if ok else "failed"
    return False, f"unknown QoS op {name}"

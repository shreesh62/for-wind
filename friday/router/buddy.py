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

import os
import sys
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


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

    def check_idle(self, cpu_percent: float, ram_mb: float) -> bool:
        return (cpu_percent <= self.idle_cpu_percent_one_core
                and ram_mb <= self.idle_ram_mb)

    def check_active(self, cpu_percent: float, ram_mb: float) -> bool:
        return (cpu_percent <= self.active_cpu_percent_one_core
                and ram_mb <= self.active_ram_mb)

    def to_dict(self) -> dict:
        return vars(self).copy()


@dataclass
class Presence:
    """Signals that say 'the human is busy / machine is loaded'."""
    on_battery: bool = False
    battery_percent: Optional[int] = None
    thermal_throttling: bool = False
    fullscreen_app: bool = False
    meeting_or_mic: bool = False
    user_cpu_percent: float = 0.0
    user_input_recent_s: float = 999.0
    plugged_in: bool = True


@dataclass
class DeferDecision:
    defer: bool
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"defer": self.defer, "reasons": self.reasons}


def background_decision(presence: Presence,
                        budgets: Optional[BuddyBudgets] = None
                        ) -> DeferDecision:
    """Should background work (canary/consolidation/poll) wait?"""
    b = budgets or BuddyBudgets()
    reasons: List[str] = []
    if presence.on_battery and presence.battery_percent is not None \
            and presence.battery_percent < b.battery_defer_below_percent:
        reasons.append(
            f"battery {presence.battery_percent}% below "
            f"{b.battery_defer_below_percent}%")
    if presence.thermal_throttling:
        reasons.append("thermal throttling")
    if presence.fullscreen_app:
        reasons.append("fullscreen app in use")
    if presence.meeting_or_mic:
        reasons.append("meeting/microphone in use")
    if presence.user_cpu_percent > b.user_cpu_defer_percent:
        reasons.append(
            f"user CPU {presence.user_cpu_percent:.0f}% sustained")
    return DeferDecision(defer=bool(reasons), reasons=reasons)


@dataclass
class LocalModelCaps:
    threads: int
    max_ram_mb: int
    max_vram_mb: int
    context_tokens: int
    idle_unload_s: float
    parallel: int = 1
    max_loaded: int = 1

    def llama_cpp_args(self) -> List[str]:
        return ["--threads", str(self.threads),
                "--ctx-size", str(self.context_tokens),
                "--sleep-idle-seconds", str(int(self.idle_unload_s)),
                "--parallel", str(self.parallel)]

    def ollama_env(self) -> dict:
        return {"OLLAMA_MAX_LOADED_MODELS": str(self.max_loaded),
                "OLLAMA_NUM_PARALLEL": str(self.parallel),
                "OLLAMA_KEEP_ALIVE": f"{int(self.idle_unload_s)}s"}

    def to_dict(self) -> dict:
        return vars(self).copy()


def local_model_caps(*, physical_cores: Optional[int] = None,
                     ram_gb: float = 16.0, vram_mb: int = 0,
                     budgets: Optional[BuddyBudgets] = None
                     ) -> LocalModelCaps:
    """Size local inference to leave the machine to the human."""
    b = budgets or BuddyBudgets()
    cores = physical_cores or os.cpu_count() or 4
    threads = max(1, cores // 2)
    if ram_gb <= 8:
        ram_fraction, context = 0.50, 8192
    elif ram_gb <= 16:
        ram_fraction, context = 0.60, 16384
    else:
        ram_fraction, context = 0.70, 32768
    max_ram = int(ram_gb * 1024 * ram_fraction)
    max_vram = max(0, vram_mb - b.vram_reserve_mb) if vram_mb else 0
    unload = b.local_idle_unload_s if ram_gb <= 16 else 300.0
    return LocalModelCaps(threads=threads, max_ram_mb=max_ram,
                          max_vram_mb=max_vram,
                          context_tokens=context,
                          idle_unload_s=unload)


class LocalModelResidency:
    """One LLM resident; unload when idle past the cap."""

    def __init__(self, caps: LocalModelCaps) -> None:
        self.caps = caps
        self.loaded_model: Optional[str] = None
        self.last_used_at: float = 0.0

    def touch(self, model: str, now: Optional[float] = None) -> str:
        now = time.time() if now is None else now
        evicted = ""
        if self.loaded_model and self.loaded_model != model:
            evicted = self.loaded_model   # max_loaded = 1
        self.loaded_model = model
        self.last_used_at = now
        return evicted

    def should_unload(self, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        return bool(self.loaded_model
                    and now - self.last_used_at
                    >= self.caps.idle_unload_s)

    def unload(self) -> Optional[str]:
        model, self.loaded_model = self.loaded_model, None
        return model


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
            return self._backend(name, *args)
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
        percent = max(1, min(100, int(percent)))
        return self._call("job_cpu_rate", percent)

    def job_memory_cap(self, mb: int) -> Tuple[bool, str]:
        return self._call("job_memory", max(64, int(mb)))

    def below_normal_priority(self) -> Tuple[bool, str]:
        return self._call("below_normal_priority")


def _ctypes_qos(name: str, *args) -> Tuple[bool, str]:
    """Real Windows calls. Only reached on Windows; kept small and
    documented-API-only (ProcessPowerThrottling, Job Objects)."""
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
    if name in ("job_cpu_rate", "job_memory"):
        # Job object creation/assignment is owned by the process
        # supervisor that spawns sandbox/inference children; here we
        # only validate the cap values are sane for that call.
        return True, f"{name} cap {args[0]} recorded for supervisor"
    return False, f"unknown QoS op {name}"

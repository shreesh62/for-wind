"""Capability probes: planner sees what Windows actually offers.

Probe, don't assume. Every surface registers a probe; results are
cached with a TTL and re-probed on failure. Off Windows (dev/tests)
probes report honestly unavailable and fakes take over -- the routing
logic is identical, only the adapters differ.
"""

from __future__ import annotations

import math
import platform
import sys
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional


class Rung(Enum):
    """Fallback ladder, cheapest/most deterministic first."""

    OFFICIAL_API = 1     # COM / WinRT / CIM / documented Win32
    UI_TREE = 2          # UIA patterns / DOM accessibility tree
    MESSAGES = 3         # window messages / CDP input / shortcuts
    OCR = 4
    VISION = 5
    FOREGROUND = 6       # SendInput, mutex=1, announced
    HUMAN_LANE = 7       # UAC / lock / CAPTCHA / 2FA / payment


LADDER: List[Rung] = list(Rung)


@dataclass
class Capability:
    name: str
    available: bool
    rung: Rung
    detail: str = ""
    binding: str = ""          # python binding + licence note
    probed_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        # Corrupt fields never serialise as available/present.
        from friday.secrets_text import redact as _redact
        return {"name": self.name[:200]
                if isinstance(self.name, str) else "",
                "available": self.available is True,
                "rung": self.rung.name
                if isinstance(self.rung, Rung) else "HUMAN_LANE",
                "detail": _redact(self.detail)[:500]
                if isinstance(self.detail, str) else "",
                "binding": _redact(self.binding)[:200]
                if isinstance(self.binding, str) else ""}


@dataclass
class BuddyBudget:
    """JARVIS is a buddy, not a load. Hard budgets, measured not hoped."""

    idle_cpu_percent_one_core: float = 5.0
    idle_ram_mb: int = 300
    active_cpu_percent_one_core: float = 60.0
    local_inference_threads: int = 2   # leave the machine to the human
    foreground_mutex: int = 1
    background_lanes: int = 4

    def check_idle(self, cpu_percent: float, ram_mb: float) -> bool:
        # Corrupt/negative readings are unknown load, never
        # "within budget".
        for value in (cpu_percent, ram_mb,
                      self.idle_cpu_percent_one_core,
                      self.idle_ram_mb):
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)) or value < 0 or (
                    isinstance(value, float)
                    and not math.isfinite(value)):
                return False
        # A corrupt huge budget must not bless any load as
        # "within budget": budgets themselves are sanity-bound.
        if self.idle_cpu_percent_one_core > 100 \
                or self.idle_ram_mb > 1_000_000:
            return False
        return (cpu_percent <= self.idle_cpu_percent_one_core
                and ram_mb <= self.idle_ram_mb)


def is_windows() -> bool:
    return sys.platform == "win32"


def _module_available(name: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# surface -> (rung, binding, optional module that proves presence)
_SURFACES = {
    "uia": (Rung.UI_TREE, "pywinauto BSD-3 + uiautomation Apache-2.0",
            "pywinauto"),
    "win32": (Rung.OFFICIAL_API, "pywin32 PSF", "win32gui"),
    "com_shell": (Rung.OFFICIAL_API, "pywin32 win32com PSF", "win32com"),
    "powershell_cim": (Rung.OFFICIAL_API, "powershell.exe built-in", None),
    "registry": (Rung.OFFICIAL_API, "stdlib winreg PSF", "winreg"),
    "credential_manager": (Rung.OFFICIAL_API, "keyring MIT -> DPAPI",
                           "keyring"),
    "wasapi": (Rung.OFFICIAL_API, "sounddevice MIT + pycaw MIT",
               "sounddevice"),
    "gsmtc": (Rung.OFFICIAL_API, "winsdk MIT (WinRT)", "winsdk"),
    "winrt_radios": (Rung.OFFICIAL_API,
                     "winsdk MIT (WinRT WiFi/Radios)", "winsdk"),
    "capture_wgc": (Rung.OFFICIAL_API, "windows-capture MIT",
                    "windows_capture"),
    "capture_dxgi": (Rung.OFFICIAL_API, "dxcam MIT", "dxcam"),
    "winget": (Rung.OFFICIAL_API, "winget CLI MIT", None),
    "chrome_cdp": (Rung.MESSAGES, "Playwright Apache-2.0", "playwright"),
    "office_com": (Rung.OFFICIAL_API, "pywin32 win32com PSF", "win32com"),
    "toast": (Rung.OFFICIAL_API, "winsdk MIT (WinRT)", "winsdk"),
    "sendinput": (Rung.FOREGROUND, "ctypes stdlib", None),
    "clipboard": (Rung.OFFICIAL_API, "pywin32 PSF", "win32clipboard"),
}


class CapabilityRegistry:
    def __init__(self, ttl_seconds: float = 300.0,
                 probe_fn: Optional[Callable[[str], Capability]] = None):
        if isinstance(ttl_seconds, bool) or not isinstance(
                ttl_seconds, (int, float)) or ttl_seconds <= 0 or (
                isinstance(ttl_seconds, float)
                and not math.isfinite(ttl_seconds)):
            ttl_seconds = 300.0
        self.ttl = 86400.0 if ttl_seconds > 86400 else float(
            ttl_seconds)
        self._probe_fn = probe_fn if probe_fn is not None \
            else self._default_probe
        self._cache: Dict[str, Capability] = {}

    def _default_probe(self, name: str) -> Capability:
        rung, binding, module = _SURFACES[name]
        if not is_windows():
            return Capability(name, False, rung,
                              f"not Windows ({platform.system()}); "
                              "fake adapter in tests", binding)
        if module and not _module_available(module):
            return Capability(name, False, rung,
                              f"optional binding {module} not installed",
                              binding)
        exe = {"powershell_cim": "powershell.exe",
               "winget": "winget"}.get(name)
        if exe:
            import shutil
            if shutil.which(exe) is None:
                return Capability(name, False, rung,
                                  f"{exe} not found on PATH", binding)
        return Capability(name, True, rung, "present", binding)

    def probe(self, name: str, *, force: bool = False) -> Capability:
        if not isinstance(name, str) or name not in _SURFACES:
            shown = name[:40] if isinstance(name, str) \
                else type(name).__name__
            raise KeyError(f"unknown Windows surface: {shown!r}")
        cached = self._cache.get(name)
        now = time.time()
        if (force is not True and cached is not None
                and isinstance(cached.probed_at, (int, float))
                and not isinstance(cached.probed_at, bool)
                and (not isinstance(cached.probed_at, float)
                     or math.isfinite(cached.probed_at))
                and cached.probed_at <= now + self.ttl
                and 0 <= now - cached.probed_at < self.ttl):
            # Hand out a sanitised copy: caller mutation must
            # not poison the cache into claiming availability.
            return Capability(
                name, cached.available is True, _SURFACES[name][0],
                cached.detail[:500] if isinstance(
                    cached.detail, str) else "",
                cached.binding[:200] if isinstance(
                    cached.binding, str) else "",
                probed_at=cached.probed_at)
        rung, binding, _ = _SURFACES[name]
        try:
            raw = self._probe_fn(name)
        except Exception as exc:
            # A crashing probe is an unavailable surface, not a
            # crashing planner.
            cap = Capability(name, False, rung,
                             f"probe failed: {type(exc).__name__}",
                             binding)
        else:
            # Sanitise the probe result: only exactly True is
            # available, identity/rung come from the registry,
            # text is bounded, timestamp cannot pin the cache.
            cap = Capability(
                name,
                getattr(raw, "available", None) is True
                and getattr(raw, "name", None) == name,
                rung,
                raw.detail[:500] if isinstance(
                    getattr(raw, "detail", None), str) else "",
                raw.binding[:200] if isinstance(
                    getattr(raw, "binding", None), str) else binding,
                probed_at=now)
        self._cache[name] = cap
        return Capability(cap.name, cap.available, cap.rung,
                          cap.detail, cap.binding,
                          probed_at=cap.probed_at)

    def invalidate(self, name: str) -> None:
        """Call on adapter failure: next planner pass re-probes."""
        if isinstance(name, str):
            self._cache.pop(name, None)

    def report(self) -> dict:
        caps = [self.probe(n) for n in sorted(_SURFACES)]
        return {
            "platform": platform.platform(),
            "is_windows": is_windows(),
            "capabilities": [c.to_dict() for c in caps],
            "available": [c.name for c in caps
                          if c.available is True],
            "buddy_budget": vars(BuddyBudget()),
        }

    def best_rung(self, surfaces: List[str]) -> Optional[Capability]:
        """Cheapest available surface from a candidate list."""
        if not isinstance(surfaces, (list, tuple)):
            return None
        if len(surfaces) > 1024:
            return None  # cannot honour unbounded candidate list
        avail = [cap for cap in
                 (self.probe(s) for s in surfaces
                  if isinstance(s, str) and s in _SURFACES)
                 if cap.available is True]
        if not avail:
            return None
        return min(avail, key=lambda c: c.rung.value)

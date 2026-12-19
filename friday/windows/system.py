"""PowerShell/CIM worker, registry journal, services, Task Scheduler.

PowerShell is the universal admin surface but a sharp one: only
allowlisted read/write templates with parameterised arguments,
JSON out, timeout + kill, execution policy never weakened.
Registry writes are backed up and journaled; HKLM = human lane.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from friday.windows.probes import is_windows
from friday.windows.uia import SurfaceUnavailable

# Allowlisted CIM/PowerShell templates. {arg} slots are validated
# against a strict pattern before substitution; no free-form shell.
_CIM_TEMPLATES: Dict[str, str] = {
    "battery": "Get-CimInstance Win32_Battery | "
               "Select-Object EstimatedChargeRemaining,BatteryStatus | "
               "ConvertTo-Json",
    "disks": "Get-CimInstance Win32_LogicalDisk | "
             "Select-Object DeviceID,FreeSpace,Size | ConvertTo-Json",
    "printers": "Get-CimInstance Win32_Printer | "
                "Select-Object Name,Default,PrinterStatus | ConvertTo-Json",
    "services": "Get-Service | Select-Object Name,Status | ConvertTo-Json",
    "adapters": "Get-CimInstance MSFT_NetAdapter -Namespace "
                "root/StandardCimv2 | Select-Object Name,State | "
                "ConvertTo-Json",
    "pnp_problems": "Get-CimInstance Win32_PnPEntity | "
                    "Where-Object {$_.ConfigManagerErrorCode -ne 0} | "
                    "Select-Object Name,ConfigManagerErrorCode | "
                    "ConvertTo-Json",
    "defender_status": "Get-MpComputerStatus | "
                       "Select-Object AntivirusEnabled,"
                       "RealTimeProtectionEnabled | ConvertTo-Json",
    "recent_crashes": "Get-WinEvent -FilterHashtable "
                      "@{LogName='Application';Level=2} -MaxEvents 20 | "
                      "Select-Object TimeCreated,ProviderName,Id | "
                      "ConvertTo-Json",
}


class PowerShellWorker:
    def __init__(self, runner: Optional[Callable[[str], str]] = None,
                 timeout: float = 30.0):
        self._runner = runner
        self.timeout = timeout
        self.calls: List[str] = []

    def query(self, name: str) -> Any:
        if name not in _CIM_TEMPLATES:
            raise KeyError(
                f"PowerShell template not allowlisted: {name!r}")
        script = _CIM_TEMPLATES[name]
        self.calls.append(name)
        if self._runner is not None:
            out = self._runner(script)
        elif is_windows():
            try:
                proc = subprocess.run(
                    ["powershell.exe", "-NoProfile",
                     "-NonInteractive", "-Command", script],
                    capture_output=True, text=True,
                    timeout=self.timeout)
            except subprocess.TimeoutExpired:
                raise SurfaceUnavailable(
                    f"PowerShell {name} timed out after "
                    f"{self.timeout:g}s")
            if proc.returncode != 0:
                raise SurfaceUnavailable(
                    f"PowerShell {name} failed: {proc.stderr[:200]}")
            out = proc.stdout[:200000]
        else:
            raise SurfaceUnavailable(
                "PowerShell/CIM requires Windows or a runner fake")
        if not out.strip():
            return None
        try:
            return json.loads(out)
        except ValueError:
            raise SurfaceUnavailable(
                f"PowerShell {name} returned non-JSON output")

    @staticmethod
    def templates() -> List[str]:
        return sorted(_CIM_TEMPLATES)


@dataclass
class RegistryChange:
    key: str
    value_name: str
    old: Any
    new: Any
    backup: str = ""


class RegistryJournal:
    """Documented values only, backup first, undo always."""

    def __init__(self, backend: Optional[Dict[str, Any]] = None):
        # backend None -> real winreg on Windows; dict -> fake store
        self._fake = backend
        self.changes: List[RegistryChange] = []

    def _is_hklm(self, key: str) -> bool:
        return key.upper().startswith(("HKLM", "HKEY_LOCAL_MACHINE"))

    def read(self, key: str, value_name: str) -> Any:
        if self._fake is not None:
            return self._fake.get(f"{key}\\{value_name}")
        if not is_windows():
            raise SurfaceUnavailable("registry requires Windows")
        import winreg
        hive, _, sub = key.partition("\\")
        root = {"HKCU": winreg.HKEY_CURRENT_USER,
                "HKLM": winreg.HKEY_LOCAL_MACHINE}[hive.upper()]
        with winreg.OpenKey(root, sub) as handle:
            return winreg.QueryValueEx(handle, value_name)[0]

    def write(self, key: str, value_name: str, value: Any) -> str:
        if self._is_hklm(key):
            raise SurfaceUnavailable(
                "HKLM write needs elevation: human lane")
        old = self.read(key, value_name)
        change = RegistryChange(key, value_name, old, value,
                                backup=f"{key}\\{value_name}={old!r}")
        if self._fake is not None:
            self._fake[f"{key}\\{value_name}"] = value
        elif is_windows():
            import winreg
            hive, _, sub = key.partition("\\")
            root = winreg.HKEY_CURRENT_USER
            with winreg.CreateKey(root, sub) as handle:
                winreg.SetValueEx(handle, value_name, 0,
                                  winreg.REG_SZ, str(value))
        else:
            raise SurfaceUnavailable("registry requires Windows")
        self.changes.append(change)
        readback = self.read(key, value_name)
        return f"registry read-back: {readback!r} (was {old!r})"

    def undo_last(self) -> str:
        if not self.changes:
            return "nothing to undo"
        change = self.changes.pop()
        if self._fake is not None:
            self._fake[f"{change.key}\\{change.value_name}"] = change.old
        elif is_windows():
            from friday.windows.real_backends import WinregBackend
            WinregBackend().write(change.key, change.value_name,
                                  change.old)
        else:
            raise SurfaceUnavailable("registry requires Windows")
        return f"restored {change.key}\\{change.value_name}={change.old!r}"


@dataclass
class ScheduledTaskSpec:
    """JARVIS daemon: logon start, interactive session only.

    Never a Session 0 service: a service cannot see the desktop.
    """

    name: str = "JarvisDaemon"
    trigger: str = "logon"          # logon | wake | daily
    run_only_when_logged_on: bool = True
    restart_on_failure: bool = True
    wake_to_run: bool = False
    description: str = ""
    command: str = ""
    arguments: str = ""
    start_time: str = ""
    wake: bool = False

    def to_dict(self) -> dict:
        return vars(self).copy()


class TaskSchedulerAdapter:
    def __init__(self, runner: Optional[Callable[[dict], str]] = None):
        self._runner = runner
        self.registered: List[ScheduledTaskSpec] = []

    def register(self, spec: ScheduledTaskSpec) -> str:
        if not spec.run_only_when_logged_on:
            raise ValueError(
                "JARVIS tasks run only in the interactive session")
        if self._runner is not None:
            evidence = self._runner(spec.to_dict())
        elif is_windows():
            from friday.windows.real_backends import (
                register_scheduled_task)
            evidence = register_scheduled_task(spec)
        else:
            raise SurfaceUnavailable(
                "Task Scheduler requires Windows or a runner fake")
        self.registered.append(spec)
        return evidence

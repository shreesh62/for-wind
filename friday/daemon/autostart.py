"""Windows autostart via Task Scheduler (interactive session).

JARVIS must see the desktop, so it is a logon task in the user's
session, never a Session 0 service. The generated task restarts
on failure, does not wake the machine by default, and runs the
daemon supervisor entrypoint. Generation is pure/testable;
install/uninstall go through an injected runner so tests never
touch a real scheduler, and non-Windows refuses honestly.
"""
from __future__ import annotations

import os
import sys
import xml.sax.saxutils as sax
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

TASK_NAME = "JARVIS Daemon"


@dataclass
class AutostartSpec:
    command: str
    arguments: str = ""
    working_dir: str = ""
    task_name: str = TASK_NAME
    delay_s: int = 15
    restart_count: int = 3
    restart_interval_min: int = 1
    wake_to_run: bool = False
    run_on_battery: bool = True
    description: str = ("JARVIS personal assistant daemon: "
                        "scheduler, heartbeat, orb status.")

    def to_dict(self) -> dict:
        return vars(self).copy()


def _validate_spec(spec: "AutostartSpec") -> None:
    """Reject values that would produce invalid XML or inject
    into generated PowerShell: negative delay/restart, control
    characters, quotes/newlines in the task name."""
    if not spec.task_name or not spec.task_name.strip():
        raise ValueError("autostart task_name must not be empty")
    if any(ch in spec.task_name for ch in "'\"\n\r\x00"):
        raise ValueError(
            f"autostart task_name contains a quote/control "
            f"character: {spec.task_name!r}")
    for field_name in ("command", "arguments", "working_dir",
                       "description"):
        value = getattr(spec, field_name) or ""
        if any(ord(ch) < 0x20 and ch not in "\t" for ch in value):
            raise ValueError(
                f"autostart {field_name} contains control "
                "characters")
    if not spec.command.strip():
        raise ValueError("autostart command must not be empty")
    if int(spec.delay_s) < 0 or int(spec.delay_s) > 86400:
        raise ValueError("autostart delay_s out of range 0..86400")
    if int(spec.restart_count) < 0 or int(spec.restart_count) > 999:
        raise ValueError("autostart restart_count out of range")
    if int(spec.restart_interval_min) < 1 or \
            int(spec.restart_interval_min) > 1440:
        raise ValueError(
            "autostart restart_interval_min out of range 1..1440")


def _ps_single_quote(value: str) -> str:
    """PowerShell single-quoted literal: '' escapes a quote."""
    return "'" + str(value).replace("'", "''") + "'"


def default_spec(root: Path, *, python: Optional[str] = None,
                 profile_dir: Optional[Path] = None) -> AutostartSpec:
    """Prefer the frozen daemon exe; else pythonw -m friday.daemon."""
    root = Path(root)
    frozen = root / "jarvis-daemon.exe"
    if frozen.exists():
        command, args = str(frozen), "run"
    else:
        exe = python or sys.executable
        if os.name == "nt" and exe.lower().endswith("python.exe"):
            pythonw = Path(exe).with_name("pythonw.exe")
            if pythonw.exists():
                exe = str(pythonw)
        command, args = exe, "-m friday.daemon run"
    if profile_dir is not None:
        # Windows command-line quoting: embedded quotes and
        # trailing backslashes escaped, never raw interpolation.
        raw = str(profile_dir)
        if any(ord(ch) < 0x20 for ch in raw):
            raise ValueError("profile_dir contains control chars")
        quoted = raw.replace("\\", "\\\\").replace(
            '"', '\\"')
        args += f' --profile-dir "{quoted}"'
    spec = AutostartSpec(command=command, arguments=args,
                         working_dir=str(root))
    _validate_spec(spec)
    return spec


def task_xml(spec: AutostartSpec) -> str:
    _validate_spec(spec)
    esc = sax.escape
    delay = f"PT{int(spec.delay_s)}S"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{esc(spec.description)}</Description>
    <URI>\\{esc(spec.task_name)}</URI>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <Delay>{delay}</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>{str(not spec.run_on_battery).lower()}</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>{str(spec.wake_to_run).lower()}</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT{int(spec.restart_interval_min)}M</Interval>
      <Count>{int(spec.restart_count)}</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{esc(spec.command)}</Command>
      <Arguments>{esc(spec.arguments)}</Arguments>
      <WorkingDirectory>{esc(spec.working_dir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def schtasks_install_argv(spec: AutostartSpec,
                          xml_path: Path) -> List[str]:
    _validate_spec(spec)
    return ["schtasks", "/Create", "/TN", spec.task_name,
            "/XML", str(xml_path), "/F"]


def schtasks_uninstall_argv(task_name: str = TASK_NAME) -> List[str]:
    _validate_spec(AutostartSpec(command="x", task_name=task_name))
    return ["schtasks", "/Delete", "/TN", task_name, "/F"]


def schtasks_status_argv(task_name: str = TASK_NAME) -> List[str]:
    _validate_spec(AutostartSpec(command="x", task_name=task_name))
    return ["schtasks", "/Query", "/TN", task_name, "/FO", "LIST"]


class AutostartManager:
    def __init__(self, *, runner: Optional[Callable] = None,
                 platform_name: Optional[str] = None):
        self.runner = runner
        self.platform = platform_name or sys.platform

    def _run(self, argv: List[str]) -> Tuple[int, str]:
        if self.runner is not None:
            return self.runner(argv)
        if self.platform != "win32":
            raise RuntimeError(
                "Task Scheduler autostart is Windows-only; "
                "generated XML/script are ready for the PC")
        import subprocess
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=30)
        return proc.returncode, (proc.stdout + proc.stderr).strip()

    def install(self, spec: AutostartSpec, xml_path: Path) -> dict:
        xml_path = Path(xml_path)
        xml_path.parent.mkdir(parents=True, exist_ok=True)
        xml_path.write_text(task_xml(spec), encoding="utf-16")
        code, out = self._run(schtasks_install_argv(spec, xml_path))
        return {"installed": code == 0, "task": spec.task_name,
                "xml": str(xml_path), "detail": out[:500]}

    def uninstall(self, task_name: str = TASK_NAME) -> dict:
        code, out = self._run(schtasks_uninstall_argv(task_name))
        return {"uninstalled": code == 0, "task": task_name,
                "detail": out[:500]}

    def status(self, task_name: str = TASK_NAME) -> dict:
        try:
            code, out = self._run(schtasks_status_argv(task_name))
        except RuntimeError as exc:
            return {"installed": False, "task": task_name,
                    "detail": str(exc)}
        return {"installed": code == 0, "task": task_name,
                "detail": out[:1000]}


def install_script_ps1(spec: AutostartSpec) -> str:
    """Human-runnable installer for the PC (no admin needed).

    The task XML is embedded as a PowerShell single-quoted string
    with '' escaping -- never a here-string, which a line
    containing '@ in the content would break out of. Task name is
    validated and single-quote-escaped."""
    _validate_spec(spec)
    xml = task_xml(spec)
    return f"""# JARVIS autostart: per-user logon task, no admin required.
# Run: powershell -ExecutionPolicy Bypass -File install_autostart.ps1
$ErrorActionPreference = 'Stop'
$xml = {_ps_single_quote(xml)}
$path = Join-Path $env:TEMP 'jarvis-daemon-task.xml'
[IO.File]::WriteAllText($path, $xml, [Text.Encoding]::Unicode)
schtasks /Create /TN {_ps_single_quote(spec.task_name)} /XML $path /F
schtasks /Query /TN {_ps_single_quote(spec.task_name)} /FO LIST
Write-Host 'JARVIS will start at logon. Remove with uninstall_autostart.ps1'
"""


def uninstall_script_ps1(task_name: str = TASK_NAME) -> str:
    _validate_spec(AutostartSpec(command="x", task_name=task_name))
    return f"""# Remove JARVIS autostart task (does not delete profile data).
schtasks /Delete /TN {_ps_single_quote(task_name)} /F
Write-Host 'JARVIS autostart removed.'
"""

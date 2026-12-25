"""Windows autostart via Task Scheduler (interactive session).

JARVIS must see the desktop, so it is a logon task in the user's
session, never a Session 0 service. The generated task restarts
on failure, does not wake the machine by default, and runs the
daemon supervisor entrypoint. Generation is pure/testable;
install/uninstall go through an injected runner so tests never
touch a real scheduler, and non-Windows refuses honestly.

There is deliberately no Linux systemd/XDG or macOS launchd
implementation here: on those platforms install refuses and
status/uninstall report not-installed with the reason, rather
than claiming an autostart that does not exist. Install is
only reported after a verification query succeeds; uninstall
is idempotent (already-absent is the desired end state, as in
the generated PowerShell). Windows behaviour is fake-tested
only on this VM -- PC proof is still owed.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import xml.sax.saxutils as sax
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from friday.exc_note import exc_note

TASK_NAME = "JARVIS Daemon"

# Characters Windows forbids in a task name; backslash/slash
# would silently create/query a task in a subfolder instead
# of the named task, and a leading dash/slash reads as a flag.
_TASK_NAME_FORBIDDEN = set('\\/:*?"<>|')
# XML 1.0 legal characters; anything else (controls, DEL/C1,
# lone surrogates, U+FFFE/U+FFFF) produces invalid task XML
# that schtasks rejects -- or worse, parses differently.
def _xml_legal(ch: str) -> bool:
    code = ord(ch)
    return code in (0x9, 0xA, 0xD) or 0x20 <= code <= 0xD7FF \
        or 0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF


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
        # Bounded/redacted copy vs mutation: arguments can
        # carry a secret-shaped value after construction.
        out = {}
        for name, value in vars(self).items():
            if isinstance(value, str):
                out[name] = _safe_detail(value)[:2000]
            elif isinstance(value, bool):
                out[name] = value
            elif isinstance(value, int):
                out[name] = max(-10 ** 9, min(value, 10 ** 9))
            else:
                out[name] = None
        return out


def _validate_spec(spec: "AutostartSpec") -> None:
    """Reject values that would produce invalid XML or inject
    into generated PowerShell: negative delay/restart, control
    characters, quotes/newlines in the task name, and wrong
    types (a string "false" for wake_to_run is truthy and
    would silently enable wake; a float delay would silently
    truncate)."""
    for field_name in ("command", "arguments", "working_dir",
                       "description", "task_name"):
        value = getattr(spec, field_name)
        if not isinstance(value, str):
            raise ValueError(
                f"autostart {field_name} must be a string")
        if any(not _xml_legal(ch) for ch in value):
            raise ValueError(
                f"autostart {field_name} contains characters "
                "that are not legal in task XML")
        if any(ord(ch) < 0x20 and ch not in "\t" for ch in value):
            raise ValueError(
                f"autostart {field_name} contains control "
                "characters")
        if len(value) > 8192:
            # Unbounded spec strings bloat task XML / the
            # generated PowerShell without limit.
            raise ValueError(
                f"autostart {field_name} is too long")
    if not spec.task_name.strip():
        raise ValueError("autostart task_name must not be empty")
    if spec.task_name != spec.task_name.strip() or \
            spec.task_name.endswith(".") or \
            spec.task_name[0] in "-/" or \
            any(ch in _TASK_NAME_FORBIDDEN or ch == "'"
                for ch in spec.task_name):
        raise ValueError(
            f"autostart task_name is not a plain task name: "
            f"{spec.task_name!r}")
    if not spec.command.strip():
        raise ValueError("autostart command must not be empty")
    for field_name in ("command", "working_dir"):
        if '"' in getattr(spec, field_name):
            # A quote in an exe/working-dir path is never a
            # valid Windows path and breaks command parsing.
            raise ValueError(
                f"autostart {field_name} contains a quote")
    for field_name, low, high in (
            ("delay_s", 0, 86400),
            ("restart_count", 0, 999),
            ("restart_interval_min", 1, 1440)):
        value = getattr(spec, field_name)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(
                f"autostart {field_name} must be an integer")
        if value < low or value > high:
            raise ValueError(
                f"autostart {field_name} out of range "
                f"{low}..{high}")
    for field_name in ("wake_to_run", "run_on_battery"):
        if not isinstance(getattr(spec, field_name), bool):
            raise ValueError(
                f"autostart {field_name} must be a boolean")




def default_spec(root: Path, *, python: Optional[str] = None,
                 profile_dir: Optional[Path] = None) -> AutostartSpec:
    """Prefer the frozen daemon exe; else pythonw -m friday.daemon."""
    # A logon task runs with an unknown cwd: relative root /
    # profile paths baked into the task would point somewhere
    # else at logon. Resolve them against the caller's cwd
    # now, while that is still what the caller means.
    root = Path(root).expanduser()
    if not root.is_absolute():
        root = (Path.cwd() / root).resolve()
    frozen = root / "jarvis-daemon.exe"
    if not frozen.exists():
        # Installer layout: $INSTDIR\jarvis-daemon\jarvis-daemon.exe
        nested = root / "jarvis-daemon" / "jarvis-daemon.exe"
        if nested.exists():
            frozen = nested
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
        _profile = Path(profile_dir).expanduser()
        if not _profile.is_absolute():
            _profile = (Path.cwd() / _profile).resolve()
        raw = str(_profile)
        if any(ord(ch) < 0x20 for ch in raw):
            raise ValueError("profile_dir contains control chars")
        # list2cmdline implements CommandLineToArgvW rules:
        # backslashes are literal unless they precede a quote,
        # so doubling every separator (the old code) handed the
        # daemon a different path than the one configured.
        args += " --profile-dir " + subprocess.list2cmdline([raw])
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


def _safe_detail(out) -> str:
    try:
        from friday.daemon.logs import redact
        return redact(str(out))[:1000]
    except Exception:  # noqa: BLE001
        return "[detail withheld]"


def _coerce_runner_result(result) -> Tuple[int, str]:
    """A runner returning junk must read as failure, never
    crash the manager or (worse) count as success."""
    try:
        code, out = result
        if isinstance(code, bool) or not isinstance(code, int):
            raise TypeError("runner exit code is not an int")
        if isinstance(out, bytes):
            out = out[:262144].decode("utf-8", "replace")
        return code, str(out)[:262144]
    except Exception as exc:  # noqa: BLE001
        return 1, f"runner returned unusable result: {exc_note(exc)}"


class AutostartManager:
    def __init__(self, *, runner: Optional[Callable] = None,
                 platform_name: Optional[str] = None):
        self.runner = runner
        self.platform = platform_name or sys.platform

    def _run(self, argv: List[str]) -> Tuple[int, str]:
        if self.runner is not None:
            return _coerce_runner_result(self.runner(argv))
        if self.platform != "win32":
            raise RuntimeError(
                "Task Scheduler autostart is Windows-only; "
                "generated XML/script are ready for the PC")
        import subprocess
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=30, encoding="utf-8", errors="replace")
        return proc.returncode, (proc.stdout + proc.stderr).strip()

    def _refuse_non_windows(self) -> None:
        if self.runner is None and self.platform != "win32":
            raise RuntimeError(
                "Task Scheduler autostart is Windows-only; "
                "generated XML/script are ready for the PC")

    def install(self, spec: AutostartSpec, xml_path: Path) -> dict:
        # Validate and check the platform BEFORE touching the
        # filesystem: previously a non-Windows install wrote
        # the XML file and only then refused.
        xml = task_xml(spec)
        self._refuse_non_windows()
        xml_path = Path(xml_path)
        try:
            xml_path.parent.mkdir(parents=True, exist_ok=True)
            # Atomic publish: schtasks must never read a
            # partial file, and a symlinked xml_path must not
            # truncate its target (replace swaps the link).
            fd, tmp_name = tempfile.mkstemp(
                dir=str(xml_path.parent), prefix=".jarvis-task-",
                suffix=".xml")
            try:
                with os.fdopen(fd, "w", encoding="utf-16") as fh:
                    fh.write(xml)
                os.replace(tmp_name, xml_path)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            return {"installed": False, "task": spec.task_name,
                    "xml": str(xml_path),
                    "detail": f"task XML write failed: "
                              f"{exc_note(exc)}"}
        try:
            code, out = self._run(
                schtasks_install_argv(spec, xml_path))
        except Exception as exc:  # noqa: BLE001
            return {"installed": False, "task": spec.task_name,
                    "xml": str(xml_path),
                    "detail": f"schtasks /Create failed: "
                              f"{exc_note(exc)}"}
        if code != 0:
            return {"installed": False, "task": spec.task_name,
                    "xml": str(xml_path), "detail": _safe_detail(out)[:500]}
        # Never claim success unverified: the task must be
        # queryable after creation (mirrors the PS script).
        try:
            verify_code, verify_out = self._run(
                schtasks_status_argv(spec.task_name))
        except Exception as exc:  # noqa: BLE001
            verify_code, verify_out = 1, exc_note(exc)
        if verify_code != 0 or not str(verify_out or "").strip():
            # Empty success proves nothing (status() agrees).
            return {"installed": False, "task": spec.task_name,
                    "xml": str(xml_path),
                    "detail": ("schtasks /Create succeeded but "
                               "verification query failed; task "
                               f"not verified: {_safe_detail(verify_out)[:400]}")}
        name_match = re.search(
            r"(?im)^\s*TaskName:\s*(.+?)\s*$", str(verify_out))
        if not name_match or name_match.group(1).strip().lstrip(
                "\\").casefold() != spec.task_name.casefold():
            return {"installed": False, "task": spec.task_name,
                    "xml": str(xml_path),
                    "detail": "verification query returned a "
                              "different task; not verified"}
        state_match = re.search(
            r"(?im)^\s*Status:\s*(\S+)", str(verify_out))
        if not state_match or state_match.group(1).casefold() \
                == "disabled":
            return {"installed": False, "task": spec.task_name,
                    "xml": str(xml_path),
                    "detail": "task created but Disabled; it will "
                              "not run at logon"}
        return {"installed": True, "task": spec.task_name,
                "xml": str(xml_path), "detail": _safe_detail(out)[:500]}

    def uninstall(self, task_name: str = TASK_NAME) -> dict:
        try:
            query_code, query_out = self._run(
                schtasks_status_argv(task_name))
        except RuntimeError as exc:
            # Non-Windows: honest refusal as a result, not a
            # traceback (status already behaved this way).
            return {"uninstalled": False, "task": task_name,
                    "detail": exc_note(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"uninstalled": False, "task": task_name,
                    "detail": f"schtasks /Query failed: "
                              f"{exc_note(exc)}"}
        if query_code != 0:
            # Already absent is the desired end state only when
            # schtasks actually says so; access-denied/timeout
            # query errors are unknown, not uninstalled.
            if not re.search(
                    r"(?i)cannot find|does not exist|not found|"
                    r"no such|the system cannot find", query_out):
                return {"uninstalled": False, "task": task_name,
                        "detail": ("autostart query failed; "
                                   "presence unknown: "
                                   f"{_safe_detail(query_out)[:400]}")}
            return {"uninstalled": True, "task": task_name,
                    "detail": ("autostart task not present; "
                               "nothing to remove: "
                               f"{_safe_detail(query_out)[:400]}")}
        try:
            code, out = self._run(
                schtasks_uninstall_argv(task_name))
        except Exception as exc:  # noqa: BLE001
            return {"uninstalled": False, "task": task_name,
                    "detail": f"schtasks /Delete failed: "
                              f"{exc_note(exc)}"}
        if code != 0 or re.search(
                r"(?i)\berror\b|access is denied|failed", out):
            # Delete success code beside an explicit error
            # body is not an uninstall.
            return {"uninstalled": False, "task": task_name,
                    "detail": _safe_detail(out)[:500]}
        # A delete exit code is not the end state: verify the
        # task is actually gone before claiming uninstall.
        try:
            verify_code, verify_out = self._run(
                schtasks_status_argv(task_name))
        except Exception as exc:  # noqa: BLE001
            return {"uninstalled": False, "task": task_name,
                    "detail": "delete reported success but "
                              "absence could not be verified: "
                              f"{exc_note(exc)}"}
        _still = re.search(
            r"(?im)^\s*TaskName:\s*(.+?)\s*$", verify_out)
        if verify_code == 0 and _still and \
                _still.group(1).strip().lstrip(
                    "\\").casefold() == task_name.casefold():
            return {"uninstalled": False, "task": task_name,
                    "detail": "delete reported success but the "
                              "task is still present"}
        if not (verify_code != 0 and re.search(
                r"(?i)cannot find|does not exist|not found|"
                r"no such|the system cannot find", verify_out)):
            # Garbage/empty success proves nothing either: only
            # schtasks explicitly saying absent verifies removal.
            return {"uninstalled": False, "task": task_name,
                    "detail": "delete reported success but "
                              "absence is unknown: "
                              f"{_safe_detail(verify_out)[:400]}"}
        return {"uninstalled": True, "task": task_name,
                "detail": _safe_detail(out)[:500]}

    def status(self, task_name: str = TASK_NAME) -> dict:
        try:
            code, out = self._run(schtasks_status_argv(task_name))
        except Exception as exc:  # noqa: BLE001
            # Unknown is not "not installed": timeout/missing
            # schtasks/non-Windows all land here, flagged.
            return {"installed": False, "enabled": None,
                    "state": None, "unknown": True,
                    "task": task_name, "detail": exc_note(exc)}
        if code == 0 and not out.strip():
            # schtasks LIST always prints fields; an empty
            # success proves nothing about the task.
            return {"installed": False, "enabled": None,
                    "state": None, "unknown": True,
                    "task": task_name,
                    "detail": "schtasks query returned no output; "
                              "presence unknown"}
        if code != 0 and not re.search(
                r"(?i)cannot find|does not exist|not found|"
                r"no such|the system cannot find", out):
            # Access-denied/timeout is unknown, not absent.
            return {"installed": False, "enabled": None,
                    "state": None, "unknown": True,
                    "task": task_name,
                    "detail": _safe_detail(out)[:1000]}
        if code == 0:
            _name_m = re.search(
                r"(?im)^\s*TaskName:\s*(.+?)\s*$", out)
            _state_m = re.search(
                r"(?im)^\s*Status:\s*(\S+)", out)
            if not _state_m or not _name_m or (
                    _name_m.group(1).strip().lstrip(
                        "\\").casefold() != task_name.casefold()):
                return {"installed": False, "enabled": None,
                    "state": None, "unknown": True,
                        "task": task_name,
                        "detail": "schtasks query did not verify "
                                  "this task; presence unknown"}
        result = {"installed": code == 0,
                  "enabled": None if code == 0 else False,
                  "state": None, "unknown": False,
                  "task": task_name,
                  "detail": _safe_detail(out)[:1000]}
        if code == 0:
            # LIST output carries "Status: Ready|Disabled|
            # Running"; a disabled task is installed but will
            # not run at logon, and status must say so.
            match = re.search(r"(?im)^\s*Status:\s*(\S+)", out)
            state = match.group(1) if match else None
            result["state"] = state
            result["enabled"] = (
                True if state is not None and state.casefold()
                in ("ready", "running")
                else False if state is not None
                and state.casefold() == "disabled" else None)
        return result



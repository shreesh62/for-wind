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
        if any(ch in value for ch in
               "\u200b\u200c\u200d\u200e\u200f\u202a\u202b"
               "\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
               "\u061c\ufeff\u2060\u00ad"):
            # Invisible/bidi text spoofs the task identity
            # a reviewer reads in Task Scheduler.
            raise ValueError(
                f"autostart {field_name} contains invisible "
                "or bidi-override characters")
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
    # A logon task runs with an unknown cwd: a relative
    # path with separators (subdir\daemon.exe, .\daemon.exe)
    # or a drive-relative path (C:daemon.exe) points
    # somewhere else at logon. A bare exe name is a PATH
    # lookup and stays allowed; absolute drive/UNC/POSIX
    # paths are exact.
    def _absolute(value: str) -> bool:
        return value.startswith(("/", "\\\\")) or bool(
            re.match(r"^[A-Za-z]:[\\/]", value))
    if (("\\" in spec.command or "/" in spec.command)
            and not _absolute(spec.command)) or re.match(
                r"^[A-Za-z]:(?![\\/])", spec.command):
        raise ValueError(
            "autostart command must be an absolute path "
            "(a relative path resolves against the unknown "
            "logon cwd)")
    if spec.working_dir and not _absolute(spec.working_dir):
        raise ValueError(
            "autostart working_dir must be an absolute path")
    # A logon task must run an executable, not a
    # script/shortcut (interpreter association at logon is
    # whatever the shell decides then).
    if re.search(r"\.(bat|cmd|ps1|vbs|vbe|js|jse|wsf|"
                 r"wsh|lnk|scr|com|msi)$",
                 spec.command.strip(), re.IGNORECASE):
        raise ValueError(
            "autostart command must be an executable, "
            "not a script or shortcut")
    # Launcher/interpreter identity (crazy276): a logon task
    # runs the daemon itself or python -m friday.daemon,
    # never a shell/launcher host (cmd, PowerShell, mshta,
    # rundll32, wscript, explorer...) whose arguments are a
    # second, unreviewed program, and never python running
    # some other module/script/-c payload.
    _basename = re.split(r"[\\/]", spec.command.strip())[-1] \
        .casefold()
    # Bare launcher names too (crazy293): "cmd" resolves
    # through PATH/PATHEXT to the same shell host.
    _launchers = (
        "cmd", "powershell", "pwsh", "powershell_ise",
        "mshta", "rundll32", "regsvr32", "wscript",
        "cscript", "explorer", "conhost", "forfiles",
        "pcalua", "msiexec", "control", "hh",
        # crazy310 LOLBin/shell hosts: a logon task
        # running any of these runs their arguments as
        # a second, unreviewed program.
        "wsl", "bash", "sh", "curl", "wget", "schtasks",
        "reg", "net", "net1", "sc", "wmic", "certutil",
        "bitsadmin", "wt", "windowsterminal", "ssh",
        "ftp", "telnet", "msbuild", "installutil",
        "regasm", "regsvcs", "dllhost", "svchost",
        "atbroker", "odbcconf", "mofcomp", "xwizard",
        "presentationhost", "taskeng", "consent",
        "dwwin", "werfault", "rundll", "runonce",
        "ieexec", "cmstp", "msdt", "wusa", "dism",
        "pnputil", "driverquery", "klist", "qwinsta",
        # crazy328 LOLBin/browser/editor hosts: mmc/netsh/
        # regedit/eventvwr/openwith/makecab/expand and
        # friends run their arguments as a second program,
        # and a browser/editor logon task is not the daemon.
        "mmc", "netsh", "regedit", "regedt32", "eventvwr",
        "openwith", "makecab", "expand", "extrac32",
        "findstr", "finger", "fsutil", "vssadmin",
        "wbadmin", "bcdedit", "diskpart", "at", "runas",
        "mavinject", "dfsvc", "aspnet_compiler", "jsc",
        "vbc", "tracker", "sqlps", "msedge", "chrome",
        "firefox", "notepad", "calc", "advpack",
        "appinstaller", "bginfo", "cmdl32", "colorcpl",
        "computerdefaults", "credentialwizard",
        "customshellhost", "dcomcnfg", "devtoolslauncher",
        "deviceenroller", "dialer", "diskshadow",
        "dnscmd", "dxcap", "eudcedit", "fsquirt",
        "gpscript", "grpconv", "ie4uinit", "imewdbld",
        "infdefaultinstall", "msconfig", "msdeploy",
        "msra", "mstsc", "narrator", "ncpa", "pcwrun",
        "pksetup", "printbrm", "provlaunch", "rasautou",
        "regini", "replace", "rpcping", "runexehelper",
        "scriptrunner", "setres", "shadow", "tcmsetup",
        "tscon", "tskill", "typeperf", "unregmp2",
        "utility", "vsjitdebugger", "wab", "wextract",
        "wfc", "wfs", "workfolders", "wuauclt",
        "backgroundtaskhost", "taskhostw", "runtimebroker",
        "shellexperiencehost", "startmenuexperiencehost",
        "textinputhost", "ctfmon", "smartscreen",
        "taskmgr", "spoolsv", "searchindexer",
        # crazy346 LOLBin/compiler/interpreter/browser/
        # editor/system hosts: esentutl/csc/node/deno/
        # ruby/java/dotnet/brave/chromium/code and the
        # session/system hosts run their arguments (or
        # nothing reviewed) as a second program; a logon
        # task is the daemon or python -m friday.daemon.
        "esentutl", "microsoft.workflow.compiler",
        "syncappvpublishingserver", "runscripthelper",
        "csc", "aspnet_regiis", "caspol", "ilasm",
        "gacutil", "mage", "ngen", "mscorsvw", "signtool",
        "node", "nodejs", "deno", "bun", "ruby", "perl",
        "php", "java", "javaw", "dotnet", "mono", "lua",
        "tclsh", "wish", "rscript", "julia", "pypy",
        "pypy3", "micropython", "jython", "groovy",
        "brave", "opera", "vivaldi", "arc", "chromium",
        "iexplore", "code", "codium", "wordpad", "write",
        "mspaint", "snippingtool", "calculator", "dwm",
        "sihost", "taskhost", "taskhostex", "dashost",
        "browser_broker", "widgets", "lockapp", "logonui",
        "userinit", "winlogon", "csrss", "lsass",
        "services", "smss", "wininit", "sppsvc",
        "searchhost", "openconsole", "audiodg",
        "fontdrvhost", "wudfhost",
        "securityhealthservice", "msmpeng", "cmdkey",
        "vaultcmd", "icacls", "takeown", "robocopy",
        "xcopy", "attrib", "cipher", "defrag", "chkdsk",
        "sfc", "shutdown", "taskkill")
    if _basename in _launchers or (
            _basename.endswith(".exe")
            and _basename[:-4] in _launchers):
        raise ValueError(
            "autostart command must be the daemon, not a "
            "shell/launcher host")
    if re.fullmatch(
            r"(?:py|python\d*(?:\.\d+)?|pythonw\d*"
            r"(?:\.\d+)?)(?:\.exe)?", _basename):
        # py/python3/pythonw3.12 are the same interpreter
        # identity (crazy293).
        _args = spec.arguments.strip()
        # Bare python/py/pythonw (crazy328) is an
        # interpreter with no daemon module: the logon
        # task would run nothing reviewed.
        if not re.match(
                r"^-m\s+friday\.daemon(?:\s|$)", _args):
            raise ValueError(
                "autostart python command must run "
                "-m friday.daemon, nothing else")
    # Task-name lookalikes (crazy276): a case/space variant,
    # a suffixed duplicate ("JARVIS Daemon 2") or a
    # non-ASCII homoglyph of the canonical name is a second
    # task identity a reviewer reads as ours. Other plain
    # names stay allowed; near-names of ours do not.
    _name = spec.task_name
    # Separator/homoglyph/fullwidth lookalikes
    # (crazy293): JARVIS-Daemon, JARVIS_Daemon,
    # fullwidth JARVIS and JARVIS Daemon! are the same
    # task identity a reviewer reads as ours.
    import unicodedata as _ud
    _conf = {"\u0430": "a", "\u0435": "e", "\u043e": "o",
             "\u0440": "p", "\u0441": "c", "\u0445": "x",
             "\u0456": "i", "\u0458": "j", "\u04bb": "h",
             "\u0455": "s", "\u0442": "t", "\u043c": "m",
             "\u043d": "h", "\u043a": "k", "\u0432": "b"}
    def _name_key(value):
        folded = "".join(
            _conf.get(c, c) for c in _ud.normalize(
                "NFKC", value).casefold())
        return " ".join(
            re.sub(r"[^a-z0-9]+", " ", folded).split())
    if _name != TASK_NAME and (
            _name_key(_name) == _name_key(TASK_NAME)
            or _name_key(_name).startswith(
                _name_key(TASK_NAME) + " ")):
        raise ValueError(
            "autostart task_name is a lookalike of "
            f"{TASK_NAME!r}")
    # Task arguments are readable by any local process
    # that can query the task: credentials never ride in
    # them (provider keys live in the OS keychain).
    if re.search(
            r"(?i)(?:--?|/)(?:api[-_]?key|token|secret|"
            r"password|passwd|auth|credential)s?"
            r"(?:\s+|=)\S+",
            spec.arguments):
        raise ValueError(
            "autostart arguments must not carry a "
            "credential value")
    # Windows alias spellings name a different file than
    # the one reviewed: trailing dot/space segments are
    # stripped by Windows, reserved device stems and ADS
    # colons are not plain files, wildcards match whatever
    # is there at logon, and dot segments walk out of the
    # install folder. None may ride in a logon task.
    for field_name in ("command", "working_dir"):
        value = getattr(spec, field_name)
        if not value:
            continue
        if any(ch in value for ch in '*?<>|'):
            raise ValueError(
                f"autostart {field_name} contains a wildcard "
                "or invalid path character")
        _body = value[2:] if re.match(
            r"^[A-Za-z]:", value) else value
        _segments = re.split(r"[\\/]", _body)
        # Rooted (one leading separator) and UNC (two)
        # spellings start with empty split parts; an empty
        # segment anywhere else is a doubled separator.
        _lead = 2 if _body.startswith("\\\\") else \
            1 if _body[:1] in ("\\", "/") else 0
        _segments = _segments[_lead:]
        if _segments == [""]:
            # A drive/filesystem root (C:\\, /) is a plain
            # working directory, not an empty segment.
            _segments = []
        for _segment in _segments:
            _stem = _segment.split(".")[0].upper().translate({
                0x00B9: "1", 0x00B2: "2", 0x00B3: "3"})
            if not _segment or _segment in (".", "..") \
                    or _segment != _segment.strip() \
                    or _segment.endswith(".") \
                    or ":" in _segment or _stem in (
                        "CON", "PRN", "AUX", "NUL", "CONIN$",
                        "CONOUT$", "CLOCK$",
                        *(f"COM{i}" for i in range(10)),
                        *(f"LPT{i}" for i in range(10))):
                raise ValueError(
                    f"autostart {field_name} contains an "
                    f"alias/reserved path segment: "
                    f"{_segment!r}")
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
    def _usable_exe(path: Path) -> bool:
        # A zero-byte/text placeholder or a symlink is not
        # the frozen daemon (run71): it was chosen over the
        # nested real exe and over python, so logon ran
        # nothing (or whatever the link pointed at).
        try:
            return path.is_file() and not path.is_symlink() \
                and path.stat().st_size > 0
        except OSError:
            return False

    frozen = root / "jarvis-daemon.exe"
    if not _usable_exe(frozen):
        # Installer layout: $INSTDIR\jarvis-daemon\jarvis-daemon.exe
        # A folder named jarvis-daemon.exe is not the daemon.
        nested = root / "jarvis-daemon" / "jarvis-daemon.exe"
        if _usable_exe(nested):
            frozen = nested
    if _usable_exe(frozen):
        command, args = str(frozen), "run"
    else:
        exe = python or sys.executable
        if os.name == "nt" and exe.lower().endswith("python.exe"):
            pythonw = Path(exe).with_name("pythonw.exe")
            if _usable_exe(pythonw):
                exe = str(pythonw)
        command, args = exe, "-m friday.daemon run"
    if profile_dir is not None:
        # Windows command-line quoting: embedded quotes and
        # trailing backslashes escaped, never raw interpolation.
        _raw_profile = str(profile_dir)
        if re.match(r"^[A-Za-z]:[\\/]", _raw_profile) or \
                _raw_profile.startswith("\\\\"):
            # A Windows absolute path is absolute even when
            # this code runs on POSIX (tests, cross-checks):
            # resolving it against the POSIX cwd corrupts it.
            raw = _raw_profile
        else:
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


def _task_fields(out):
    """(task_name, status) from schtasks LIST output, or
    (None, None) when either field is missing or duplicated.

    Duplicate TaskName/Status lines are contradictory
    evidence: taking the first let a Ready line mask a
    Disabled/other-task line in the same output."""
    names = re.findall(r"(?im)^\s*TaskName:\s*(.+?)\s*$",
                       str(out or ""))
    states = re.findall(r"(?im)^\s*Status:\s*(\S+)",
                        str(out or ""))
    if len(names) != 1 or len(states) != 1:
        return None, None
    return names[0].strip().lstrip("\\"), states[0]


def _task_actions(out):
    """Task To Run action lines from verbose LIST output."""
    return re.findall(
        r"(?im)^\s*Task To Run:\s*(.+?)\s*$",
        str(out or ""))


def _action_is_daemon(action) -> bool:
    """True when a Task To Run action runs our daemon.

    The frozen exe, or a python interpreter running
    -m friday.daemon; anything else is another program's
    task however it is named (crazy293)."""
    text = str(action or "").strip()
    if not text:
        return False
    # Exact first-token identity (crazy310): the daemon
    # name as a substring/argument of another program
    # (evil.exe jarvis-daemon.exe, notjarvis-daemon.exe,
    # jarvis-daemon.exe.evil) is that program's task,
    # not ours to delete or claim.
    if text[:1] == '"':
        end = text.find('"', 1)
        if end < 0:
            return False
        program, rest = text[1:end], text[end + 1:].strip()
    else:
        parts = text.split(None, 1)
        program = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ""
    basename = re.split(r"[\\/]", program)[-1].casefold()
    if basename == "jarvis-daemon.exe":
        return True
    return bool(
        re.fullmatch(
            r"(?:py|python\d*(?:\.\d+)?|pythonw\d*"
            r"(?:\.\d+)?)(?:\.exe)?", basename)
        and re.match(r"^-m\s+friday\.daemon(?:\s|$)",
                     rest.casefold()))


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
        from friday.bounded_subprocess import run_bounded
        proc = run_bounded(argv, timeout_s=30,
                           max_stdout_chars=1_000_000,
                           max_stderr_chars=262144,
                           stderr_tail=True, eof_grace_s=0.1)
        if proc.timed_out:
            raise TimeoutError("schtasks timed out")
        code = proc.returncode if proc.returncode is not None else -1
        return code, (proc.stdout + proc.stderr).strip()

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
        if xml_path.parent.is_symlink():
            # Writing through a linked folder puts the task
            # XML outside the folder the caller named.
            return {"installed": False, "task": spec.task_name,
                    "xml": str(xml_path),
                    "detail": "task XML folder is a symlink; "
                              "refusing to write through it"}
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
        if code != 0 or re.search(
                r"(?i)\berror\b|access is denied|failed", out):
            # Create success code beside an explicit error
            # body is not an install (mirrors uninstall).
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
        _vname, _vstate = _task_fields(verify_out)
        if _vname is None or _vname.casefold() != \
                spec.task_name.casefold():
            return {"installed": False, "task": spec.task_name,
                    "xml": str(xml_path),
                    "detail": "verification query returned a "
                              "different task; not verified"}
        if _vstate is None or _vstate.casefold() not in (
                "ready", "running"):
            return {"installed": False, "task": spec.task_name,
                    "xml": str(xml_path),
                    "detail": "task created but its state is "
                              f"{_vstate or 'unknown'}; it is "
                              "not verified to run at logon"}
        _run_match = re.search(
            r"(?im)^\s*Task To Run:\s*(.+?)\s*$",
            str(verify_out or ""))
        if _run_match is not None:
            # Verbose query names the action: a Ready task
            # running some other exe is not our daemon,
            # however right its name and state look.
            _action = _run_match.group(1).strip().strip('"')
            _want = spec.command.replace("/", "\\") \
                .rsplit("\\", 1)[-1]
            _have = _action.replace("/", "\\") \
                .split(" ")[0].strip('"') \
                .rsplit("\\", 1)[-1]
            if _have.casefold() != _want.casefold():
                return {"installed": False,
                        "task": spec.task_name,
                        "xml": str(xml_path),
                        "detail": "verification query shows "
                                  "a different task action; "
                                  "not verified"}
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
        _found, _fstate = _task_fields(query_out)
        if _found is None or _found.casefold() != \
                task_name.casefold():
            # A successful query naming a different task
            # proves nothing about ours; deleting on that
            # evidence could remove a task we never verified
            # (and claim an uninstall we never saw).
            return {"uninstalled": False, "task": task_name,
                    "detail": ("autostart query returned a "
                               "different task; presence "
                               "unknown, nothing deleted")}
        _actions = _task_actions(query_out)
        if len(_actions) > 1 or (
                _actions and not _action_is_daemon(
                    _actions[0])):
            # Identity proof (crazy293): a same-named
            # task running a foreign exe (or duplicate
            # contradictory actions) is not ours to
            # delete, however right its name/status look.
            return {"uninstalled": False, "task": task_name,
                    "detail": ("autostart task action is not "
                               "the JARVIS daemon; refusing "
                               "to delete another program's "
                               "task")}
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
        _still, _sstate = _task_fields(verify_out)
        if verify_code == 0 and _still and \
                _still.casefold() == task_name.casefold():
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
        if code != 0:
            _absent_name, _absent_state = _task_fields(out)
            if _absent_name is not None and \
                    _absent_name.casefold() == \
                    task_name.casefold():
                # A failure body naming this task as Ready
                # beside "cannot find" is contradictory
                # evidence, not a verified absence.
                return {"installed": False, "enabled": None,
                        "state": None, "unknown": True,
                        "task": task_name,
                        "detail": "schtasks query output is "
                                  "contradictory; presence "
                                  "unknown"}
        if code == 0:
            _name_m, _state_m = _task_fields(out)
            _actions = _task_actions(out)
            if _state_m is None or _name_m is None or (
                    _name_m.casefold() != task_name.casefold()) \
                    or len(_actions) > 1 or (
                        _actions and not _action_is_daemon(
                            _actions[0])):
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
            _n, state = _task_fields(out)
            result["state"] = state
            result["enabled"] = (
                True if state is not None and state.casefold()
                in ("ready", "running")
                else False if state is not None
                and state.casefold() == "disabled" else None)
        return result



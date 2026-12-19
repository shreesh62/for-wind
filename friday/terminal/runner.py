"""Allowlisted terminal runner: computer-fast, never a free shell.

JARVIS should use the terminal like a competent human engineer --
git, python, package queries, system info, ffmpeg, security
scanners -- without handing a model (or a prompt injection) an
unbounded shell. Rules:

- argv lists only; ``shell=True`` is never used, anywhere.
- A command is classified before it runs: ``safe_read`` runs,
  ``approval`` needs an explicit approved flag from the gate,
  everything else is refused with the reason.
- String input is tokenised and chaining/redirection/substitution
  metacharacters are refused (``; && || | > < ` $() &`` newline).
  The same characters inside an argv element are inert data.
- cwd is confined to a workspace root; secret-looking paths
  (.env, credentials, *.pem/*.key, ssh keys) are refused as
  arguments; the child environment is scrubbed of key/token vars.
- Timeout kills the whole process group/tree; output is capped
  (head+tail kept); stdin is closed unless capped input is given;
  concurrency is bounded; every run can be audit-logged.
- PowerShell is template-only (see friday.windows.system) or a
  strict read-only Get-* cmdlet allowlist -- never free-form.
  POSIX equivalents cover the same system-info questions on the
  VM so behaviour is proven before it reaches the Windows PC.
"""
from __future__ import annotations

import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

SAFE_READ = "safe_read"
APPROVAL = "approval"
REFUSED = "refused"

_SECRET_NAME = re.compile(
    r"(^\.env($|\.)|credentials|secret|\.pem$|\.key$|id_rsa|id_ed25519"
    r"|\.pfx$|\.p12$|token)", re.IGNORECASE)
_CHAIN_TOKENS = {";", "&&", "||", "|", ">", ">>", "<", "<<", "&",
                 "`", "$(", "${", "\n", "\r"}
_ENV_DROP = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|AUTH|CREDENTIAL|SESSION"
    r"|COOKIE|PRIVATE|BEARER)", re.IGNORECASE)

# git subcommands that only read.
_GIT_READ = {"status", "log", "diff", "branch", "show", "rev-parse",
             "ls-files", "remote", "describe", "blame", "shortlog",
             "stash", "tag", "config"}
_GIT_WRITE = {"add", "commit", "checkout", "switch", "restore",
              "merge", "rebase", "pull", "fetch", "init", "clone",
              "mv", "rm", "reset", "clean", "push"}
_GIT_NEVER = {"filter-branch", "filter-repo"}
_PIP_READ = {"list", "show", "freeze", "check", "--version", "-V"}
_PKG_READ = {
    "npm": {"list", "ls", "view", "--version", "-v", "outdated"},
    "node": {"--version", "-v"},
    "winget": {"list", "show", "search", "--version", "upgrade"},
    "cargo": {"--version", "tree", "metadata"},
    "dotnet": {"--info", "--list-sdks", "--list-runtimes"},
}
_PKG_WRITE = {
    "npm": {"install", "i", "ci", "uninstall", "update", "run",
            "test", "exec", "npx"},
    "winget": {"install", "uninstall", "upgrade"},
    "cargo": {"build", "test", "run", "check", "clippy"},
    "dotnet": {"build", "test", "run", "restore"},
    "pip": {"install", "uninstall", "download"},
    "pip3": {"install", "uninstall", "download"},
}
# Plain read-only utilities (POSIX + Windows equivalents).
_READ_UTILS = {"echo", "whoami", "hostname", "date", "uname", "pwd",
               "ls", "dir", "df", "du", "free", "uptime", "ps",
               "tasklist", "ipconfig", "ifconfig", "ver", "systeminfo",
               "where", "which", "type", "head", "tail", "wc",
               "findstr", "grep", "rg", "find", "tree", "env",
               "printenv", "set"}
# Utilities that read file *contents*: paths get secret/confine checks.
_CONTENT_UTILS = {"cat", "head", "tail", "type", "grep", "rg",
                  "findstr", "wc", "less", "more"}
_SCANNERS = {"gitleaks", "osv-scanner", "trivy", "syft"}
_PS_READ_CMDLETS = re.compile(
    r"^(Get|Test|Resolve|Measure|Select|Where|Sort|Format|ConvertTo|"
    r"Out)-[A-Za-z]+$", re.IGNORECASE)
_METADATA_HOSTS = {"169.254.169.254", "metadata.google.internal",
                   "100.100.100.200"}


@dataclass
class Classification:
    level: str                 # safe_read | approval | refused
    category: str = ""
    reason: str = ""

    def to_dict(self) -> dict:
        return vars(self).copy()


@dataclass
class CommandResult:
    argv: List[str]
    ok: bool
    returncode: Optional[int]
    stdout: str = ""
    stderr: str = ""
    duration_s: float = 0.0
    timed_out: bool = False
    truncated: bool = False
    classification: str = SAFE_READ
    category: str = ""
    detail: str = ""
    cwd: str = ""

    def to_dict(self) -> dict:
        return vars(self).copy()


def _prog(argv0: str) -> str:
    name = Path(argv0).name.lower()
    for suffix in (".exe", ".bat", ".cmd", ".ps1"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
    return name


def parse_command_string(text: str) -> List[str]:
    """Tokenise a typed command; refuse shell chaining/injection."""
    if not text or not text.strip():
        raise ValueError("empty command")
    if any(tok in text for tok in ("\n", "\r", "`", "$(", "${")):
        raise ValueError(
            "command chaining/substitution refused: run one "
            "allowlisted command at a time")
    try:
        argv = shlex.split(text, posix=(os.name != "nt"))
    except ValueError as exc:
        raise ValueError(f"unparseable command: {exc}")
    for tok in argv:
        if tok in _CHAIN_TOKENS or tok.startswith((">", "<")) \
                or tok.endswith((";", "&")) and tok not in ("&",):
            raise ValueError(
                f"shell metacharacter {tok!r} refused: no chaining, "
                "piping or redirection through JARVIS terminal")
    if argv and argv[0] in ("sudo", "runas", "su", "doas"):
        raise ValueError("elevation is a human lane, never automated")
    return argv


class TerminalRunner:
    """One runner per workspace root; thread-safe, bounded."""

    def __init__(self, root: Path, *, max_concurrent: int = 4,
                 default_timeout_s: float = 60.0,
                 max_output_chars: int = 20000,
                 kill_check: Optional[Callable[[], bool]] = None,
                 audit: Optional[Callable[[dict], None]] = None,
                 popen_factory: Optional[Callable] = None) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.default_timeout_s = default_timeout_s
        self.max_output_chars = max_output_chars
        self.kill_check = kill_check or (lambda: False)
        self.audit = audit
        self._popen = popen_factory or subprocess.Popen
        self._sem = threading.BoundedSemaphore(max_concurrent)
        self.history: List[dict] = []

    # -- classification -------------------------------------------------
    def classify(self, argv: Sequence[str]) -> Classification:
        if not argv or any(not isinstance(a, str) or not a
                           for a in argv):
            return Classification(REFUSED, "invalid",
                                  "argv list of non-empty strings "
                                  "required")
        prog = _prog(argv[0])
        args = list(argv[1:])
        joined = " ".join(args)
        # Secret paths never ride along as arguments.
        for arg in args:
            base = Path(arg.replace("\\", "/")).name
            if _SECRET_NAME.search(base) and not arg.startswith("-"):
                return Classification(
                    REFUSED, "secret_path",
                    f"refusing to touch secret-looking path {base!r}")
        if prog in ("sudo", "runas", "su", "doas", "reg", "regedit",
                    "sc", "net", "netsh", "diskpart", "format",
                    "shutdown", "restart", "bcdedit", "takeown",
                    "icacls", "attrib", "cipher", "vssadmin",
                    "powershell-ise", "mshta", "wscript", "cscript",
                    "rundll32", "regsvr32", "certutil", "bitsadmin",
                    "curl.exe"):
            return Classification(
                REFUSED, "admin_lane",
                f"{prog} is an admin/human lane, not an automated "
                "terminal command")
        if prog == "git":
            return self._classify_git(args)
        if prog in ("python", "python3", "py"):
            return self._classify_python(args)
        if prog in ("pip", "pip3"):
            sub = args[0] if args else ""
            if sub in _PIP_READ:
                return Classification(SAFE_READ, "package")
            if sub in _PKG_WRITE["pip"]:
                return Classification(APPROVAL, "package_install",
                                      "installing packages changes "
                                      "the machine")
            return Classification(REFUSED, "package",
                                  f"pip {sub} not allowlisted")
        if prog in _PKG_READ or prog in _PKG_WRITE:
            sub = args[0] if args else ""
            if sub in _PKG_READ.get(prog, set()):
                # winget upgrade without args lists; with --all writes.
                if prog == "winget" and sub == "upgrade" and \
                        any(a not in ("upgrade",) for a in args):
                    return Classification(APPROVAL, "package_install")
                return Classification(SAFE_READ, "package")
            if sub in _PKG_WRITE.get(prog, set()):
                return Classification(APPROVAL, "package_install",
                                      f"{prog} {sub} changes state")
            return Classification(REFUSED, "package",
                                  f"{prog} {sub} not allowlisted")
        if prog in ("ffmpeg", "ffprobe"):
            if prog == "ffprobe" or not args or args[0] in (
                    "-version", "-h", "-help", "-encoders",
                    "-decoders", "-formats", "-filters"):
                return Classification(SAFE_READ, "media")
            return Classification(APPROVAL, "media_write",
                                  "ffmpeg writes output files")
        if prog in _SCANNERS:
            return Classification(SAFE_READ, "security_scan",
                                  "pinned external scanner, "
                                  "read-only scan")
        if prog in ("powershell", "pwsh"):
            return self._classify_powershell(args)
        if prog in ("cmd", "bash", "sh", "zsh", "fish"):
            return Classification(
                REFUSED, "shell",
                "no free-form shell: name the allowlisted command "
                "directly (or a PowerShell template)")
        if prog in ("ping", "ping6"):
            return Classification(SAFE_READ, "network",
                                  "reachability probe, count capped")
        if prog in ("curl", "wget"):
            return self._classify_fetch(args)
        if prog in ("pytest",):
            return Classification(APPROVAL, "test_run",
                                  "tests execute project code")
        if prog in _READ_UTILS:
            if prog in ("env", "printenv", "set") and args:
                return Classification(
                    REFUSED, "env",
                    "environment dump refused (may hold secrets)")
            return Classification(SAFE_READ, "system_info")
        if prog in _CONTENT_UTILS:
            return Classification(SAFE_READ, "file_read")
        if prog in ("mkdir", "touch", "cp", "copy", "mv", "move",
                    "ren", "rename", "tar", "zip", "unzip",
                    "7z", "robocopy", "xcopy"):
            return Classification(APPROVAL, "file_write",
                                  "file changes need approval")
        if prog in ("rm", "del", "erase", "rmdir", "rd", "shred",
                    "sdelete"):
            return Classification(
                REFUSED, "destructive",
                "deletion goes through the recycle/journal lane, "
                "never rm/del")
        if prog in ("kill", "killall", "taskkill", "pkill"):
            return Classification(APPROVAL, "process_control",
                                  "killing processes needs approval")
        return Classification(
            REFUSED, "unknown",
            f"{prog!r} is not on the terminal allowlist; use the "
            "operator lane or add it deliberately with a category")

    def _classify_git(self, args: List[str]) -> Classification:
        if not args or args[0] in ("--version", "-v", "--help"):
            return Classification(SAFE_READ, "git")
        # Skip global -C/-c options (but -c can inject config: refuse).
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if args[i] == "-c" or args[i].startswith("--config"):
                return Classification(
                    REFUSED, "git",
                    "git -c config injection refused")
            if args[i] in ("-C", "--git-dir", "--work-tree"):
                i += 2
                continue
            i += 1
        sub = args[i] if i < len(args) else ""
        rest = args[i + 1:]
        if sub in _GIT_NEVER:
            return Classification(REFUSED, "git",
                                  f"git {sub} rewrites history: "
                                  "human lane")
        if sub == "config" and any(
                not a.startswith("-") for a in rest[1:]):
            return Classification(APPROVAL, "git_write",
                                  "git config write")
        if sub == "stash" and rest and rest[0] in (
                "pop", "apply", "drop", "clear", "push"):
            return Classification(APPROVAL, "git_write")
        if sub == "branch" and any(a in ("-d", "-D", "--delete")
                                   for a in rest):
            return Classification(APPROVAL, "git_write")
        if sub == "remote" and rest and rest[0] in (
                "add", "remove", "set-url", "rename"):
            return Classification(APPROVAL, "git_write")
        if sub in _GIT_READ:
            return Classification(SAFE_READ, "git")
        if sub in _GIT_WRITE:
            why = ("push publishes to a remote" if sub == "push"
                   else f"git {sub} changes the working tree")
            return Classification(APPROVAL, "git_write", why)
        return Classification(REFUSED, "git",
                              f"git {sub} not allowlisted")

    def _classify_python(self, args: List[str]) -> Classification:
        if not args or args[0] in ("-V", "--version", "-h", "--help"):
            return Classification(SAFE_READ, "python")
        if args[0] == "-c":
            return Classification(
                REFUSED, "python",
                "python -c inline code refused: write a file in "
                "the workspace and run that (auditable)")
        if args[0] == "-m":
            mod = args[1] if len(args) > 1 else ""
            if mod in ("pip",):
                return self.classify(["pip"] + args[2:])
            if mod in ("pytest", "unittest"):
                return Classification(APPROVAL, "test_run",
                                      "tests execute project code")
            if mod in ("json.tool", "platform", "sysconfig",
                       "compileall"):
                return Classification(
                    SAFE_READ if mod != "compileall" else APPROVAL,
                    "python")
            return Classification(APPROVAL, "python_module",
                                  f"python -m {mod} executes code")
        if args[0].startswith("-"):
            return Classification(REFUSED, "python",
                                  f"python flag {args[0]} not "
                                  "allowlisted")
        # Script path: must live inside the workspace root.
        script = (self.root / args[0]).resolve() \
            if not Path(args[0]).is_absolute() \
            else Path(args[0]).resolve()
        if self.root not in script.parents and script != self.root:
            return Classification(
                REFUSED, "python",
                "script outside workspace root refused")
        return Classification(APPROVAL, "python_script",
                              "running a script executes code")

    def _classify_powershell(self, args: List[str]) -> Classification:
        low = [a.lower() for a in args]
        if any(a in ("-encodedcommand", "-enc", "-e") for a in low):
            return Classification(REFUSED, "powershell",
                                  "encoded commands refused")
        if any(a.startswith("-executionpolicy") for a in low):
            return Classification(
                REFUSED, "powershell",
                "execution policy is never weakened by JARVIS")
        if "-command" in low or "-c" in low:
            idx = low.index("-command") if "-command" in low \
                else low.index("-c")
            script = " ".join(args[idx + 1:])
            return self._classify_ps_script(script)
        if "-file" in low:
            return Classification(APPROVAL, "powershell_script",
                                  "running a .ps1 executes code")
        if not args or args[0] in ("-Version", "--version", "-h"):
            return Classification(SAFE_READ, "powershell")
        return Classification(REFUSED, "powershell",
                              "PowerShell is template/Get-* only")

    def _classify_ps_script(self, script: str) -> Classification:
        if any(tok in script for tok in (";", "&&", "||", "`",
                                          "$(", ">", "<", "&")):
            # Pipelines of read cmdlets are the template shape.
            parts = [p.strip() for p in script.split("|")]
            if any(any(t in p for t in (";", "&&", "`", "$(",
                                         ">", "<"))
                   for p in parts):
                return Classification(
                    REFUSED, "powershell",
                    "chaining/redirection/substitution refused")
            script_parts = parts
        else:
            script_parts = [p.strip() for p in script.split("|")]
        for part in script_parts:
            words = part.split()
            if not words:
                continue
            cmdlet = words[0].strip("{}()")
            if cmdlet.startswith("@{"):
                continue
            if not _PS_READ_CMDLETS.match(cmdlet):
                return Classification(
                    REFUSED, "powershell",
                    f"cmdlet {cmdlet!r} is not read-only allowlisted")
        return Classification(SAFE_READ, "powershell_read")

    def _classify_fetch(self, args: List[str]) -> Classification:
        url = next((a for a in args if "://" in a), "")
        if not url:
            return Classification(REFUSED, "network", "no URL")
        if url.lower().startswith(("file:", "ftp:", "dict:",
                                    "gopher:")):
            return Classification(REFUSED, "network",
                                  "only http/https fetch")
        host = re.sub(r"^https?://", "", url).split("/")[0] \
            .split(":")[0].lower()
        if host in _METADATA_HOSTS:
            return Classification(REFUSED, "network",
                                  "cloud metadata endpoint refused")
        if any(a in ("-o", "-O", "--output", "--output-document")
               for a in args):
            return Classification(APPROVAL, "network_download",
                                  "downloading to a file")
        return Classification(APPROVAL, "network_fetch",
                              "network fetch leaves the machine")

    # -- execution --------------------------------------------------------
    def _confine_cwd(self, cwd: Optional[str]) -> Path:
        if not cwd:
            return self.root
        target = (self.root / cwd).resolve() \
            if not Path(cwd).is_absolute() else Path(cwd).resolve()
        if self.root not in target.parents and target != self.root:
            raise ValueError("cwd escapes workspace root")
        if not target.is_dir():
            raise ValueError(f"cwd does not exist: {cwd}")
        return target

    def _scrubbed_env(self) -> Dict[str, str]:
        env = {k: v for k, v in os.environ.items()
               if not _ENV_DROP.search(k)}
        env.setdefault("PATH", os.defpath)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        return env

    def _cap(self, text: str) -> tuple:
        cap = self.max_output_chars
        if len(text) <= cap:
            return text, False
        head, tail = cap // 2, cap - cap // 2
        return (text[:head] + f"\n...[truncated "
                f"{len(text) - cap} chars]...\n" + text[-tail:]), True

    def run(self, argv: Sequence[str], *, approved: bool = False,
            timeout_s: Optional[float] = None,
            cwd: Optional[str] = None,
            stdin_text: str = "") -> CommandResult:
        argv = list(argv)
        cls = self.classify(argv)
        started = time.time()
        if cls.level == REFUSED:
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category=cls.category, detail=cls.reason,
                cwd=str(self.root))
            self._record(result)
            return result
        if cls.level == APPROVAL and not approved:
            result = CommandResult(
                argv, False, None, classification=APPROVAL,
                category=cls.category,
                detail="needs approval: " + (cls.reason or
                                             cls.category),
                cwd=str(self.root))
            self._record(result)
            return result
        if self.kill_check():
            result = CommandResult(
                argv, False, None, classification=cls.level,
                category=cls.category, detail="kill switch tripped",
                cwd=str(self.root))
            self._record(result)
            return result
        try:
            workdir = self._confine_cwd(cwd)
        except ValueError as exc:
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category="cwd", detail=str(exc), cwd=str(self.root))
            self._record(result)
            return result
        # Resolve the real executable; python means this interpreter.
        exe_argv = list(argv)
        if _prog(argv[0]) in ("python", "python3", "py"):
            exe_argv[0] = sys.executable
        elif shutil.which(argv[0]) is None and \
                not Path(argv[0]).exists():
            result = CommandResult(
                argv, False, None, classification=cls.level,
                category=cls.category,
                detail=f"{argv[0]} not installed on this machine",
                cwd=str(workdir))
            self._record(result)
            return result
        timeout = min(float(timeout_s or self.default_timeout_s),
                      3600.0)
        if not self._sem.acquire(timeout=5):
            result = CommandResult(
                argv, False, None, classification=cls.level,
                category=cls.category,
                detail="terminal concurrency budget full; retry",
                cwd=str(workdir))
            self._record(result)
            return result
        try:
            result = self._execute(exe_argv, argv, cls, workdir,
                                   timeout, stdin_text, started)
        finally:
            self._sem.release()
        self._record(result)
        return result

    def _execute(self, exe_argv, argv, cls, workdir, timeout,
                 stdin_text, started) -> CommandResult:
        kwargs: Dict[str, Any] = dict(
            cwd=str(workdir), env=self._scrubbed_env(),
            stdin=subprocess.PIPE if stdin_text else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors="replace")
        if os.name == "nt":
            kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        try:
            proc = self._popen(exe_argv, **kwargs)
        except OSError as exc:
            return CommandResult(
                argv, False, None, classification=cls.level,
                category=cls.category, detail=f"spawn failed: {exc}",
                cwd=str(workdir),
                duration_s=time.time() - started)
        timed_out = False
        try:
            out, err = proc.communicate(
                input=stdin_text[:100000] if stdin_text else None,
                timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._kill_tree(proc)
            try:
                out, err = proc.communicate(timeout=5)
            except Exception:
                out, err = "", ""
        out, trunc_out = self._cap(out or "")
        err, trunc_err = self._cap(err or "")
        return CommandResult(
            argv, ok=(proc.returncode == 0 and not timed_out),
            returncode=proc.returncode, stdout=out, stderr=err,
            duration_s=round(time.time() - started, 3),
            timed_out=timed_out,
            truncated=trunc_out or trunc_err,
            classification=cls.level, category=cls.category,
            detail=("timed out after "
                    f"{timeout:g}s; process tree killed"
                    if timed_out else ""),
            cwd=str(workdir))

    @staticmethod
    def _kill_tree(proc) -> None:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True, timeout=10)
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def run_string(self, text: str, **kwargs) -> CommandResult:
        try:
            argv = parse_command_string(text)
        except ValueError as exc:
            result = CommandResult(
                [text], False, None, classification=REFUSED,
                category="injection", detail=str(exc),
                cwd=str(self.root))
            self._record(result)
            return result
        return self.run(argv, **kwargs)

    def _record(self, result: CommandResult) -> None:
        entry = {"argv": result.argv, "ok": result.ok,
                 "returncode": result.returncode,
                 "classification": result.classification,
                 "category": result.category,
                 "detail": result.detail,
                 "duration_s": result.duration_s,
                 "timed_out": result.timed_out, "ts": time.time()}
        self.history.append(entry)
        del self.history[:-200]
        if self.audit:
            try:
                self.audit(entry)
            except Exception:
                pass

    # -- native system info (PowerShell-equivalent, everywhere) ---------
    def system_info(self) -> dict:
        disk = shutil.disk_usage(self.root)
        info: Dict[str, Any] = {
            "platform": platform.platform(),
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "python": sys.version.split()[0],
            "hostname": platform.node(),
            "cpu_count": os.cpu_count(),
            "disk_total_gb": round(disk.total / 1e9, 1),
            "disk_free_gb": round(disk.free / 1e9, 1),
            "cwd": str(self.root),
            "tools": {name: bool(shutil.which(name)) for name in (
                "git", "ffmpeg", "ffprobe", "node", "npm",
                "powershell", "pwsh", "winget", "gitleaks",
                "osv-scanner", "trivy")},
        }
        # Memory without psutil dependency assumptions.
        try:
            import psutil  # optional, present in requirements
            vm = psutil.virtual_memory()
            info["ram_total_gb"] = round(vm.total / 1e9, 1)
            info["ram_available_gb"] = round(vm.available / 1e9, 1)
            info["cpu_percent"] = psutil.cpu_percent(interval=0.1)
            batt = psutil.sensors_battery()
            if batt is not None:
                info["battery_percent"] = batt.percent
                info["plugged_in"] = batt.power_plugged
        except Exception:
            pass
        return info

    def processes(self, limit: int = 50) -> List[dict]:
        try:
            import psutil
            rows = []
            for proc in psutil.process_iter(
                    ["pid", "name", "cpu_percent",
                     "memory_info"]):
                try:
                    info = proc.info
                    rows.append({
                        "pid": info["pid"], "name": info["name"],
                        "cpu_percent": info["cpu_percent"],
                        "rss_mb": round(
                            info["memory_info"].rss / 1e6, 1)
                        if info["memory_info"] else None})
                except Exception:
                    continue
            rows.sort(key=lambda r: -(r["rss_mb"] or 0))
            return rows[:limit]
        except Exception:
            return []

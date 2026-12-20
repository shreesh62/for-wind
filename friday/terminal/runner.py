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
    r"(^\.env($|\.|rc$)|^\.npmrc$|^\.netrc$|credentials|secret|"
    r"\.pem$|\.key$|id_rsa|id_ed25519|\.pfx$|\.p12$|token|"
    r"^auth\.json$|^\.aws$|^\.ssh$|::\$DATA)", re.IGNORECASE)
_SECRET_PARTS = {".aws", ".ssh", ".gnupg"}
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
               "findstr", "grep", "rg", "find", "tree"}
_ENV_DUMP = {"env", "printenv", "set"}
# Utilities that read file *contents*: paths get secret/confine checks.
_CONTENT_UTILS = {"cat", "head", "tail", "type", "grep", "rg",
                  "findstr", "wc", "less", "more"}
_SCANNERS = {"gitleaks", "osv-scanner", "trivy", "syft"}
_PS_READ_CMDLETS = re.compile(
    r"^(Get|Test|Resolve|Measure|Select|Where|Sort|Format|ConvertTo)-"
    r"[A-Za-z]+$|^Out-String$", re.IGNORECASE)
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
        if tok in _CHAIN_TOKENS or ">" in tok or "<" in tok \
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
        self._sem = threading.BoundedSemaphore(max(1, int(max_concurrent)))
        self.history: List[dict] = []

    # -- classification -------------------------------------------------
    def classify(self, argv: Sequence[str]) -> Classification:
        if not argv or any(not isinstance(a, str) or not a
                           for a in argv):
            return Classification(REFUSED, "invalid",
                                  "argv list of non-empty strings "
                                  "required")
        if any("\x00" in a for a in argv):
            return Classification(REFUSED, "invalid", "NUL in argv")
        prog = _prog(argv[0])
        args = list(argv[1:])
        joined = " ".join(args)
        # argv0 trust: a path-like argv0 must resolve to the program
        # it claims to be; workspace scripts are code execution.
        if "/" in argv[0] or "\\" in argv[0]:
            _p0 = Path(argv[0])
            _resolved = (_p0 if _p0.is_absolute()
                         else self.root / _p0)
            try:
                _real = _resolved.resolve()
            except Exception:
                _real = _resolved
            if _real.exists() and _prog(str(_real)) != prog:
                return Classification(
                    REFUSED, "argv0_spoof",
                    f"argv0 {argv[0]!r} resolves to {_real.name!r}, "
                    "not the allowlisted program it claims")
            if self.root in _real.parents or _real.parent == self.root:
                return Classification(
                    APPROVAL, "workspace_program",
                    "running a workspace program executes code")
            if _real.exists():
                # A same-named binary outside the workspace/system
                # dirs (e.g. /tmp/evil/git) is arbitrary code, not
                # the allowlisted program: approval, never safe_read.
                _sys_roots = ("/usr/bin", "/usr/local/bin", "/bin",
                              "/sbin", "/usr/sbin")
                _low = str(_real).replace("\\", "/").lower()
                _win_sys = ("c:/windows/system32" in _low
                            or "c:/program files" in _low
                            or "c:/program files (x86)" in _low)
                _claimed = str(_p0).replace("\\", "/")
                if not _win_sys and not any(
                        str(_real.parent) == r
                        or str(_real).startswith(r + "/")
                        or _claimed.startswith(r + "/")
                        for r in _sys_roots):
                    return Classification(
                        APPROVAL, "external_program",
                        "running a program by path outside system "
                        "directories executes code")
        # Secret paths never ride along as arguments (incl. --file=).
        _prev = ""
        for arg in args:
            if _prev in ("--scanners",) or arg in (
                    "vuln,secret", "vuln", "secret,misconfig"):
                _prev = arg
                continue
            _val = arg.split("=", 1)[1] if arg.startswith("-") \
                and "=" in arg else arg
            _parts = set(Path(_val.replace("\\", "/")).parts)
            base = Path(_val.replace("\\", "/")).name
            if (_SECRET_NAME.search(base)
                    or _parts & _SECRET_PARTS) and not (
                    arg.startswith("-") and "=" not in arg):
                return Classification(
                    REFUSED, "secret_path",
                    f"refusing to touch secret-looking path {base!r}")
            _prev = arg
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
            if (prog, sub) in (("cargo", "metadata"),
                               ("npm", "view"), ("npm", "outdated"),
                               ("winget", "search"),
                               ("winget", "show")):
                return Classification(
                    APPROVAL, "package_network",
                    f"{prog} {sub} contacts a package registry/"
                    "network; not a local safe read")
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
            if any("://" in a for a in args):
                return Classification(REFUSED, "media",
                                      "URL media input refused")
            if prog == "ffprobe":
                bad = self._path_args_ok("cat", args)
                if bad:
                    return bad
            if prog == "ffprobe" or not args or args[0] in (
                    "-version", "-h", "-help", "-encoders",
                    "-decoders", "-formats", "-filters"):
                return Classification(SAFE_READ, "media")
            return Classification(APPROVAL, "media_write",
                                  "ffmpeg writes output files")
        if prog in _SCANNERS:
            return self._classify_scanner(prog, args)
        if prog in ("powershell", "pwsh"):
            return self._classify_powershell(args)
        if prog in ("cmd", "bash", "sh", "zsh", "fish"):
            return Classification(
                REFUSED, "shell",
                "no free-form shell: name the allowlisted command "
                "directly (or a PowerShell template)")
        if prog in ("ping", "ping6"):
            if any(a in ("-f", "--flood") for a in args):
                return Classification(REFUSED, "network",
                                      "ping flood refused")
            for i, a in enumerate(args):
                if a in ("-c", "-n", "--count") and i + 1 < len(args):
                    try:
                        if int(args[i + 1]) > 10:
                            return Classification(
                                REFUSED, "network",
                                "ping count capped at 10")
                    except ValueError:
                        return Classification(REFUSED, "network",
                                              "bad ping count")
                if a.startswith("-c") and a[2:].isdigit() and \
                        int(a[2:]) > 10:
                    return Classification(REFUSED, "network",
                                          "ping count capped at 10")
            return Classification(SAFE_READ, "network",
                                  "reachability probe, count capped")
        if prog in ("curl", "wget"):
            return self._classify_fetch(args)
        if prog in ("pytest",):
            return Classification(APPROVAL, "test_run",
                                  "tests execute project code")
        if prog in _ENV_DUMP:
            return Classification(
                REFUSED, "env",
                "environment dump refused (may hold secrets)")
        if prog == "find":
            if any(a in ("-exec", "-execdir", "-delete", "-fprintf",
                         "-fprint", "-fprint0", "-fls", "-ok",
                         "-okdir") for a in args):
                return Classification(
                    REFUSED, "find",
                    "find action flags execute/delete/write: refused")
            _paths = []
            for a in args:
                if a.startswith("-") or a in ("(", ")", "!"):
                    break
                _paths.append(a)
            bad = self._path_args_ok("find", _paths or ["."])
            if bad:
                return bad
            return Classification(SAFE_READ, "file_read")
        if prog in ("grep", "rg", "findstr"):
            if any(a == "--pre" or a.startswith("--pre=")
                   or a == "--pre-glob" for a in args):
                return Classification(REFUSED, "search",
                                      "search preprocessor executes code")
            bad = self._path_args_ok(prog, args)
            if bad:
                return bad
            return Classification(SAFE_READ, "file_read")
        if prog == "date" and args and not all(
                a.startswith("+") or a in ("-u", "--utc", "-R",
                                           "--rfc-email", "-I",
                                           "--iso-8601")
                or a.startswith("--iso-8601=")
                for a in args):
            return Classification(
                APPROVAL, "system_write",
                "date with arguments can set the system clock")
        if prog == "hostname" and args and not all(
                a in ("-f", "--fqdn", "-s", "--short", "-i",
                      "--ip-address", "-I", "--all-ip-addresses",
                      "-d", "--domain", "-y", "--yp", "--nis")
                for a in args):
            return Classification(
                APPROVAL, "system_write",
                "hostname with a name argument sets the hostname")
        if prog == "ipconfig" and any(
                a.lower().startswith(("/release", "/renew",
                                      "/flushdns", "/registerdns",
                                      "/setclassid"))
                for a in args):
            return Classification(
                APPROVAL, "network_write",
                "ipconfig release/renew/flush changes network "
                "state")
        if prog in _READ_UTILS or prog in _CONTENT_UTILS:
            if prog in ("ls", "dir", "du", "tree", "cat", "head",
                        "tail", "wc", "type", "less", "more"):
                bad = self._path_args_ok(prog, args)
                if bad:
                    return bad
            return Classification(SAFE_READ, "file_read"
                                  if prog in _CONTENT_UTILS
                                  else "system_info")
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

    def _confined(self, arg: str) -> bool:
        if arg in (".", "./", "-"):
            return True
        if arg.startswith(("\\.\\", "/dev/")):
            return arg == "/dev/null"
        p = Path(arg.replace("\\", "/"))
        target = (p if p.is_absolute() else self.root / p)
        try:
            target = target.resolve()
        except Exception:
            return False
        return target == self.root or self.root in target.parents

    def _path_args_ok(self, prog: str, args: List[str]):
        """None if ok, else Classification. File args confined."""
        skip_first = prog in ("grep", "rg", "findstr")
        seen_pattern = False
        i = 0
        while i < len(args):
            arg = args[i]
            i += 1
            if arg == "--":
                continue
            if arg.startswith("-") and arg != "-":
                if arg in ("-f", "--file", "--exclude-from",
                           "--ignore-file", "--files-from") \
                        and i < len(args):
                    val = args[i]
                    i += 1
                    seen_pattern = True
                    if not self._confined(val):
                        return Classification(
                            REFUSED, "path_escape",
                            f"pattern file outside workspace: {val!r}")
                    continue
                if arg in ("-e", "--regexp") and i < len(args):
                    i += 1  # pattern value, not a path
                    seen_pattern = True
                    continue
                if "=" in arg:
                    val = arg.split("=", 1)[1]
                    if "/" in val or "\\" in val:
                        if not self._confined(val):
                            return Classification(
                                REFUSED, "path_escape",
                                f"path outside workspace: {val!r}")
                continue
            if skip_first and not seen_pattern:
                seen_pattern = True
                continue
            if "://" in arg:
                return Classification(REFUSED, "url",
                                      "URL file arguments refused")
            if not self._confined(arg):
                return Classification(
                    REFUSED, "path_escape",
                    f"path outside workspace root refused: {arg!r}")
        return None

    def _classify_scanner(self, prog: str,
                          args: List[str]) -> Classification:
        if any(a in ("--output", "--report-path", "-o")
               or a.startswith(("--output=", "--report-path="))
               for a in args):
            return Classification(APPROVAL, "security_scan_write",
                                  "scanner writing a report file")
        if any(a in ("-c", "--config", "--config-file")
               or a.startswith(("--config=", "--config-file="))
               for a in args):
            return Classification(
                REFUSED, "security_scan",
                "scanner config files can define hooks/commands; "
                "refused")
        if any("://" in a for a in args):
            return Classification(
                REFUSED, "security_scan",
                "scanner URL/remote targets refused; scan the "
                "workspace")
        if prog == "trivy" and args and args[0] in (
                "image", "rootfs", "vm", "sbom"):
            return Classification(
                APPROVAL, "security_scan_network",
                "trivy image/rootfs pulls or reads outside the "
                "workspace")
        path_flags = {"--source", "-s", "--path", "--dir",
                      "--directory", "--lockfile", "-L",
                      "--file", "-f", "--input", "--db-path",
                      "--cache-dir"}
        i = 0
        while i < len(args):
            arg = args[i]
            i += 1
            value = None
            if arg in path_flags and i < len(args):
                value = args[i]
                i += 1
            elif "=" in arg and arg.split("=", 1)[0] in path_flags:
                value = arg.split("=", 1)[1]
            elif not arg.startswith("-") and (
                    "/" in arg or "\\" in arg or arg in (".", "..")
                    or arg.startswith(".")):
                value = arg
            if value is not None and not self._confined(value):
                return Classification(
                    REFUSED, "path_escape",
                    f"scanner path outside workspace refused: "
                    f"{value!r}")
        return Classification(SAFE_READ, "security_scan",
                              "pinned external scanner, "
                              "workspace-confined read-only scan")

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
                if i + 1 >= len(args) or \
                        not self._confined(args[i + 1]):
                    return Classification(
                        REFUSED, "git",
                        "git directory outside workspace refused")
                i += 2
                continue
            if args[i].startswith(("--git-dir=", "--work-tree=")):
                if not self._confined(args[i].split("=", 1)[1]):
                    return Classification(
                        REFUSED, "git",
                        "git directory outside workspace refused")
            i += 1
        sub = args[i] if i < len(args) else ""
        rest = args[i + 1:]
        if sub in _GIT_NEVER:
            return Classification(REFUSED, "git",
                                  f"git {sub} rewrites history: "
                                  "human lane")
        if any(a == "--output" or a.startswith("--output=")
               or a in ("--ext-diff", "--textconv", "--open-files-in-pager")
               or a.startswith("--output-indicator") for a in rest):
            return Classification(APPROVAL, "git_write",
                                  "git option writes/launches external tool")
        if sub == "branch" and any(
                not a.startswith("-") for a in rest):
            return Classification(APPROVAL, "git_write",
                                  "creating a branch")
        if sub == "tag" and rest and (
                any(not a.startswith("-") for a in rest)
                or any(a in ("-d", "--delete", "-a", "-s", "-f")
                       for a in rest)):
            return Classification(APPROVAL, "git_write",
                                  "creating/deleting a tag")
        if sub == "stash" and not (rest and rest[0] in ("list", "show")):
            return Classification(APPROVAL, "git_write", "git stash")
        if sub == "remote" and rest and rest[0] == "show" and not any(
                a in ("-n", "--dry-run") for a in rest):
            return Classification(APPROVAL, "git_network",
                                  "git remote show contacts the remote")
        if sub == "remote" and rest and rest[0] in (
                "update", "prune", "set-head", "set-branches"):
            return Classification(APPROVAL, "git_write",
                                  "git remote mutation")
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
            bad = self._git_read_paths_ok(sub, rest)
            if bad:
                return bad
            return Classification(SAFE_READ, "git")
        if sub in _GIT_WRITE:
            why = ("push publishes to a remote" if sub == "push"
                   else f"git {sub} changes the working tree")
            return Classification(APPROVAL, "git_write", why)
        return Classification(REFUSED, "git",
                              f"git {sub} not allowlisted")

    def _git_read_paths_ok(self, sub: str, rest: List[str]):
        """Read subcommands must not read outside the workspace:
        --no-index file pairs, absolute pathspecs, pathspecs after
        --, and <ref>:<path> secret files are confined/refused."""
        after_dashdash = False
        for arg in rest:
            if arg == "--":
                after_dashdash = True
                continue
            if arg == "--no-index":
                continue
            value = arg.split("=", 1)[1] if arg.startswith("-") \
                and "=" in arg else arg
            if ":" in value and not value.startswith("-"):
                # <ref>:<path> tree read (git show/blame/cat-file)
                _ref, _, tree_path = value.partition(":")
                base = Path(tree_path.replace("\\", "/")).name
                if _SECRET_NAME.search(base) or \
                        set(Path(tree_path).parts) & _SECRET_PARTS:
                    return Classification(
                        REFUSED, "secret_path",
                        f"refusing git tree read of secret-looking "
                        f"path {base!r}")
                continue
            is_path = after_dashdash or "--no-index" in rest \
                and not arg.startswith("-") \
                or value.startswith(("/", "\\")) \
                or re.match(r"^[A-Za-z]:[\\/]", value) \
                or value.startswith("../") or value == ".."
            if is_path and value not in ("/dev/null",) \
                    and not self._confined(value):
                return Classification(
                    REFUSED, "path_escape",
                    f"git {sub} path outside workspace refused: "
                    f"{value!r}")
        return None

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
                if mod == "json.tool":
                    bad = self._path_args_ok("cat", args[2:])
                    if bad:
                        return bad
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
        # Chaining/background/conditional operators anywhere --
        # including & and ||, which a pipeline split would hide --
        # and multi-statement newline scripts are refused. Every
        # pipeline statement is then validated, not just the first
        # word of the whole script.
        if any(tok in script for tok in (";", "&&", "||", "&", "`",
                                          "$(", ">", "<", "\n",
                                          "\r")):
            return Classification(
                REFUSED, "powershell",
                "chaining/background/redirection/substitution/"
                "multi-statement PowerShell refused; one read-only "
                "pipeline only")
        script_parts = [p.strip() for p in script.split("|")]
        if "{" in script or "}" in script:
            return Classification(REFUSED, "powershell",
                                  "scriptblocks refused")
        if re.search(r"[A-Za-z]:[\\/]|\\\\|\.\.[\\/]|"
                     r"(?<![\w-])/(?:etc|home|root|var|usr)/|"
                     r"\$(?:HOME|env:|USERPROFILE)|~[\\/]",
                     script):
            return Classification(
                REFUSED, "powershell",
                "absolute/home/variable paths refused: PowerShell "
                "reads stay inside the workspace")
        if re.search(r"\benv:|Out-File|Out-Printer|Set-Content|"
                     r"Remove-Item|Invoke-|Start-Process|\.ssh|\.aws|"
                     r"\.env|credentials", script, re.IGNORECASE):
            return Classification(REFUSED, "powershell",
                                  "env/secret/write access refused")
        # Registry/other providers are not workspace reads.
        if re.search(r"\b(?:HKLM|HKCU|HKCR|HKU|HKCC|Registry|"
                     r"Cert|WSMan|Variable|Function|Alias):",
                     script, re.IGNORECASE):
            return Classification(
                REFUSED, "powershell",
                "registry/provider paths refused: PowerShell "
                "reads stay inside the workspace")
        for part in script_parts:
            words = part.split()
            if not words:
                return Classification(
                    REFUSED, "powershell",
                    "empty pipeline statement refused")
            cmdlet = words[0].strip("{}()")
            if cmdlet.startswith("@{"):
                continue
            if not _PS_READ_CMDLETS.match(cmdlet):
                return Classification(
                    REFUSED, "powershell",
                    f"cmdlet {cmdlet!r} is not read-only allowlisted")
            bad = self._ps_cmdlet_paths_ok(cmdlet, words[1:])
            if bad:
                return bad
        return Classification(SAFE_READ, "powershell_read")

    def _ps_cmdlet_paths_ok(self, cmdlet: str, words: List[str]):
        """Get-Content/Select-String/Get-ItemProperty and friends:
        path arguments get the same secret + workspace confinement
        as cat/grep; registry reads are refused outright."""
        content_cmdlets = {"get-content", "select-string",
                           "get-item", "get-itemproperty",
                           "get-itempropertyvalue", "get-childitem",
                           "resolve-path", "test-path"}
        if cmdlet.lower() not in content_cmdlets:
            return None
        i = 0
        while i < len(words):
            word = words[i].strip("'\"")
            i += 1
            if word.startswith("-"):
                if word.lower() in ("-path", "-literalpath",
                                    "-filepath") and i < len(words):
                    value = words[i].strip("'\"")
                    i += 1
                    bad = self._ps_path_value_ok(value)
                    if bad:
                        return bad
                continue
            if cmdlet.lower() == "select-string" and \
                    not any(c in word for c in "/\\."):
                continue        # the search pattern, not a path
            bad = self._ps_path_value_ok(word)
            if bad:
                return bad
        return None

    def _ps_path_value_ok(self, value: str):
        base = Path(value.replace("\\", "/")).name
        if _SECRET_NAME.search(base) or \
                set(Path(value.replace("\\", "/")).parts) \
                & _SECRET_PARTS:
            return Classification(
                REFUSED, "secret_path",
                f"refusing PowerShell read of secret-looking "
                f"path {base!r}")
        if value and not self._confined(value):
            return Classification(
                REFUSED, "path_escape",
                f"PowerShell path outside workspace refused: "
                f"{value!r}")
        return None

    def _classify_fetch(self, args: List[str]) -> Classification:
        from urllib.parse import urlparse
        url = next((a for a in args if "://" in a), "")
        if not url:
            return Classification(REFUSED, "network", "no URL")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return Classification(REFUSED, "network",
                                  "only http/https fetch")
        host = (parsed.hostname or "").lower()
        # Integer/hex IP forms of metadata/loopback.
        _int_host = None
        try:
            _int_host = int(host, 0)
        except ValueError:
            pass
        if host in _METADATA_HOSTS or _int_host in (
                2852039166, 2130706433) or host.startswith("169.254."):
            return Classification(REFUSED, "network",
                                  "cloud metadata endpoint refused")
        if any(a == "--resolve" or a.startswith("--resolve=")
               or a == "--connect-to"
               or a.startswith("--connect-to=") for a in args):
            return Classification(REFUSED, "network",
                                  "--resolve/--connect-to host "
                                  "override refused")
        if any(a in ("-K", "--config", "--netrc-file", "--cert",
                     "--key", "--cacert", "--cert-type")
               or a.startswith(("--config=", "--netrc-file=",
                                "--cert=", "--key=", "--cacert="))
               for a in args):
            return Classification(
                REFUSED, "network",
                "curl config/cert/key/netrc file reads refused: "
                "they can smuggle credentials and options past "
                "the approver")
        from friday.human.surfaces import _parse_inet_aton
        import ipaddress as _ip
        _ip_host = _parse_inet_aton(host)
        if _ip_host is None:
            try:
                _ip_host = _ip.ip_address(host)
            except ValueError:
                _ip_host = None
        if _ip_host is not None and not _ip_host.is_global:
            return Classification(
                REFUSED, "network",
                "fetch to a non-global (loopback/private/metadata) "
                "address refused in every IP spelling")
        upload = any(a in ("-T", "--upload-file", "--data-binary",
                           "--data", "-d", "--form", "-F")
                     or a.startswith(("--upload-file=", "-T"))
                     for a in args)
        if upload:
            return Classification(APPROVAL, "network_upload",
                                  "uploading data leaves the machine")
        download = any(a in ("-o", "-O", "--output",
                             "--output-document")
                       or a.startswith(("--output=", "-o"))
                       and len(a) > 2 for a in args)
        if download:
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
        # Allowlist, not denylist: loader/pager/node/database vars
        # never reach a child (round2 B-C3).
        keep = {"PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR",
                "TEMP", "TMP", "LANG", "TERM", "NUMBER_OF_PROCESSORS",
                "PROCESSOR_ARCHITECTURE", "OS", "PATHEXT", "APPDATA",
                "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMDATA",
                "COMSPEC", "SHELL", "USER", "USERNAME", "HOSTNAME"}
        env = {k: v for k, v in os.environ.items()
               if k.upper() in keep or k.upper().startswith("LC_")}
        env.setdefault("PATH", os.defpath)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_PAGER"] = "cat"
        env["PAGER"] = "cat"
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
        elif "/" not in argv[0] and "\\" not in argv[0]:
            # Resolve bare names via PATH ourselves, never cwd.
            _found = shutil.which(argv[0])
            if _found:
                exe_argv[0] = _found
            else:
                result = CommandResult(
                    argv, False, None, classification=cls.level,
                    category=cls.category,
                    detail=f"{argv[0]} not installed on this machine",
                    cwd=str(workdir))
                self._record(result)
                return result
        elif shutil.which(argv[0]) is None and \
                not Path(argv[0]).exists():
            result = CommandResult(
                argv, False, None, classification=cls.level,
                category=cls.category,
                detail=f"{argv[0]} not installed on this machine",
                cwd=str(workdir))
            self._record(result)
            return result
        if len(stdin_text or "") > 100000:
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category="stdin", detail="stdin over 100k refused",
                cwd=str(workdir))
            self._record(result)
            return result
        try:
            timeout = float(timeout_s or self.default_timeout_s)
        except (TypeError, ValueError):
            timeout = float("nan")
        if timeout != timeout or timeout in (float("inf"),) \
                or timeout <= 0:
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category="timeout", detail="invalid timeout",
                cwd=str(workdir))
            self._record(result)
            return result
        timeout = min(timeout, 3600.0)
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
        # Streaming capped readers: output can never balloon RAM,
        # and kill/timeout are honoured during the run (B-C9/H7).
        cap_bytes = max(self.max_output_chars * 4, 65536)
        buffers: Dict[str, list] = {"out": [], "err": []}
        sizes = {"out": 0, "err": 0}
        overflow = threading.Event()

        def reader(stream, key):
            try:
                while True:
                    chunk = stream.read(8192)
                    if not chunk:
                        break
                    sizes[key] += len(chunk)
                    if sizes[key] <= cap_bytes:
                        buffers[key].append(chunk)
                    else:
                        overflow.set()
            except Exception:
                pass

        threads = []
        for stream, key in ((proc.stdout, "out"),
                            (proc.stderr, "err")):
            if stream is not None:
                t = threading.Thread(target=reader,
                                     args=(stream, key), daemon=True)
                t.start()
                threads.append(t)
        if stdin_text and proc.stdin is not None:
            def writer():
                try:
                    proc.stdin.write(stdin_text)
                    proc.stdin.close()
                except Exception:
                    pass
            threading.Thread(target=writer, daemon=True).start()
        timed_out = killed = False
        deadline = time.time() + timeout
        while proc.poll() is None:
            if self.kill_check():
                killed = True
                self._kill_tree(proc)
                break
            if overflow.is_set() and sizes["out"] + sizes["err"] \
                    > cap_bytes * 4:
                self._kill_tree(proc)
                break
            if time.time() > deadline:
                timed_out = True
                self._kill_tree(proc)
                break
            time.sleep(0.02)
        try:
            proc.wait(timeout=5)
        except Exception:
            self._kill_tree(proc)
        for t in threads:
            t.join(timeout=2)
        out = "".join(buffers["out"])
        err = "".join(buffers["err"])
        out, trunc_out = self._cap(out)
        err, trunc_err = self._cap(err)
        truncated = trunc_out or trunc_err or overflow.is_set()
        detail = ("killed: kill switch tripped during run" if killed
                  else f"timed out after {timeout:g}s; process tree "
                       "killed" if timed_out
                  else "output cap exceeded; process stopped"
                  if overflow.is_set() else "")
        return CommandResult(
            argv, ok=(proc.returncode == 0 and not timed_out
                      and not killed),
            returncode=proc.returncode, stdout=out, stderr=err,
            duration_s=round(time.time() - started, 3),
            timed_out=timed_out, truncated=truncated,
            classification=cls.level, category=cls.category,
            detail=detail, cwd=str(workdir))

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
        from friday.secrets_text import redact
        entry = {"argv": [redact(a) for a in result.argv], "ok": result.ok,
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

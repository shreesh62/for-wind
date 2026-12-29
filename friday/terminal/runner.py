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

import hashlib
import logging
import math
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable, Dict, List, Optional, Sequence
from friday.exc_note import exc_note

log = logging.getLogger("jarvis.terminal")


def _exc_note(exc) -> str:
    return exc_note(exc)


SAFE_READ = "safe_read"
APPROVAL = "approval"
REFUSED = "refused"

_SECRET_NAME = re.compile(
    r"(^\.env($|\.|rc$)|\.env$|^\.npmrc$|^\.netrc$|credentials?(?!\.helper\b)|"
    # Benign concept compounds (secret-recipe.txt,
    # password-manager-guide.txt) name a document.
    r"secret(?![-_](?:recipe|sauce|ingredient|"
    r"ingredients|plan|mission|project|level|room|"
    r"weapon)(?:[-_.]|$))|"
    r"password(?![-_](?:manager|guide|policy|reset|"
    r"field|fields)(?:[-_.]|$))|"
    r"\.pem$|\.key$|id_rsa|id_ed25519|\.pfx$|\.p12$|token|"
    r"(^|[._-])(passwd|shadow)([._-]|$)|"
    r"(^|[._-])(service[-_]?account|private[-_]?key|"
    r"keyfile|key[-_]?file|adminsdk)([._-]|$)|"
    r"(^|[._-])((?:signing|encryption|decryption|"
    r"master|license|licence|activation|session|"
    r"access|auth|api|ssh|gpg|pgp)[-_]?key|"
    r"keypair|key[-_]?pair|keyring|key[-_]?ring)"
    r"([._-]|$)|"
    r"^auth\.json$|^\.aws$|^\.ssh$|::\$DATA)", re.IGNORECASE)
_SECRET_PARTS = {".aws", ".ssh", ".gnupg"}
_CHAIN_TOKENS = {";", "&&", "||", "|", ">", ">>", "<", "<<", "&",
                 "`", "$(", "${", "\n", "\r"}

# git subcommands that only read.
_GIT_READ = {"status", "log", "diff", "branch", "show", "rev-parse",
             "ls-files", "remote", "describe", "blame", "shortlog",
             "stash", "tag", "config",
             # Pure reads (crazy184): refused outright while
             # their write forms (reflog expire/delete, grep
             # pager, cat-file --batch) gate below.
             "rev-list", "ls-tree", "cat-file", "grep", "reflog",
             "name-rev", "for-each-ref", "count-objects",
             "merge-base", "show-ref", "diff-tree",
             # Next pure reads (crazy253).
             "check-ignore", "check-attr",
             "check-ref-format",
             # Next pure reads (crazy271): read forms of
             # symbolic-ref/replace/rerere intercept below;
             # their write forms gate.
             "verify-pack", "replace",
             "rerere", "range-diff", "diff-index",
             "diff-files", "cherry", "hash-object",
             "commit-graph", "multi-pack-index",
             # Verify reads (crazy291).
             "verify-tag", "verify-commit",
             # Legacy pure reads (crazy308): annotate is
             # blame, whatchanged/show-branch only report.
             "annotate", "whatchanged", "show-branch",
             # Next pure read (crazy344).
             "show-index"}
_GIT_WRITE = {"add", "commit", "checkout", "switch", "restore",
              "merge", "rebase", "pull", "fetch", "init", "clone",
              "mv", "rm", "reset", "clean", "push",
              # Next write forms (crazy217): refused outright
              # as unknown while merge/rebase gated; they are
              # ordinary approval-lane writes. Read forms of
              # worktree/submodule/notes intercept below.
              "cherry-pick", "gc", "prune", "repack", "fsck",
              "archive", "bundle", "bisect", "worktree",
              "submodule", "notes",
              # Patch/help/sparse forms (crazy253): refused
              # outright while ordinary writes gated; the
              # read forms (sparse-checkout list, bisect
              # log) intercept below.
              "apply", "format-patch", "help",
              "sparse-checkout",
              # Next write forms (crazy271): refused
              # outright while cherry-pick gated.
              "revert", "update-ref", "check-mailmap",
              "mktree", "pack-refs", "maintenance", "am",
              # Plumbing writes (crazy291): refused
              # outright while ordinary writes gated.
              "mktag", "write-tree", "commit-tree",
              "read-tree", "update-index", "merge-tree",
              "interpret-trailers", "stripspace",
              # Plumbing/tool writes (crazy308): pack and
              # mail plumbing, import/export streams and
              # external diff/merge tools gate like writes.
              "pack-objects", "unpack-objects", "index-pack",
              "mailinfo", "mailsplit", "quiltimport",
              "fast-import", "fast-export", "difftool",
              "mergetool",
              # LFS writes (crazy326): refused outright
              # while ordinary writes gated; status/
              # ls-files read forms intercept below.
              "lfs",
              # Next write forms (crazy344): refused
              # outright while ordinary writes gated.
              "stage", "checkout-index", "fmt-merge-msg",
              "merge-file", "merge-index", "unpack-file",
              "prune-packed", "pack-redundant", "patch-id",
              "get-tar-commit-id", "bugreport", "diagnose",
              "scalar", "hook", "fsck-objects"}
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
            "test", "exec", "npx", "pack"},
    "winget": {"install", "uninstall", "upgrade"},
    "cargo": {"build", "test", "run", "check", "clippy",
              "install", "publish", "package", "doc"},
    "dotnet": {"build", "test", "run", "restore", "publish",
               "pack"},
    "pip": {"install", "uninstall", "download", "wheel"},
    "pip3": {"install", "uninstall", "download", "wheel"},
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
                   "metadata.google.com", "100.100.100.200"}
_INTRANET_SUFFIXES = (".local", ".internal", ".home", ".corp",
                      ".intranet", ".private", ".localdomain",
                      ".home.arpa")
# Allowlisted names with no executable on Windows (cmd.exe
# builtins) or POSIX (type/copy/move/ren/ver): implemented
# natively in _run_builtin when PATH has no real binary.
_NATIVE_BUILTINS = {"dir", "ls", "mkdir", "echo", "type", "cat",
                    "head", "tail", "wc", "pwd", "ver", "copy",
                    "cp", "move", "mv", "ren", "rename", "touch"}
# Windows reserved device names: opening one reaches a device
# (CON reads the keyboard and blocks), never a workspace file.
_RESERVED_DEVICES = (
    {"con", "prn", "aux", "nul", "conin$", "conout$", "clock$"}
    | {f"com{i}" for i in range(10)}
    | {f"lpt{i}" for i in range(10)})


def _is_device_operand(arg: str) -> bool:
    stem = arg.replace("\\", "/").rstrip("/").split("/")[-1]
    stem = stem.split(".")[0].strip().lower().translate(
        {0xB9: "1", 0xB2: "2", 0xB3: "3"})
    return stem in _RESERVED_DEVICES


_POSIX_SYS_ROOTS = ("/usr/bin", "/usr/local/bin", "/bin",
                    "/sbin", "/usr/sbin")


def _norm_platform(name) -> str:
    name = str(name or sys.platform).lower()
    return "win32" if name.startswith(("win", "cygwin")) else "posix"


def _pure_norm(raw: str, plat: str) -> str:
    """Normalise a path in the target platform's flavour.

    Host Path.resolve() mangles foreign spellings (on Windows
    /bin/echo becomes C:\\bin\\echo; on POSIX a Windows path
    becomes one relative segment), so trust decisions for a
    simulated/other platform must be made on the target
    spelling, with .. collapsed lexically."""
    cls = PureWindowsPath if plat == "win32" else PurePosixPath
    parts = []
    for part in cls(str(raw).replace("\\", "/")).parts:
        part = part.replace("\\", "/").strip("/") or part
        if part in ("", "."):
            continue
        if part == "..":
            if parts and parts[-1] not in ("..",) and \
                    not parts[-1].endswith(":") and \
                    parts[-1] not in ("/", "\\"):
                parts.pop()
            continue
        parts.append(part)
    joined = "/".join(parts)
    if plat == "posix" and str(raw).replace("\\", "/").startswith("/"):
        joined = "/" + joined
    return joined


def _in_system_dir(norm: str, plat: str, environ) -> bool:
    """Is a normalised program path inside a system directory
    of the target platform?  POSIX roots are only system dirs
    on POSIX; on Windows /bin is an ordinary folder anyone can
    plant a binary in, so it earns no trust.  Windows roots
    come from the environment (SystemRoot/ProgramFiles, any
    drive), never a hard-coded C:."""
    low = norm.lower().strip("/")
    if plat == "posix":
        return any(low == r.strip("/") or
                   low.startswith(r.strip("/") + "/")
                   for r in _POSIX_SYS_ROOTS)
    env = {str(k).lower(): str(v) for k, v in
           dict(environ or {}).items() if v}
    roots = []
    for key in ("systemroot", "windir"):
        if env.get(key):
            roots.append(_pure_norm(env[key], plat).lower()
                         .strip("/") + "/system32")
    for key in ("programfiles", "programfiles(x86)",
                "programw6432"):
        if env.get(key):
            roots.append(_pure_norm(env[key], plat).lower()
                         .strip("/"))
    if roots:
        return any(low == r or low.startswith(r + "/")
                   for r in roots)
    # No environment to consult: any drive's standard layout.
    return bool(re.match(
        r"^(?:[a-z]:/)?(?:windows/system32|program files"
        r"(?: \(x86\))?)(?:/|$)", low))


@dataclass
class Classification:
    level: str                 # safe_read | approval | refused
    category: str = field(default="", repr=False)
    reason: str = field(default="", repr=False)

    def to_dict(self) -> dict:
        # Unknown level serialises as refused, never as a
        # permissive spelling; text fields are bounded and
        # redacted (reasons can embed raw argv values).
        from friday.secrets_text import redact
        import unicodedata as _ud

        def _clean(value):
            return "".join(
                c for c in value[:5000]
                if ord(c) >= 32 and ord(c) != 127
                and _ud.category(c) != "Cf") \
                if isinstance(value, str) else ""
        level = self.level if self.level in (
            SAFE_READ, APPROVAL, REFUSED) else REFUSED
        # Redact a wider window than is emitted, so a secret
        # straddling the emit cap is recognised whole.
        return {
            "level": level,
            "category": redact(_clean(self.category))[:100],
            "reason": redact(_clean(self.reason))[:1000],
            "truncated": (
                (isinstance(self.category, str)
                 and len(self.category) > 100)
                or (isinstance(self.reason, str)
                    and len(self.reason) > 1000)),
        }


@dataclass
class CommandResult:
    # argv/output/detail can carry secrets: never in repr.
    argv: List[str] = field(repr=False)
    ok: bool = False
    returncode: Optional[int] = None
    stdout: str = field(default="", repr=False)
    stderr: str = field(default="", repr=False)
    duration_s: float = 0.0
    timed_out: bool = False
    truncated: bool = False
    classification: str = SAFE_READ
    category: str = field(default="", repr=False)
    detail: str = field(default="", repr=False)
    cwd: str = field(default="", repr=False)

    def to_dict(self) -> dict:
        # Serialisation must not fabricate success: ok is only a
        # real True with a zero/unknown-free returncode and no
        # timeout; strict-bool flags; bounded text/argv; finite
        # duration; unknown classification reads as refused.
        rc = self.returncode if isinstance(self.returncode, int) \
            and not isinstance(self.returncode, bool) \
            and -100000 <= self.returncode <= 100000 else None
        timed_out = self.timed_out is True
        classification = self.classification if \
            self.classification in (SAFE_READ, APPROVAL, REFUSED) \
            else REFUSED
        # A refused/unknown classification never serialises ok,
        # whatever returncode was mutated in beside it.
        _detail = self.detail.strip().lower() \
            if isinstance(self.detail, str) else ""
        _failed = _detail.startswith((
            "failed", "failure", "error", "killed", "timed out",
            "spawn failed", "needs approval", "refused",
            "kill switch", "classification failed",
            "audit failed", "invalid", "not installed",
            "unsuccessful", "did not", "not run",
            "write may have partially", "path outside",
            "terminal concurrency", "output hard cap",
            "cwd does not exist", "cwd escapes")) or \
            " failed" in _detail or "partially applied" in _detail
        ok = self.ok is True and not timed_out and not _failed \
            and classification != REFUSED and (
                rc == 0 or rc is None)
        duration = self.duration_s if isinstance(
            self.duration_s, (int, float)) and not isinstance(
            self.duration_s, bool) and 0 <= self.duration_s <= 86400 \
            and (not isinstance(self.duration_s, float)
                 or math.isfinite(self.duration_s)) else 0.0
        from friday.secrets_text import redact

        def _pii(value):
            # Serialised output also drops plain PII shapes
            # (crazy138): an email, grouped phone or grouped
            # card in command output must not ride into
            # panel/log/history serialisation. Raw stdout on
            # the result object is untouched for the user.
            # Local part / domain labels are bounded to
            # their real maxima (64 / 63): unbounded, the
            # local-part run backtracks quadratically over a
            # huge alphanumeric output with no "@" in it
            # (500k chars took ~2 minutes), and serialised
            # output is capped at 200k, not small.
            if "@" in value:
                value = re.sub(
                    r"\b[\w.+-]{1,64}@[\w-]{1,63}"
                    r"(?:\.[\w-]{1,63})+\b",
                    "[redacted]", value)
                # UPI handles carry no dot
                # ("name@okhdfcbank").
                value = re.sub(
                    r"\b[\w.+-]{1,64}@(?:ok\w+|paytm|ybl|"
                    r"ibl|axl|upi|apl|yapl)\b", "[redacted]",
                    value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}\b",
                "[redacted]", value)
            # Aadhaar grouping and ungrouped card/IMEI runs
            # (crazy166: long output with no trigger word
            # nearby serialised them whole).
            value = re.sub(
                r"\b\d{4}[\s-]\d{4}[\s-]\d{4}\b",
                "[redacted]", value)
            value = re.sub(r"\b\d{13,19}\b", "[redacted]",
                           value)
            value = re.sub(
                r"(?:\+?\d{1,3}[\s-])?\b\d{5}[\s-]\d{5}\b",
                "[redacted]", value)
            # Ungrouped Indian mobile, with +91, bare 91, or
            # the trunk-0 spelling (crazy184: 09876543210
            # serialised whole).
            value = re.sub(
                r"(?:\+?91[\s-]?|\b0|\b)[6-9]\d{9}\b",
                "[redacted]", value)
            # PAN shape.
            value = re.sub(r"\b[A-Z]{5}\d{4}[A-Z]\b",
                           "[redacted]", value)
            # Labelled date of birth / address: the label is
            # what makes the value PII, so only labelled
            # forms drop (a bare date/address noun stays).
            # Labelled DOB in every spelling (crazy184: ISO,
            # textual month and "born" forms leaked).
            value = re.sub(
                r"\b(?:dob|date of birth|birth date|born)\b"
                r"\s*(?:on\s+)?[:=]?\s*(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}"
                r"|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
                r"|\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|"
                r"aug|sep|oct|nov|dec)[a-z]*\s+\d{4}"
                r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|"
                r"oct|nov|dec)[a-z]*\s+\d{1,2},?\s+\d{4})",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:home\s+|residential\s+)?"
                r"(?:address|residence)\s*(?:[:=]\s*|\s+\d)[^\n]*",
                "[redacted]", value, flags=re.IGNORECASE)
            # Labelled coordinates / a precise lat,lon pair:
            # where someone is, serialised nowhere.
            value = re.sub(
                r"\b(?:lat(?:itude)?|lon(?:gitude)?|lng|"
                r"coordinates?|coords?|gps)\b\s*[:=]?\s*"
                r"-?\d{1,3}\.\d{3,}(?:\s*[, ]\s*"
                r"(?:lon(?:gitude)?|lng)?\s*[:=]?\s*"
                r"-?\d{1,3}\.\d{3,})?",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b-?\d{1,2}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}\b",
                "[redacted]", value)
            # Private/link-local IPv6 (fe80::/10, fc00::/7,
            # ::1) beside the IPv4 private ranges below.
            value = re.sub(
                r"\b(?:fe[89ab][0-9a-f]|f[cd][0-9a-f]{2})"
                r"(?::[0-9a-f]{0,4}){2,}\b"
                r"|(?<![0-9a-f:])::1\b",
                "[redacted]", value, flags=re.IGNORECASE)
            # PEM private-key blocks, header included.
            value = re.sub(
                r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?"
                r"(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
                "[redacted]", value, flags=re.DOTALL)
            # Next PII shapes (crazy217): labelled IBAN/
            # SWIFT, Indian vehicle plate, spaced pin-code
            # label, ssh public-key blob, global IPv6 with
            # compression, and lives-at/home address labels.
            value = re.sub(
                r"\b(?:iban|swift|bic)\b\s*[:=]?\s*"
                r"[A-Z0-9][A-Z0-9 ]{5,40}",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}"
                r"(?:[ ]?[A-Z0-9]{1,3})?\b",
                "[redacted]", value)
            value = re.sub(
                r"\b[A-Z]{2}\d{1,2}[A-Z]{1,3}\d{4}\b",
                "[redacted]", value)
            value = re.sub(
                r"\bpin\s*code\b\s*[:=]?\s*\d{6}\b",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\bssh-(?:rsa|ed25519|dss|ecdsa[^\s]*)\s+"
                r"[A-Za-z0-9+/=]{20,}",
                "[redacted]", value)
            value = re.sub(
                r"\b[0-9a-f]{1,4}(?::[0-9a-f]{0,4})*::"
                r"[0-9a-f]{0,4}(?::[0-9a-f]{1,4})*\b",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:lives at|residing at)\s+[^\n]*"
                r"|\bhome\s*:\s*(?=[^\n]*\d)[^\n]*",
                "[redacted]", value, flags=re.IGNORECASE)
            # Next PII shapes (crazy291): labelled Indian
            # id/account/pass shapes. The value must carry
            # a digit, so gate-pass-office / customer-id-
            # field / folio-size neighbours stay; family
            # names redact unless a form word follows.
            value = re.sub(
                r"\b(?:gstin|tan|folio|insurance\s+claim|"
                r"patient\s+id|hospital\s+id|"
                r"admission\s+(?:no|number)|hall\s+ticket|"
                r"visa\s+(?:no|number)|micr|customer\s+id|"
                r"cif|loan\s+account|gate\s+pass|"
                r"visitor\s+pass|(?:flight\s+|train\s+)?pnr|"
                r"seat\s+(?:no|number))"
                r"\b\s*[:=]?\s*"
                r"[A-Za-z0-9]*\d[A-Za-z0-9/\-]*",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:cibil|salary\s+account)\b\s*[:=]?\s*"
                r"(?:rs\.?|inr|\$)?\s*\d[\d,]*\b"
                r"|\bpassport\s+expiry\b\s*[:=]?\s*"
                r"\d{4}[-/]\d{1,2}[-/]\d{1,2}\b"
                r"|\b(?:aadhaar|aadhar|pan)\s+last\s+"
                r"(?:four|4)\b\s*[:=]?\s*[A-Za-z0-9]{4}\b",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:mother|father|spouse|nominee)"
                r"(?:'s)?\s+name\b\s*[:=]?\s+"
                r"(?!(?:field|form|blank|required|is|was)\b)"
                r"[A-Za-z][A-Za-z\-]*"
                r"(?:\s+[A-Z][a-z]+)?",
                "[redacted]", value, flags=re.IGNORECASE)
            # Next PII shapes (crazy237): flat/house/plot
            # address heads, landline grouping, hyphenated
            # vehicle plate, labelled serial/VIN/device/
            # EIN/routing/zip/balance/salary, and crypto
            # wallet addresses. Labels or address context
            # are what make the value PII, so bare room/
            # version/test numbers stay.
            value = re.sub(
                r"\b(?:flat|house|plot|bungalow)\s*"
                r"(?:no\.?|number)?\s*[:#]?\s*"
                r"[0-9]+[A-Za-z]?\b[^ \n]*"
                r"(?:\s*,\s*[^,\n]*){0,2}",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b0\d{2,4}[\s-]\d{3,4}[\s-]\d{4}\b",
                "[redacted]", value)
            value = re.sub(
                r"\b[A-Z]{2}-\d{1,2}-[A-Z]{1,3}-\d{4}\b",
                "[redacted]", value)
            value = re.sub(
                r"\b(?:vin|"
                r"device\s*id|ein|routing(?:\s*number)?|"
                r"zip(?:\s*code)?)\b"
                r"\s*[:=]?\s*(?:rs\.?|inr|\$)?\s*"
                r"[A-Za-z0-9][A-Za-z0-9,\-]{2,}",
                "[redacted]", value, flags=re.IGNORECASE)
            # Serial/balance/salary values must carry a
            # digit (crazy326): serial-number-sticker and
            # balance-enquiry/offer neighbours stay.
            value = re.sub(
                r"\b(?:serial(?:\s*(?:no|number|#))?|"
                r"balance|salary)\b"
                r"\s*[:=]?\s*(?:rs\.?|inr|\$)?\s*"
                r"[A-Za-z0-9]*\d[A-Za-z0-9,\-]*",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b0x[0-9a-fA-F]{40}\b"
                r"|\bbc1[ac-hj-np-z02-9]{25,60}\b",
                "[redacted]", value)
            # Next PII shapes (crazy253): labelled licence/
            # employee/student ids, credit score, access
            # codes, plus-code location, Devanagari-digit
            # phone, card expiry, rent/emi/loan amounts,
            # home-wifi value and labelled health facts.
            # Labels are what make these PII; bare game
            # score / door / rent-due neighbours stay.
            value = re.sub(
                r"\b(?:licence|license|driving\s+licence|"
                r"employee(?:\s+id)?(?!\s+code\b)|student\s+id|"
                r"credit\s+score|door\s+code|garage\s+code|"
                r"safe\s+code|locker\s+combination|"
                r"plus\s+code|card\s+expiry|expiry\s+date|"
                r"diagnosis)\b\s*[:=]?\s*"
                r"(?:rs\.?|inr|\$)?\s*"
                r"[A-Za-z0-9][A-Za-z0-9,+/\-]*"
                r"(?:\s+\d[\d,\-]*)?",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:rent|emi|loan\s+amount)\b\s*[:=]?\s*"
                r"(?:rs\.?|inr|\$)?\s*\d[\d,]*\b",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:home\s+wifi|wifi)\b\s*[:=]?\s+"
                r"(?![\w-]*\b(?:connected|on|off|signal)\b)"
                r"[A-Za-z0-9][A-Za-z0-9_.\-]{3,}",
                "[redacted]", value, flags=re.IGNORECASE)
            # Next PII shapes (crazy271): labelled UAN/
            # chassis/policy/booking/PF/ration/frequent-
            # flyer ids, ctc/credit-limit amounts, maiden
            # name and labelled health values. Labels make
            # these PII; allergy-free / prescription-ready
            # neighbours stay.
            value = re.sub(
                r"\b(?:uan|chassis(?:\s*(?:no|number))?|"
                r"policy\s*(?:no|number)|"
                r"booking\s*(?:reference|ref|id)|"
                r"pf\s*account|ration\s*card|"
                r"frequent\s*flyer|ctc|credit\s*limit|"
                r"(?:mother'?s?\s+)?maiden\s+name|"
                r"blood\s+pressure|sugar\s+level|hba1c)"
                r"\b\s*[:=]?\s*(?:rs\.?|inr|\$)?\s*"
                r"[A-Za-z0-9][A-Za-z0-9,/\-]*"
                r"(?:\s+\d[\d,\-]*)?",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:allergy|prescription)\b\s*[:=]?\s+"
                r"(?!(?:free|ready|refill)\b)"
                r"[A-Za-z][A-Za-z\-]*(?:\s+\d+\s*mg)?",
                "[redacted]", value, flags=re.IGNORECASE)
            # Next PII shapes (crazy308): labelled work/
            # exam/travel/health/finance/utility ids and
            # amounts. Values must carry a digit (or a
            # date / named result), so field/office/chart/
            # calculator neighbours stay; blood group only
            # redacts a blood-type value, not a camp.
            value = re.sub(
                r"\bblood\s+group\b\s*[:=]?\s*"
                r"(?:AB|A|B|O)\s*(?:\+|-|positive|negative)"
                r"(?![A-Za-z])",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:epfo|employee\s+code|staff\s+id|"
                r"roll\s+(?:no|number)|exam\s+centre|"
                r"centre\s+code|school\s+code|"
                r"college\s+code|registration\s+"
                r"(?:no|number)|application\s+(?:no|number)|"
                r"form\s+(?:no|number)|ticket\s+"
                r"(?:no|number)|flight\s+seat|"
                r"boarding\s+pass|engine\s+(?:no|number)|"
                r"trading\s+account|client\s+code|"
                r"broker\s+id|survey\s+(?:no|number)|"
                r"gat\s+(?:no|number)|"
                r"electricity\s+consumer|meter\s+"
                r"(?:no|number)|gas\s+consumer|"
                r"water\s+connection|broadband\s+account|"
                r"signature\s+image|thumb\s+impression|"
                r"fingerprint|face\s+id)\b\s*[:=]?\s*"
                r"[A-Za-z0-9]*\d[A-Za-z0-9/.\-]*",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:gratuity|pension|bonus|increment|"
                r"notice\s+period|credit\s+card\s+limit|"
                r"interest\s+rate|cholesterol|"
                r"thyroid\s+tsh|vitamin\s+d|bmi)\b"
                r"\s*[:=]?\s*(?:rs\.?|inr|\$)?\s*"
                r"\d[\d,.]*\s*(?:percent|%|days?)?\b"
                r"|\bappraisal\s+rating\b\s*[:=]?\s*\d"
                r"(?:\.\d+)?\b"
                r"|\bweight\b\s*[:=]?\s*(?!limit\b)"
                r"\d[\d.]*\s*(?:kg|kgs|lb|lbs)\b"
                r"|\bheight\b\s*[:=]?\s*\d[\d.]*\s*"
                r"(?:cm|ft|feet|in|inch|inches)\b",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:joining\s+date|date\s+of\s+joining|"
                r"relieving\s+date|visa\s+expiry|"
                r"passport\s+issue|anniversary|"
                r"wedding\s+date)\b\s*[:=]?\s*"
                r"\d{4}[-/]\d{1,2}[-/]\d{1,2}\b",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:medical\s+history|surgery|"
                r"vaccination|mental\s+health)\b\s*[:=]?\s+"
                r"(?!(?:ward|office|field|form|ready|"
                r"camp|sign)\b)[A-Za-z][A-Za-z\-]*"
                r"|\b(?:covid\s+report|pregnancy\s+test)\b"
                r"\s*[:=]?\s*(?:positive|negative)\b"
                r"|\bsociety\s+name\b\s*[:=]?\s+"
                r"(?!(?:field|form|blank|required)\b)"
                r"[A-Z][A-Za-z\-]*(?:\s+[A-Z][a-z]+)+",
                "[redacted]", value, flags=re.IGNORECASE)
            # Next PII shapes (crazy326): labelled order/
            # invoice/transaction/complaint/case/fir/
            # enrollment/library/membership/dth/lpg/admit/
            # property-tax ids and outstanding/emi/reward/
            # cashback amounts. Values must carry a digit,
            # so field/chart/hearing/board/map/offer/
            # office neighbours stay.
            value = re.sub(
                r"\b(?:order\s+id|invoice\s+"
                r"(?:no|number)|utr|transaction\s+id|"
                r"complaint\s+id|case\s+(?:no|number)|"
                r"fir\s+(?:no|number)|enrollment\s+"
                r"(?:no|number)|library\s+card|"
                r"membership\s+id|dth\s+id|lpg\s+id|"
                r"admit\s+card|property\s+tax\s+id)\b"
                r"\s*[:=]?\s*"
                r"[A-Za-z0-9]*\d[A-Za-z0-9/.\-]*",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:outstanding\s+amount|emi\s+amount|"
                r"reward\s+points|cashback)\b"
                r"\s*[:=]?\s*(?:rs\.?|inr|\$)?\s*"
                r"\d[\d,.]*\b",
                "[redacted]", value, flags=re.IGNORECASE)
            # Next PII shapes (crazy344): labelled
            # udyam/fastag/metro/hotel/fee-receipt/
            # insurance/demat/provident/esic/ration-shop/
            # kisan ids and scholarship/premium amounts.
            # Values must carry a digit, so field/office/
            # counter/chart/board neighbours stay.
            value = re.sub(
                r"\b(?:udyam|fastag\s+id|metro\s+card|"
                r"hotel\s+booking|fee\s+receipt|"
                r"insurance\s+policy|demat\s+account|"
                r"provident\s+fund|esic\s+(?:no|number)|"
                r"ration\s+shop|kisan\s+credit)\b"
                r"\s*[:=]?\s*"
                r"[A-Za-z0-9\-]*\d[A-Za-z0-9/.\-]*",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:scholarship\s+amount|"
                r"premium\s+amount)\b"
                r"\s*[:=]?\s*(?:rs\.?|inr|\$)?\s*"
                r"\d[\d,.]*\b"
                r"|\btrain\s+seat\b\s*[:=]?\s*"
                r"[A-Za-z]\d+\s+\d+\b",
                "[redacted]", value, flags=re.IGNORECASE)
            value = re.sub(
                r"\b(?:medical\s+condition)\b\s*[:=]?\s+"
                r"(?!(?:field|form|blank|office)\b)"
                r"[A-Za-z][A-Za-z\-]*"
                r"|\bschool\s+name\b\s*[:=]?\s+"
                r"(?!(?:field|form|blank|required)\b)"
                r"[A-Z][A-Za-z\-]*(?:\s+[A-Z][a-z]+)+",
                "[redacted]", value, flags=re.IGNORECASE)
            # Devanagari-digit Indian mobile.
            value = re.sub(
                r"(?:\+?९१[\s-]?)?[६-९][०-९]{9}\b",
                "[redacted]", value)
            # Bare plus-code shape (8FW4V75V+8F).
            value = re.sub(
                r"\b[23456789CFGHJMPQRVWX]{4,8}\+"
                r"[23456789CFGHJMPQRVWX]{2,3}\b",
                "[redacted]", value)
            # Private-range IP and MAC shapes.
            value = re.sub(
                r"\b(?:192\.168|10\.\d{1,3}|172\."
                r"(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b",
                "[redacted]", value)
            return re.sub(
                r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b",
                "[redacted]", value)

        def _redact(value):
            return redact(_pii(value))

        argv = [_redact(a[:5000])[:500] for a in self.argv[:256]
                if isinstance(a, str)] \
            if isinstance(self.argv, (list, tuple)) else []
        def _text(value, cap):
            # Every serialised text field is redacted, stdout
            # included: a labelled secret in command output
            # must not ride into panel/log serialisation.
            # redact() is superlinear on glued text, so large
            # output is redacted in windows around secret-shaped
            # triggers instead of whole (a 200k glued blob must
            # not hang serialisation); trigger-dense output
            # falls back to a bounded redacted prefix.
            if not isinstance(value, str):
                return ""
            text = value[:cap]
            if len(text) <= 4000:
                return _redact(text)
            trigger = re.compile(
                r"(password|passwd|passcode|secret|token|"
                r"api[_ -]?key|bearer|otp|cvv|credential|"
                r"authorization|cookie|session|private[_ -]?key|"
                r"aadhaar|passport|BEGIN [A-Z ]*PRIVATE|"
                r"sk-[A-Za-z0-9]|ghp_|glpat-|hf_|npm_|xox[baprs]-|"
                r"AIza|ya29\.|whsec_|rk_live_|eyJ[A-Za-z0-9_-]{10,}|"
                r"AKIA|://[^/@\s]+:[^/@\s]+@|"
                r"\b(?:pin|dob|pan|phone|mobile|upi|ifsc|"
                r"address)\b|\d{10,}|[A-Z]{5}\d{4}[A-Z]|"
                # Bounded local part: unbounded, this
                # trigger scan itself backtracks
                # quadratically over glued output.
                r"[\w.+-]{1,64}@[\w-]{1,63}|"
                r"\d{4}[\s-]\d{4}[\s-]\d{4})",
                re.IGNORECASE)
            spans = []
            for match in trigger.finditer(text):
                start = max(0, match.start() - 100)
                end = min(len(text), match.start() + 1000)
                if spans and start <= spans[-1][1]:
                    spans[-1] = (spans[-1][0],
                                 max(spans[-1][1], end))
                else:
                    spans.append((start, end))
                if sum(b - a for a, b in spans) > 20000:
                    return _redact(text[:4000]) + \
                        "\n[output withheld: secret-shaped]"
            if not spans:
                return _pii(text)
            out, pos = [], 0
            for start, end in spans:
                if end < len(text) and not text[end].isspace() \
                        and not text[end - 1].isspace():
                    # The window cuts through a glued token: the
                    # continuation may be the tail of the very
                    # secret being redacted. Withhold a bounded
                    # secret-value run (4k) past the window, then
                    # resume: benign glued tails survive, secret
                    # tails up to the bound never emit.
                    out.append(text[pos:start])
                    out.append(redact(text[start:end]))
                    j = end
                    while j < len(text) and j < end + 4096 \
                            and not text[j].isspace():
                        j += 1
                    out.append("[withheld]")
                    pos = j
                    continue
                out.append(text[pos:start])
                out.append(redact(text[start:end]))
                pos = end
            out.append(text[pos:])
            return _pii("".join(out))
        return {
            "argv": argv,
            "ok": ok,
            "returncode": rc,
            "stdout": _text(self.stdout, 200000),
            "stderr": _text(self.stderr, 200000),
            "duration_s": float(duration),
            "timed_out": timed_out,
            # Strict-bool pinned: the serialisation caps are
            # display bounds, not a truncation verdict.
            "truncated": self.truncated is True,
            "classification": classification,
            "category": _text(self.category, 100),
            "detail": _text(self.detail, 2000),
            "cwd": _text(self.cwd, 4096),
        }


def _prog(argv0: str) -> str:
    # Split on both separators: host Path.name keeps a foreign
    # spelling whole (D:\\Windows\\echo.exe on POSIX), which
    # would misname the program on either host.
    name = str(argv0).replace("\\", "/").rstrip("/") \
        .rsplit("/", 1)[-1].lower()
    for suffix in (".exe", ".bat", ".cmd", ".ps1"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
    return name


def _is_long_abbrev(arg: str, options) -> bool:
    """True when arg's long-option name is an unambiguous-style
    abbreviation of a dangerous option (GNU/curl/pip-style
    parsers accept --pref for --prefix, --out for --output):
    the abbreviation is that option, not a benign unknown."""
    if not arg.startswith("--") or len(arg) < 5:
        return False
    name = arg[2:].split("=", 1)[0]
    if len(name) < 3:
        return False
    return any(opt.startswith(name) for opt in options)


def _has_ads(value: str) -> bool:
    """Windows alternate-data-stream spelling (file.txt:stream).

    A drive prefix (C:) and a URL scheme are not ADS; every
    other colon inside a path segment is.  Callers apply this
    only to path operands, never to patterns/git refs.
    """
    if not isinstance(value, str) or "://" in value:
        return False
    for segment in value.replace("\\", "/").split("/"):
        if ":" not in segment:
            continue
        if re.fullmatch(r"[A-Za-z]:", segment):
            continue
        return True
    return False


# Characters a backslash can escape in a typed Windows command
# outside quotes: the quote/grouping and shell-metachar shapes.
# A backslash before anything else stays a literal path
# separator (C:\Users), which is why shlex(posix=True) cannot
# tokenise Windows paths and shlex(posix=False) kept the quotes.
_WIN_ESCAPABLE = "'\";|&>< \t"


def _split_windows_argv(text: str) -> List[str]:
    """Typed-command tokenising for Windows.

    ``shlex.split(posix=False)`` keeps the quote characters in
    argv, so every quoted argument on Windows arrived wrapped in
    literal quotes.  The typed JARVIS terminal is one syntax on
    both platforms (no shell ever runs): whitespace delimits
    outside quotes, double quotes group with the MSVC rule (a
    backslash run before a double quote halves, an odd run
    leaves one literal quote), and single quotes group exactly
    as on POSIX -- a single-quoted metacharacter ('a; b',
    'fix a > b') is argv data on Windows too, never chaining.
    Inside single quotes everything is literal; inside double
    quotes a single quote is literal (an apostrophe path typed
    with double quotes stays whole).  Outside quotes a backslash
    escapes only a quote/metacharacter/space (an escaped
    semicolon is data, an escaped quote is a literal quote);
    before anything else it is a literal path separator.  An unterminated quote of either kind is
    refused rather than guessed at.
    """
    argv: List[str] = []
    cur: List[str] = []
    started = False
    in_single = in_double = False
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if in_single:
            if ch == "'":
                in_single = False
            else:
                cur.append(ch)
            i += 1
            continue
        if ch == "\\":
            j = i
            while j < n and text[j] == "\\":
                j += 1
            run = j - i
            nxt = text[j] if j < n else ""
            if nxt == '"':
                cur.append("\\" * (run // 2))
                started = True
                if run % 2:
                    cur.append('"')
                else:
                    in_double = not in_double
                i = j + 1
            elif nxt and nxt in _WIN_ESCAPABLE \
                    and not in_double:
                cur.append("\\" * (run // 2))
                started = True
                if run % 2:
                    cur.append(nxt)
                    i = j + 1
                else:
                    # Even run: literal backslashes, and the
                    # next character keeps its own meaning
                    # (a\\;b still chains, a\\'b' still groups).
                    i = j
            else:
                cur.append("\\" * run)
                started = True
                i = j
        elif ch == "'" and not in_double:
            in_single = True
            started = True
            i += 1
        elif ch == '"':
            in_double = not in_double
            started = True
            i += 1
        elif ch in " \t" and not in_double:
            if started:
                argv.append("".join(cur))
                cur, started = [], False
            i += 1
        else:
            cur.append(ch)
            started = True
            i += 1
    if in_single or in_double:
        raise ValueError("unterminated quote in command")
    if started:
        argv.append("".join(cur))
    return argv


def _unquoted_redirect(text: str, windows: bool,
                       chars: str = "><") -> bool:
    """True when a metachar sits outside quotes in a typed
    command (redirects by default; chaining ;|& on request --
    attached spellings like "echo a;b" are chaining too,
    crazy184, while quoted ones are data).

    Both platforms: single quotes are literal, a double-quoted
    span groups, and a backslash-escaped metacharacter outside
    quotes is data. Windows additionally keeps backslashes
    before ordinary characters as path separators, and a
    backslash run before a quote halves (odd run = literal
    quote), matching _split_windows_argv.  Only the unquoted,
    unescaped shape refuses; quoting never weakens that.
    """
    in_single = in_double = False
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if windows:
            if in_single:
                if ch == "'":
                    in_single = False
                i += 1
                continue
            if ch == "\\":
                j = i
                while j < n and text[j] == "\\":
                    j += 1
                nxt = text[j] if j < n else ""
                if nxt == '"' and (j - i) % 2 == 0:
                    in_double = not in_double
                    i = j + 1
                    continue
                if nxt and nxt in _WIN_ESCAPABLE \
                        and not in_double and (j - i) % 2:
                    i = j + 1  # escaped character is data
                    continue
                i = j
                continue
            if ch == "'" and not in_double:
                in_single = True
            elif ch == '"':
                in_double = not in_double
            elif ch in chars and not in_double:
                return True
            i += 1
            continue
        if in_single:
            if ch == "'":
                in_single = False
        elif ch == "\\":
            i += 1  # escaped character is data
        elif ch == "'" and not in_double:
            in_single = True
        elif ch == '"':
            in_double = not in_double
        elif ch in chars and not in_double:
            return True
        i += 1
    return False


def _quoted_contents(text: str, windows: bool) -> List[str]:
    """Exact contents of each quoted span in a typed command.

    A metacharacter token that was quoted ("grep '>' f") is
    argv data, not a shell operator (crazy166); the tokeniser
    drops the quotes, so the quoted spellings are recovered
    here and matched by count -- an unquoted twin beside a
    quoted one ("echo > '>'") still refuses. Single quotes
    group on both platforms; an escaped quote outside a span
    starts no span, and the other quote kind inside a span is
    literal content."""
    contents = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            j = i
            while j < n and text[j] == "\\":
                j += 1
            nxt = text[j] if j < n else ""
            if windows:
                # Odd run before an escapable character: that
                # character is literal data, not a quote span.
                # Even run: backslashes are data and the next
                # character is judged on its own.
                i = j + 1 if nxt and nxt in _WIN_ESCAPABLE \
                    and (j - i) % 2 else j
            else:
                i += 2
            continue
        if ch in ("\"", "'"):
            quote = ch
            i += 1
            buf = []
            while i < n and text[i] != quote:
                if quote == '"' and text[i] == "\\" \
                        and i + 1 < n:
                    if windows:
                        # MSVC rule inside the span too: a
                        # backslash run before the closing
                        # quote halves (odd run = one literal
                        # quote, span continues); before
                        # anything else backslashes are path
                        # separators and stay in the content.
                        j = i
                        while j < n and text[j] == "\\":
                            j += 1
                        if j < n and text[j] == '"':
                            buf.append("\\" * ((j - i) // 2))
                            if (j - i) % 2:
                                buf.append('"')
                                i = j + 1
                                continue
                            i = j
                            break
                        buf.append(text[i:j])
                        i = j
                        continue
                    if text[i + 1] in '"\\$`':
                        buf.append(text[i + 1])
                        i += 2
                        continue
                buf.append(text[i])
                i += 1
            contents.append("".join(buf))
            i += 1
            continue
        i += 1
    return contents


def parse_command_string(text: str, *,
                         windows: Optional[bool] = None) -> List[str]:
    """Tokenise a typed command; refuse shell chaining/injection."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty command")
    if len(text) > 8192:
        raise ValueError("command too long")
    if windows is not None and not isinstance(windows, bool):
        raise ValueError("windows flag must be a bool")
    if any((ord(c) < 32 and c != "\t") or ord(c) == 127
           or 0xD800 <= ord(c) <= 0xDFFF for c in text):
        raise ValueError("command has control characters")
    if any(tok in text for tok in ("\n", "\r", "`", "$(", "${")):
        raise ValueError(
            "command chaining/substitution refused: run one "
            "allowlisted command at a time")
    if windows is None:
        windows = os.name == "nt"
    try:
        argv = (_split_windows_argv(text) if windows
                else shlex.split(text, posix=True))
    except ValueError as exc:
        raise ValueError(
            "unparseable command: " + _exc_note(exc)) from exc
    # Redirection is a shell shape only outside quotes: a quoted
    # "fix a > b" commit message is inert argv data (no shell
    # ever runs), while an unquoted >/< anywhere -- attached or
    # standalone -- is refused exactly as before.
    if _unquoted_redirect(text, windows):
        raise ValueError(
            "shell redirection refused: no chaining, piping or "
            "redirection through JARVIS terminal")
    if _unquoted_redirect(text, windows, chars=";|&"):
        raise ValueError(
            "shell chaining refused: no chaining, piping or "
            "redirection through JARVIS terminal")
    _quoted = _quoted_contents(text, windows)
    for tok in argv:
        if tok in _CHAIN_TOKENS \
                or tok.endswith((";", "&")) and tok not in ("&",):
            if tok in _quoted:
                # This occurrence was quoted data; consume one
                # quoted spelling so an unquoted twin refuses.
                _quoted.remove(tok)
                continue
            raise ValueError(
                f"shell metacharacter {tok!r} refused: no chaining, "
                "piping or redirection through JARVIS terminal")
    if argv and _prog(argv[0]) in ("sudo", "runas", "su", "doas"):
        raise ValueError("elevation is a human lane, never automated")
    if len(argv) > 256 or any(len(a) > 8192 for a in argv):
        raise ValueError("command argv too large")
    return argv


class TerminalRunner:
    """One runner per workspace root; thread-safe, bounded."""

    def __init__(self, root: Path, *, max_concurrent: int = 4,
                 default_timeout_s: float = 60.0,
                 max_output_chars: int = 20000,
                 kill_check: Optional[Callable[[], bool]] = None,
                 audit: Optional[Callable[[dict], None]] = None,
                 popen_factory: Optional[Callable] = None,
                 platform_name: Optional[str] = None,
                 environ: Optional[dict] = None,
                 protected_roots=None) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        # Corrupt default timeout falls back to a bounded
        # default; an explicit bad timeout at run() refuses.
        self.default_timeout_s = (
            float(default_timeout_s)
            if isinstance(default_timeout_s, (int, float))
            and not isinstance(default_timeout_s, bool)
            and 0 < default_timeout_s <= 3600
            and (not isinstance(default_timeout_s, float)
                 or math.isfinite(default_timeout_s))
            else 60.0)

        def _bounded_int(value, default, low, high):
            if isinstance(value, bool):
                return default
            try:
                number = int(value)
            except (TypeError, ValueError, OverflowError):
                return default
            return max(low, min(high, number))

        # Corrupt/huge bounds must not unbound RAM or process
        # fan-out; cap<=0 also broke _cap (text[-0:] is the
        # whole string, so a "0 cap" returned everything).
        self.max_output_chars = _bounded_int(
            max_output_chars, 20000, 100, 200000)
        self.kill_check = kill_check or (lambda: False)
        self.audit = audit
        self._popen = popen_factory or subprocess.Popen
        self._sem = threading.BoundedSemaphore(
            _bounded_int(max_concurrent, 4, 1, 16))
        # Target platform for argv0 trust: defaults to the host;
        # injectable so Windows behaviour is provable on POSIX
        # and vice versa without host-path mangling.
        self.platform_name = _norm_platform(platform_name)
        self._environ = dict(os.environ if environ is None
                             else environ)
        # Protected roots (crazy116 mechanism, crazy119
        # wiring): canonical folders where destructive git
        # (checkout/switch/restore/reset/clean/stash/
        # branch-delete) and file writes are refused outright,
        # even approved -- approval is not a licence to discard
        # the canonical working tree. The running install
        # folder is always included (derived from runtime
        # location, never hard-coded); profile/panel/executor
        # callers pass terminal.protected_roots via this
        # argument, and JARVIS_PROTECTED_ROOTS (pathsep list)
        # adds env roots. Reads stay safe_read. Raw shapes are
        # kept beside resolved paths so Windows spellings judge
        # case-insensitively on any host.
        from friday.protected_roots import collect_protected_roots
        _extra = [p for p in protected_roots
                  if isinstance(p, (str, Path)) and str(p)] \
            if isinstance(protected_roots, (list, tuple)) else []
        self._protected_shapes = [str(p) for p in _extra]
        self.protected_roots = collect_protected_roots(
            environ=self._environ, extra=_extra)
        self.history: List[dict] = []
        self._history_lock = threading.Lock()
        # Classify base (crazy184): operands resolve from the
        # cwd the command will run in, not always the root --
        # approval judged root/job.py while cwd=sub executed
        # sub/job.py. Thread-local so concurrent classify/run
        # calls never share a base.
        self._classify_local = threading.local()
        self.last_audit_error = ""
        self.last_confine_error = ""
        self.last_processes_error = ""
        self.last_kill_error = ""
        self.last_classify_error = ""

    # -- classification -------------------------------------------------
    def _base(self) -> Path:
        base = getattr(self._classify_local, "base", None)
        return base if isinstance(base, Path) else self.root

    def _abs_base(self, value) -> Path:
        p = Path(str(value).replace("\\", "/"))
        return p if p.is_absolute() else self._base() / p

    def classify(self, argv: Sequence[str],
                 cwd: Optional[str] = None) -> Classification:
        """Classify argv as it will run from cwd (default root).

        Relative operands, script identity and protected-root
        destinations are judged from that cwd (crazy184); a
        cwd escaping the root refuses here exactly as run()
        refuses it, so preview/approval never judge a
        different command than the one that executes."""
        if cwd is None:
            return self._classify(argv)
        try:
            base = self._confine_cwd(cwd)
        except (ValueError, TypeError, OSError) as exc:
            return Classification(REFUSED, "cwd", _exc_note(exc))
        prev = getattr(self._classify_local, "base", None)
        self._classify_local.base = base
        try:
            return self._classify(argv)
        finally:
            self._classify_local.base = prev

    def _classify(self, argv: Sequence[str]) -> Classification:
        if isinstance(argv, (str, bytes)) or not isinstance(
                argv, (list, tuple)) or not argv or any(
                not isinstance(a, str) or not a for a in argv):
            return Classification(REFUSED, "invalid",
                                  "argv list of non-empty strings "
                                  "required")
        if len(argv) > 256 or any(len(a) > 8192 for a in argv) \
                or sum(len(a) for a in argv) > 65536:
            return Classification(REFUSED, "invalid",
                                  "argv too large")
        if any("\x00" in a for a in argv):
            return Classification(REFUSED, "invalid", "NUL in argv")
        prog = _prog(argv[0])
        args = list(argv[1:])
        # Shell operator tokens as argv elements: inert for this
        # runner (no shell), but classifying ["echo","hi",">",
        # "f.txt"] safe_read invites any lane that shell-joins
        # argv to write a file ungated.  Standalone/attached
        # redirection and chaining operators are refused here
        # exactly as parse_command_string refuses them in typed
        # form.  Metacharacters inside a larger argument (a git
        # commit message, a PowerShell script string, a grep
        # pattern) are data and keep their existing lanes.
        _pattern_positions = set()
        if prog in ("grep", "rg", "findstr"):
            _seen_pattern = False
            for _i, _a in enumerate(args):
                if _a in ("-e", "--regexp", "-f", "--file") \
                        and _i + 1 < len(args):
                    _pattern_positions.add(_i + 1)
                    _seen_pattern = True
                elif not _a.startswith("-") and not _seen_pattern:
                    _pattern_positions.add(_i)
                    _seen_pattern = True
        for _i, _a in enumerate(args):
            if _i in _pattern_positions:
                continue
            if _a in _CHAIN_TOKENS or re.fullmatch(
                    r"(?:\d*>>?|\d*<<?<?|&>>?)(?:\S+)?"
                    r"|\d*>&\d+|>&\d+", _a):
                return Classification(
                    REFUSED, "shell_metachar",
                    f"shell operator {_a!r} refused: no chaining, "
                    "piping or redirection through JARVIS "
                    "terminal")
        # argv0 trust: a path-like argv0 must resolve to the program
        # it claims to be; workspace scripts are code execution.
        if "/" in argv[0] or "\\" in argv[0]:
            plat = self.platform_name
            host = _norm_platform(sys.platform)
            raw0 = argv[0]
            cls = PureWindowsPath if plat == "win32" \
                else PurePosixPath
            _rooted = raw0.replace("\\", "/").startswith("/")
            if not _rooted and not cls(
                    raw0.replace("\\", "/")).is_absolute():
                raw0 = str(self.root).replace("\\", "/") \
                    + "/" + raw0.replace("\\", "/")
            norm = _pure_norm(raw0, plat)
            _in_sys = _in_system_dir(norm, plat, self._environ)
            _root_norm = _pure_norm(str(self.root), plat)
            _in_workspace = norm.lower() == _root_norm.lower() \
                or norm.lower().startswith(
                    _root_norm.lower().rstrip("/") + "/")
            if plat == host:
                # Same platform: resolve symlinks for the spoof
                # check; a differently-named binary outside
                # system dirs is a spoof, inside them it is the
                # OS's own aliasing (python3 -> python3.12).
                _p0 = Path(argv[0])
                _resolved = (_p0 if _p0.is_absolute()
                             else self._base() / _p0)
                try:
                    _real = _resolved.resolve()
                except Exception as exc:
                    # Unresolvable argv0 cannot prove it is
                    # the allowlisted program it claims.
                    return Classification(
                        APPROVAL, "argv0_unresolved",
                        f"argv0 {argv[0]!r} could not be "
                        f"resolved ({_exc_note(exc)}); "
                        "identity unproven")
                if (_real.exists() or _resolved.is_symlink()) and \
                        _prog(str(_real)) != prog and not _in_sys:
                    return Classification(
                        REFUSED, "argv0_spoof",
                        f"argv0 {argv[0]!r} resolves to "
                        f"{_real.name!r}, not the allowlisted "
                        "program it claims")
                _in_workspace = _in_workspace or \
                    self.root in _real.parents or \
                    _real.parent == self.root
            if _in_workspace:
                return Classification(
                    APPROVAL, "workspace_program",
                    "running a workspace program executes code")
            # A same-named binary outside the workspace/system
            # dirs (e.g. /tmp/evil/git, or /bin/echo on Windows
            # where /bin is not a system dir) is arbitrary code,
            # not the allowlisted program: approval, never
            # safe_read.  Existence is irrelevant -- only the
            # resolved location on the target platform is
            # trusted, never the claimed spelling
            # (/usr/bin/../tmp/git resolves outside).
            if not _in_sys:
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
            _parts = {part.casefold() for part in
                      Path(_val.replace("\\", "/")).parts}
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
                    "powershell-ise", "mshta",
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
                if any(a.startswith((
                        "--path", "--target", "--root", "--prefix"))
                        or _is_long_abbrev(a, (
                            "path", "target", "root", "prefix",
                            "outdated", "uptodate"))
                        or a in ("-g", "--global")
                        or ("=" in a and a.split("=", 1)[1].startswith(
                            ("/", "~", "../", "\\")))
                        for a in args):
                    return Classification(
                        APPROVAL, "package_path",
                        "pip path option can read outside the "
                        "workspace; needs approval")
                if any(a in ("--outdated", "--uptodate")
                       for a in args):
                    return Classification(
                        APPROVAL, "package_network",
                        "pip --outdated contacts a package index")
                return Classification(SAFE_READ, "package")
            if sub in _PKG_WRITE["pip"] and \
                    self._protected_flag_dest(args, (
                        "--target", "--prefix", "--root",
                        # pip download destination
                        # (crazy271) writes there too;
                        # -t is install --target (crazy291).
                        "-d", "--dest", "-t",
                        # pip wheel destination (crazy326).
                        "-w", "--wheel-dir",
                        "--destination-directory")):
                return Classification(
                    REFUSED, "protected_root",
                    "pip into a protected canonical root is "
                    "refused outright, even approved")
            if sub in _PKG_WRITE["pip"]:
                return Classification(APPROVAL, "package_install",
                                      "installing packages changes "
                                      "the machine")
            return Classification(REFUSED, "package",
                                  f"pip {sub} not allowlisted")
        if prog == "node" and args and (
                args[0] in ("--", "--trace-warnings",
                            "--no-warnings",
                            "--max-old-space-size")
                and len(args) > 1
                or args[0].startswith(
                    "--max-old-space-size=")
                or args[0].endswith((".js", ".mjs", ".cjs"))):
            return self._classify_script_file(
                prog, args, (".js", ".mjs", ".cjs"))
        if prog in _PKG_READ or prog in _PKG_WRITE:
            sub = args[0] if args else ""
            # Package/build write destinations inside a
            # protected root refuse however spelled
            # (crazy217: --prefix/--target/--target-dir into
            # canonical was merely approval).
            if sub in _PKG_WRITE.get(prog, set()) and \
                    self._protected_flag_dest(args, (
                        "--prefix", "--target", "--target-dir",
                        "--root", "--cwd", "--manifest-path",
                        "-C",
                        # Build output destinations
                        # (crazy253: dotnet build -o canonical
                        # was merely approval).
                        "-o", "--output", "--outdir",
                        # npm pack destination (crazy326).
                        "--pack-destination")):
                return Classification(
                    REFUSED, "protected_root",
                    f"{prog} {sub} into a protected canonical "
                    "root is refused outright, even approved")
            if any(a.startswith((
                    "--prefix", "--manifest-path", "--target",
                    "--root", "--cwd", "--path", "-C"))
                    or _is_long_abbrev(a, (
                        "prefix", "manifest-path", "target",
                        "root", "cwd", "path"))
                    or a in ("-g", "--global")
                    or ("=" in a and a.split("=", 1)[1].startswith(
                        ("/", "~", "../", "\\")))
                    for a in args):
                return Classification(
                    APPROVAL, "package_path",
                    f"{prog} path option can read outside the "
                    "workspace; needs approval")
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
            if prog == "ffprobe":
                return Classification(SAFE_READ, "media")
            if not args or (len(args) == 1 and args[0] in (
                    "-version", "-h", "-help", "-encoders",
                    "-decoders", "-formats", "-filters")):
                return Classification(SAFE_READ, "media")
            # Output into a protected canonical root refuses
            # like cp/archive into it (crazy166); the output
            # operand is the last non-flag argument.
            _outputs = [a for a in args
                        if not a.startswith("-")]
            if _outputs:
                _dest = Path(
                    _outputs[-1].replace("\\", "/"))
                _abs_dest = _dest if _dest.is_absolute() \
                    else self._base() / _dest
                if self._in_protected(_abs_dest):
                    return Classification(
                        REFUSED, "protected_root",
                        "ffmpeg into a protected canonical "
                        "root is refused outright, even "
                        "approved")
            return Classification(APPROVAL, "media_write",
                                  "ffmpeg writes output files")
        if prog in _SCANNERS:
            return self._classify_scanner(prog, args)
        if prog in ("powershell", "pwsh"):
            return self._classify_powershell(args)
        if prog in ("bash", "sh"):
            # A named script file is the preview-bound
            # approval lane like python/node (crazy217);
            # inline -c stays refused below.
            return self._classify_script_file(
                prog, args, (".sh", ".bash"))
        if prog in ("ruby", "perl", "php", "deno", "bun"):
            # php -f names the script file (crazy271),
            # like awk -f; php -r inline still refuses.
            _args = list(args)
            if prog == "php" and _args[:1] == ["-f"]:
                _args = _args[1:]
            return self._classify_script_file(
                prog, _args,
                (".rb", ".pl", ".php", ".ts", ".js", ".mjs"))
        # Next interpreters (crazy253) share the same
        # preview-bound lane; inline forms refuse inside.
        _interp253 = {
            "tsx": (".ts", ".js", ".mjs"),
            "ts-node": (".ts", ".js", ".mjs"),
            "lua": (".lua",), "rscript": (".r",),
            "julia": (".jl",), "swift": (".swift",),
            "dart": (".dart",), "elixir": (".exs", ".ex"),
            "groovy": (".groovy",), "java": (".java",),
        }
        if prog in _interp253:
            return self._classify_script_file(
                prog, args, _interp253[prog])
        # Next interpreters (crazy271) share the same
        # preview-bound lane; inline forms refuse inside
        # _classify_script_file. awk/sed/php name the
        # script after -f, sbcl after --script.
        _interp271 = {
            "awk": (".awk",), "gawk": (".awk",),
            "sed": (".sed",), "tclsh": (".tcl",),
            "wish": (".tcl",),
            "osascript": (".scpt", ".applescript"),
            "kotlin": (".kts", ".kt"),
            "scala": (".scala",), "clojure": (".clj",),
            "racket": (".rkt",), "guile": (".scm",),
            "sbcl": (".lisp",), "octave": (".m",),
        }
        if prog in _interp271:
            _args271 = list(args)
            if _args271[:1] in (["-f"], ["--script"]):
                _args271 = _args271[1:]
            return self._classify_script_file(
                prog, _args271, _interp271[prog])
        # Next interpreters (crazy291) share the same
        # preview-bound lane: shells name a script file
        # like bash/sh, raku its .raku, mawk/nawk the
        # awk -f shape. Inline -c/-e refuses inside.
        _interp291 = {
            "ksh": (".ksh", ".sh"), "zsh": (".zsh", ".sh"),
            "fish": (".fish",), "csh": (".csh", ".tcsh"),
            "tcsh": (".csh", ".tcsh"),
            "raku": (".raku",),
            "mawk": (".awk",), "nawk": (".awk",),
        }
        if prog in _interp291:
            _args291 = list(args)
            if prog in ("mawk", "nawk") and \
                    _args291[:1] == ["-f"]:
                _args291 = _args291[1:]
            return self._classify_script_file(
                prog, _args291, _interp291[prog])
        # Next interpreters (crazy308) share the same
        # preview-bound lane: POSIX-ish shells, elvish/
        # xonsh/nushell, runghc/janet/clj runners, jq/yq
        # -f filter files and mix/zig run <file>. Inline
        # -c/-e/filter forms refuse inside.
        _interp308 = {
            "dash": (".sh",), "ash": (".sh",),
            "mksh": (".ksh", ".sh"), "yash": (".sh",),
            "elvish": (".elv",), "xonsh": (".xsh",),
            "nu": (".nu",), "nushell": (".nu",),
            "runghc": (".hs",), "janet": (".janet",),
            "bb": (".clj",), "clj": (".clj",),
            "jq": (".jq",), "yq": (".yq",),
            "mix": (".exs", ".ex"), "zig": (".zig",),
        }
        if prog in _interp308:
            _args308 = list(args)
            if prog in ("jq", "yq") and \
                    _args308[:1] == ["-f"]:
                _args308 = _args308[1:]
            return self._classify_script_file(
                prog, _args308, _interp308[prog])
        # Next interpreters (crazy326) share the same
        # preview-bound lane: cmd/wscript/cscript name a
        # script file like pwsh -File, kotlinc after
        # -script, expect/crystal/nim their script.
        # Inline /c-echo/-e/eval forms refuse inside.
        _interp326 = {
            "wscript": (".vbs", ".js"),
            "cscript": (".vbs", ".js"),
            "kotlinc": (".kts", ".kt"),
            "expect": (".exp",),
            "crystal": (".cr",),
            "nim": (".nim",),
        }
        if prog in _interp326:
            _args326 = list(args)
            if prog == "kotlinc" and \
                    _args326[:1] == ["-script"]:
                _args326 = _args326[1:]
            return self._classify_script_file(
                prog, _args326, _interp326[prog])
        if prog == "cmd":
            _args326 = list(args)
            if _args326[:1] in (["/c"], ["/C"]):
                _args326 = _args326[1:]
            return self._classify_script_file(
                prog, _args326, (".bat", ".cmd"))
        # Next interpreters (crazy344) share the same
        # preview-bound lane: scheme/lisp dialects, hy/
        # fennel/wren/squirrel and math/text tools name
        # a script file. Inline -c/-e refuses inside.
        _interp344 = {
            "perl6": (".p6", ".raku"),
            "ccl": (".lisp",), "ecl": (".lisp",),
            "gosh": (".scm",), "chibi-scheme": (".scm",),
            "mit-scheme": (".scm",), "chez": (".ss", ".scm"),
            "hy": (".hy",), "fennel": (".fnl",),
            "wren": (".wren",), "squirrel": (".nut",),
            "newlisp": (".lsp",), "picolisp": (".l",),
            "m4": (".m4",), "bc": (".bc",), "dc": (".dc",),
            "gnuplot": (".gnu",), "maxima": (".mac",),
            "gap": (".g",), "sage": (".sage",),
            "scilab": (".sce",),
        }
        if prog in _interp344:
            return self._classify_script_file(
                prog, args, _interp344[prog])
        if prog in ("env", "command"):
            # A wrapper around a named interpreter+script
            # is that script's preview-bound lane; any
            # other wrapped program refuses (env rm).
            _rest326 = list(args)
            while _rest326 and re.fullmatch(
                    r"[A-Za-z_][A-Za-z0-9_]*=\S*",
                    _rest326[0]):
                _rest326 = _rest326[1:]
            if _rest326 and _prog(_rest326[0]) in (
                    "python", "python3", "py", "node",
                    "ruby", "perl", "php", "bash", "sh",
                    # Next wrapped interpreters (crazy344).
                    "hy", "fennel", "gosh", "raku", "lua",
                    "julia", "dart", "swift"):
                return self.classify(_rest326)
            return Classification(
                REFUSED, "script",
                f"{prog} wrapper around a non-script "
                "program refused")
        if prog == "go":
            if args[:1] == ["run"]:
                return self._classify_script_file(
                    prog, args, (".go",))
            return Classification(
                REFUSED, "script",
                "go forms other than run <file.go> refused")
        if prog in ("cmd",):
            return Classification(
                REFUSED, "shell",
                "no free-form shell: name the allowlisted command "
                "directly (or a PowerShell template)")
        if prog in ("ping", "ping6"):
            return self._classify_ping(args)
        if prog == "ps":
            return self._classify_ps(args)
        if prog in ("curl", "wget"):
            return self._classify_fetch(prog, args)
        if prog in ("pytest",):
            return Classification(APPROVAL, "test_run",
                                  "tests execute project code")
        if prog in _ENV_DUMP:
            return Classification(
                REFUSED, "env",
                "environment dump refused (may hold secrets)")
        if prog == "find":
            if any(a in ("-printf", "-fprintf", "-fprint",
                         "-fprint0", "-fls") for a in args):
                return Classification(
                    APPROVAL, "find",
                    "find -printf/-fprint formats/writes file "
                    "metadata implicitly; needs approval")
            if any(a in ("-exec", "-execdir", "-delete", "-fprintf",
                         "-fprint", "-fprint0", "-fls", "-ok",
                         "-okdir") for a in args):
                return Classification(
                    REFUSED, "find",
                    "find action flags execute/delete/write: refused")
            if any(a in ("-L", "-H") for a in args):
                return Classification(
                    APPROVAL, "find",
                    "find following symlinks can leave the "
                    "workspace; needs approval")
            # Paths can appear after the expression too
            # ("find -name x /etc"): every absolute/parent
            # operand anywhere is confined, not just leading
            # ones a flag-first spelling could hide behind.
            _paths = []
            for a in args:
                if a.startswith("-") or a in ("(", ")", "!"):
                    continue
                if a.startswith(("/", "\\", "../")) or a == ".." \
                        or re.match(r"^[A-Za-z]:[\\/]", a):
                    _paths.append(a)
                elif not _paths and a in (".", "./"):
                    _paths.append(a)
            # Leading relative paths before any flag.
            for a in args:
                if a.startswith("-") or a in ("(", ")", "!"):
                    break
                if a not in _paths:
                    _paths.append(a)
            bad = self._path_args_ok("find", _paths or ["."])
            if bad:
                return bad
            return Classification(SAFE_READ, "file_read")
        if prog in ("grep", "rg", "findstr"):
            return self._classify_search(prog, args)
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
        if prog == "ifconfig" and not (
                len(args) <= 1 and all(
                    a in ("-a", "-s", "--all")
                    or re.fullmatch(r"[A-Za-z0-9_.-]+", a)
                    for a in args)):
            return Classification(
                APPROVAL, "network_write",
                "ifconfig with address/state arguments changes "
                "network state")
        if prog in ("tasklist", "systeminfo") and any(
                a.lower() in ("/s", "/u", "/p")
                or a.lower().startswith(("/s:", "/u:", "/p:"))
                for a in args):
            return Classification(
                APPROVAL, "process_info",
                f"{prog} remote-system form contacts another "
                "machine with credentials; needs approval")
        if prog == "tasklist" and any(
                a.lower() in ("/v", "/svc", "/m") or
                a.lower().startswith(("/svc", "/m:"))
                for a in args):
            return Classification(
                APPROVAL, "process_info",
                "tasklist verbose/service/module forms can leak "
                "window titles and loaded modules")
        if prog == "where" and any(
                a.lower() == "/r" for a in args):
            return Classification(
                APPROVAL, "file_list",
                "where /r searches a directory tree implicitly")
        if prog == "whoami" and args:
            return Classification(
                APPROVAL, "system_info",
                "whoami with arguments lists groups/SIDs")
        if prog == "wc" and any(
                a.startswith("--files0-from") for a in args):
            return Classification(
                APPROVAL, "file_read",
                "wc --files0-from reads an implicit file list")
        if prog in _READ_UTILS or prog in _CONTENT_UTILS:
            if prog in ("ls", "dir", "du", "tree", "cat", "head",
                        "tail", "wc", "type", "less", "more",
                        "df"):
                bad = self._path_args_ok(prog, args)
                if bad:
                    return bad
            # Bounded, non-leaking forms only: pagers wait for a
            # human, tail --follow never ends, recursive listings
            # traverse without bound. Those are approval, never
            # safe_read; the plain forms stay autonomous.
            if prog in ("less", "more"):
                return Classification(
                    APPROVAL, "pager",
                    "interactive pager needs approval; use "
                    "head/tail/cat for a bounded read")
            if prog == "tail" and any(
                    a in ("-f", "-F", "--follow")
                    or a.startswith("--follow=")
                    or re.fullmatch(r"-[a-zA-Z]*[fF][a-zA-Z]*", a)
                    for a in args):
                return Classification(
                    APPROVAL, "file_read",
                    "tail --follow is unbounded; needs approval")
            if prog in ("head", "tail"):
                for i, a in enumerate(args):
                    value = None
                    if a in ("-n", "--lines", "-c", "--bytes") \
                            and i + 1 < len(args):
                        value = args[i + 1]
                    elif re.fullmatch(r"-\d+", a):
                        value = a[1:]
                    elif re.fullmatch(
                            r"(?:--lines|--bytes|-n|-c)=?-?\d+", a):
                        value = re.sub(
                            r"^(?:--lines|--bytes|-n|-c)=?", "", a)
                    elif re.fullmatch(r"-[nc]-?\d+", a):
                        value = a[2:]
                    if value is not None:
                        try:
                            if int(value) <= 0 or \
                                    int(value) > 100000:
                                return Classification(
                                    APPROVAL, "file_read",
                                    "head/tail count outside "
                                    "1..100000 needs approval "
                                    "(zero/negative semantics "
                                    "differ by platform)")
                        except ValueError:
                            return Classification(
                                APPROVAL, "file_read",
                                "unparseable head/tail count")
            if prog == "ls" and any(
                    a in ("-R", "--recursive")
                    or re.fullmatch(r"-[a-zA-Z]*R[a-zA-Z]*", a)
                    for a in args):
                return Classification(
                    APPROVAL, "file_list",
                    "recursive listing is unbounded; needs "
                    "approval")
            if prog == "dir" and any(
                    a.lower() == "/s" for a in args):
                return Classification(
                    APPROVAL, "file_list",
                    "recursive listing is unbounded; needs "
                    "approval")
            if prog == "tree":
                depth = None
                for i, a in enumerate(args):
                    if a == "-L" and i + 1 < len(args):
                        depth = args[i + 1]
                    elif a.startswith("-L") and a[2:].isdigit():
                        depth = a[2:]
                try:
                    bounded = depth is not None \
                        and 0 < int(depth) <= 3
                except ValueError:
                    bounded = False
                if not bounded:
                    return Classification(
                        APPROVAL, "file_list",
                        "tree without a small -L depth is an "
                        "unbounded recursive listing")
            if prog == "du" and not any(
                    a in ("-s", "--summarize")
                    or re.fullmatch(r"-[a-zA-Z]*s[a-zA-Z]*", a)
                    for a in args):
                return Classification(
                    APPROVAL, "file_list",
                    "du without -s traverses and lists every "
                    "directory; needs approval")
            return Classification(SAFE_READ, "file_read"
                                  if prog in _CONTENT_UTILS
                                  else "system_info")
        if prog in ("mkdir", "touch", "cp", "copy", "mv", "move",
                    "ren", "rename"):
            # Approval is not a licence to write anywhere: the
            # simple file ops stay inside the workspace root
            # whether they run as a real binary or the native
            # builtin lane.
            _operands = []
            _target_dir = None
            _args = list(args)
            _i = 0
            while _i < len(_args):
                arg = _args[_i]
                _i += 1
                if arg in ("-t", "--target-directory"):
                    # Separate-value target dir (crazy184):
                    # "cp -t canonical a.txt" wrote into the
                    # protected root because only the attached
                    # spelling was recognised as the destination.
                    if _i >= len(_args):
                        return Classification(
                            REFUSED, "invalid",
                            f"{arg} needs a directory argument")
                    value = _args[_i]
                    _i += 1
                    if _has_ads(value) or \
                            not self._confined(value):
                        return Classification(
                            REFUSED, "path_escape",
                            f"path outside workspace root "
                            f"refused: {value!r}")
                    _target_dir = value
                    continue
                if arg.startswith(("-", "/")) and \
                        re.fullmatch(r"[-/][a-zA-Z-]+(:.*)?", arg) \
                        and not re.fullmatch(r"-t.+", arg):
                    continue
                if arg.startswith("-") and "=" in arg:
                    # --target-directory=canonical writes there
                    # with or without a slash in the value
                    # (crazy184); other =values with a path
                    # spelling are confined the same way.
                    value = arg.split("=", 1)[1]
                    if arg.split("=", 1)[0] in (
                            "--target-directory",) or \
                            "/" in value or "\\" in value:
                        if _has_ads(value) or \
                                not self._confined(value):
                            return Classification(
                                REFUSED, "path_escape",
                                f"path outside workspace root "
                                f"refused: {value!r}")
                        if arg.split("=", 1)[0] == \
                                "--target-directory":
                            _target_dir = value
                    continue
                if re.fullmatch(r"-t.+", arg):
                    value = arg[2:]
                    if _has_ads(value) or not self._confined(value):
                        return Classification(
                            REFUSED, "path_escape",
                            f"path outside workspace root "
                            f"refused: {value!r}")
                    _target_dir = value
                    continue
                if _has_ads(arg):
                    return Classification(
                        REFUSED, "ads_path",
                        "alternate data stream paths refused")
                if _is_device_operand(arg):
                    return Classification(
                        REFUSED, "device_path",
                        f"reserved device name {arg!r} refused")
                if not self._confined(arg):
                    return Classification(
                        REFUSED, "path_escape",
                        f"path outside workspace root refused: "
                        f"{arg!r}")
                _operands.append(arg)
            # Protected canonical roots (crazy119): approval
            # cannot move/rename out of, copy into, or create
            # inside them. Copying OUT is a read and stays in
            # the approval lane.
            def _abs_op(value):
                _p = Path(str(value).replace("\\", "/"))
                return _p if _p.is_absolute() else self._base() / _p
            if prog in ("mkdir", "touch"):
                _bad = _operands
            elif prog in ("mv", "move", "ren", "rename"):
                _bad = _operands + (
                    [_target_dir] if _target_dir else [])
            else:  # cp/copy: destination only
                _bad = ([_target_dir] if _target_dir
                        else _operands[-1:])
            if any(self._in_protected(_abs_op(v)) for v in _bad):
                return Classification(
                    REFUSED, "protected_root",
                    f"{prog} in a protected canonical root is "
                    "refused outright, even approved")
            return Classification(APPROVAL, "file_write",
                                  "file changes need approval")
        if prog in ("tar", "zip", "unzip", "7z", "robocopy",
                    "xcopy"):
            return self._classify_archive(prog, args)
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

    def _classify_archive(self, prog: str,
                          args: List[str]) -> Classification:
        """Archive/copy-tree lane: approval, never a licence to
        read or write outside the workspace root (same rule as
        cp/mv). Every path operand and path-valued flag is
        confined; flags that execute a helper command are
        refused outright; wildcard operands are refused for
        tools that expand them themselves (one named operand
        must not become an implicit set incl. secret files),
        except robocopy file-spec patterns, which only select
        inside the already-confined source tree."""
        # Flags whose value is a separate path argument.
        _path_value_flags = {
            "tar": {"-C", "-f", "-T", "-X", "--file",
                    "--directory", "--files-from",
                    "--exclude-from", "--listed-incremental",
                    "--newer-mtime-file", "--volno-file"},
            "zip": {"-b", "--out", "--temp-path"},
            "unzip": {"-d"},
            "7z": set(),
            "robocopy": set(),
            "xcopy": set(),
        }[prog]
        # Attached path values: --file=X, -oX (7z), /LOG:X.
        _attached = {
            "tar": ("--file=", "--directory=", "--files-from=",
                    "--exclude-from=", "--listed-incremental="),
            "zip": ("--out=", "--temp-path="),
            "unzip": (),
            "7z": ("-o", "-w", "-i@", "-x@", "-sfx"),
            "robocopy": ("/log:", "/unilog:", "/job:", "/save:",
                         "/xd:", "/xf:", "/if:", "/lev:"),
            "xcopy": ("/exclude:",),
        }[prog]
        _exec_flags = ("--to-command", "--checkpoint-action",
                       "--use-compress-program", "--test-command",
                       "-TT")
        operands = []
        i = 0
        while i < len(args):
            arg = args[i]
            i += 1
            low = arg.lower()
            if any(low == f.lower()
                   or low.startswith(f.lower() + "=")
                   for f in _exec_flags) or (
                    prog == "tar" and (
                        arg == "-I" or re.fullmatch(
                            r"-[a-zA-Z]*I.+", arg))):
                return Classification(
                    REFUSED, "archive_exec",
                    "archive helper-command flags execute code; "
                    "refused")
            if arg in _path_value_flags:
                if i >= len(args):
                    return Classification(
                        REFUSED, "invalid",
                        f"{arg} needs a path argument")
                operands.append(args[i])
                i += 1
                continue
            matched = False
            for prefix in _attached:
                if low.startswith(prefix) and len(arg) > len(
                        prefix):
                    value = arg[len(prefix):]
                    if prefix not in ("/lev:",):
                        operands.append(value)
                    matched = True
                    break
            if matched:
                continue
            if prog == "tar" and re.fullmatch(
                    r"-[a-zA-Z]*[fCTX]", arg):
                # Cluster ending in a path-valued letter:
                # -czf archive, -xf archive -C dir.
                if i >= len(args):
                    return Classification(
                        REFUSED, "invalid",
                        f"{arg} needs a path argument")
                operands.append(args[i])
                i += 1
                continue
            if prog == "tar" and re.fullmatch(
                    r"-[a-zA-Z]*[fCTX].+", arg):
                operands.append(re.sub(
                    r"^-[a-zA-Z]*?[fCTX]", "", arg, count=1))
                continue
            if arg.startswith(("-", "/")) and arg not in ("-",) \
                    and re.fullmatch(r"[-/][^\s]*", arg) and (
                    prog in ("robocopy", "xcopy")
                    or arg.startswith("-")):
                # Plain flag; an =value/:value carrying a path
                # spelling is still a path operand.
                for sep in ("=", ":"):
                    if sep in arg:
                        value = arg.split(sep, 1)[1]
                        if "/" in value or "\\" in value or \
                                value.startswith(("~", "..")):
                            operands.append(value)
                        break
                continue
            operands.append(arg)
        # 7z subcommand (a/x/e/l/t/...) is not a path.
        _sub7z = ""
        if prog == "7z" and operands and re.fullmatch(
                r"[a-z]{1,2}", operands[0].lower()):
            _sub7z = operands[0].lower()
            operands = operands[1:]
        # Old-style tar mode cluster (czf/xf) is not a path;
        # its archive operand follows and stays confined.
        _tar_mode = ""
        if prog == "tar" and operands and re.fullmatch(
                r"[a-zA-Z]{1,6}", operands[0]) and any(
                c in operands[0] for c in "cxtr"):
            _tar_mode = operands[0]
            operands = operands[1:]
        if prog == "tar" and not _tar_mode:
            for _a in args:
                if re.fullmatch(r"-[a-zA-Z]+", _a) and any(
                        c in _a[1:] for c in "cxtruA"):
                    _tar_mode = _a[1:]
                    break
                if _a in ("--create", "--extract", "--get",
                          "--list", "--append", "--update"):
                    _tar_mode = {"--create": "c",
                                 "--extract": "x",
                                 "--get": "x", "--list": "t",
                                 "--append": "r",
                                 "--update": "u"}[_a]
                    break
        for index, arg in enumerate(operands):
            if prog == "robocopy" and index >= 2 and \
                    "/" not in arg and "\\" not in arg and \
                    arg not in ("..",) and \
                    not self._home_spelling(arg):
                continue  # file-spec pattern inside confined src
            if any(c in arg for c in "*?"):
                return Classification(
                    REFUSED, "wildcard_content",
                    f"wildcard archive operand {arg!r} refused: "
                    "name files explicitly")
            if "://" in arg:
                return Classification(REFUSED, "url",
                                      "URL file arguments refused")
            if _has_ads(arg):
                return Classification(
                    REFUSED, "ads_path",
                    "alternate data stream paths refused")
            if not self._confined(arg):
                return Classification(
                    REFUSED, "path_escape",
                    f"path outside workspace root refused: "
                    f"{arg!r}")
        # Protected canonical roots (crazy119/184): every
        # write destination inside them refuses even approved
        # -- the archive being created (tar -czf/zip/7z a),
        # the extraction directory (-d/-C/-o or the cwd it
        # extracts into), and copy-tree destinations.
        # Archiving FROM them is a read and stays approval.
        def _flag_value(names, attached=()):
            for _i, _a in enumerate(args):
                if _a in names and _i + 1 < len(args):
                    return args[_i + 1]
                for _p in attached:
                    if _a.startswith(_p) and len(_a) > len(_p):
                        return _a[len(_p):]
                if prog == "tar" and re.fullmatch(
                        r"-[a-zA-Z]*[fC]", _a) and \
                        _i + 1 < len(args):
                    if _a.endswith("f") and "-f" in names:
                        return args[_i + 1]
                    if _a.endswith("C") and "-C" in names:
                        return args[_i + 1]
            return None

        _dests = []
        if prog in ("robocopy", "xcopy") and len(operands) >= 2:
            _dests.append(operands[1])
        elif prog == "tar":
            _cdir = _flag_value(("-C", "--directory"),
                                ("--directory=", "-C"))
            if any(c in _tar_mode for c in "cruA"):
                _arch = _flag_value(("-f", "--file"),
                                    ("--file=",))
                if _arch is None and operands:
                    _arch = operands[0]
                if _arch:
                    _dests.append(
                        str(Path(_cdir) / _arch)
                        if _cdir and not Path(
                            _arch).is_absolute() else _arch)
            elif "x" in _tar_mode:
                _dests.append(_cdir or ".")
        elif prog == "zip":
            if operands and not any(
                    a in ("-T", "--test") for a in args):
                _dests.append(operands[0])
        elif prog == "unzip":
            if not any(a in ("-l", "-t", "-v", "-Z")
                       for a in args):
                _dests.append(
                    _flag_value(("-d",), ("-d",)) or ".")
        elif prog == "7z":
            if _sub7z in ("a", "u", "d", "rn") and operands:
                _dests.append(operands[0])
            elif _sub7z in ("x", "e"):
                _dests.append(
                    _flag_value(("-o",), ("-o",)) or ".")
        def _abs_dest(value):
            _p = Path(str(value).replace("\\", "/"))
            return _p if _p.is_absolute() else self._base() / _p
        if any(self._in_protected(_abs_dest(d)) for d in _dests):
            return Classification(
                REFUSED, "protected_root",
                f"{prog} into a protected canonical root is "
                "refused outright, even approved")
        return Classification(APPROVAL, "file_write",
                              "file changes need approval")

    @staticmethod
    def _home_spelling(arg: str) -> bool:
        """Home/env spellings no lane here expands (~, %VAR%,
        $VAR): the runner would touch a literal workspace
        segment of that name while the approver reads a home
        path -- an identity mismatch, never confined."""
        return bool(re.match(
            r"^(?:~(?:[/\\]|$|[A-Za-z0-9_.-]+[/\\])"
            r"|%[A-Za-z_][A-Za-z0-9_]*%"
            r"|\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[^}]+\}))", arg))

    def _confined(self, arg: str) -> bool:
        if arg in (".", "./", "-"):
            return True
        if not isinstance(arg, str) or self._home_spelling(arg):
            return False
        # Drive/UNC/rooted-backslash spellings resolve as
        # relative segments on a POSIX host, so host
        # resolution would call them confined while the
        # approver (and Windows) reads an absolute path
        # outside the root (files25: ls "C:\\Users" was
        # safe_read here while the builtin lane refused it).
        # Only a Windows host may judge them by resolution,
        # and then only inside the root.
        if re.match(r"^[A-Za-z]:", arg) or arg.startswith(
                ("\\\\", "\\")):
            if os.name != "nt":
                return False
            if re.match(r"^[A-Za-z]:(?![\\/])", arg):
                return False  # drive-relative: another cwd
        if arg.startswith(("\\.\\", "/dev/")):
            return arg == "/dev/null"
        p = Path(arg.replace("\\", "/"))
        target = (p if p.is_absolute() else self._base() / p)
        try:
            target = target.resolve()
        except Exception as exc:
            self.last_confine_error = (
                f"path {arg!r} could not be resolved: "
                + _exc_note(exc))
            return False
        return target == self.root or self.root in target.parents

    def _path_args_ok(self, prog: str, args: List[str]):
        """None if ok, else Classification. File args confined.

        Content readers additionally refuse wildcard operands:
        no shell expands them here, but Windows content tools
        (type/findstr) expand wildcards themselves, turning one
        named file into an implicit set that can include secret
        files the approver never saw. Name files explicitly.
        """
        skip_first = prog in ("grep", "rg", "findstr")
        content = prog in _CONTENT_UTILS
        seen_pattern = False
        operands = 0
        i = 0
        while i < len(args):
            arg = args[i]
            i += 1
            if arg == "--":
                continue
            if prog in ("dir", "type", "findstr", "tree") and \
                    re.fullmatch(r"/[a-zA-Z](:.*)?", arg):
                continue  # cmd.exe flag (/b, /s, /a:d), not a path
            if arg.startswith("-") and arg != "-":
                attached = re.fullmatch(r"-[a-zA-Z]*f(.+)", arg) \
                    if prog in ("grep", "rg") else None
                if attached:
                    val = attached.group(1)
                    seen_pattern = True
                    if _has_ads(val) or _SECRET_NAME.search(
                            Path(val.replace("\\", "/")).name):
                        return Classification(
                            REFUSED, "secret_path",
                            "pattern file is secret-looking or "
                            "an alternate data stream")
                    if content and any(c in val for c in "*?"):
                        return Classification(
                            REFUSED, "wildcard_content",
                            "wildcard pattern file refused: name "
                            "files explicitly")
                    if not self._confined(val):
                        return Classification(
                            REFUSED, "path_escape",
                            f"pattern file outside workspace: {val!r}")
                    continue
                if arg in ("-f", "--file", "--exclude-from",
                           "--ignore-file", "--files-from") \
                        and i < len(args):
                    val = args[i]
                    i += 1
                    seen_pattern = True
                    if content and any(c in val for c in "*?"):
                        return Classification(
                            REFUSED, "wildcard_content",
                            "wildcard pattern file refused: name "
                            "files explicitly")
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
            operands += 1
            if content and operands > 50:
                return Classification(
                    APPROVAL, "file_read",
                    "reading over 50 files at once needs approval")
            if content and arg == "-":
                return Classification(
                    APPROVAL, "file_read",
                    "reading stdin is implicit input; name a file")
            if content and any(c in arg for c in "*?"):
                return Classification(
                    REFUSED, "wildcard_content",
                    f"wildcard content operand {arg!r} refused: "
                    "name files explicitly")
            if "://" in arg:
                return Classification(REFUSED, "url",
                                      "URL file arguments refused")
            if _has_ads(arg):
                return Classification(
                    REFUSED, "ads_path",
                    "alternate data stream paths refused")
            if _is_device_operand(arg):
                return Classification(
                    REFUSED, "device_path",
                    f"reserved device name {arg!r} refused: "
                    "it reaches a device, not a workspace file")
            if not self._confined(arg):
                return Classification(
                    REFUSED, "path_escape",
                    f"path outside workspace root refused: {arg!r}")
        return None

    def _classify_ping(self, args: List[str]) -> Classification:
        """Bounded reachability probe only.

        Windows ``ping -t`` runs until interrupted and POSIX ping
        without a count runs forever; the runner injects a small
        count at execution when none is given, and continuous /
        flood / oversized forms are approval or refused here.
        """
        hosts = []
        i = 0
        while i < len(args):
            arg = args[i]
            i += 1
            if arg == "-n" and self.platform_name != "win32":
                continue  # POSIX numeric output, not a count
            value = None
            flag = arg
            for prefix in ("--count=", "-c", "-n"):
                if arg.startswith(prefix) and len(arg) > len(prefix):
                    flag, value = prefix.rstrip("="), \
                        arg[len(prefix):]
                    break
            if flag in ("-c", "-n", "--count"):
                if value is None:
                    if i >= len(args):
                        return Classification(
                            REFUSED, "network", "missing ping count")
                    value = args[i]
                    i += 1
                try:
                    count = int(value)
                except ValueError:
                    return Classification(
                        REFUSED, "network", "bad ping count")
                if not 1 <= count <= 10:
                    return Classification(
                        REFUSED, "network",
                        "ping count capped at 10")
                continue
            if arg in ("-f", "--flood"):
                return Classification(REFUSED, "network",
                                      "ping flood refused")
            if arg == "-t" or arg.startswith("-t") \
                    and arg[2:].isdigit():
                return Classification(
                    APPROVAL, "network",
                    "ping -t is continuous on Windows (TTL on "
                    "POSIX); unbounded probes need approval")
            if arg in ("-4", "-6", "-q", "-v", "-n") or \
                    arg in ("--ipv4", "--ipv6"):
                continue
            # Bounded numeric options, separate or attached.
            match = re.fullmatch(r"(-[iWsWl])(.+)?", arg)
            if match:
                opt, attached = match.group(1), match.group(2)
                if attached is None:
                    if i >= len(args):
                        return Classification(
                            REFUSED, "network",
                            f"missing value for ping {opt}")
                    attached = args[i]
                    i += 1
                try:
                    number = float(attached)
                    if not math.isfinite(number) or number < 0 \
                            or number > 10 ** 9:
                        raise ValueError("ping value out of range")
                except ValueError:
                    return Classification(
                        REFUSED, "network",
                        f"bad ping {opt} value")
                if opt == "-i" and number < 0.2:
                    return Classification(
                        REFUSED, "network",
                        "ping interval under 0.2s is a flood")
                if opt == "-i" and number > 5:
                    return Classification(
                        APPROVAL, "network",
                        "long ping interval needs approval")
                if opt in ("-s", "-l") and number > 1472:
                    return Classification(
                        APPROVAL, "network",
                        "oversized ping packet needs approval")
                if opt == "-W" and number > 10:
                    return Classification(
                        APPROVAL, "network",
                        "long ping timeout needs approval")
                if opt == "-w" and number > (
                        10000 if self.platform_name == "win32"
                        else 30):
                    return Classification(
                        APPROVAL, "network",
                        "long ping deadline needs approval")
                continue
            if arg.startswith("-"):
                return Classification(
                    APPROVAL, "network",
                    f"ping option {arg!r} is not in the bounded "
                    "allowlist")
            hosts.append(arg)
        if len(hosts) != 1:
            return Classification(
                APPROVAL, "network",
                "ping needs exactly one host")
        host = hosts[0].lower().rstrip(".")
        if host in _METADATA_HOSTS or host.startswith("169.254."):
            return Classification(
                APPROVAL, "network",
                "pinging a metadata/link-local address needs "
                "approval")
        import ipaddress as _ip
        try:
            addr = _ip.ip_address(host)
        except ValueError:
            addr = None
        if addr is None:
            # inet_aton spellings (2130706433, 0177.0.0.1,
            # 127.1, 0x7f000001) are the same address to ping.
            from friday.safety.web_fetch import _parse_numeric_ipv4
            addr = _parse_numeric_ipv4(host)
        if addr is not None:
            from friday.safety.web_fetch import _embedded_ipv4
            judged = _embedded_ipv4(addr) or addr
            if not judged.is_global and not judged.is_loopback:
                return Classification(
                    APPROVAL, "network",
                    "pinging a private/LAN address needs approval")
        return Classification(SAFE_READ, "network",
                              "reachability probe, count capped")

    def _classify_ps(self, args: List[str]) -> Classification:
        """Process listing without environment/command-line leaks.

        ``ps eww`` prints every process's environment, and the
        common ``aux`` / ``-ef`` forms print full command lines,
        which routinely carry tokens. Safe forms name only
        non-secret fields (pid/comm/cpu/mem/...); everything
        else is approval.
        """
        safe_fields = {
            "pid", "ppid", "pgid", "sid", "comm", "%cpu", "%mem",
            "pcpu", "pmem", "rss", "rsz", "vsz", "sz", "stat",
            "state", "etime", "time", "tty", "user", "uid", "gid",
            "nlwp", "thcount", "pri", "ni", "psr", "class",
            "policy", "start", "lstart",
        }
        i = 0
        while i < len(args):
            arg = args[i]
            i += 1
            if arg in ("-e", "-A", "--all", "-eA", "-Ae"):
                continue
            fields = None
            if arg in ("-o", "--format"):
                if i >= len(args):
                    return Classification(
                        APPROVAL, "process_info",
                        "ps format missing")
                fields = args[i]
                i += 1
            elif arg.startswith("--format="):
                fields = arg.split("=", 1)[1]
            elif arg.startswith("-o") and len(arg) > 2:
                fields = arg[2:]
            if fields is not None:
                names = [f.split("=")[0].strip().lower()
                         for f in fields.split(",") if f.strip()]
                if not names or any(n not in safe_fields
                                    for n in names):
                    return Classification(
                        APPROVAL, "process_info",
                        "ps fields beyond pid/comm/cpu/mem can "
                        "leak command lines or environments")
                continue
            if arg in ("-p", "--pid", "--ppid", "-u", "--user",
                       "-t", "--tty"):
                if i >= len(args):
                    return Classification(
                        APPROVAL, "process_info",
                        "ps selector value missing")
                i += 1  # selector value, default comm format
                continue
            if re.fullmatch(r"--(pid|ppid|user|tty)=.+", arg):
                continue
            return Classification(
                APPROVAL, "process_info",
                f"ps form {arg!r} can print command lines or "
                "environments; needs approval")
        return Classification(SAFE_READ, "process_info")

    def _classify_search(self, prog: str,
                         args: List[str]) -> Classification:
        """Content search over explicitly named files only.

        Recursive/hidden/no-ignore search (grep -r, rg implicit
        cwd search, rg --hidden/-uuu, findstr /s, wildcard or
        directory operands) reads an implicit file set that can
        include .env/credentials the approver never saw, so it
        is refused, not merely gated. Searching named confined
        files with ordinary match options stays safe_read.
        """
        bad = self._path_args_ok(prog, args)
        if bad:
            return bad
        if prog == "findstr":
            return self._classify_findstr(args)
        # Long options: (allowed, refused-recursive, value-taking)
        if prog == "grep":
            allowed_long = {
                "--line-number", "--with-filename",
                "--no-filename", "--ignore-case",
                "--word-regexp", "--line-regexp",
                "--invert-match", "--count",
                "--files-with-matches", "--files-without-match",
                "--only-matching", "--extended-regexp",
                "--fixed-strings", "--basic-regexp",
                "--perl-regexp", "--quiet", "--silent",
                "--no-messages", "--text", "--line-buffered",
                "--null", "--byte-offset", "--initial-tab",
                "--color", "--colour",
            }
            value_long = {"--max-count", "--after-context",
                          "--before-context", "--context",
                          "--regexp", "--file", "--label",
                          "--binary-files"}
            refused_long = {
                "--recursive", "--dereference-recursive",
                "--include", "--exclude", "--exclude-dir",
                "--exclude-from", "--devices",
            }
            allowed_short = set("inHhwxvclLoEFGPqsaIUbTzy")
            value_short = set("efmABCdD")
        else:  # rg
            allowed_long = {
                "--line-number", "--with-filename",
                "--no-filename", "--ignore-case",
                "--smart-case", "--case-sensitive",
                "--word-regexp", "--invert-match", "--count",
                "--files-with-matches", "--files-without-match",
                "--only-matching", "--fixed-strings",
                "--pcre2", "--quiet", "--color", "--heading",
                "--no-heading", "--column", "--byte-offset",
                "--text", "--binary", "--multiline", "--crlf",
                "--trim", "--no-mmap", "--mmap",
            }
            value_long = {"--max-count", "--after-context",
                          "--before-context", "--context",
                          "--regexp", "--file", "--max-columns",
                          "--replace", "--type", "--type-not",
                          "--encoding"}
            refused_long = {
                "--hidden", "--no-ignore", "--no-ignore-vcs",
                "--no-ignore-global", "--no-ignore-parent",
                "--no-ignore-dot", "--unrestricted", "--follow",
                "--files", "--glob", "--iglob", "--ignore-file",
                "--max-depth", "--pre", "--pre-glob",
                "--hostname-bin", "--with-filename-glob",
            }
            allowed_short = set("iSswxvcloFPqnNHaU")
            value_short = set("efmABCMtTr")
        pattern_seen = False
        files = []
        i = 0
        while i < len(args):
            arg = args[i]
            i += 1
            if arg == "--":
                files.extend(args[i:])
                break
            if arg.startswith("--"):
                name, eq, _val = arg.partition("=")
                if name in refused_long or \
                        name.startswith("--pre"):
                    return Classification(
                        REFUSED, "recursive_search",
                        f"{prog} {name} searches an implicit "
                        "file set (hidden/ignored/recursive) "
                        "that can include secrets; name files "
                        "explicitly")
                if name == "--directories" and (
                        _val == "recurse" or not eq and i < len(args)
                        and args[i] == "recurse"):
                    return Classification(
                        REFUSED, "recursive_search",
                        "grep --directories=recurse searches an "
                        "implicit file set; name files explicitly")
                if name in value_long:
                    if name in ("--regexp", "--file"):
                        pattern_seen = True
                    if not eq:
                        i += 1  # option value
                    continue
                if name in allowed_long or name == "--directories":
                    if name == "--directories" and not eq:
                        i += 1
                    continue
                return Classification(
                    APPROVAL, "search",
                    f"{prog} option {name} is not in the "
                    "bounded search allowlist")
            if arg.startswith("-") and arg != "-":
                chars = arg[1:]
                j = 0
                while j < len(chars):
                    ch = chars[j]
                    if prog == "grep" and ch in "rR":
                        return Classification(
                            REFUSED, "recursive_search",
                            "grep -r/-R searches an implicit "
                            "file set that can include secrets; "
                            "name files explicitly")
                    if prog == "rg" and ch in "uLg":
                        return Classification(
                            REFUSED, "recursive_search",
                            f"rg -{ch} searches hidden/ignored/"
                            "globbed files implicitly; name "
                            "files explicitly")
                    if ch in value_short:
                        if ch in "ef":
                            pattern_seen = True
                        attached = chars[j + 1:]
                        if not attached and i < len(args):
                            attached = args[i]
                            i += 1  # separate option value
                        if prog == "grep" and ch in "dD" and \
                                attached == "recurse":
                            return Classification(
                                REFUSED, "recursive_search",
                                "grep -d recurse searches an "
                                "implicit file set; name files "
                                "explicitly")
                        break  # rest is the attached value
                    if ch not in allowed_short:
                        return Classification(
                            APPROVAL, "search",
                            f"{prog} option -{ch} is not in the "
                            "bounded search allowlist")
                    j += 1
                continue
            if not pattern_seen:
                pattern_seen = True  # the pattern operand
                continue
            files.append(arg)
        if not pattern_seen:
            return Classification(
                APPROVAL, "search", "search pattern missing")
        if not files:
            return Classification(
                APPROVAL, "search",
                f"{prog} without a named file searches stdin "
                "or the whole workspace implicitly; name files")
        for name in files:
            if name == "-":
                return Classification(
                    APPROVAL, "search",
                    "searching stdin is implicit input")
            target = Path(name.replace("\\", "/"))
            resolved = (target if target.is_absolute()
                        else self._base() / target)
            try:
                resolved = resolved.resolve()
            except Exception as exc:
                return Classification(
                    APPROVAL, "search",
                    f"search target {name!r} could not be "
                    f"resolved ({_exc_note(exc)}); implicit "
                    "directory search unproven")
            if resolved.is_dir():
                return Classification(
                    REFUSED, "recursive_search",
                    f"searching directory {name!r} reads an "
                    "implicit file set that can include "
                    "secrets; name files explicitly")
        return Classification(SAFE_READ, "file_read")

    def _classify_findstr(self, args: List[str]) -> Classification:
        pattern_seen = False
        files = []
        for arg in args:
            if re.fullmatch(r"/[a-zA-Z](:.*)?", arg):
                flag = arg[1].lower()
                if flag == "s":
                    return Classification(
                        REFUSED, "recursive_search",
                        "findstr /s searches subdirectories "
                        "implicitly; name files explicitly")
                if flag in "fgd":
                    return Classification(
                        REFUSED, "recursive_search",
                        f"findstr /{flag}: reads a file/dir "
                        "list implicitly; name files explicitly")
                if flag == "c":
                    pattern_seen = True
                    continue
                if flag in "ixvnmoprlbe":
                    continue
                return Classification(
                    APPROVAL, "search",
                    f"findstr option /{flag} is not in the "
                    "bounded search allowlist")
            if not pattern_seen:
                pattern_seen = True
                continue
            files.append(arg)
        if not pattern_seen or not files:
            return Classification(
                APPROVAL, "search",
                "findstr needs a pattern and named files")
        for name in files:
            target = Path(name.replace("\\", "/"))
            resolved = (target if target.is_absolute()
                        else self._base() / target)
            try:
                if resolved.resolve().is_dir():
                    return Classification(
                        REFUSED, "recursive_search",
                        "searching a directory reads an "
                        "implicit file set; name files")
            except Exception as exc:
                return Classification(
                    APPROVAL, "search",
                    f"findstr target {name!r} could not be "
                    f"resolved ({_exc_note(exc)}); implicit "
                    "directory search unproven")
        return Classification(SAFE_READ, "file_read")

    def _classify_scanner(self, prog: str,
                          args: List[str]) -> Classification:
        if any(a in ("--output", "--report-path", "-o")
               or a.startswith(("--output=", "--report-path="))
               or _is_long_abbrev(a, ("output", "report-path"))
               or re.fullmatch(r"-o\S+", a)
               for a in args):
            return Classification(APPROVAL, "security_scan_write",
                                  "scanner writing a report file")
        if any(a in ("-c", "--config", "--config-file")
               or a.startswith(("--config=", "--config-file=",
                                "-c=", "-c"))
               and len(a) > 2
               or _is_long_abbrev(a, ("config", "config-file"))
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
                      "--cache-dir", "--template",
                      "--baseline-path", "--report-path",
                      "--output", "--config", "--config-file"}
        for arg in args:
            value = arg[1:] if arg.startswith("@") else (
                arg.split("=", 1)[1]
                if arg.startswith("--") and "=" in arg
                and ("/" in arg.split("=", 1)[1]
                     or "\\" in arg.split("=", 1)[1]
                     or arg.split("=", 1)[1].startswith("@"))
                else None)
            if value is not None:
                value = value.lstrip("@")
                if _has_ads(value) or not self._confined(value):
                    return Classification(
                        REFUSED, "path_escape",
                        "scanner file argument outside "
                        "workspace refused")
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
                # Scheme-prefixed targets (dir:/etc, file:/etc)
                # name the path after the colon.
                scheme, sep, rest = arg.partition(":")
                if sep and scheme.isalpha() and (
                        rest.startswith(("/", "\\"))
                        or rest in (".", "..")):
                    value = rest
            if value is not None and not self._confined(value):
                return Classification(
                    REFUSED, "path_escape",
                    f"scanner path outside workspace refused: "
                    f"{value!r}")
        return Classification(SAFE_READ, "security_scan",
                              "pinned external scanner, "
                              "workspace-confined read-only scan")

    def set_protected_roots(self, settings=None) -> int:
        """Live-refresh profile-supplied roots (panel settings
        change applies without restart). Install + env roots
        are re-derived, so removing a profile root can never
        unprotect the canonical install folder."""
        from friday.protected_roots import collect_protected_roots
        self.protected_roots = collect_protected_roots(
            settings=settings if isinstance(settings, dict)
            else None,
            environ=getattr(self, "_environ", None))
        self._protected_shapes = [
            str(p) for p in self.protected_roots]
        return len(self.protected_roots)

    def _in_protected(self, path) -> bool:
        from friday.protected_roots import is_protected
        roots = list(getattr(self, "protected_roots", []) or [])
        roots.extend(
            getattr(self, "_protected_shapes", []) or [])
        return is_protected(
            path, roots,
            platform_name=getattr(self, "platform_name", None))

    @staticmethod
    def _protected_destructive_git(sub: str, rest) -> bool:
        """Any git write in the effective tree, not only the
        discard shapes (crazy166): merge/rebase/pull/commit/
        add/rm/mv/tag/branch-create/config-write in a
        protected canonical root were merely approval, while
        cp into the same root refused outright. Reads keep
        their safe forms; every other subcommand is a write
        or unknown, and neither touches the canonical tree."""
        rest = list(rest or [])
        if any(a == "--output" or a.startswith("--output=")
               or a in ("--ext-diff", "--textconv", "-O",
                        "--open-files-in-pager")
               or a.startswith("--open-files-in-pager=")
               for a in rest):
            return True
        if sub in ("status", "log", "diff", "show", "blame",
                   "describe", "shortlog", "ls-files",
                   "rev-parse", "--version", "-v", "--help",
                   "rev-list", "ls-tree", "cat-file", "grep",
                   "name-rev", "for-each-ref", "count-objects",
                   "merge-base", "show-ref", "diff-tree",
                   "check-ignore", "check-attr",
                   "check-ref-format",
                   "verify-pack", "range-diff",
                   "diff-index", "diff-files", "cherry",
                   "verify-tag", "verify-commit",
                   "annotate", "whatchanged", "show-branch",
                   "show-index"):
            return False
        if sub == "symbolic-ref":
            # One ref argument reads; a second writes it.
            return len([a for a in rest
                        if not a.startswith("-")]) > 1
        if sub == "replace":
            return not (rest and rest[0] in (
                "--list", "-l"))
        if sub == "rerere":
            return not (rest and rest[0] in (
                "status", "diff", "remaining"))
        if sub in ("commit-graph", "multi-pack-index"):
            return not (rest and rest[0] == "verify")
        if sub == "hash-object":
            return any(a == "-w" or a.startswith("--literally")
                       for a in rest)
        if sub == "sparse-checkout":
            return not (rest and rest[0] == "list")
        # Bundle/LFS read forms (crazy326) touch nothing.
        if sub == "bundle":
            return not (rest and rest[0] in (
                "verify", "list-heads"))
        if sub == "lfs":
            return not (rest and rest[0] in (
                "status", "ls-files"))
        if sub == "bisect":
            return not (rest and rest[0] == "log")
        if sub == "reflog":
            return bool(rest) and rest[0] not in ("show",)
        if sub in ("version",):
            return False
        if sub == "worktree":
            return not (rest and rest[0] == "list")
        if sub == "submodule":
            return not (rest and rest[0] == "status")
        if sub == "notes":
            return not (rest and rest[0] in ("list", "show"))
        if sub in ("branch", "tag"):
            # Separate-arg --contains/--points-at refs and
            # a list pattern are reads (crazy253).
            _ok = ("-a", "-l", "--list", "--all", "-r",
                   "--remotes", "-v", "-vv", "--verbose",
                   "--show-current", "--merged",
                   "--no-merged", "--contains",
                   "--points-at") if sub == "branch" else (
                   "-l", "--list", "--contains",
                   "--points-at")
            _prev = ""
            for a in rest:
                if _prev in ("--contains", "--points-at"):
                    _prev = a
                    continue
                if a in _ok or a.startswith(
                        ("--contains=", "--points-at=",
                         "--format=")) or any(
                        x in ("-l", "--list") for x in rest):
                    _prev = a
                    continue
                return True
            return False
        if sub == "stash":
            return not (rest and rest[0] in ("list", "show"))
        if sub == "remote":
            return bool(rest)
        if sub == "config":
            benign = {"user.name", "init.defaultbranch",
                      "pull.rebase", "core.autocrlf",
                      "core.eol", "core.filemode",
                      "fetch.prune", "branch.autosetupmerge"}
            keys = [a for a in rest if not a.startswith("-")]
            read_form = len(keys) == 1 and keys[0].lower() \
                in benign and (len(rest) == 1 or rest[0] in (
                    "--get", "--get-all"))
            return not read_form
        return True

    def _classify_git(self, args: List[str]) -> Classification:
        if not args or args[0] in ("--version", "-v", "--help"):
            return Classification(SAFE_READ, "git")
        # Global options, every spelling: -c (separate or
        # attached, e.g. -ccore.fsmonitor=evil) injects config
        # that can name commands to execute, so it is refused;
        # -C/--git-dir/--work-tree must stay in the workspace;
        # pager/exec-path/glob-pathspec forms are approval;
        # unknown global options are approval, never skipped
        # past as if they were the subcommand.
        i = 0
        _git_targets = []
        while i < len(args) and args[i].startswith("-") \
                and args[i] != "--":
            arg = args[i]
            if arg == "-c" or arg.startswith("-c") \
                    or arg.startswith("--config"):
                return Classification(
                    REFUSED, "git",
                    "git -c config injection refused")
            if arg in ("-C", "--git-dir", "--work-tree"):
                if i + 1 >= len(args) or \
                        not self._confined(args[i + 1]):
                    return Classification(
                        REFUSED, "git",
                        "git directory outside workspace refused")
                _git_targets.append((arg, args[i + 1]))
                i += 2
                continue
            if arg.startswith(("--git-dir=", "--work-tree=")):
                if not self._confined(arg.split("=", 1)[1]):
                    return Classification(
                        REFUSED, "git",
                        "git directory outside workspace refused")
                _git_targets.append(
                    (arg.split("=", 1)[0],
                     arg.split("=", 1)[1]))
                i += 1
                continue
            if arg.startswith("-C") and len(arg) > 2:
                if not self._confined(arg[2:]):
                    return Classification(
                        REFUSED, "git",
                        "git directory outside workspace refused")
                _git_targets.append(("-C", arg[2:]))
                i += 1
                continue
            if arg in ("--no-pager", "--no-optional-locks",
                       "--literal-pathspecs",
                       "--noglob-pathspecs"):
                i += 1
                continue
            if arg in ("-p", "--paginate") or \
                    arg.startswith("--exec-path"):
                return Classification(
                    APPROVAL, "git",
                    "git pager/exec-path can launch a configured "
                    "command; needs approval")
            if arg in ("--glob-pathspecs",
                       "--icase-pathspecs"):
                return Classification(
                    APPROVAL, "git",
                    "glob pathspecs match an implicit file set; "
                    "needs approval")
            return Classification(
                APPROVAL, "git",
                f"git global option {arg!r} is not in the "
                "bounded allowlist")
        sub = args[i] if i < len(args) else ""
        rest = args[i + 1:]
        if self._protected_destructive_git(sub, rest):
            # Effective tree, not just runner root: -C /
            # --work-tree / --git-dir can aim a destructive
            # command at a protected subfolder from a parent
            # workspace, and a pathspec can name a protected
            # file from outside it.
            def _abs(value):
                p = Path(str(value).replace("\\", "/"))
                return p if p.is_absolute() else self._base() / p
            _effective = self.root
            for _kind, _value in _git_targets:
                if _kind in ("-C", "--work-tree"):
                    _effective = _abs(_value)
            _targets = [_effective] + [
                _abs(v) for k, v in _git_targets
                if k == "--git-dir"]
            _after_dd = False
            for _a in rest:
                if _a == "--":
                    _after_dd = True
                    continue
                if _after_dd or "/" in _a or "\\" in _a:
                    _p = Path(_a.replace("\\", "/"))
                    _targets.append(
                        _p if _p.is_absolute()
                        else _effective / _p)
            from friday.protected_roots import overlaps_protected
            _roots = list(self.protected_roots) + list(
                getattr(self, "_protected_shapes", []) or [])
            if any(overlaps_protected(
                    t, _roots,
                    platform_name=self.platform_name)
                    for t in _targets):
                return Classification(
                    REFUSED, "git_protected",
                    f"git {sub} in a protected canonical root "
                    "is refused outright, even approved: it "
                    "can discard the canonical working tree")
        if sub in _GIT_NEVER:
            return Classification(REFUSED, "git",
                                  f"git {sub} rewrites history: "
                                  "human lane")
        if any(a == "--output" or a.startswith("--output=")
               or a in ("--ext-diff", "--textconv",
                        "--open-files-in-pager", "-O")
               or a.startswith(("--output-indicator",
                                "--open-files-in-pager=",
                                "--submodule"))
               or _is_long_abbrev(a, (
                   "output", "ext-diff", "textconv",
                   "open-files-in-pager"))
               for a in rest):
            return Classification(APPROVAL, "git_write",
                                  "git option writes/launches external tool")
        if sub == "branch" and any(
                a == "--edit-description" or
                a.startswith("--edit-description=")
                or _is_long_abbrev(a, ("edit-description",))
                or a.startswith(("--delete=", "-d", "-D"))
                and len(a) > 2
                for a in rest):
            return Classification(
                APPROVAL, "git_write",
                "branch --edit-description launches an editor")
        if sub == "branch" and any(
                not a.startswith("-") for a in rest) and not any(
                a in ("--list", "-l", "--contains",
                      "--merged", "--no-merged",
                      "--points-at") or a.startswith(
                      ("--contains=", "--points-at="))
                for a in rest):
            return Classification(APPROVAL, "git_write",
                                  "creating a branch")
        if sub == "tag" and rest and (
                any(not a.startswith("-") for a in rest)
                and not any(a in ("--list", "-l", "--contains",
                                  "--points-at")
                            or a.startswith(
                                ("--contains=",
                                 "--points-at="))
                            for a in rest)
                or any(a in ("-d", "--delete", "-a", "-s", "-f")
                       or a.startswith(("--delete=", "-d"))
                       and len(a) > 2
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
                "update", "prune", "set-head", "set-branches",
                "rm"):
            return Classification(APPROVAL, "git_write",
                                  "git remote mutation")
        if sub == "config":
            # Config values can carry credential helpers, proxy
            # and remote URLs with embedded tokens, and command
            # paths (core.fsmonitor & friends). Listing or
            # reading arbitrary keys is approval; only a small
            # benign key set reads autonomously. Writes and
            # --global/--system/--file forms are approval too.
            benign_keys = {
                "user.name", "init.defaultbranch",
                "pull.rebase", "core.autocrlf", "core.eol",
                "core.filemode", "fetch.prune",
                "branch.autosetupmerge",
            }
            keys = [a for a in rest if not a.startswith("-")]
            read_form = (
                (len(rest) == 1 and len(keys) == 1)
                or (len(rest) == 2 and rest[0] in (
                    "--get", "--get-all") and len(keys) == 1))
            if read_form and keys[0].lower() in benign_keys:
                return Classification(SAFE_READ, "git")
            return Classification(
                APPROVAL, "git_config",
                "git config can reveal credential/command "
                "settings or write them; needs approval")
        if sub == "remote" and any(
                a in ("-v", "--verbose", "get-url")
                or _is_long_abbrev(a, ("verbose",))
                for a in rest):
            return Classification(
                APPROVAL, "git_remote",
                "remote URLs can embed tokens; needs approval")
        if sub == "stash" and rest and rest[0] in (
                "pop", "apply", "drop", "clear", "push"):
            return Classification(APPROVAL, "git_write")
        if sub == "branch" and any(a in ("-d", "-D", "--delete")
                                   for a in rest):
            return Classification(APPROVAL, "git_write")
        if sub == "remote" and rest and rest[0] in (
                "add", "remove", "set-url", "rename"):
            return Classification(APPROVAL, "git_write")
        if sub == "reflog" and rest and rest[0] not in ("show",):
            return Classification(
                APPROVAL, "git_write",
                "git reflog expire/delete rewrites reflogs")
        if sub == "cat-file" and any(
                a.startswith("--batch") for a in rest):
            return Classification(
                APPROVAL, "git_write",
                "git cat-file --batch is a stdin protocol, "
                "not a bounded read")
        if sub == "ls-remote":
            return Classification(
                APPROVAL, "git_network",
                "git ls-remote contacts the remote")
        if sub == "var":
            return Classification(
                APPROVAL, "git_config",
                "git var can reveal config/identity settings")
        # Next pure reads (crazy217): only the named read
        # form is safe; every other form of these subcommands
        # is in _GIT_WRITE and gates below.
        # Identity-bearing read forms gate (crazy253):
        # author/committer placeholders, shortlog -e and
        # blame porcelain name people/emails.
        if any(re.search(r"%(?:a|c)[enEN]", a) for a in rest) \
                or (sub == "shortlog" and any(
                    re.fullmatch(r"-[a-z]*e[a-z]*", a)
                    for a in rest)) or (
                sub == "blame" and any(
                    a in ("--line-porcelain", "--porcelain")
                    for a in rest)):
            return Classification(
                APPROVAL, "git_identity",
                "git identity-bearing form can reveal "
                "author names/emails; needs approval")
        if sub == "version" or (
                # Bundle/LFS read forms (crazy326).
                sub == "bundle" and rest
                and rest[0] in ("verify", "list-heads")) or (
                sub == "lfs" and rest
                and rest[0] in ("status", "ls-files")) or (
                sub == "worktree" and rest
                and rest[0] == "list") or (
                sub == "submodule" and rest
                and rest[0] == "status") or (
                sub == "notes" and rest
                and rest[0] in ("list", "show")) or (
                sub == "sparse-checkout" and rest
                and rest[0] == "list") or (
                sub == "bisect" and rest
                and rest[0] == "log"):
            bad = self._git_read_paths_ok(sub, rest)
            if bad:
                return bad
            return Classification(SAFE_READ, "git")
        # Next read/write forms (crazy271): only the named
        # read form is safe; identity (check-mailmap) and
        # write forms gate in _GIT_WRITE / below.
        if sub == "symbolic-ref":
            # Read form stays refused (crazy138 pin,
            # stricter never loosened); the write form
            # gates like update-ref (crazy271).
            if len([a for a in rest
                    if not a.startswith("-")]) > 1:
                return Classification(
                    APPROVAL, "git_write",
                    "git symbolic-ref writes a ref")
            return Classification(
                REFUSED, "git",
                "git symbolic-ref not allowlisted")
        if sub == "replace" and not (
                rest and rest[0] in ("--list", "-l")):
            return Classification(APPROVAL, "git_write",
                                  "git replace rewrites refs")
        if sub == "rerere" and not (
                rest and rest[0] in (
                    "status", "diff", "remaining")):
            return Classification(APPROVAL, "git_write",
                                  "git rerere mutation")
        if sub in ("commit-graph", "multi-pack-index") \
                and not (rest and rest[0] == "verify"):
            return Classification(APPROVAL, "git_write",
                                  f"git {sub} writes an index")
        if sub == "hash-object" and any(
                a == "-w" for a in rest):
            return Classification(APPROVAL, "git_write",
                                  "git hash-object -w writes")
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
                        {part.casefold() for part in
                         Path(tree_path).parts} & _SECRET_PARTS:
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

    def _git_config_danger(self, workdir: Path,
                           argv: Sequence[str]) -> str:
        """Reason string if repo config can execute commands
        during a read in ways trusted -c overrides cannot name,
        else "".

        Filter/textconv/merge drivers are named by the repo, so
        no fixed override list can disable them; included config
        files can define such drivers out of sight; alternate
        object directories read another repo. Those downgrade a
        safe git read to approval. Ordinary config (user, remote
        names, editor/pager/fsmonitor -- neutralised by the
        execution overrides) does not.
        """
        # Locate the git dir: explicit --git-dir/-C first, else
        # walk from the workdir up to (not past) the root.
        start = workdir
        git_dir = None
        args = list(argv[1:])
        i = 0
        while i < len(args) and args[i].startswith("-"):
            arg = args[i]
            if arg == "--git-dir" and i + 1 < len(args):
                git_dir = args[i + 1]
                i += 2
                continue
            if arg.startswith("--git-dir="):
                git_dir = arg.split("=", 1)[1]
            elif arg == "-C" and i + 1 < len(args):
                target = Path(args[i + 1].replace("\\", "/"))
                start = (target if target.is_absolute()
                         else workdir / target).resolve()
                i += 2
                continue
            elif arg.startswith("-C") and len(arg) > 2:
                target = Path(arg[2:].replace("\\", "/"))
                start = (target if target.is_absolute()
                         else workdir / target).resolve()
            i += 1
        candidates = []
        if git_dir:
            target = Path(git_dir.replace("\\", "/"))
            candidates.append(
                (target if target.is_absolute()
                 else workdir / target).resolve())
        else:
            current = start
            while True:
                candidates.append(current / ".git")
                if current == self.root or \
                        self.root not in current.parents:
                    break
                current = current.parent
        config_paths = []
        for candidate in candidates:
            try:
                if candidate.is_dir():
                    config_paths = [candidate / "config",
                                    candidate / "config.worktree"]
                    break
                if candidate.is_file():
                    # Worktree/submodule pointer: "gitdir: <path>"
                    text = candidate.read_text(
                        encoding="utf-8", errors="replace")[:4096]
                    match = re.search(r"^gitdir:\s*(.+)$", text,
                                      re.MULTILINE)
                    if not match:
                        return "has an unreadable .git pointer"
                    target = Path(match.group(1).strip()
                                  .replace("\\", "/"))
                    resolved = (target if target.is_absolute()
                                else candidate.parent / target
                                ).resolve()
                    if resolved != self.root and \
                            self.root not in resolved.parents:
                        return ("points its git dir outside "
                                "the workspace")
                    config_paths = [resolved / "config",
                                    resolved / "config.worktree"]
                    break
            except OSError as exc:
                return ("has an unreadable .git ("
                        + _exc_note(exc) + ")")
        danger = re.compile(
            r"^\s*\[(?:filter|merge|include|includeif)\b"
            r"|^\s*(?:clean|smudge|process|textconv|command|"
            r"alternateobjectdirectories|attributesfile)\s*=",
            re.IGNORECASE | re.MULTILINE)
        # An alternates file reads objects from another repo.
        for config in config_paths:
            alternates = (config.parent / "objects" / "info"
                          / "alternates")
            try:
                if alternates.is_file() and \
                        alternates.stat().st_size > 0:
                    return ("names alternate object directories "
                            "outside the workspace")
            except OSError as exc:
                return ("has an unreadable alternates file ("
                        + _exc_note(exc) + ")")
        for config in config_paths:
            try:
                if not config.is_file():
                    continue
                if config.stat().st_size > 262144:
                    # A danger section past the read cap must
                    # not read as a clean config.
                    return ("has an oversized config that cannot "
                            "be fully inspected")
                with config.open("rb") as handle:
                    text = handle.read(262144).decode(
                        "utf-8", errors="replace")
            except OSError as exc:
                return ("has an unreadable config ("
                        + _exc_note(exc) + ")")
            if danger.search(text):
                return ("defines filter/textconv/merge drivers "
                        "or included config")
        return ""

    def _protected_flag_dest(self, args, names) -> bool:
        """A path-valued destination flag (separate, =value
        or attached short form) naming a protected root."""
        for i, arg in enumerate(args):
            value = None
            if arg in names and i + 1 < len(args):
                value = args[i + 1]
            else:
                for name in names:
                    if name.startswith("--") and \
                            arg.startswith(name + "="):
                        value = arg[len(name) + 1:]
                    elif len(name) == 2 and \
                            arg.startswith(name) and \
                            len(arg) > 2:
                        # -o=canonical attached spelling.
                        value = arg[2:].lstrip("=")
            if value and self._in_protected(
                    self._abs_base(value)):
                return True
        return False

    def _classify_script_file(self, prog, args, exts):
        """Interpreter + named workspace script file: the
        preview-bound approval lane (crazy217). Inline code
        flags and scripts outside the root refuse, exactly
        like python -c / an outside .py."""
        rest = list(args)
        # deno/bun name the script after their run
        # subcommand (crazy237: "deno run main.ts" refused
        # whole while "deno main.ts" was approval; any
        # permission flag after run still refuses below).
        if prog in ("deno", "bun", "go", "mix", "zig",
                    "crystal") and \
                rest[:1] == ["run"]:
            rest = rest[1:]
        if prog == "nim" and rest[:1] in (["r"], ["run"]):
            rest = rest[1:]
        # Benign interpreter flags name the same
        # preview-bound script (crazy237: node
        # --trace-warnings / bash -x / sh -e refused whole
        # like inline code); any other flag refuses.
        _benign = {
            "node": ("--trace-warnings", "--no-warnings"),
            "ruby": ("-w",), "perl": ("-w",),
            "php": ("-n",),
            "bash": ("--noprofile", "--norc", "-l",
                     "--login"),
            "sh": ("-l", "--login"),
        }.get(prog, ())
        while rest:
            if rest[0] in _benign or (
                    prog in ("bash", "sh")
                    and re.fullmatch(r"-[xeul]+", rest[0])):
                rest = rest[1:]
                continue
            # Benign flag values (crazy253): node memory
            # cap, bash -o pipefail, php -d key=value name
            # the same preview-bound script.
            if prog == "node" and re.fullmatch(
                    r"--max-old-space-size=\d+", rest[0]):
                rest = rest[1:]
                continue
            if prog == "node" and rest[0] == \
                    "--max-old-space-size" and len(rest) > 1 \
                    and rest[1].isdigit():
                rest = rest[2:]
                continue
            if prog in ("bash", "sh") and rest[0] == "-o" \
                    and len(rest) > 1 and rest[1] in (
                        "pipefail", "errexit", "nounset",
                        "xtrace"):
                rest = rest[2:]
                continue
            if prog == "php" and rest[0] == "-d" \
                    and len(rest) > 1 and re.fullmatch(
                        r"[A-Za-z0-9_.]+=[A-Za-z0-9_.-]*",
                        rest[1]):
                rest = rest[2:]
                continue
            break
        if rest and rest[0] == "--":
            rest = rest[1:]
        if not rest or rest[0].startswith("-"):
            return Classification(
                REFUSED, "script",
                f"{prog} inline/flag forms refused: name a "
                "workspace script file (auditable)")
        script = self._abs_base(rest[0]).resolve()
        if self.root not in script.parents and \
                script != self.root:
            return Classification(
                REFUSED, "script",
                "script outside workspace root refused")
        if not rest[0].lower().endswith(exts):
            return Classification(
                REFUSED, "script",
                f"{prog} script must be a {'/'.join(exts)} "
                "file in the workspace")
        return Classification(APPROVAL, "script",
                              "running a script executes code")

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
                       "compileall", "build"):
                if mod == "json.tool":
                    bad = self._path_args_ok("cat", args[2:])
                    if bad:
                        return bad
                    # A second operand is an output file
                    # (crazy291): writing it is approval,
                    # into a protected root refused; the
                    # one-operand read stays safe.
                    _ops291 = []
                    _skip291 = False
                    for _a291 in args[2:]:
                        if _skip291:
                            _skip291 = False
                            continue
                        if _a291 == "--indent":
                            _skip291 = True
                            continue
                        if not _a291.startswith("-"):
                            _ops291.append(_a291)
                    if len(_ops291) >= 2:
                        if self._in_protected(
                                self._abs_base(_ops291[1])):
                            return Classification(
                                REFUSED, "protected_root",
                                "python -m json.tool into a "
                                "protected canonical root "
                                "is refused outright, "
                                "even approved")
                        return Classification(
                            APPROVAL, "python",
                            "json.tool writes its output "
                            "operand")
                # Build/compile destinations into a
                # protected root refuse (crazy253:
                # -m build --outdir canonical / -m
                # compileall canonical were approval).
                if mod in ("compileall", "build") and (
                        self._protected_flag_dest(
                            args[2:], ("--outdir", "-o",
                                       "--output"))
                        or any(
                            not a.startswith("-")
                            and self._in_protected(
                                self._abs_base(a))
                            for a in args[2:])):
                    return Classification(
                        REFUSED, "protected_root",
                        f"python -m {mod} into a protected "
                        "canonical root is refused outright, "
                        "even approved")
                return Classification(
                    SAFE_READ if mod not in (
                        "compileall", "build") else APPROVAL,
                    "python")
            # py_compile writes __pycache__ beside each
            # named source (crazy291): approval generally,
            # a protected source refused outright.
            if mod == "py_compile":
                if any(not a.startswith("-") and
                       self._in_protected(self._abs_base(a))
                       for a in args[2:]):
                    return Classification(
                        REFUSED, "protected_root",
                        "python -m py_compile into a "
                        "protected canonical root is "
                        "refused outright, even approved")
                return Classification(
                    APPROVAL, "python_module",
                    "py_compile writes bytecode beside "
                    "the source")
            # zipapp/ensurepip write to their named
            # destination (crazy291) like venv does.
            if mod in ("zipapp", "ensurepip"):
                if self._protected_flag_dest(
                        args[2:], ("-o", "--output",
                                   "--root")):
                    return Classification(
                        REFUSED, "protected_root",
                        f"python -m {mod} into a protected "
                        "canonical root is refused "
                        "outright, even approved")
                return Classification(
                    APPROVAL, "python_module",
                    f"python -m {mod} writes its "
                    "destination")
            # pydoc -w writes <name>.html beside its
            # operand and base64's second operand is its
            # output file (crazy308): into a protected
            # root refused, elsewhere approval; the
            # one-operand/read forms keep approval.
            if mod in ("pydoc", "base64"):
                _ops308 = [a for a in args[2:]
                           if not a.startswith("-")]
                _dest308 = None
                if mod == "pydoc" and "-w" in args[2:] \
                        and _ops308:
                    _dest308 = _ops308[0]
                elif mod == "base64" and len(_ops308) >= 2:
                    _dest308 = _ops308[1]
                if _dest308 and self._in_protected(
                        self._abs_base(_dest308)):
                    return Classification(
                        REFUSED, "protected_root",
                        f"python -m {mod} into a protected "
                        "canonical root is refused outright, "
                        "even approved")
                return Classification(
                    APPROVAL, "python_module",
                    f"python -m {mod} executes code")
            # gzip compresses beside each named operand
            # (crazy326): a protected operand refuses,
            # elsewhere approval like py_compile.
            if mod == "gzip":
                if any(not a.startswith("-") and
                       self._in_protected(self._abs_base(a))
                       for a in args[2:]):
                    return Classification(
                        REFUSED, "protected_root",
                        "python -m gzip into a protected "
                        "canonical root is refused outright, "
                        "even approved")
                return Classification(
                    APPROVAL, "python_module",
                    "gzip writes beside its operand")
            # Archive/venv modules write to their named
            # destination (crazy271): -m zipfile -c/-e,
            # -m tarfile -c/-e and -m venv into a protected
            # root refuse like cp into it; -l listing and
            # elsewhere destinations keep approval.
            if mod in ("zipfile", "tarfile", "venv"):
                _rest = [a for a in args[2:]
                         if not a.startswith("-")]
                _write = mod == "venv" or any(
                    a in ("-c", "-e", "--create", "--extract")
                    for a in args[2:])
                # Destination only: -c writes its first
                # operand, -e extracts into its last, venv
                # creates its first; archiving FROM a
                # protected root is a read.
                _dest = None
                if _write and _rest:
                    if mod == "venv" or any(
                            a in ("-c", "--create")
                            for a in args[2:]):
                        _dest = _rest[0]
                    else:
                        _dest = _rest[-1]
                if _dest and self._in_protected(
                        self._abs_base(_dest)):
                    return Classification(
                        REFUSED, "protected_root",
                        f"python -m {mod} into a protected "
                        "canonical root is refused outright, "
                        "even approved")
            return Classification(APPROVAL, "python_module",
                                  f"python -m {mod} executes code")
        # Benign interpreter flags (crazy217: -u/-B/-s/-E/-I
        # and clusters, then an optional --) name the same
        # preview-bound script; any other flag refuses.
        _i = 0
        while _i < len(args) and re.fullmatch(
                r"-[uBsEI]+", args[_i]):
            _i += 1
        # -W <action> only tunes warnings (crazy237:
        # "python -W ignore job.py" refused whole).
        if _i + 1 < len(args) and args[_i] == "-W" and \
                re.fullmatch(r"(?:ignore|default|all|"
                             r"module|once|error)",
                             args[_i + 1]):
            _i += 2
            while _i < len(args) and re.fullmatch(
                    r"-[uBsEI]+", args[_i]):
                _i += 1
        # -X <opt> dev-mode tuning (crazy253: -X dev /
        # -Xdev refused whole like inline code).
        if _i < len(args) and (
                re.fullmatch(r"-X(?:dev|utf8|faulthandler|"
                             r"tracemalloc)", args[_i])
                or (args[_i] == "-X" and _i + 1 < len(args)
                    and args[_i + 1] in (
                        "dev", "utf8", "faulthandler",
                        "tracemalloc"))):
            _i += 1 if args[_i] != "-X" else 2
            while _i < len(args) and re.fullmatch(
                    r"-[uBsEI]+", args[_i]):
                _i += 1
        if _i < len(args) and args[_i] == "--":
            _i += 1
        if _i >= len(args) or args[_i].startswith("-"):
            return Classification(REFUSED, "python",
                                  "python flag "
                                  f"{args[_i] if _i < len(args) else ''} "
                                  "not allowlisted")
        args = args[_i:]
        # Script path: must live inside the workspace root.
        script = (self._base() / args[0]).resolve() \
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
            idx = low.index("-file")
            if idx + 1 >= len(args):
                return Classification(
                    REFUSED, "powershell",
                    "-File needs a script path")
            script = self._abs_base(args[idx + 1]).resolve()
            if self.root not in script.parents and \
                    script != self.root:
                return Classification(
                    REFUSED, "powershell",
                    "script outside workspace root refused")
            return Classification(APPROVAL, "powershell_script",
                                  "running a .ps1 executes code")
        if args and args[0].lower().endswith(".ps1"):
            # Bare script path is the -File lane (crazy217).
            return self._classify_script_file(
                "powershell", args, (".ps1",))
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
        # Variables expand to paths/values the classifier cannot
        # confine ($PROFILE, $PWD, ...): approval, never safe.
        if "$" in script:
            return Classification(
                APPROVAL, "powershell",
                "PowerShell variables expand implicitly; "
                "needs approval")
        # Win32_Process carries every process's full command
        # line, which routinely holds tokens (the ps eww leak
        # in PowerShell form).
        if re.search(
                r"\bGet-(Clipboard|History|Credential|Variable)\b",
                script, re.IGNORECASE):
            return Classification(
                APPROVAL, "powershell",
                "clipboard/history/credential/variable reads can "
                "carry secrets; needs approval")
        if re.search(r"Win32_Process\b", script, re.IGNORECASE):
            return Classification(
                APPROVAL, "powershell",
                "Win32_Process command lines can leak tokens; "
                "needs approval")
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
            # PowerShell resolves unambiguous cmdlet
            # abbreviations (Get-Cont, Get-Clip): canonicalise
            # known sensitive/path cmdlets before judging, or
            # the abbreviation walks past every exact-name check.
            _known = (
                "get-content", "select-string", "get-item",
                "get-itemproperty", "get-itempropertyvalue",
                "get-childitem", "resolve-path", "test-path",
                "get-clipboard", "get-history", "get-credential",
                "get-variable")
            _low = cmdlet.lower()
            _matches = [k for k in _known
                        if k.startswith(_low)]
            if len(_matches) > 1 and _low not in _known:
                return Classification(
                    APPROVAL, "powershell",
                    f"ambiguous cmdlet abbreviation {cmdlet!r} "
                    "needs approval")
            if len(_matches) == 1:
                cmdlet = _matches[0]
            if cmdlet in ("get-clipboard", "get-history",
                          "get-credential", "get-variable"):
                return Classification(
                    APPROVAL, "powershell",
                    "clipboard/history/credential/variable reads "
                    "can carry secrets; needs approval")
            bad = self._ps_cmdlet_paths_ok(cmdlet, words[1:])
            if bad:
                return bad
        return Classification(SAFE_READ, "powershell_read")

    def _ps_cmdlet_paths_ok(self, cmdlet: str, words: List[str]):
        """Path cmdlets: secret + workspace confinement, and no
        implicit file sets.

        Wildcard content reads (Get-Content *.txt, Select-String
        -Path notes.*) expand inside PowerShell to files the
        approver never named, potentially secret ones: refused.
        Recursive/forced/wildcard listings are approval. A
        content cmdlet with no named path reads stdin/pipeline
        input implicitly: approval.
        """
        name = cmdlet.lower()
        content_cmdlets = {"get-content", "select-string"}
        listing_cmdlets = {
            "get-item", "get-itemproperty",
            "get-itempropertyvalue", "get-childitem",
            "resolve-path", "test-path"}
        if name not in content_cmdlets | listing_cmdlets:
            return None
        content = name in content_cmdlets
        saw_path = False
        pattern_seen = False
        i = 0
        while i < len(words):
            word = words[i].strip("'\"")
            i += 1
            if word.startswith("-"):
                flag = word.lower().split(":")[0]
                # PowerShell accepts unambiguous parameter
                # abbreviations (-r, -rec, -fo): a prefix of an
                # implicit-set flag is that flag.
                def _is_abbrev(full):
                    return len(flag) >= 2 and full.startswith(flag)
                if any(_is_abbrev(full) for full in (
                        "-recurse", "-include", "-exclude",
                        "-filter")) or (
                        _is_abbrev("-force") and not content):
                    return Classification(
                        APPROVAL, "powershell",
                        f"{cmdlet} {flag} reads an implicit/"
                        "recursive file set; needs approval")
                if flag in ("-path", "-literalpath",
                            "-filepath"):
                    # -Path:value carries the value attached;
                    # it is the path, not the next word.
                    if ":" in word:
                        value = word.split(":", 1)[1].strip("'\"")
                    elif i < len(words):
                        value = words[i].strip("'\"")
                        i += 1
                    else:
                        continue
                    saw_path = True
                    for part in value.split(","):
                        bad = self._ps_path_value_ok(
                            part.strip("'\""), content=content)
                        if bad:
                            return bad
                    continue
                if flag == "-pattern" and i < len(words):
                    pattern_seen = True
                    i += 1  # pattern value, not a path
                    continue
                continue
            if name == "select-string" and not pattern_seen:
                pattern_seen = True  # positional pattern first
                continue
            saw_path = True
            for part in word.split(","):
                bad = self._ps_path_value_ok(
                    part.strip("'\""), content=content)
                if bad:
                    return bad
        if content and not saw_path:
            return Classification(
                APPROVAL, "powershell",
                f"{cmdlet} without a named path reads "
                "implicit input; needs approval")
        return None

    def _ps_path_value_ok(self, value: str, content: bool = False):
        if any(c in value for c in "*?["):
            if content:
                return Classification(
                    REFUSED, "wildcard_content",
                    "wildcard PowerShell content path refused: "
                    "name files explicitly")
            return Classification(
                APPROVAL, "powershell",
                "wildcard PowerShell path matches an implicit "
                "file set; needs approval")
        base = Path(value.replace("\\", "/")).name
        if _has_ads(value):
            return Classification(
                REFUSED, "ads_path",
                "alternate data stream paths refused")
        if _SECRET_NAME.search(base) or \
                {part.casefold() for part in
                 Path(value.replace("\\", "/")).parts} \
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

    def _classify_fetch(self, prog: str,
                        args: List[str]) -> Classification:
        from urllib.parse import urlparse
        urls = [a for a in args if "://" in a]
        if not urls:
            return Classification(REFUSED, "network", "no URL")
        if any(a in ("-K", "--config", "--netrc-file", "--cert",
                     "--key", "--cacert", "--cert-type",
                     "--netrc", "-n", "--input-file", "-i")
               or a.startswith(("--config=", "--netrc-file=",
                                "--cert=", "--key=", "--cacert=",
                                "--input-file=", "-K"))
               or _is_long_abbrev(a, (
                   "config", "netrc-file", "cert", "key",
                   "cacert", "input-file", "resolve",
                   "connect-to"))
               or (a.startswith("-") and not a.startswith("--")
                   and any(c in a[1:] for c in "Kni"))
               for a in args):
            return Classification(
                REFUSED, "network",
                "curl config/cert/key/netrc/input file reads "
                "refused: they can smuggle credentials and "
                "options past the approver")
        if any(a == "--resolve" or a.startswith("--resolve=")
               or a == "--connect-to"
               or a.startswith("--connect-to=") for a in args):
            return Classification(REFUSED, "network",
                                  "--resolve/--connect-to host "
                                  "override refused")
        if any(a in ("--unix-socket", "--abstract-unix-socket")
               or a.startswith(("--unix-socket=",
                                "--abstract-unix-socket="))
               or _is_long_abbrev(a, (
                   "unix-socket", "abstract-unix-socket"))
               for a in args):
            # A local socket is not a network fetch: it reaches
            # local services the URL host check never judged.
            return Classification(
                REFUSED, "network",
                "unix-socket fetch reaches a local service; refused")
        from friday.human.surfaces import _parse_inet_aton
        import ipaddress as _ip
        for url in urls:
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https"):
                return Classification(REFUSED, "network",
                                      "only http/https fetch")
            host = (parsed.hostname or "").lower()
            _int_host = None
            try:
                _int_host = int(host, 0)
            except ValueError:
                _int_host = None
            if host in _METADATA_HOSTS or _int_host in (
                    2852039166, 2130706433) or \
                    host.startswith("169.254.") or \
                    host.endswith(_INTRANET_SUFFIXES):
                return Classification(
                    REFUSED, "network",
                    "cloud metadata endpoint refused")
            _ip_host = _parse_inet_aton(host)
            if _ip_host is None:
                try:
                    _ip_host = _ip.ip_address(host)
                except ValueError:
                    _ip_host = None
            if _ip_host is not None:
                from friday.safety.web_fetch import _embedded_ipv4
                _ip_host = _embedded_ipv4(_ip_host) or _ip_host
            if _ip_host is not None and not _ip_host.is_global:
                return Classification(
                    REFUSED, "network",
                    "fetch to a non-global (loopback/private/"
                    "metadata) address refused in every IP "
                    "spelling")
        upload = any(a in ("-T", "--upload-file", "--data-binary",
                           "--data", "-d", "--form", "-F",
                           "--post-file", "--post-data")
                     or a.startswith(("--upload-file=", "-T",
                                       "--post-file=",
                                       "--data-binary="))
                     for a in args)
        # File-valued options (output, cookie jar, trace,
        # upload source...): approval is not a licence to
        # read/write anywhere -- values stay confined exactly
        # like the simple file ops, abbreviations included.
        _long_file_opts = (
            "output", "output-document", "output-dir",
            "output-file", "append-output", "cookie-jar",
            "cookie", "dump-header", "trace", "trace-ascii",
            "etag-save", "alt-svc", "hsts", "libcurl",
            "directory-prefix", "save-cookies", "load-cookies",
            "upload-file", "post-file")
        _short_file_opts = (
            {"o", "c", "b", "D", "T"} if prog == "curl"
            else {"O", "P", "o", "a"})
        _file_values = []
        _write_values = []
        _download = False
        _long_write_opts = {
            "output", "output-document", "output-dir",
            "output-file", "append-output", "cookie-jar",
            "dump-header", "trace", "trace-ascii", "etag-save",
            "alt-svc", "hsts", "libcurl", "directory-prefix",
            "save-cookies"}
        _short_write_opts = (
            {"o", "c", "D"} if prog == "curl"
            else {"O", "P", "o", "a"})
        for _i, _a in enumerate(args):
            _value = None
            _is_file_opt = False
            _is_write = False
            if _a.startswith("--"):
                _name = _a[2:].split("=", 1)[0]
                if _name in _long_file_opts or _is_long_abbrev(
                        _a, _long_file_opts):
                    _is_file_opt = True
                    _is_write = _name in _long_write_opts or \
                        _is_long_abbrev(
                            _a, tuple(_long_write_opts))
                    _value = (_a.split("=", 1)[1] if "=" in _a
                              else args[_i + 1]
                              if _i + 1 < len(args) else None)
            elif _a.startswith("-") and len(_a) >= 2:
                for _j, _ch in enumerate(_a[1:], start=1):
                    if _ch in _short_file_opts:
                        _is_file_opt = True
                        _is_write = _ch in _short_write_opts
                        _value = (_a[_j + 1:] or (
                            args[_i + 1]
                            if _i + 1 < len(args) else None))
                        break
            if _is_file_opt:
                _download = True
                if _value:
                    _file_values.append(_value)
                    if _is_write:
                        _write_values.append(_value)
        for _value in _file_values:
            if _value == "-" or ("=" in _value
                                 and "/" not in _value
                                 and "\\" not in _value):
                continue  # stdout, or a cookie name=value pair
            if _has_ads(_value) or not self._confined(_value):
                return Classification(
                    REFUSED, "path_escape",
                    f"fetch file path outside workspace root "
                    f"refused: {_value!r}")
        # Protected canonical roots (crazy184): a download
        # destination inside them refuses even approved, and
        # an implicit download (curl -O, bare wget) into a
        # protected cwd is the same write with no operand.
        for _value in _write_values:
            if _value != "-" and self._in_protected(
                    self._abs_base(_value)):
                return Classification(
                    REFUSED, "protected_root",
                    f"{prog} into a protected canonical root "
                    "is refused outright, even approved")
        _implicit = (
            prog == "curl" and any(
                a in ("-O", "--remote-name",
                      "--remote-name-all")
                or _is_long_abbrev(a, ("remote-name",))
                for a in args)) or (
            prog == "wget" and not any(
                a in ("-O-", "--output-document=-")
                or a.startswith("--output-document=-")
                for a in args) and not _write_values)
        if _implicit and self._in_protected(self._base()):
            return Classification(
                REFUSED, "protected_root",
                f"{prog} into a protected canonical root "
                "is refused outright, even approved")
        if upload:
            return Classification(APPROVAL, "network_upload",
                                  "uploading data leaves the machine")
        download = _download or any(
            a in ("-O", "--remote-name", "--remote-name-all")
            or _is_long_abbrev(a, ("remote-name",))
            for a in args)
        if download:
            return Classification(APPROVAL, "network_download",
                                  "downloading to a file")
        return Classification(APPROVAL, "network_fetch",
                              "network fetch leaves the machine")

    # -- execution --------------------------------------------------------
    def _confine_cwd(self, cwd: Optional[str]) -> Path:
        if cwd is None or cwd == "":
            return self.root
        if not isinstance(cwd, str) or _has_ads(cwd) \
                or self._home_spelling(cwd):
            raise ValueError("cwd must be a confined path string")
        target = (self.root / cwd).resolve() \
            if not Path(cwd).is_absolute() else Path(cwd).resolve()
        if self.root not in target.parents and target != self.root:
            raise ValueError("cwd escapes workspace root")
        if not target.is_dir():
            raise ValueError(f"cwd does not exist: {cwd}")
        return target

    def _kill_tripped(self) -> bool:
        """Unknown kill-switch state reads tripped: a command
        must never run because the stop check crashed."""
        # Clear first: a stale error must not annotate a later
        # genuine trip, and a fresh failure must replace it.
        self.last_kill_error = ""
        errors: list = []
        try:
            # Canonical: only an exact False is "not tripped".
            # The canonical reader swallows a raising check into
            # "blocked"; errors carries the typed reason back so
            # the refusal detail names it instead of claiming a
            # plain trip.
            from friday.kill_control import kill_value_blocked
            blocked = kill_value_blocked(
                self.kill_check, errors=errors)
        except Exception as exc:
            self.last_kill_error = (
                "kill check failed: " + _exc_note(exc))
            log.warning("%s", self.last_kill_error)
            return True
        if errors:
            self.last_kill_error = (
                "kill check failed: " + errors[0])
            log.warning("%s", self.last_kill_error)
        return blocked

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
        env["PYTHONIOENCODING"] = "utf-8"
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_PAGER"] = "cat"
        env["PAGER"] = "cat"
        env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        return env

    def _cap(self, text: str) -> tuple:
        if not isinstance(text, str):
            text = ""
        try:
            cap = int(self.max_output_chars)
        except (TypeError, ValueError, OverflowError):
            cap = 20000
        cap = max(100, min(200000, cap))
        if len(text) <= cap:
            return text, False
        head, tail = cap // 2, cap - cap // 2
        return (text[:head] + f"\n...[truncated "
                f"{len(text) - cap} chars]...\n"
                + (text[-tail:] if tail else "")), True

    def preview(self, argv: Sequence[str],
                cwd: Optional[str] = None) -> dict:
        """Approval preview bound to the exact command.

        Crazy138 pinned the absence: approval showed only the
        command string, so a script swapped between approval
        and execution ran unpreviewed, and cwd made the same
        argv name a different file than the one judged. The
        preview names the script that will run from this cwd
        (path, sha256, bounded redacted content) and a digest
        over argv+cwd+classification+script hash; run() with
        approved_preview=<digest> refuses if anything changed.
        A preview is not approval: approval-class commands
        still need approved=True."""
        argv_list = list(argv) if isinstance(
            argv, (list, tuple)) else []
        try:
            workdir = self._confine_cwd(cwd)
        except (ValueError, TypeError, OSError) as exc:
            cls = Classification(REFUSED, "cwd", _exc_note(exc))
            workdir = self.root
        else:
            cls = self.classify(argv_list, cwd=cwd)
        script = None
        script_path = self._script_operand(argv_list, workdir)
        if script_path is not None:
            try:
                digest = hashlib.sha256()
                size = 0
                head = b""
                with script_path.open("rb") as handle:
                    while True:
                        chunk = handle.read(65536)
                        if not chunk:
                            break
                        size += len(chunk)
                        digest.update(chunk)
                        if len(head) < 8192:
                            head += chunk[:8192 - len(head)]
                text = head.decode("utf-8", errors="replace")
                redacted = CommandResult(
                    argv_list, stdout=text).to_dict()["stdout"]
                script = {
                    "path": str(script_path),
                    "sha256": digest.hexdigest(),
                    "size": size,
                    "preview": redacted[:2000],
                    "truncated": size > len(head),
                }
            except OSError as exc:
                script = {"path": str(script_path),
                          "sha256": "", "size": 0,
                          "preview": "",
                          "error": _exc_note(exc)}
        # A local ``python -m pkg.mod`` also executes every
        # package __init__ on the way in (crazy308):
        # swapping one after approval is unpreviewed code
        # exactly like swapping __main__, so their hashes
        # ride in the digest material too.
        _bound308 = []
        # Crazy356: a previewed script's local imports are
        # code that will run too; swapping an imported
        # helper after approval is unpreviewed code exactly
        # like swapping the script, so their hashes ride
        # in the digest material as well.
        _bound_files356 = list(self._module_bound_files(
            argv_list, workdir))
        if script_path is not None and _prog(
                argv_list[0] if argv_list else "") in (
                "python", "python3", "py"):
            for _extra356 in self._local_import_bound_files(
                    script_path, workdir):
                if _extra356 not in _bound_files356:
                    _bound_files356.append(_extra356)
        for _extra308 in _bound_files356:
            try:
                _h308 = hashlib.sha256(
                    _extra308.read_bytes()).hexdigest()
            except OSError:
                _h308 = ""
            _bound308.append(
                {"path": str(_extra308), "sha256": _h308})
        if script is not None and _bound308:
            script["also_bound"] = _bound308
        material = "\x00".join(
            [str(a) for a in argv_list]
            + [str(workdir), cls.level,
               script["sha256"] if script else ""]
            + [b["path"] + "=" + b["sha256"]
               for b in _bound308])
        return {
            "argv": argv_list,
            "cwd": str(workdir),
            "classification": cls.level,
            "category": cls.category,
            "reason": cls.reason,
            "script": script,
            "digest": hashlib.sha256(
                material.encode("utf-8", "surrogatepass")
            ).hexdigest(),
        }

    def _module_bound_files(self, argv, workdir):
        """Package __init__ files a local ``python -m``
        will execute importing the named module (crazy308),
        confined to the workspace root like the script."""
        if not argv or not all(
                isinstance(a, str) for a in argv):
            return []
        if _prog(argv[0]) not in ("python", "python3", "py"):
            return []
        if "-m" not in argv:
            return []
        idx = argv.index("-m")
        if idx + 1 >= len(argv):
            return []
        parts = argv[idx + 1].split(".")
        if not all(p.isidentifier() for p in parts):
            return []
        out = []
        for depth in range(1, len(parts) + 1):
            cand = workdir.joinpath(
                *parts[:depth]) / "__init__.py"
            try:
                resolved = cand.resolve()
            except OSError:
                continue
            if resolved.is_file() and (
                    resolved == self.root
                    or self.root in resolved.parents):
                out.append(resolved)
        return out

    def _local_import_bound_files(self, script_path, workdir):
        """Local modules a previewed Python script imports
        (crazy356), confined to the workspace root like
        the script. Stdlib/site imports have no local
        file and are not bound; the walk is bounded and
        cycle-safe, and a parse failure binds nothing
        extra (the script itself is already bound)."""
        import ast as _ast356
        out = []
        seen = set()
        try:
            seen.add(script_path.resolve())
        except OSError:
            return out
        queue = [script_path]
        while queue and len(out) < 64:
            current = queue.pop(0)
            try:
                tree = _ast356.parse(
                    current.read_bytes().decode(
                        "utf-8", errors="replace"))
            except (OSError, SyntaxError, ValueError):
                continue
            names = []
            for node in _ast356.walk(tree):
                if isinstance(node, _ast356.Import):
                    names.extend(
                        (alias.name, 0, ())
                        for alias in node.names)
                elif isinstance(node, _ast356.ImportFrom):
                    names.append((
                        node.module or "", node.level,
                        tuple(alias.name
                              for alias in node.names)))
            for dotted, level, subs in names:
                parts = [p for p in dotted.split(".") if p]
                if not all(p.isidentifier() for p in parts):
                    continue
                if level:
                    bases = [current.parent]
                    for _ in range(level - 1):
                        bases = [b.parent for b in bases]
                else:
                    bases = [current.parent, workdir,
                             self.root]
                candidates = []
                for base in bases:
                    if parts:
                        target = base.joinpath(*parts)
                        candidates.extend((
                            target.with_suffix(".py"),
                            target / "__init__.py"))
                        for sub in subs:
                            if sub.isidentifier():
                                candidates.extend((
                                    target / (sub + ".py"),
                                    target / sub
                                    / "__init__.py"))
                    else:
                        for sub in subs:
                            if sub.isidentifier():
                                candidates.extend((
                                    base / (sub + ".py"),
                                    base / sub
                                    / "__init__.py"))
                for cand in candidates:
                    try:
                        resolved = cand.resolve()
                    except OSError:
                        continue
                    if resolved in seen:
                        continue
                    if resolved.is_file() and (
                            resolved == self.root
                            or self.root in resolved.parents):
                        seen.add(resolved)
                        out.append(resolved)
                        queue.append(resolved)
                        if len(out) >= 64:
                            break
        return out

    def _script_operand(self, argv, workdir) -> Optional[Path]:
        if not argv or not all(isinstance(a, str) for a in argv):
            return None
        prog = _prog(argv[0])
        candidate = None
        if prog in ("python", "python3", "py", "node", "ruby",
                    "perl", "php", "deno", "bun", "bash", "sh",
                    # Next interpreters (crazy253).
                    "tsx", "ts-node", "lua", "rscript",
                    "julia", "swift", "dart", "elixir",
                    "groovy", "java", "go",
                    # Next interpreters (crazy271).
                    "awk", "gawk", "sed", "tclsh", "wish",
                    "osascript", "kotlin", "scala",
                    "clojure", "racket", "guile", "sbcl",
                    "octave",
                    # Next interpreters (crazy291).
                    "ksh", "zsh", "fish", "csh", "tcsh",
                    "raku", "mawk", "nawk",
                    # Next interpreters (crazy308).
                    "dash", "ash", "mksh", "yash", "elvish",
                    "xonsh", "nu", "nushell", "runghc",
                    "janet", "bb", "clj", "jq", "yq", "mix",
                    "zig",
                    # Next interpreters (crazy326).
                    "cmd", "wscript", "cscript", "kotlinc",
                    "expect", "crystal", "nim", "env",
                    "command",
                    # Next interpreters (crazy344).
                    "perl6", "ccl", "ecl", "gosh",
                    "chibi-scheme", "mit-scheme", "chez",
                    "hy", "fennel", "wren", "squirrel",
                    "newlisp", "picolisp", "m4", "bc", "dc",
                    "gnuplot", "maxima", "gap", "sage",
                    "scilab"):
            _skip_next = False
            for arg in argv[1:]:
                if _skip_next:
                    _skip_next = False
                    continue
                # Inline-code flags are per-interpreter
                # (crazy237: sh -e is errexit, not inline
                # code, and its preview lost the script).
                if arg == "-m" and prog in (
                        "python", "python3", "py"):
                    # A local module is the script that
                    # will run (crazy291): bind its file
                    # (or package __main__) in the preview
                    # so a swap after approval refuses.
                    # Stdlib modules have no local file.
                    _idx291 = argv.index(arg)
                    if _idx291 + 1 >= len(argv):
                        return None
                    _parts291 = argv[_idx291 + 1].split(".")
                    if not all(_p291.isidentifier()
                               for _p291 in _parts291):
                        return None
                    _base291 = workdir.joinpath(*_parts291)
                    for _cand291 in (
                            _base291.with_suffix(".py"),
                            _base291 / "__main__.py"):
                        try:
                            _res291 = _cand291.resolve()
                        except OSError:
                            continue
                        if _res291.is_file() and (
                                _res291 == self.root or
                                self.root in _res291.parents):
                            return _res291
                    return None
                if arg == "-c" and prog in (
                        "python", "python3", "py",
                        "bash", "sh", "ksh", "zsh", "fish",
                        "csh", "tcsh", "dash", "ash", "mksh",
                        "yash", "elvish", "xonsh", "nu",
                        "nushell"):
                    return None
                if arg == "-e" and prog in (
                        "node", "ruby", "perl", "lua",
                        "tsx", "ts-node", "julia",
                        "osascript", "kotlin", "scala",
                        "clojure", "racket", "raku", "runghc",
                        "janet", "bb", "clj", "mix", "zig",
                        "perl6", "ccl", "ecl", "gosh",
                        "chibi-scheme", "mit-scheme", "chez",
                        "fennel", "wren", "squirrel",
                        "newlisp", "bc", "gnuplot"):
                    return None
                if arg == "-c" and prog in ("hy",):
                    return None
                if arg in ("-f", "--script") and prog in (
                        "awk", "gawk", "sed", "php", "sbcl",
                        "mawk", "nawk", "jq", "yq", "kotlinc"):
                    continue
                # Wrapper/subcommand tokens are not the
                # script (crazy326): cmd /c, crystal run,
                # nim r, env VAR=1 python, command python.
                if arg in ("/c", "/C") and prog == "cmd":
                    continue
                if arg == "run" and prog == "crystal":
                    continue
                if arg in ("r", "run") and prog == "nim":
                    continue
                if prog in ("env", "command") and (
                        re.fullmatch(
                            r"[A-Za-z_][A-Za-z0-9_]*=\S*",
                            arg)
                        or _prog(arg) in (
                            "python", "python3", "py",
                            "node", "ruby", "perl", "php",
                            "bash", "sh", "hy", "fennel",
                            "gosh", "raku", "lua", "julia",
                            "dart", "swift")):
                    continue
                if arg in ("-e", "-c", "eval") and prog in (
                        "wscript", "cscript", "kotlinc",
                        "expect", "crystal", "nim"):
                    return None
                if arg in ("--eval", "-c") and prog in (
                        "sbcl", "octave", "guile"):
                    return None
                if arg == "-r" and prog == "php":
                    return None
                # Flag values are not the script (crazy237:
                # python -W ignore previewed "ignore"), and
                # deno/bun's run subcommand is not either.
                if arg in ("-W", "-X") or (
                        arg == "-d" and prog == "php") or (
                        arg == "-o" and prog in (
                            "bash", "sh")) or (
                        arg == "--max-old-space-size"
                        and prog == "node"):
                    _skip_next = True
                    continue
                if arg == "run" and prog in (
                        "deno", "bun", "go", "mix", "zig"):
                    continue
                if not arg.startswith("-"):
                    candidate = arg
                    break
        elif prog in ("powershell", "pwsh"):
            low = [a.lower() for a in argv]
            if "-file" in low:
                idx = low.index("-file")
                if idx + 1 < len(argv):
                    candidate = argv[idx + 1]
            elif len(argv) > 1 and \
                    argv[1].lower().endswith(".ps1"):
                candidate = argv[1]
        elif "/" in argv[0] or "\\" in argv[0]:
            candidate = argv[0]
        if not candidate:
            return None
        path = Path(candidate.replace("\\", "/"))
        resolved = (path if path.is_absolute()
                    else workdir / path)
        try:
            resolved = resolved.resolve()
        except OSError:
            return None
        if resolved != self.root and \
                self.root not in resolved.parents:
            return None
        return resolved if resolved.is_file() else None

    def run(self, argv: Sequence[str], *, approved: bool = False,
            timeout_s: Optional[float] = None,
            cwd: Optional[str] = None,
            stdin_text: str = "",
            approved_preview: Optional[str] = None
            ) -> CommandResult:
        # Only an exact True is approval: "false"/1/objects
        # from a corrupt gate must never execute approval work.
        approved = approved is True
        argv = list(argv) if isinstance(argv, (list, tuple)) else []
        started = time.time()
        # Cwd first (crazy184): classification, protected
        # destinations and script identity are judged from
        # the directory the command will actually run in.
        try:
            workdir = self._confine_cwd(cwd)
        except (ValueError, TypeError, OSError) as exc:
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category="cwd", detail=_exc_note(exc),
                cwd=str(self.root))
            self._record(result)
            return result
        try:
            cls = self.classify(argv, cwd=cwd)
        except Exception as exc:
            self.last_classify_error = _exc_note(exc)
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category="classify_error",
                detail=("classification failed, command not "
                        f"run: {_exc_note(exc)}"),
                cwd=str(workdir))
            self._record(result)
            return result
        if getattr(cls, "level", None) not in (
                SAFE_READ, APPROVAL, REFUSED):
            # Unknown classification is never a run lane.
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category="classify_error",
                detail="classification level unknown; command "
                       "not run",
                cwd=str(workdir))
            self._record(result)
            return result
        if cls.level == REFUSED:
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category=cls.category, detail=cls.reason,
                cwd=str(workdir))
            self._record(result)
            return result
        if approved_preview is not None:
            # Preview-bound approval (crazy184): the digest
            # the approver saw must still describe this exact
            # argv+cwd+script content, or nothing runs.
            _now = self.preview(argv, cwd=cwd)
            if not isinstance(approved_preview, str) or \
                    approved_preview != _now["digest"]:
                result = CommandResult(
                    argv, False, None, classification=REFUSED,
                    category="preview_changed",
                    detail=("approved preview changed since "
                            "approval; command not run, "
                            "re-approve the current preview"),
                    cwd=str(workdir))
                self._record(result)
                return result
        if cls.level == APPROVAL and not approved:
            result = CommandResult(
                argv, False, None, classification=APPROVAL,
                category=cls.category,
                detail="needs approval: " + (cls.reason or
                                             cls.category),
                cwd=str(workdir))
            self._record(result)
            return result
        if self._kill_tripped():
            result = CommandResult(
                argv, False, None, classification=cls.level,
                category=cls.category,
                detail=("kill switch tripped"
                        + (f" ({self.last_kill_error})"
                           if self.last_kill_error else "")),
                cwd=str(workdir))
            self._record(result)
            return result
        # Protected canonical root via cwd (crazy116): classify
        # sees only the runner root, so a destructive git run
        # whose cwd sits inside a protected folder is refused
        # here even when approved. Global options are parsed,
        # not assumed away (crazy138): "git -C . checkout" from
        # a protected cwd has subcommand checkout and an
        # effective tree of cwd + -C/--work-tree, and an
        # ancestor effective tree overlaps the protected root
        # inside it.
        _git_sub, _git_rest, _git_effective = "", [], workdir
        if _prog(argv[0]) == "git":
            _i = 1
            while _i < len(argv) and argv[_i].startswith("-") \
                    and argv[_i] != "--":
                _a = argv[_i]
                if _a in ("-C", "--work-tree") \
                        and _i + 1 < len(argv):
                    _t = Path(argv[_i + 1].replace("\\", "/"))
                    _git_effective = _t if _t.is_absolute() \
                        else workdir / _t
                    _i += 2
                    continue
                if _a.startswith("--work-tree="):
                    _t = Path(_a.split("=", 1)[1]
                              .replace("\\", "/"))
                    _git_effective = _t if _t.is_absolute() \
                        else workdir / _t
                elif _a.startswith("-C") and len(_a) > 2:
                    _t = Path(_a[2:].replace("\\", "/"))
                    _git_effective = _t if _t.is_absolute() \
                        else workdir / _t
                elif _a in ("--git-dir", "-c") \
                        and _i + 1 < len(argv):
                    _i += 1
                _i += 1
            if _i < len(argv):
                _git_sub = argv[_i]
                _git_rest = list(argv[_i + 1:])
        from friday.protected_roots import overlaps_protected
        if _git_sub and self._protected_destructive_git(
                _git_sub, _git_rest) and overlaps_protected(
                    _git_effective,
                    list(self.protected_roots) + list(
                        getattr(self, "_protected_shapes",
                                []) or []),
                    platform_name=self.platform_name):
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category="git_protected",
                detail=("refused: destructive git in a "
                        "protected canonical root, even "
                        "approved"),
                cwd=str(workdir))
            self._record(result)
            return result
        # Safe-read git must not execute repository-configured
        # commands: a workspace repo's .git/config can name an
        # fsmonitor/pager/hooks/external-diff/filter/textconv
        # command that plain `git status`/`diff` would run.
        # Known exec keys are neutralised with trusted overrides
        # below; driver/include config that overrides cannot
        # name (filter/textconv drivers, included config files)
        # downgrades the run to approval unless already approved.
        extra_env: Dict[str, str] = {}
        git_safe = _prog(argv[0]) == "git" \
            and cls.level == SAFE_READ and not (
                len(argv) > 1 and argv[1] in (
                    "--version", "-v", "--help", "-h"))
        if git_safe:
            try:
                danger = self._git_config_danger(workdir, argv)
            except Exception as exc:
                danger = ("could not be inspected ("
                          + _exc_note(exc) + ")")
            if danger and not approved:
                result = CommandResult(
                    argv, False, None, classification=APPROVAL,
                    category="git_repo_config",
                    detail=("needs approval: repository config "
                            f"{danger} can execute commands "
                            "during a git read"),
                    cwd=str(workdir))
                self._record(result)
                return result
            extra_env = {
                # Global/system config is outside the workspace
                # and can carry the same exec keys; discovery
                # stops at the workspace root.
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_ATTR_NOSYSTEM": "1",
                "GIT_CEILING_DIRECTORIES": str(self.root.parent),
            }
        # Resolve the real executable; python means this interpreter.
        exe_argv = list(argv)
        builtin = False
        if _prog(argv[0]) in ("python", "python3", "py"):
            exe_argv[0] = sys.executable
        elif "/" not in argv[0] and "\\" not in argv[0]:
            # Resolve bare names via absolute PATH entries,
            # never cwd (shutil.which searches cwd first on
            # Windows; the fallback accepts only an absolute
            # hit outside cwd, for injected resolvers).
            from friday.bounded_subprocess import \
                resolve_executable as _resolve_exe
            _found = _resolve_exe(argv[0])
            if not _found:
                _which_found = shutil.which(argv[0])
                if _which_found and (os.path.isabs(_which_found) or (len(_which_found) >= 3 and _which_found[1] == ':' and _which_found[2] in '\\/') or _which_found.startswith('\\\\')) \
                        and os.path.normcase(os.path.dirname(
                            _which_found)) != os.path.normcase(
                            os.getcwd()):
                    _found = _which_found
            if _prog(argv[0]) in _NATIVE_BUILTINS and (
                    os.name == "nt" or not _found or any(
                        re.fullmatch(r"/[a-zA-Z](:.*)?", a)
                        for a in argv[1:])):
                # Native lane wins on Windows (consistent cmd
                # semantics even if a GNU port is on PATH) and
                # whenever cmd-style /flags are used anywhere.
                builtin = True
            elif _found:
                _found_path = Path(_found)
                try:
                    _found_real = _found_path.resolve()
                except Exception:  # noqa: BLE001
                    _found_real = _found_path
                if _found_real == self.root or \
                        self.root in _found_real.parents:
                    # PATH planted inside the workspace: a
                    # same-named workspace binary is code
                    # execution, not the allowlisted program.
                    result = CommandResult(
                        argv, False, None,
                        classification=APPROVAL,
                        category="workspace_program",
                        detail=(f"{argv[0]} resolves inside the "
                                "workspace; refusing to run it "
                                "as the allowlisted program"),
                        cwd=str(workdir))
                    self._record(result)
                    return result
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
        if stdin_text is None:
            stdin_text = ""
        if not isinstance(stdin_text, str) \
                or len(stdin_text) > 100000:
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category="stdin",
                detail="stdin must be a string of at most 100k",
                cwd=str(workdir))
            self._record(result)
            return result
        if timeout_s is None:
            timeout = self.default_timeout_s
        elif isinstance(timeout_s, bool) or not isinstance(
                timeout_s, (int, float)) or timeout_s <= 0 \
                or timeout_s > 3600 or (
                    isinstance(timeout_s, float)
                    and not math.isfinite(timeout_s)):
            result = CommandResult(
                argv, False, None, classification=REFUSED,
                category="timeout", detail="invalid timeout",
                cwd=str(workdir))
            self._record(result)
            return result
        else:
            timeout = float(timeout_s)
        timeout = min(timeout, 3600.0)
        if git_safe and not builtin:
            # Trusted overrides win over repo/global config:
            # no fsmonitor, pager, hooks, external diff,
            # credential helper, auto-gc or ext transport, and
            # no index write (--no-optional-locks) during a read.
            exe_argv = [exe_argv[0], "--no-optional-locks",
                        "-c", "core.fsmonitor=",
                        "-c", "core.pager=cat",
                        "-c", "diff.external=",
                        "-c", f"core.hooksPath={os.devnull}",
                        "-c", "credential.helper=",
                        "-c", "gc.auto=0",
                        "-c", "protocol.ext.allow=never",
                        ] + exe_argv[1:]
        if _prog(argv[0]) in ("ping", "ping6") \
                and cls.level == SAFE_READ and not builtin:
            # Bound the probe even when the caller gave no
            # count (POSIX ping otherwise runs forever).
            has_count = any(
                a in ("-c", "--count")
                or a.startswith(("--count=", "-c"))
                and len(a) > 2
                or (self.platform_name == "win32" and (
                    a == "-n" or a.startswith("-n")
                    and len(a) > 2))
                for a in argv[1:])
            if not has_count:
                flag = "-n" if self.platform_name == "win32" \
                    else "-c"
                exe_argv = [exe_argv[0], flag, "4"] + exe_argv[1:]
        if not self._sem.acquire(timeout=5):
            result = CommandResult(
                argv, False, None, classification=cls.level,
                category=cls.category,
                detail="terminal concurrency budget full; retry",
                cwd=str(workdir))
            self._record(result)
            return result
        try:
            result = (self._run_builtin(argv, cls, workdir, started,
                                        timeout)
                      if builtin else
                      self._execute(exe_argv, argv, cls, workdir,
                                    timeout, stdin_text, started,
                                    extra_env=extra_env))
        finally:
            self._sem.release()
        self._record(result)
        return result

    def _run_builtin(self, argv, cls, workdir, started,
                     timeout=None) \
            -> CommandResult:
        """Native bounded equivalent of a shell builtin.

        Classification (allowlist, approval, secret paths) has
        already run; every path touched here must additionally
        resolve inside the workspace root, writes never overwrite
        an existing destination, and output is capped like a
        spawned process.  No shell is involved anywhere.
        """
        prog = _prog(argv[0])
        args = list(argv[1:])
        # Native lane honours the same deadline/kill as a
        # spawned process: long loops check in, and a stop
        # mid-write is reported as partial, never success.
        _deadline = (started + timeout) if isinstance(
            timeout, (int, float)) and not isinstance(
            timeout, bool) and timeout > 0 else None

        class _Stopped(Exception):
            pass

        def check():
            if self._kill_tripped():
                raise _Stopped("kill switch tripped")
            if _deadline is not None and time.time() >= _deadline:
                raise _Stopped("timed out")


        def done(ok, out="", err="", detail="",
                 truncated=False, timed_out=False):
            out, trunc = self._cap(out)
            return CommandResult(
                argv, ok=ok, returncode=0 if ok else 1,
                stdout=out, stderr=err, timed_out=timed_out,
                truncated=trunc or truncated,
                classification=cls.level, category=cls.category,
                detail=detail, cwd=str(workdir),
                duration_s=round(time.time() - started, 3))

        def confined(arg):
            if _is_device_operand(arg):
                return None
            if _has_ads(arg) or self._home_spelling(arg) \
                    or re.match(r"^[A-Za-z]:", arg) \
                    or arg.startswith(("\\\\", "\\")):
                # Same spelling rules as classify: the builtin
                # lane must not touch a literal ~/C: segment
                # the approver read as a home/absolute path.
                # (A real absolute path inside the root arrives
                # in host spelling and resolves below.)
                if not (os.name == "nt" and re.match(
                        r"^[A-Za-z]:[\\/]", arg)):
                    return None
            p = Path(arg.replace("\\", "/"))
            target = (p if p.is_absolute() else workdir / p)
            try:
                target = target.resolve()
            except Exception as exc:
                self.last_confine_error = (
                    f"builtin path {arg!r} could not be "
                    f"resolved: {_exc_note(exc)}")
                return None
            if target == self.root or self.root in target.parents:
                return target
            return None

        try:
            check()
            if prog == "echo":
                return done(True, " ".join(args) + "\n")
            if prog == "pwd":
                return done(True, str(workdir) + "\n")
            if prog == "ver":
                return done(True, f"{platform.system()} "
                                  f"{platform.release()}\n")
            if prog in ("dir", "ls"):
                bare = recursive = False
                paths = []
                for a in args:
                    low = a.lower()
                    if low in ("/b", "-1"):
                        bare = True
                    elif low in ("/s", "-r", "--recursive"):
                        recursive = True
                    elif (re.fullmatch(r"/[a-z](:.*)?", low)
                            or (a.startswith("-") and a != "-")) \
                            and low not in ("/a", "-a", "-l", "-la",
                                            "-al", "--all"):
                        return done(False, err=f"unsupported "
                                               f"flag {a}\n")
                    elif low not in ("/a", "-a", "-l", "-la",
                                     "-al", "--all"):
                        paths.append(a)
                targets = [confined(p) for p in paths] or [workdir]
                if any(t is None for t in targets):
                    return done(False, detail="path outside "
                                              "workspace refused")
                lines = []
                listing_truncated = False
                for t in targets:
                    if not t.exists():
                        return done(False, err=f"not found: {t}\n")
                    if t.is_file():
                        lines.append(t.name if bare else str(t))
                        continue
                    # Collect bounded, then sort: materialising
                    # a whole recursive tree to show 5000 names
                    # is the unbounded read this lane must avoid.
                    entries = []
                    for e in (t.rglob("*") if recursive
                              else t.iterdir()):
                        check()
                        entries.append(e)
                        if len(entries) >= 5000:
                            listing_truncated = True
                            break
                    entries.sort()
                    for e in entries:
                        name = (str(e.relative_to(t)) if recursive
                                else e.name)
                        lines.append(name if bare else
                                     name + ("/" if e.is_dir()
                                             else ""))
                return done(
                    True, "\n".join(lines)
                    + ("\n" if lines else "")
                    + ("...[listing truncated at 5000 "
                       "entries]\n"
                       if listing_truncated else ""),
                    truncated=listing_truncated)
            if prog in ("type", "cat", "head", "tail", "wc"):
                count = 10
                paths = []
                i = 0
                while i < len(args):
                    a = args[i]
                    if a in ("-n", "--lines") and i + 1 < len(args):
                        count = int(args[i + 1])
                        i += 2
                    elif re.fullmatch(r"-\d+", a):
                        count = int(a[1:])
                        i += 1
                    elif a.startswith("-") and a != "-":
                        return done(False, err=f"unsupported "
                                               f"flag {a}\n")
                    else:
                        paths.append(a)
                        i += 1
                if not paths:
                    return done(False, err="no file given\n")
                if len(paths) > 50 or count <= 0:
                    return done(False, err="too many files or "
                                           "bad line count\n")
                out = []
                for p in paths:
                    check()
                    t = confined(p)
                    if t is None:
                        return done(False, detail="path outside "
                                                  "workspace refused")
                    if not t.is_file():
                        return done(False, err=f"not a file: {p}\n")
                    # Bounded reads only: never pull a whole
                    # huge file into memory to show a capped
                    # output. wc streams counts in chunks.
                    limit = max(self.max_output_chars * 4, 65536)
                    if prog == "wc":
                        lines = words = size = 0
                        in_word = False
                        with t.open("rb") as handle:
                            while True:
                                check()
                                chunk = handle.read(65536)
                                if not chunk:
                                    break
                                size += len(chunk)
                                lines += chunk.count(b"\n")
                                for byte in chunk:
                                    is_space = byte in b" \t\r\n\v\f"
                                    if not is_space and not in_word:
                                        words += 1
                                    in_word = not is_space
                        text = f"{lines} {words} {size} {p}\n"
                    elif prog == "tail":
                        size = t.stat().st_size
                        with t.open("rb") as handle:
                            if size > limit:
                                handle.seek(size - limit)
                            raw = handle.read(limit)
                        text = raw.decode("utf-8",
                                          errors="replace")
                        text = "\n".join(
                            text.splitlines()[-count:]) + "\n"
                    else:
                        with t.open("rb") as handle:
                            raw = handle.read(limit)
                        text = raw.decode("utf-8",
                                          errors="replace")
                        if prog == "head":
                            text = "\n".join(
                                text.splitlines()[:count]) + "\n"
                    out.append(text)
                return done(True, "".join(out))
            if prog in ("mkdir", "touch"):
                paths = [a for a in args
                         if a not in ("-p", "--parents")]
                if len(paths) > 50:
                    return done(False, err="too many paths\n")
                if not paths:
                    return done(False, err="no path given\n")
                for p in paths:
                    check()
                    t = confined(p)
                    if t is None:
                        return done(False, detail="path outside "
                                                  "workspace refused")
                    if prog == "mkdir":
                        t.mkdir(parents=True, exist_ok=False)
                    else:
                        t.parent.mkdir(parents=True, exist_ok=True)
                        t.touch(exist_ok=True)
                return done(True)
            if prog in ("copy", "cp", "move", "mv", "ren",
                        "rename"):
                paths = [a for a in args if not a.startswith(
                    ("/", "-"))]
                if len(paths) != 2:
                    return done(False, err="source and "
                                           "destination required\n")
                src, dst = confined(paths[0]), confined(paths[1])
                if src is None or dst is None:
                    return done(False, detail="path outside "
                                              "workspace refused")
                if not src.exists():
                    return done(False, err=f"not found: "
                                           f"{paths[0]}\n")
                if dst.is_dir():
                    dst = dst / src.name
                if dst.exists() or dst.is_symlink():
                    return done(False, err="destination exists; "
                                           "refusing to overwrite\n")
                if src.is_dir():
                    # copytree/move would follow symlinks inside
                    # the tree and pull outside content in (or
                    # push workspace content out): refuse any
                    # symlink, bounded walk.
                    entries = 0
                    for entry in src.rglob("*"):
                        check()
                        entries += 1
                        if entries > 5000 or entry.is_symlink():
                            return done(
                                False,
                                err="directory contains a "
                                    "symlink or is too large; "
                                    "refusing\n")
                elif src.is_symlink():
                    return done(False, err="source is a symlink; "
                                           "refusing\n")
                dst.parent.mkdir(parents=True, exist_ok=True)
                check()
                if prog in ("copy", "cp"):
                    def _copy_file(s_, d_):
                        d_.parent.mkdir(parents=True,
                                        exist_ok=True)
                        with open(s_, "rb") as fin, \
                                open(d_, "xb") as fout:
                            while True:
                                check()
                                chunk = fin.read(262144)
                                if not chunk:
                                    break
                                fout.write(chunk)
                        shutil.copystat(s_, d_)
                    if src.is_dir():
                        dst.mkdir(parents=True, exist_ok=False)
                        for entry in sorted(src.rglob("*")):
                            check()
                            target = dst / entry.relative_to(src)
                            if entry.is_dir():
                                target.mkdir(parents=True,
                                             exist_ok=True)
                            else:
                                _copy_file(entry, target)
                    else:
                        _copy_file(src, dst)
                else:
                    shutil.move(str(src), str(dst))
                check()
                return done(True)
        except _Stopped as exc:
            partial = prog in (
                "mkdir", "touch", "copy", "cp", "move", "mv",
                "ren", "rename")
            return done(
                False, err=f"{prog}: {_exc_note(exc)}\n",
                detail=(f"{_exc_note(exc)}; write may have "
                        "partially applied before the stop"
                        if partial else _exc_note(exc)),
                timed_out=str(exc) == "timed out")
        except (OSError, ValueError) as exc:
            partial = prog in (
                "mkdir", "touch", "copy", "cp", "move", "mv",
                "ren", "rename")
            return done(
                False,
                err=f"{prog}: {_exc_note(exc)}\n",
                detail=("write may have partially applied "
                        "before the failure"
                        if partial else ""))
        return done(False, err=f"{prog} not implemented\n")

    def _execute(self, exe_argv, argv, cls, workdir, timeout,
                 stdin_text, started,
                 extra_env: Optional[Dict[str, str]] = None
                 ) -> CommandResult:
        env = self._scrubbed_env()
        if extra_env:
            env.update(extra_env)
        kwargs: Dict[str, Any] = dict(
            cwd=str(workdir), env=env,
            stdin=subprocess.PIPE if stdin_text else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace")
        if os.name == "nt":
            kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        try:
            proc = self._popen(exe_argv, **kwargs)
        except Exception as exc:
            return CommandResult(
                argv, False, None, classification=cls.level,
                category=cls.category,
                detail="spawn failed: " + _exc_note(exc),
                cwd=str(workdir),
                duration_s=time.time() - started)
        # Streaming capped readers: output can never balloon RAM,
        # and kill/timeout are honoured during the run (B-C9/H7).
        cap_bytes = max(self.max_output_chars * 4, 65536)
        buffers: Dict[str, list] = {"out": [], "err": []}
        sizes = {"out": 0, "err": 0}
        overflow = threading.Event()
        io_errors: Dict[str, str] = {}

        def reader(stream, key):
            try:
                while True:
                    chunk = stream.read(8192)
                    if not chunk:
                        break
                    if not isinstance(chunk, str):
                        raise TypeError("non-text process output")
                    sizes[key] += len(chunk)
                    if sizes[key] <= cap_bytes:
                        buffers[key].append(chunk)
                    else:
                        overflow.set()
            except Exception as exc:
                io_errors[key] = (
                    f"{key} reader failed: "
                    + _exc_note(exc))

        threads = []
        for stream, key in ((proc.stdout, "out"),
                            (proc.stderr, "err")):
            if stream is not None:
                t = threading.Thread(target=reader,
                                     args=(stream, key), daemon=True)
                t.start()
                threads.append(t)
        writer_thread = None
        if stdin_text and proc.stdin is not None:
            def writer():
                try:
                    proc.stdin.write(stdin_text)
                    proc.stdin.close()
                except Exception as exc:
                    io_errors["stdin"] = (
                        "stdin writer failed (input may be "
                        "partial/unconsumed): "
                        + _exc_note(exc))
            writer_thread = threading.Thread(
                target=writer, daemon=True)
            writer_thread.start()
        timed_out = killed = False
        kill_error = ""
        poll_error = ""
        deadline = time.time() + timeout
        while True:
            try:
                if proc.poll() is not None:
                    break
            except Exception as exc:
                poll_error = _exc_note(exc)
                kill_error = self._kill_tree(proc)
                break
            if self._kill_tripped():
                killed = True
                kill_error = self._kill_tree(proc)
                break
            if overflow.is_set() and sizes["out"] + sizes["err"] \
                    > cap_bytes * 4:
                kill_error = self._kill_tree(proc)
                break
            if time.time() > deadline:
                timed_out = True
                kill_error = self._kill_tree(proc)
                break
            time.sleep(min(0.02, max(0.0, deadline - time.time())))
        # Shared cleanup deadlines: sequential per-phase waits
        # stacked to ~16s after a timeout/kill (5+5 wait,
        # 2+2 readers, 2 writer) while holding a concurrency
        # slot. Each phase now shares one budget.
        wait_error = ""
        wait_deadline = time.monotonic() + 5.0
        try:
            proc.wait(timeout=max(
                0.0, wait_deadline - time.monotonic()))
        except Exception as exc:
            wait_error = _exc_note(exc)
            kill_error = kill_error or self._kill_tree(proc)
            try:
                proc.wait(timeout=max(
                    0.0, wait_deadline - time.monotonic()))
            except Exception as exc2:
                wait_error += "; second wait: " \
                    + _exc_note(exc2)
        join_deadline = time.monotonic() + 2.0
        readers_alive = False
        for t in threads:
            t.join(timeout=max(
                0.0, join_deadline - time.monotonic()))
            readers_alive = readers_alive or t.is_alive()
        if writer_thread is not None:
            writer_thread.join(timeout=max(
                0.0, join_deadline - time.monotonic()))
            if writer_thread.is_alive():
                io_errors.setdefault(
                    "stdin",
                    "stdin writer still running; input "
                    "delivery unproven")
        out = "".join(buffers["out"])
        err = "".join(buffers["err"])
        out, trunc_out = self._cap(out)
        err, trunc_err = self._cap(err)
        truncated = (trunc_out or trunc_err
                     or overflow.is_set() or readers_alive)
        # Soft truncation (past the display cap) keeps the
        # existing ok+truncated contract; blowing the hard
        # cap (4x) means the result is materially incomplete
        # and must not read as success.
        hard_overflow = sizes["out"] + sizes["err"] > cap_bytes * 4
        detail = ("killed: kill switch tripped during run" if killed
                  else f"timed out after {timeout:g}s; process tree "
                       "killed" if timed_out
                  else "output hard cap exceeded; result incomplete"
                  if hard_overflow
                  else "output truncated at cap"
                  if overflow.is_set() else "")
        extras = []
        if poll_error:
            extras.append("poll failed: " + poll_error)
        if kill_error:
            extras.append("kill failed: " + kill_error)
        if wait_error:
            extras.append("wait failed: " + wait_error)
        extras.extend(io_errors[k] for k in sorted(io_errors))
        if readers_alive:
            extras.append(
                "output reader still running; output partial")
        if extras:
            detail = "; ".join(
                [d for d in (detail, *extras) if d])
        returncode = proc.returncode
        if isinstance(returncode, bool) or not isinstance(
                returncode, int):
            returncode = None
        return CommandResult(
            argv, ok=(returncode == 0 and not timed_out
                      and not killed and not io_errors
                      and not readers_alive
                      and not wait_error and not kill_error
                      and not poll_error
                      and not hard_overflow),
            returncode=returncode, stdout=out, stderr=err,
            duration_s=round(time.time() - started, 3),
            timed_out=timed_out, truncated=truncated,
            classification=cls.level, category=cls.category,
            detail=detail, cwd=str(workdir))

    @staticmethod
    def _kill_tree(proc) -> str:
        """Kill the tree; "" only when death is proven or
        the tree kill succeeded, else a typed error note.

        Shared hard-kill semantics (friday.process_kill):
        Windows has no signal.SIGKILL/os.killpg, a failed
        taskkill falls back to the direct kill but stays a
        named error here (helpers may survive a direct-only
        kill, so the result must not read clean), and
        taskkill 128 counts only for a provably dead child.
        """
        from friday.process_kill import hard_kill_tree
        pgid = proc.pid if os.name != "nt" and isinstance(
            proc, subprocess.Popen) else None
        outcome = hard_kill_tree(proc, pgid=pgid)
        if outcome.tree:
            return ""
        return "; ".join(outcome.errors) or "kill unproven"

    def run_string(self, text: str, **kwargs) -> CommandResult:
        try:
            argv = parse_command_string(text)
        except ValueError as exc:
            result = CommandResult(
                ["[refused command]"], False, None,
                classification=REFUSED,
                category="injection", detail=_exc_note(exc),
                cwd=str(self.root))
            self._record(result)
            return result
        return self.run(argv, **kwargs)

    def _record(self, result: CommandResult) -> None:
        try:
            from friday.secrets_text import redact
            # Detail/category can embed raw argv/path values:
            # redact + bound before history, audit callback or
            # any caller-visible result carries them.
            # Bound before redacting: the redaction patterns
            # must never run over unbounded attacker text.
            # Redact a wider window than emitted so a secret
            # straddling the emit cap is recognised whole.
            result.detail = redact(
                result.detail[:5000] if isinstance(
                    result.detail, str) else "")[:1000]
            result.category = redact(
                result.category[:1000] if isinstance(
                    result.category, str) else "")[:128]
            # Audit/history get the same sanitised verdict as
            # to_dict: a contradictory ok/returncode/timed_out
            # must not fabricate success in the record.
            _clean = result.to_dict()
            if not isinstance(_clean, dict):
                _clean = {}
            _argv = _clean.get("argv")
            if not isinstance(_argv, list):
                # A result-like object whose serialisation
                # omits argv must still record (serialised
                # append is the invariant), with argv
                # redacted here rather than dropped or raw.
                _raw_argv = getattr(result, "argv", [])
                _argv = [redact(str(a))[:500]
                         for a in _raw_argv[:64]] \
                    if isinstance(_raw_argv, (list, tuple)) \
                    else []
            entry = {
                # PII-redacted argv, same as serialisation
                # (crazy253: history kept door-code/employee
                # argv whole while to_dict redacted it).
                "argv": _argv,
                "ok": _clean.get("ok") is True,
                "returncode": _clean.get("returncode"),
                "classification": _clean.get(
                    "classification", REFUSED),
                "category": result.category,
                "detail": result.detail,
                "duration_s": _clean.get("duration_s", 0.0),
                "timed_out": _clean.get("timed_out") is True,
                "truncated": _clean.get("truncated") is True,
                "ts": time.time()}
        except Exception as exc:
            self.last_audit_error = (
                "audit entry build failed: "
                + _exc_note(exc))
            log.warning("%s", self.last_audit_error)
            result.detail = "; ".join(
                d for d in (result.detail,
                            "audit failed: "
                            + self.last_audit_error) if d)
            return
        with self._history_lock:
            self.history.append(entry)
            del self.history[:-200]
        if self.audit:
            try:
                self.audit(dict(entry))
                self.last_audit_error = ""
            except Exception as exc:
                # Persistence failure must not read clean:
                # name it on the result and the runner.
                self.last_audit_error = (
                    "audit callback failed: "
                    + _exc_note(exc))
                log.warning("%s", self.last_audit_error)
                result.detail = "; ".join(
                    d for d in (result.detail,
                                "audit failed: "
                                + self.last_audit_error) if d)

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
        info["errors"] = []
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
            else:
                info["battery_percent"] = None
                info["plugged_in"] = None
        except Exception as exc:
            info.setdefault("ram_total_gb", None)
            info.setdefault("ram_available_gb", None)
            info.setdefault("cpu_percent", None)
            info.setdefault("battery_percent", None)
            info.setdefault("plugged_in", None)
            info["errors"].append(
                "psutil system info unavailable: "
                + _exc_note(exc))
        return info

    def processes(self, limit: int = 50) -> List[dict]:
        if isinstance(limit, bool) or not isinstance(
                limit, (int, float)) or (
                    isinstance(limit, float)
                    and not math.isfinite(limit)):
            limit = 50
        elif limit > 500:
            limit = 500
        elif limit < 0:
            limit = 0
        else:
            limit = int(limit)
        try:
            import psutil
            rows = []
            skipped = 0
            first_error = ""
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
                except Exception as exc:
                    # Dead/access-denied processes are
                    # legitimately skipped, but the list is
                    # partial and must not read complete.
                    skipped += 1
                    first_error = first_error or _exc_note(exc)
                    continue
            self.last_processes_error = (
                f"{skipped} process(es) skipped: {first_error}"
                if skipped else "")
            def _rss(row):
                value = row.get("rss_mb")
                if isinstance(value, bool) or not isinstance(
                        value, (int, float)):
                    return 0
                if isinstance(value, int):
                    return max(-10 ** 9, min(10 ** 9, value))
                return value if math.isfinite(value) else 0
            rows.sort(key=lambda r: -_rss(r))
            return rows[:limit]
        except Exception as exc:
            self.last_processes_error = (
                "process enumeration failed: "
                + _exc_note(exc))
            log.warning("%s", self.last_processes_error)
            return []

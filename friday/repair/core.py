"""Self-repair pipeline: diagnose -> patch in isolated copy -> prove
with tests -> promote only on proof -> rollback snapshot -> audit.

Hard rules (plan v3 section 5.4 / phase 7, Shreesh's spec):
- Existing code is never deleted or replaced before the replacement
  has passed targeted + golden tests in an isolated copy/worktree.
- Consequential patches (safety/credentials/auth/payment surfaces,
  deletions, many files, new dependencies) need explicit human
  approval even after tests pass.
- A repair budget and loop prevention stop fix/regress thrash.
- The kill switch can stop a repair at any stage; the original tree
  is untouched until promotion, and promotion itself rolls back on
  any failure mid-write.
Stdlib only. The patch *author* (model/human) is injected; this
module is the proof gate, not the brain.
"""
from __future__ import annotations

import hashlib
import json
import math
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

CONSEQUENTIAL_MARKERS = (
    "safety", "credential", "auth", "payment", "gateway", "autonomy",
    "profile/model", "kill", "secret", "keyring", "broker",
    # The proof gate itself, its tests, and secret/config files:
    # a patch that weakens the gate or the golden tests must never
    # auto-promote on the strength of those same tests.
    "repair/", "tests/", ".env", "secrets_text", "terminal/",
    "sqlite_guard", "conftest", "pytest.ini", "setup.cfg",
    "tox.ini", "sitecustomize", "usercustomize",
    # CI/build definitions execute with repo credentials and
    # dependency manifests decide what code gets installed:
    # neither may auto-promote on test proof alone.
    ".github/workflows/", ".gitlab-ci", "azure-pipelines",
    "jenkinsfile", "dockerfile", "makefile", "setup.py",
    "pipfile", "poetry.lock", "uv.lock", "cargo.lock",
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "friday/kernel/", "friday/api/", "friday/daemon/",
    # Backup/restore secret exclusion, placeholder-key and
    # leak-scan surfaces: weakening them must not auto-promote
    # on the strength of tests alone either.
    "friday/hardening/", "placeholder_keys",
    "friday/escalation/",
    # Event/recovery/observability verdicts and the core
    # IO helpers decide delivery, redaction and durability
    # for every other surface: weakening them must not
    # auto-promote on test proof alone either.
    "friday/events/", "friday/recovery/",
    "friday/observability/", "friday/atomic_io",
    "friday/bounded_io",
)
_IGNORE = shutil.ignore_patterns(
    ".git", "__pycache__", ".venv*", "node_modules", ".pytest_cache",
    ".hypothesis", "*.pyc",
    # Secrets/runtime never enter the copy patched code runs in:
    ".env", ".env.*", ".envrc", "*.db", "*.sqlite", "*.sqlite3",
    "*.db-wal", "*.db-shm", "*.db-journal",
    "*.sqlite-wal", "*.sqlite-shm", "*.sqlite-journal",
    "credentials*", "security", "friday_data", "jarvis_memory",
    "profiles", "*.log",
    # Credential stores under their everyday names: the
    # copy runs unapproved patch code, so none of these may
    # be readable inside it.
    ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    "auth.json", "logins.json", "key4.db", "cert9.db",
    "kubeconfig", ".kube", ".docker", ".azure",
    "service-account*.json", "wallet.dat",
    # Key material under any name never enters the copy that
    # unapproved patch code runs in.
    "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "id_rsa*",
    "id_ed25519*", "id_ecdsa*", "id_dsa*", "*.ppk",
    ".ssh", ".aws", ".gnupg",
    "secrets*", "*token*", "*.kdbx",
    # Credential files under everyday data-file names
    # (extension-scoped so code modules stay in the copy):
    "secret.json", "secret.txt", "secret.yaml", "secret.yml",
    "password.txt", "passwords.txt", "password.json",
    "passwd.txt", "apikey.txt", "apikey.json", "api_key.txt",
    "api_key.json", "api-key.txt", "api-key.json",
    "session.json", "sessions.json", "cookie.txt",
    "cookies.txt", "cookies.json", "seed_phrase.txt",
    "seed-phrase.txt", "mnemonic.txt", "wallet.json",
    "wallet.txt", "ssh_key", "ssh_key.txt", "keystore",
    "keystore.json", "private.json", "private.txt",
    "otp.txt", "totp.txt", "backup_codes.txt",
    "recovery_codes.txt", "vault.json", "auth.txt",
    "auth.yaml", "auth.yml", "*.secret",
    "security_answer.*", "secret_answer.*", "ssh_key.*",
    "encryption_key.*", "signing_key.*", "access_key.*",
    "private_key.*", "keypair.*", "keyring.*",
    "passphrase.json", "passphrase.txt", "pass_phrase.*",
    "seed_phrase.*", "mnemonic.*", "backup_code*",
    "recovery_code*", "oauth.json", "oauth.txt",
    "bearer.json", "bearer.txt", "vault.txt",
    "vault.yaml", "vault.yml", "sessionid*",
    "cookie_jar*")
_MAX_PATCH_BYTES = 2_000_000
_MAX_PATCH_FILES = 200
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)})


def _redact(text: Any, limit: int = 2000) -> str:
    """Secret-shaped text never reaches audit/panel/logs.
    Diagnosis summaries, rationales and exception strings are
    attacker/model-influenced and may carry a pasted key."""
    out = text if isinstance(text, str) else str(text or "")
    # Bound before scanning: only the head can survive the
    # limit, and a huge rationale must not stall the gate.
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or limit < 0:
        limit = 2000
    out = out[:max(limit * 4, 4000)]
    try:
        from friday.secrets_text import redact as _shared_redact
        out = _shared_redact(out)
    except Exception:  # noqa: BLE001 - local patterns still run
        pass
    out = _SECRET_RE.sub("[redacted]", out)
    out = re.sub(r"(nvapi|gsk|sk-or|sk|AIza)[-_A-Za-z0-9]{8,}",
                 r"\1-[redacted]", out)
    out = re.sub(r"Bearer\s+\S+", "Bearer [redacted]", out)
    out = re.sub(r"(?i)\b(password|passwd|api[_-]?key|token|"
                 r"secret|authorization|x-api-key)\b(\s*[:=]\s*)"
                 r"[^\s,;]+", r"\1\2[redacted]", out)
    # Underscore-glued label values (test_password_<value> in
    # a failing-test name) are values too.
    out = re.sub(r"(?i)(?<![A-Za-z0-9])(password|passwd)"
                 r"[_-][^\s,;/]+", r"\1_[redacted]", out)
    out = re.sub(r"AKIA[0-9A-Z]{16}", "[redacted]", out)
    return out[:limit]


def _exc_note(exc: BaseException, limit: int = 300) -> str:
    return _redact(f"{type(exc).__name__}: {exc}", limit)


def _safe_rel(rel: Any) -> Optional[str]:
    """Canonical relative patch path or None. Rejects absolute/
    drive/UNC/ADS/reserved/trailing-dot-space/control shapes
    that escape or alias on Windows, and normalises ./ and
    duplicate separators so duplicate detection is exact."""
    if not isinstance(rel, str) or not rel or len(rel) > 512:
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in rel):
        return None
    norm = rel.replace("\\", "/")
    if norm.startswith("/") or ":" in norm:
        # Absolute, drive, or NTFS alternate data stream.
        return None
    parts = []
    for part in norm.split("/"):
        if part == "":
            return None
        if part == ".":
            continue
        if part == ".." or part != part.strip() \
                or part.endswith("."):
            return None
        stem = part.split(".")[0].lower()
        if stem in _RESERVED_NAMES:
            return None
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


def _has_symlink_component(root: Path, rel: str) -> bool:
    """True when any existing component of root/rel (including
    the final one) is a symlink: following it would read or
    write outside the tree the gate believes it is in."""
    current = Path(root)
    if current.is_symlink():
        return True
    for part in rel.split("/"):
        current = current / part
        if current.is_symlink():
            return True
        if not current.exists():
            break
    return False
_SECRET_RE = re.compile(
    r"(nvapi-[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{16,}|"
    r"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path) -> str:
    """Streaming hash: snapshot/source files are never loaded
    whole just to compare or record them."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _now() -> float:
    return time.time()


def _write_exact(path: Path, content: str) -> None:
    """Write patch content byte-for-byte. Text mode on Windows
    translates \n to \r\n, which broke the byte-exact promotion
    verify and rolled back every gated approve on the PC while
    Linux stayed green. Bytes in, bytes out, every platform."""
    path.write_bytes(content.encode("utf-8"))


def _unique_tmp(dst: Path) -> Path:
    """Fresh temp file beside ``dst`` that is never a pre-planted
    symlink: a predictable ``<name>.repair-tmp`` could be a link
    to a victim file, and writing/replacing through it would
    clobber the target and promote the link itself."""
    import tempfile
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        dir=str(dst.parent), prefix=dst.name + ".repair-",
        suffix=".tmp")
    os.close(fd)
    return Path(name)


def _replace(tmp: Path, dst: Path) -> None:
    """os.replace, retrying once after clearing a read-only bit on
    the destination (Windows refuses to replace a read-only file;
    POSIX does not). A proven patch must not roll back over a
    permission bit the repair itself is authorised to replace."""
    try:
        os.replace(tmp, dst)
    except PermissionError:
        if not dst.exists():
            raise
        dst.chmod(dst.stat().st_mode | stat.S_IWRITE)
        # Retry through replace_atomic: the failure may have been
        # a transient Windows sharing hold, not the read-only bit.
        from friday.atomic_io import replace_atomic
        replace_atomic(tmp, dst)


# ---------------------------------------------------------------- diagnose
@dataclass
class Diagnosis:
    kind: str                      # traceback|test_failure|log|unknown
    summary: str
    exception: str = ""
    files: List[str] = field(default_factory=list)
    failing_tests: List[str] = field(default_factory=list)
    fingerprint: str = ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "summary": self.summary,
                "exception": self.exception, "files": self.files,
                "failing_tests": self.failing_tests,
                "fingerprint": self.fingerprint}


def diagnose(text: str) -> Diagnosis:
    """Parse a traceback / pytest output / log excerpt. Never raises,
    even on empty, binary-ish or huge input."""
    text = (text if isinstance(text, str) else "")[-200_000:]
    files: List[str] = []
    for m in re.finditer(r'File "([^"]+)", line \d+', text):
        p = _redact(m.group(1).replace("\\", "/"), 512)
        if p not in files and len(files) < 100:
            files.append(p)
    failing = []
    for m in re.finditer(r"^(?:FAILED|ERROR)\s+(\S+)", text, re.M):
        name = _redact(m.group(1), 512)
        if name not in failing and len(failing) < 100:
            failing.append(name)
    exc, summary, kind = "", "", "unknown"
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in reversed(lines):
        m = re.match(r"^([\w.]+(?:Error|Exception|Warning|Interrupt|"
                     r"Exit|Timeout|Failure)?):\s*(.*)$", ln)
        if m and ("Traceback" in text or m.group(1)[0].isupper()):
            exc, summary = m.group(1), ln[:300]
            break
    if "Traceback (most recent call last)" in text:
        kind = "traceback"
    elif failing:
        kind = "test_failure"
        summary = summary or f"{len(failing)} failing test(s)"
    elif re.search(r"\b(ERROR|CRITICAL|FATAL)\b", text):
        kind = "log"
        summary = summary or next(
            (ln[:300] for ln in lines if "ERROR" in ln), "log error")
    if not summary:
        summary = (lines[-1][:300] if lines else "no error text supplied")
    summary = _redact(summary, 300)
    norm = re.sub(r"0x[0-9a-fA-F]+|\d+", "#", summary)
    fp = _sha(f"{kind}|{exc}|{norm}|{sorted(failing)}".encode())[:16]
    return Diagnosis(kind, summary, exc, files, failing, fp)


# ---------------------------------------------------------------- proposal
@dataclass
class PatchProposal:
    """Full new contents per relative path; None means delete (only
    ever executed at promotion, after proof)."""
    files: Dict[str, Optional[str]]
    rationale: str = ""
    author: str = "model"

    def validate(self) -> List[str]:
        problems: List[str] = []
        if not isinstance(self.files, dict) or not self.files:
            return ["empty patch"]
        if len(self.files) > _MAX_PATCH_FILES:
            problems.append("patch touches too many files")
        if not isinstance(self.rationale, str) \
                or len(self.rationale) > 20000:
            problems.append("rationale must be bounded text")
        if not isinstance(self.author, str) \
                or len(self.author) > 200:
            problems.append("author must be bounded text")
        total = 0
        seen: Dict[str, str] = {}
        for rel, content in self.files.items():
            safe = _safe_rel(rel)
            if safe is None:
                problems.append(f"unsafe path: {_redact(rel, 200)}")
                continue
            if ".git" in [part.casefold() for part in
                          PurePosixPath(safe).parts]:
                # .GIT aliases .git on case-insensitive volumes.
                problems.append(f"refuses to patch .git: {safe}")
            if any(0xD800 <= ord(c) <= 0xDFFF for c in safe):
                problems.append(
                    f"path is not encodable text: {safe}")
            if any(len(part.encode("utf-8")) > 255
                   for part in PurePosixPath(safe).parts):
                problems.append(
                    f"path component too long: {safe}")
            # NFC/NFD spellings are one file on
            # normalisation-insensitive volumes, exactly
            # like case variants.
            import unicodedata
            folded = unicodedata.normalize(
                "NFC", safe).casefold()
            if folded in seen:
                # a/b.py vs a\\b.py, ./a.py vs a.py, A.py vs
                # a.py: one effective file, two approvals.
                problems.append(
                    f"duplicate effective path: {safe}")
            seen[folded] = safe
            if content is not None:
                if not isinstance(content, str):
                    problems.append(
                        f"patch content must be text: {safe}")
                    continue
                try:
                    total += len(content.encode("utf-8"))
                except UnicodeEncodeError:
                    problems.append(
                        f"patch content is not encodable text: {safe}")
                    continue
                if total > _MAX_PATCH_BYTES:
                    # Already refused for size: scanning every
                    # remaining huge file is the unbounded work
                    # the cap exists to stop.
                    continue
                try:
                    from friday.secrets_text import contains_secret
                    secret_found = contains_secret(content)
                except Exception:  # noqa: BLE001 - unscanned != clean
                    secret_found = True
                if secret_found or _SECRET_RE.search(content):
                    problems.append(f"secret-looking content in {safe}")
        if total > _MAX_PATCH_BYTES:
            problems.append("patch too large")
        return problems

    @property
    def patch_hash(self) -> str:
        """Approval binding. Length-prefixed canonical form:
        plain concatenation collided ({"ab": "c"} hashed the
        same as {"a": "bc"}), so one approval could bind a
        different patch. 32 hex chars, not 16."""
        h = hashlib.sha256()
        files = self.files if isinstance(self.files, dict) else {}
        for rel in sorted(files, key=lambda r: str(r)):
            c = files[rel]
            # Type-tagged: an int/bytes/non-str key or content
            # hashed identically to empty text, so one
            # approval could bind a different patch shape.
            rel_bytes = (
                f"{type(rel).__name__}:{rel}").encode(
                    "utf-8", "surrogatepass")
            h.update(len(rel_bytes).to_bytes(8, "big"))
            h.update(rel_bytes)
            if c is None:
                h.update(b"D")
            elif isinstance(c, str):
                body = c.encode("utf-8", "surrogatepass")
                h.update(b"W")
                h.update(len(body).to_bytes(8, "big"))
                h.update(body)
            elif isinstance(c, (bytes, bytearray)):
                h.update(b"Y")
                h.update(len(c).to_bytes(8, "big"))
                h.update(bytes(c))
            else:
                body = (
                    f"{type(c).__module__}."
                    f"{type(c).__qualname__}:"
                    f"{repr(c)[:1000]}").encode(
                        "utf-8", "surrogatepass")
                h.update(b"O")
                h.update(len(body).to_bytes(8, "big"))
                h.update(body)
        return h.hexdigest()[:32]

    def is_consequential(self) -> bool:
        if not isinstance(self.files, dict):
            return True
        if len(self.files) > 5:
            return True
        for rel, content in self.files.items():
            # Backslash spellings alias the same Windows path:
            # friday\repair\core.py is the proof gate itself.
            low = str(rel).replace("\\", "/").lower()
            if content is None:
                return True                      # any deletion
            if any(m in low for m in CONSEQUENTIAL_MARKERS):
                return True
            base_name = low.rsplit("/", 1)[-1]
            if low.endswith((".ps1", ".bat", ".cmd", ".sh",
                             ".bash", ".zsh")):
                # Executable scripts run with the user's
                # privileges outside the test sandbox.
                return True
            if base_name.startswith("requirements") \
                    and base_name.endswith(".txt") or \
                    low.endswith((
                        "pyproject.toml", "cargo.toml",
                        "package.json", "go.mod", "go.sum",
                        "gemfile", "gemfile.lock",
                        "composer.json", "composer.lock",
                        "build.gradle", "settings.gradle",
                        "cmakelists.txt", ".pre-commit-config.yaml",
                        ".pre-commit-config.yml",
                        "bitbucket-pipelines.yml", ".travis.yml",
                        "appveyor.yml", ".csproj", ".fsproj",
                        ".sln")) or \
                    ".circleci/" in low:
                return True                      # dependency change
        return False


@dataclass
class TestResult:
    __test__ = False
    passed: int = 0
    failed: int = 0
    output: str = ""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return isinstance(self.passed, int) \
            and not isinstance(self.passed, bool) \
            and isinstance(self.failed, int) \
            and not isinstance(self.failed, bool) \
            and self.failed == 0 and self.passed > 0 \
            and self.timed_out is False


# Env keys a patch-test child may inherit. Everything else --
# API keys, tokens, cloud credentials, proxy settings -- stays
# out: the patch under test is model-authored code running
# BEFORE human approval, so it gets a scrubbed environment,
# an isolated HOME/TMP inside the copy, no stdin, its own
# process group (timeout kills the whole tree, not just
# pytest), and POSIX resource caps where available. This is
# containment, not a VM: network syscalls are not blocked at
# OS level, which is why consequential patches still need
# approval and the env carries no credentials to exfiltrate.
_ENV_ALLOWLIST = (
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR",
    "COMSPEC", "LANG", "LC_ALL", "TZ", "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
)


def _sandbox_env(cwd: Path) -> Dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_ALLOWLIST
           if k in os.environ}
    sandbox_home = Path(cwd) / ".repair-sandbox-home"
    sandbox_tmp = Path(cwd) / ".repair-sandbox-tmp"
    sandbox_home.mkdir(parents=True, exist_ok=True)
    sandbox_tmp.mkdir(parents=True, exist_ok=True)
    env.update({
        "FRIDAY_DRY_RUN": "1",
        "NO_PROXY": "*", "no_proxy": "*",
        "http_proxy": "", "https_proxy": "",
        "HTTP_PROXY": "", "HTTPS_PROXY": "",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "HOME": str(sandbox_home),
        "USERPROFILE": str(sandbox_home),
        "TMP": str(sandbox_tmp), "TEMP": str(sandbox_tmp),
        "TMPDIR": str(sandbox_tmp),
        "XDG_CACHE_HOME": str(sandbox_home / ".cache"),
        "XDG_CONFIG_HOME": str(sandbox_home / ".config"),
        "APPDATA": str(sandbox_home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(sandbox_home / "AppData" / "Local"),
    })
    return env


def _limit_resources() -> None:  # POSIX preexec only
    try:
        import resource
        # 2 GiB address space, 120s CPU, 64 MiB file writes,
        # no core dumps. Best-effort: a platform without a
        # limit must not stop the proof from running.
        for res, cap in ((resource.RLIMIT_AS, 2 * 1024 ** 3),
                         (resource.RLIMIT_CPU, 120),
                         (resource.RLIMIT_FSIZE, 64 * 1024 ** 2),
                         (resource.RLIMIT_CORE, 0)):
            try:
                _soft, hard = resource.getrlimit(res)
                resource.setrlimit(
                    res, (cap, hard if hard != resource.RLIM_INFINITY
                          and hard < cap else cap))
            except (ValueError, OSError) as exc:
                logger.warning("repair resource limit not applied "
                               "(%s)", type(exc).__name__)
    except Exception as exc:  # noqa: BLE001
        logger.warning("repair resource limits unavailable (%s); "
                       "proof runs with existing containment only",
                       type(exc).__name__)


# A patch test must not flood the proof gate: output goes to
# files in the sandbox tmp (never an unbounded pipe buffer in
# this process), the tree is killed past this many bytes, and
# only a bounded tail is read back for the verdict.
_MAX_RUNNER_OUTPUT_BYTES = 64 * 1024 * 1024
_RUNNER_TAIL_BYTES = 256 * 1024


def _job_limit_flags() -> int:
    """Windows Job Object limits for the repair test tree:
    kill-on-close (no straggler outlives the gate), an active
    process cap, and per-process + job memory caps. Pure so
    the flag arithmetic is testable off Windows."""
    kill_on_close = 0x00002000
    active_process = 0x00000008
    process_memory = 0x00000100
    job_memory = 0x00000200
    return kill_on_close | active_process | process_memory \
        | job_memory


def _assign_windows_job(proc) -> Any:
    """Best-effort Job Object containment on Windows (the real
    OS sandbox AppContainer would need a packaged identity
    this process does not have; a job at least caps memory/
    processes and kills the tree when the handle closes).
    Any failure degrades to the existing containment and
    returns None -- it must never stop the proof running."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]

        class _IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in (
                "ReadOperationCount", "WriteOperationCount",
                "OtherOperationCount", "ReadTransferCount",
                "WriteTransferCount", "OtherTransferCount")]

        class _ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimits),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = \
            _job_limit_flags()
        limits.BasicLimitInformation.ActiveProcessLimit = 64
        limits.ProcessMemoryLimit = 2 * 1024 ** 3
        limits.JobMemoryLimit = 4 * 1024 ** 3
        # JobObjectExtendedLimitInformation = 9
        if not kernel32.SetInformationJobObject(
                job, 9, ctypes.byref(limits),
                ctypes.sizeof(limits)):
            kernel32.CloseHandle(job)
            return None
        handle = int(getattr(proc, "_handle", 0) or 0)
        if not handle or not kernel32.AssignProcessToJobObject(
                job, handle):
            kernel32.CloseHandle(job)
            return None
        return job
    except Exception as exc:  # noqa: BLE001
        logger.warning("repair windows job containment failed "
                       "(%s); degraded containment",
                       type(exc).__name__)
        return None


def _close_windows_job(job) -> None:
    if job is None:
        return
    try:
        import ctypes
        # Closing the last job handle with KILL_ON_JOB_CLOSE
        # terminates any straggler the tree left behind.
        ctypes.WinDLL("kernel32").CloseHandle(job)
    except Exception as exc:  # noqa: BLE001
        logger.warning("repair windows job close failed (%s); "
                       "stragglers may survive", type(exc).__name__)


def _kill_tree(proc) -> bool:
    """Kill the runner tree; True only when a kill was delivered."""
    try:
        if os.name == "posix":
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True, timeout=10, check=True)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("repair kill-tree failed (%s); trying "
                       "direct kill", type(exc).__name__)
        try:
            proc.kill()
            return True
        except Exception as exc2:  # noqa: BLE001
            logger.warning("repair direct kill failed (%s); "
                           "runner may still be alive",
                           type(exc2).__name__)
            return False


def _read_tail(path: Path, limit: int) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > limit:
                handle.seek(size - limit)
            return handle.read(limit).decode(
                "utf-8", errors="replace")
    except OSError as exc:
        logger.warning("repair runner output unreadable (%s)",
                       type(exc).__name__)
        return ""


def _safe_test_target(target: Any) -> Optional[str]:
    """Pytest target confined to the isolated copy: relative
    path under tests/, optional ::node id, never an option
    (-p/--collect-only injects plugins/flags), never absolute
    or parent-escaping (diagnosis text is untrusted)."""
    if not isinstance(target, str) or not target \
            or len(target) > 512 or target.startswith("-"):
        return None
    path_part, sep, node = target.partition("::")
    safe = _safe_rel(path_part)
    if safe is None:
        return None
    if sep:
        if not node or any(c.isspace() or ord(c) < 0x20
                           for c in node) or ".." in node:
            return None
        return f"{safe}::{node}"
    return safe


def default_test_runner(cwd: Path, targets: List[str],
                        timeout: float = 900.0) -> TestResult:
    """Run pytest in the isolated copy, sandboxed (see above)."""
    try:
        timeout_value = float(timeout)
    except (TypeError, ValueError, OverflowError):
        timeout_value = float("nan")
    if isinstance(timeout, bool) \
            or not isinstance(timeout, (int, float)) \
            or not math.isfinite(timeout_value) \
            or timeout_value <= 0:
        timeout_value = 900.0
    timeout = min(timeout_value, 3600.0)
    if isinstance(targets, str):
        targets = [targets]
    safe_targets = []
    for target in targets or []:
        safe = _safe_test_target(target)
        if safe is None:
            return TestResult(
                0, 1, "test target refused (outside the isolated "
                f"copy or an option): {_redact(target, 200)}")
        safe_targets.append(safe)
    if not safe_targets:
        return TestResult(0, 1, "no test targets: no proof")
    targets = safe_targets
    env = _sandbox_env(Path(cwd))
    popen_kwargs: Dict[str, Any] = {}
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
        popen_kwargs["preexec_fn"] = _limit_resources
    elif os.name == "nt":
        popen_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    tmp_dir = Path(env["TMPDIR"])
    out_path = tmp_dir / "pytest-stdout.log"
    err_path = tmp_dir / "pytest-stderr.log"
    job = None
    timed_out = flooded = False
    try:
        with out_path.open("wb") as out_fh, \
                err_path.open("wb") as err_fh:
            proc = subprocess.Popen(
                [sys.executable, "-m", "pytest", "-q",
                 "-p", "no:cacheprovider", *targets],
                cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                stdout=out_fh, stderr=err_fh, **popen_kwargs)
            job = _assign_windows_job(proc)
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
                try:
                    produced = out_path.stat().st_size \
                        + err_path.stat().st_size
                except OSError:
                    produced = 0
                if produced > _MAX_RUNNER_OUTPUT_BYTES:
                    flooded = True
                    break
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
            killed = True
            if timed_out or flooded:
                killed = _kill_tree(proc)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                proc.wait(timeout=10)
    except OSError as exc:
        # pytest/cwd/interpreter vanished: a failed proof, never
        # an exception escaping the repair gate.
        return TestResult(0, 1, "test runner could not start: "
                          + _exc_note(exc, 2000))
    finally:
        _close_windows_job(job)
    out = _read_tail(out_path, _RUNNER_TAIL_BYTES) \
        + _read_tail(err_path, _RUNNER_TAIL_BYTES)
    if timed_out or flooded:
        reason = (f"timed out after {timeout}s" if timed_out
                  else "exceeded the output cap")
        return TestResult(
            0, 1,
            f"test runner {reason}; process tree "
            f"{'killed' if killed else 'kill FAILED, may still run'}. "
            f"{out[-2000:]}"[:2000],
            timed_out=timed_out)
    passed = failed = 0
    m = re.search(r"(\d+) passed", out)
    if m:
        passed = int(m.group(1))
    m = re.search(r"(\d+) (?:failed|error)", out)
    if m:
        failed = int(m.group(1))
    if proc.returncode != 0 and failed == 0:
        failed = 1
    return TestResult(passed, failed, out[-4000:])


def targeted_tests_for(proposal: PatchProposal,
                       diagnosis: Diagnosis) -> List[str]:
    targets = [t for t in (
        _safe_test_target(t)
        for t in (diagnosis.failing_tests or [])[:100])
        if t and t.startswith("tests/")]
    files = proposal.files if isinstance(proposal.files, dict) \
        else {}
    for rel in files:
        p = PurePosixPath(str(rel).replace("\\", "/"))
        if p.suffix == ".py" and p.parts and p.parts[0] == "friday":
            guess = "tests/" + "/".join(p.parts[:-1]) + \
                    f"/test_{p.stem}.py"
            if guess not in targets:
                targets.append(guess)
    return targets


# ---------------------------------------------------------------- audit
def _audit_safe(value: Any, depth: int = 0,
                _state=None) -> Any:
    """JSON-safe, redacted audit field. Custom objects were
    written via json default=str (their __str__ can carry a
    secret), NaN wrote invalid JSON, and a huge int crashed
    record() outright."""
    if depth > 8:
        if _state is not None:
            _state.append(True)
        return "[withheld: too deep]"
    if isinstance(value, str):
        return _redact(value, 2000)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if value.bit_length() <= 127 \
            else "[withheld: huge int]"
    if isinstance(value, float):
        return value if math.isfinite(value) \
            else "[withheld: non-finite]"
    if isinstance(value, (list, tuple)):
        if len(value) > 1000 and _state is not None:
            _state.append(True)
        return [_audit_safe(v, depth + 1, _state)
                for v in list(value)[:1000]]
    if isinstance(value, dict):
        if len(value) > 1000 and _state is not None:
            _state.append(True)
        out = {}
        for k, v in list(value.items())[:1000]:
            safe_key = _redact(str(k), 200)
            if safe_key in out:
                # Nested keys redacting to one name silently
                # overwrote the first entry, unflagged.
                if _state is not None:
                    _state.append(True)
                suffix = 2
                while f"{safe_key}#{suffix}" in out:
                    suffix += 1
                safe_key = f"{safe_key}#{suffix}"
            out[safe_key] = _audit_safe(v, depth + 1, _state)
        return out
    return f"[withheld: {type(value).__name__}]"


def _strict_json_loads(text: str):
    """JSON with duplicate object keys refused: last-wins
    parsing let one audit line carry two prev/hash values
    where different readers see different chains."""
    def _no_dupes(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key: {key}")
            obj[key] = value
        return obj
    return json.loads(
        text, object_pairs_hook=_no_dupes,
        parse_constant=lambda c: (_ for _ in ()).throw(
            ValueError(f"non-finite JSON constant {c}")))


class AuditTrail:
    """Append-only hash-chained JSONL. Tampering breaks verify()."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _last_hash(self) -> str:
        if not self.path.exists():
            return "genesis"
        from friday.bounded_io import tail_lines
        # A trailing blank line must not reset the chain to
        # genesis: find the last non-blank entry.
        lines = [l for l in tail_lines(self.path, 100) if l.strip()]
        last = lines[-1] if lines else ""
        if not last:
            return "genesis"
        try:
            data = _strict_json_loads(last)
            if not isinstance(data, dict):
                return "corrupt"
            digest = data.get("hash")
            return digest if isinstance(digest, str) and digest \
                else "corrupt"
        except ValueError:
            return "corrupt"

    def record(self, event: str, **fields: Any) -> dict:
        if self.path.is_symlink() or (
                self.path.exists()
                and self.path.is_file()
                and self.path.stat().st_nlink > 1):
            # Appending through a link writes the chain into
            # someone else's file (verify already refuses to
            # trust a linked trail).
            raise ValueError(
                "audit trail path is linked; refusing to "
                "append through a link")
        with self._lock:
            # Nested containers redact too: a secret one level
            # down is still written to the audit file. Reserved
            # chain fields cannot be overridden by callers.
            try:
                from friday.secrets_text import redact_obj
                safe_fields = redact_obj({
                    k: v for k, v in fields.items()
                    if k not in ("ts", "event", "prev", "hash")})
                if not isinstance(safe_fields, dict):
                    safe_fields = {}
            except Exception:  # noqa: BLE001 - withhold raw
                safe_fields = {}
            _trunc_state: list = []
            # Top-level field names are caller-controlled too:
            # bound/redact them like nested keys, flagging
            # truncation and de-colliding shortened names.
            _bounded_fields = {}
            for k, v in safe_fields.items():
                safe_key = _redact(str(k), 200)
                if safe_key != k:
                    _trunc_state.append(True)
                if safe_key in _bounded_fields:
                    _trunc_state.append(True)
                    suffix = 2
                    while f"{safe_key}#{suffix}" in \
                            _bounded_fields:
                        suffix += 1
                    safe_key = f"{safe_key}#{suffix}"
                _bounded_fields[safe_key] = v
            safe_fields = {
                k: _audit_safe(v, 0, _trunc_state)
                for k, v in _bounded_fields.items()}
            # A huge nested field must not bloat the audit file
            # (or slow every tail read): keep small scalars and
            # say the rest was truncated, never silently.
            try:
                _encoded = json.dumps(safe_fields)
            except (TypeError, ValueError):
                _encoded = ""
            if len(_encoded) > 32768:
                safe_fields = {
                    k: v for k, v in safe_fields.items()
                    if isinstance(v, (str, int, float, bool))
                    and len(str(v)) <= 2000}
                safe_fields["_truncated"] = True
            elif _trunc_state:
                safe_fields["_truncated"] = True
            entry = {"ts": _now(),
                     "event": _redact(event, 200), **safe_fields,
                     "prev": self._last_hash()}
            entry["hash"] = _sha(json.dumps(
                entry, sort_keys=True).encode())[:24]
            # A torn previous write left no trailing
            # newline: appending straight onto it fused two
            # entries into one corrupt line and lost both.
            needs_newline = False
            try:
                if self.path.exists() \
                        and self.path.stat().st_size > 0:
                    with self.path.open("rb") as fh:
                        fh.seek(-1, os.SEEK_END)
                        needs_newline = fh.read(1) != b"\n"
            except OSError:
                needs_newline = False
            with self.path.open("a", encoding="utf-8",
                                newline="") as fh:
                if needs_newline:
                    fh.write("\n")
                fh.write(json.dumps(entry) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            return entry

    def entries(self, limit: int = 5000) -> List[dict]:
        """Newest ``limit`` entries, tail-read (bounded bytes)."""
        if not self.path.exists() and not self.path.is_symlink():
            return []
        if not self.path.is_file() or self.path.is_symlink() \
                or self.path.stat().st_nlink > 1:
            # A linked trail is someone else's history;
            # record/verify already refuse to trust it.
            return [{"event": "corrupt_line"}]
        from friday.bounded_io import tail_lines
        # Strict int: a float limit silently truncated the
        # tail presented as the requested history.
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = 5000
        limit = max(0, min(limit, 100000))
        out = []
        for line in tail_lines(
                self.path, limit,
                max_bytes=min(16 * 1024 * 1024,
                              max(65536, limit * 4096))):
            if not line.strip():
                continue
            try:
                entry = _strict_json_loads(line)
                out.append(entry if isinstance(entry, dict)
                           else {"event": "corrupt_line"})
            except ValueError:
                out.append({"event": "corrupt_line"})
        return out

    def verify(self) -> bool:
        from friday.bounded_io import iter_lines_capped
        prev = "genesis"
        if not self.path.exists() and not self.path.is_symlink():
            return True
        if not self.path.is_file() or self.path.is_symlink() \
                or self.path.stat().st_nlink > 1:
            return False
        for line in iter_lines_capped(self.path):
            if not line.strip():
                continue
            try:
                entry = _strict_json_loads(line)
            except ValueError:
                entry = {"event": "corrupt_line"}
            if not isinstance(entry, dict) or \
                    entry.get("prev") != prev:
                return False
            body = {k: v for k, v in entry.items() if k != "hash"}
            expect = _sha(json.dumps(
                body, sort_keys=True, default=str).encode())[:24]
            if entry.get("hash") != expect:
                return False
            prev = entry["hash"]
        return True


# ---------------------------------------------------------------- pipeline
@dataclass
class RepairOutcome:
    status: str       # promoted|rejected_tests|needs_approval|denied|
    #                   budget_exhausted|loop_detected|killed|busy|
    #                   invalid_patch|corrupt_worktree|failed_rolled_back|
    #                   no_golden_tests|runner_error
    detail: str = ""
    repair_id: str = ""
    snapshot_id: str = ""
    diagnosis: Optional[dict] = None
    tests: Optional[dict] = None
    consequential: bool = False

    def to_dict(self) -> dict:
        return {"status": self.status, "detail": self.detail,
                "repair_id": self.repair_id,
                "snapshot_id": self.snapshot_id,
                "diagnosis": self.diagnosis, "tests": self.tests,
                "consequential": self.consequential}


class RepairPipeline:
    def __init__(self, source_root: Path, work_root: Path, *,
                 golden_tests: Optional[List[str]] = None,
                 test_runner: Callable = default_test_runner,
                 approve: Optional[Callable[[dict], bool]] = None,
                 kill_switch: Any = None,
                 max_attempts_per_fingerprint: int = 3,
                 budget_window_seconds: float = 86400.0,
                 require_approval_consequential: bool = True,
                 hooks: Optional[Dict[str, Callable]] = None) -> None:
        self.source = Path(source_root)
        self.work = Path(work_root)
        self.work.mkdir(parents=True, exist_ok=True)
        # A bare string is one target name, not an iterable of
        # one-character targets.
        self.golden = [golden_tests] if isinstance(
            golden_tests, str) else list(golden_tests or [])
        self.runner = test_runner
        self.approve = approve
        self.kill = kill_switch
        # NaN window made every attempt comparison False, so
        # loop/budget prevention silently never fired; inf
        # attempts never exhaust. Invalid falls back bounded.
        attempts = max_attempts_per_fingerprint
        try:
            attempts_value = float(attempts)
        except (TypeError, ValueError, OverflowError):
            attempts_value = float("nan")
        self.max_attempts = int(attempts_value) if isinstance(
            attempts, (int, float)) \
            and not isinstance(attempts, bool) \
            and math.isfinite(attempts_value) else 3
        self.max_attempts = max(1, min(self.max_attempts, 100))
        window = budget_window_seconds
        try:
            window_value = float(window)
        except (TypeError, ValueError, OverflowError):
            window_value = float("nan")
        self.window = window_value if isinstance(
            window, (int, float)) \
            and not isinstance(window, bool) \
            and math.isfinite(window_value) \
            and window_value > 0 else 86400.0
        self.window = max(60.0, min(self.window, 30 * 86400.0))
        # Only an explicit False disables the approval gate;
        # "false"/0/None from corrupt config keep it on.
        self.require_approval = \
            require_approval_consequential is not False
        self.hooks = hooks or {}
        self.audit = AuditTrail(self.work / "repair-audit.jsonl")
        self._lock = threading.Lock()

    # -- helpers ------------------------------------------------------
    def _killed(self) -> bool:
        if self.kill is None:
            return False
        try:
            value = getattr(self.kill, "tripped", False)
            if value is False or value is None:
                return False
            # True trips; anything else ("false", 1, objects)
            # is unknown state and fails closed as tripped.
            return True
        except Exception as exc:  # noqa: BLE001
            # Unknown kill state is treated as tripped: repair
            # must never promote past a broken kill switch.
            logger.warning("repair kill-state check failed (%s); "
                           "treating as tripped",
                           type(exc).__name__)
            return True

    def _audit_scan(self, fingerprint: str):
        """(attempts, awaiting_ids) streamed over the whole
        audit file: a tail-only read let >5000 filler entries
        push real attempts out of the window and reset the
        repair budget/loop prevention."""
        now = _now()
        cutoff = now - self.window
        out = []
        awaiting = set()
        if not self.audit.path.exists():
            return out, awaiting
        from friday.bounded_io import iter_lines_capped
        for line in iter_lines_capped(self.audit.path):
            if not line.strip():
                continue
            try:
                e = _strict_json_loads(line)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            if e.get("event") == "needs_approval" and \
                    isinstance(e.get("repair_id"), str):
                awaiting.add(e.get("repair_id"))
            ts = e.get("ts", 0)
            try:
                ts_value = float(ts)
            except (TypeError, ValueError, OverflowError):
                continue
            # A far-future attempt would never leave the window
            # and would exhaust the budget forever.
            if e.get("event") == "attempt" \
                    and e.get("fingerprint") == fingerprint \
                    and isinstance(ts, (int, float)) \
                    and not isinstance(ts, bool) \
                    and math.isfinite(ts_value) \
                    and cutoff <= ts_value <= now + 300:
                out.append(e)
        return out, awaiting

    def _attempts(self, fingerprint: str) -> List[dict]:
        return self._audit_scan(fingerprint)[0]

    def _snapshot(self, repair_id: str,
                  proposal: PatchProposal) -> Path:
        for rel in proposal.files:
            safe = _safe_rel(rel)
            src_file = self.source / safe if safe else None
            if safe is None or _has_symlink_component(
                    self.source, safe) or (
                    src_file is not None
                    and src_file.is_file()
                    and src_file.stat().st_nlink > 1):
                # Snapshotting through a symlink/hardlink
                # copies the target (possibly a secret
                # outside the tree) into the work dir.
                raise ValueError(
                    f"refusing to snapshot linked path: {rel}")
        snap = self.work / "snapshots" / repair_id
        snap.mkdir(parents=True, exist_ok=True)
        manifest = {}
        for rel in proposal.files:
            src = self.source / rel
            if src.is_file():
                # Snapshot copies live under files/: a patched
                # top-level manifest.json would otherwise be
                # overwritten by the snapshot manifest itself,
                # making rollback impossible.
                dst = snap / "files" / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                with open(src, "rb") as fin, \
                        open(dst, "wb") as fout:
                    for chunk in iter(
                            lambda: fin.read(65536), b""):
                        digest.update(chunk)
                        fout.write(chunk)
                manifest[rel] = {"sha256": digest.hexdigest(),
                                 "existed": True}
            else:
                manifest[rel] = {"sha256": None, "existed": False}
        (snap / "manifest.json").write_text(
            json.dumps(manifest, indent=1), encoding="utf-8",
            newline="")
        return snap

    def rollback(self, snapshot_id: str) -> bool:
        if not isinstance(snapshot_id, str) or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,64}", snapshot_id):
            return False  # snapshot ids are ours, never a path
        snap = self.work / "snapshots" / snapshot_id
        manifest_file = snap / "manifest.json"
        if snap.is_symlink() or manifest_file.is_symlink() \
                or not manifest_file.is_file():
            return False
        from friday.bounded_io import read_text_capped
        try:
            manifest = _strict_json_loads(read_text_capped(
                manifest_file, 4 * 1024 * 1024))
        except Exception as exc:  # noqa: BLE001 - tampered manifest
            logger.warning("repair rollback manifest unreadable "
                           "(%s)", type(exc).__name__)
            return False
        if not isinstance(manifest, dict) or not manifest \
                or len(manifest) > _MAX_PATCH_FILES:
            # An empty manifest restores nothing; reporting
            # success would be fabricated rollback proof.
            return False
        ok = True
        # Duplicate effective paths (case/NFC variants) in a
        # tampered manifest restored both onto one file,
        # the second silently winning with ok=True.
        import unicodedata
        _seen_folded = {}
        _dup_folded = set()
        for _rel in manifest:
            _safe = _safe_rel(_rel)
            if _safe is None:
                continue
            _folded = unicodedata.normalize(
                "NFC", _safe).casefold()
            if _folded in _seen_folded:
                _dup_folded.add(_folded)
            _seen_folded[_folded] = _rel
        for rel, info in manifest.items():
            safe = _safe_rel(rel)
            if safe is None or not isinstance(info, dict) \
                    or not isinstance(info.get("existed"), bool):
                ok = False
                continue  # tampered manifest cannot escape source
            if unicodedata.normalize(
                    "NFC", safe).casefold() in _dup_folded:
                ok = False
                continue
            dst = self.source / safe
            # New snapshots store copies under files/; legacy
            # snapshots stored them at the snapshot root.
            stored_rel = f"files/{safe}"
            stored = snap / "files" / safe
            if not stored.exists() and (snap / safe).exists():
                stored_rel, stored = safe, snap / safe
            try:
                if _has_symlink_component(self.source, safe) \
                        or _has_symlink_component(snap, stored_rel):
                    ok = False
                    continue
                if info["existed"]:
                    digest = info.get("sha256")
                    if not isinstance(digest, str) \
                            or _sha_file(stored) != digest:
                        ok = False
                        continue
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if _has_symlink_component(self.source, safe):
                        ok = False
                        continue
                    tmp = _unique_tmp(dst)
                    with open(stored, "rb") as fin, \
                            open(tmp, "wb") as fout:
                        for chunk in iter(
                                lambda: fin.read(65536), b""):
                            fout.write(chunk)
                    _replace(tmp, dst)
                elif dst.exists() or dst.is_symlink():
                    dst.unlink()
                    if dst.exists():
                        ok = False
                if info["existed"] and (
                        not dst.is_file()
                        or _sha_file(dst) != info["sha256"]):
                    ok = False
            except OSError as exc:
                ok = False
                logger.warning("repair rollback step failed (%s)",
                               type(exc).__name__)
        try:
            self.audit.record("rollback", snapshot_id=snapshot_id,
                              ok=ok)
        except Exception as exc:  # noqa: BLE001
            logger.warning("repair rollback audit failed (%s)",
                           type(exc).__name__)
        return ok

    # -- main ---------------------------------------------------------
    def repair(self, error_text: str, proposal: PatchProposal) -> RepairOutcome:
        # Freeze the proposal: approval and test proof bind to
        # these exact bytes. A runner/approve callback (or the
        # caller) mutating the object mid-flight must not swap
        # untested content into promotion.
        if isinstance(proposal, PatchProposal) and isinstance(
                proposal.files, dict):
            proposal = PatchProposal(
                dict(proposal.files), proposal.rationale,
                proposal.author)
        diagnosis = diagnose(error_text)
        repair_id = uuid.uuid4().hex[:12]
        if not isinstance(proposal, PatchProposal):
            # A corrupt proposal object is an invalid patch,
            # not an exception escaping the proof gate.
            try:
                self.audit.record(
                    "invalid_patch", repair_id=repair_id,
                    problems=["proposal is not a PatchProposal"])
            except Exception:  # noqa: BLE001 - outcome stands
                pass
            return RepairOutcome(
                "invalid_patch",
                "proposal is not a PatchProposal",
                repair_id=repair_id,
                diagnosis=diagnosis.to_dict(),
                consequential=True)
        base = dict(repair_id=repair_id, diagnosis=diagnosis.to_dict(),
                    consequential=proposal.is_consequential())
        problems = proposal.validate()
        if problems:
            self.audit.record("invalid_patch", repair_id=repair_id,
                              problems=problems)
            return RepairOutcome("invalid_patch", "; ".join(problems),
                                 **base)
        if not self.golden:
            return RepairOutcome(
                "no_golden_tests",
                "refusing to promote without a golden test set: "
                "no proof, no replacement", **base)
        if any(_safe_test_target(t) is None
               for t in self.golden):
            # Dropping an unsafe golden target ran a truncated
            # proof presented as the whole golden set.
            return RepairOutcome(
                "no_golden_tests",
                "golden test set contains an unsafe target; "
                "refusing a truncated proof", **base)
        if len(self.golden) > 100:
            # Truncating the golden set would promote on a
            # partial proof presented as the whole set.
            return RepairOutcome(
                "no_golden_tests",
                "golden test set too large to run in full; "
                "refusing a truncated proof", **base)
        if self._killed():
            return RepairOutcome("killed", "kill switch tripped", **base)
        # loop prevention + budget
        attempts, awaiting = self._audit_scan(
            diagnosis.fingerprint)
        # a patch that passed tests and only waited for approval is
        # not a loop when re-submitted after approval
        if any(a.get("patch_hash") == proposal.patch_hash
               and a.get("repair_id") not in awaiting
               for a in attempts):
            self.audit.record("loop_detected", repair_id=repair_id,
                              fingerprint=diagnosis.fingerprint)
            return RepairOutcome(
                "loop_detected",
                "identical patch already tried for this error; "
                "a different fix is required", **base)
        if len(attempts) >= self.max_attempts:
            return RepairOutcome(
                "budget_exhausted",
                f"{len(attempts)} attempts for this error in window; "
                "human review required", **base)
        if not self._lock.acquire(blocking=False):
            return RepairOutcome(
                "busy", "another repair is already running", **base)
        try:
            return self._repair_locked(repair_id, diagnosis, proposal,
                                       base)
        except Exception as exc:
            # Self-repair must absorb its own failures (runner
            # crash, hook/approve error, IO mid-promote): an
            # audited outcome, never an exception to the panel.
            snap = self.work / "snapshots" / repair_id
            rolled = self.rollback(repair_id) \
                if (snap / "manifest.json").is_file() else None
            try:
                self.audit.record(
                    "repair_error", repair_id=repair_id,
                    error=_exc_note(exc),
                    rolled_back=rolled)
            except Exception as audit_exc:  # noqa: BLE001
                logger.warning("repair_error audit failed (%s)",
                               type(audit_exc).__name__)
            detail = (f"repair failed internally "
                      f"({_exc_note(exc)}); original "
                      + ("restored from snapshot" if rolled
                         else "untouched" if rolled is None
                         else "rollback INCOMPLETE, see audit"))
            return RepairOutcome(
                "failed_rolled_back", detail,
                **{**base, "snapshot_id": repair_id})
        finally:
            self._lock.release()

    def _repair_locked(self, repair_id, diagnosis, proposal, base):
        # Freeze the golden set: a hook/approve callback
        # mutating self.golden mid-flight must not weaken
        # the proof this repair is judged by.
        golden_snapshot = list(self.golden)
        self.audit.record("attempt", repair_id=repair_id,
                          fingerprint=diagnosis.fingerprint,
                          patch_hash=proposal.patch_hash,
                          files=sorted(proposal.files),
                          consequential=base["consequential"],
                          rationale=_redact(proposal.rationale, 300))
        self._snapshot(repair_id, proposal)  # side effect: writes snapshot
        base = {**base, "snapshot_id": repair_id}
        copy_root = self.work / "worktrees" / repair_id
        try:
            if copy_root.exists():
                shutil.rmtree(copy_root)
            def _ignore(directory, names):
                ignored = set(_IGNORE(directory, names))
                for name in names:
                    # Symlinks are never copied: following one
                    # imports files outside the source (secrets)
                    # into the tree unapproved code runs in.
                    # Hardlinks alias outside bytes the same
                    # way under an innocent name.
                    candidate = Path(directory) / name
                    try:
                        if candidate.is_symlink() or (
                                candidate.is_file()
                                and candidate.stat().st_nlink > 1):
                            ignored.add(name)
                    except OSError:
                        ignored.add(name)
                return ignored
            shutil.copytree(self.source, copy_root, ignore=_ignore)
        except OSError as exc:
            return RepairOutcome(
                "failed_rolled_back",
                f"isolated copy failed: {_exc_note(exc)}",
                **base)
        # corrupt-worktree check: copy must match source for patched
        # files before we touch anything
        for rel in proposal.files:
            src, dst = self.source / rel, copy_root / rel
            if src.is_file() != dst.is_file() or (
                    src.is_file()
                    and _sha_file(src) != _sha_file(dst)):
                self.audit.record("corrupt_worktree",
                                  repair_id=repair_id, file=rel)
                return RepairOutcome(
                    "corrupt_worktree",
                    f"isolated copy does not match source for {rel}; "
                    "original untouched", **base)
        hook = self.hooks.get("after_copy")
        if hook:
            hook(copy_root)
            for rel in proposal.files:
                src, dst = self.source / rel, copy_root / rel
                if src.is_file() and (not dst.is_file()
                        or _sha_file(src) != _sha_file(dst)):
                    return RepairOutcome(
                        "corrupt_worktree",
                        f"worktree corrupted after copy ({rel})", **base)
        # Approve-to-test: a consequential patch is model-authored
        # code touching safety/credentials/deletions. Running its
        # tests EXECUTES it, so the exact-approval decision must
        # come before any test runs, not only before promotion.
        # The same hash-bound approval then also clears promotion
        # below (phase distinguishes the two consultations; the
        # panel's once-only inbox decision covers both for the
        # exact patch hash). Denied/absent approval = the patch
        # is never executed anywhere, original untouched.
        if base["consequential"] and self.require_approval:
            try:
                # Exact True only: "false"/1/[hash] from a
                # corrupt callback is not approval.
                may_test = self.approve is not None \
                    and self.approve(
                    {"repair_id": repair_id,
                     "patch_hash": proposal.patch_hash,
                     "files": sorted(proposal.files),
                     "rationale": _redact(proposal.rationale, 2000),
                     "diagnosis": diagnosis.to_dict(),
                     "phase": "test"}) is True
            except Exception as exc:
                self.audit.record(
                    "approve_to_test_error", repair_id=repair_id,
                    error=_exc_note(exc))
                may_test = False
            if not may_test:
                self.audit.record("needs_approval",
                                  repair_id=repair_id,
                                  phase="test")
                return RepairOutcome(
                    "needs_approval",
                    "consequential patch needs exact approval "
                    "before its tests run (executing it) or it "
                    "promotes; nothing was executed", **base)
        # apply patch ONLY in the copy
        for rel, content in proposal.files.items():
            if _has_symlink_component(copy_root, _safe_rel(rel) or ""):
                return RepairOutcome(
                    "corrupt_worktree",
                    f"symlinked path in isolated copy ({rel}); "
                    "original untouched", **base)
            dst = copy_root / rel
            if content is None:
                if dst.exists():
                    dst.unlink()
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                _write_exact(dst, content)
        if self._killed():
            self.audit.record("killed", repair_id=repair_id,
                              stage="before_tests")
            return RepairOutcome("killed",
                                 "kill switch mid-repair; original "
                                 "untouched", **base)
        targets = targeted_tests_for(proposal, diagnosis)
        # only run targeted paths that exist in the copy; golden is
        # the non-negotiable regression proof
        golden = [t for t in (_safe_test_target(t)
                              for t in golden_snapshot[:100]) if t]
        existing = [t for t in targets
                    if (copy_root / t.split("::")[0]).exists()]
        try:
            result = self.runner(copy_root, existing + golden)
            if (not isinstance(result.passed, int)
                    or not isinstance(result.failed, int)
                    or isinstance(result.passed, bool)
                    or isinstance(result.failed, bool)
                    or result.passed < 0 or result.failed < 0
                    or result.passed > 1_000_000
                    or result.failed > 1_000_000
                    or not isinstance(result.timed_out, bool)
                    or not isinstance(result.output, str)):
                raise ValueError("malformed test result")
            tests = {"passed": result.passed,
                     "failed": result.failed,
                     "targets": existing + golden,
                     "timed_out": result.timed_out}
            # Never trust result.ok: a runner object claiming
            # ok with zero tests passed is fabricated proof.
            proven = result.passed > 0 and result.failed == 0 \
                and result.timed_out is False
        except Exception as exc:
            # Runner timeouts/crashes/malformed results are
            # exactly what the proof gate must absorb: no proof,
            # no promotion, audited rejected outcome.
            tests = {"passed": 0, "failed": 1,
                     "targets": existing + golden,
                     "timed_out": False,
                     "error": _exc_note(exc)}
            self.audit.record("test_result", repair_id=repair_id,
                              **tests)
            return RepairOutcome(
                "runner_error",
                "test runner failed "
                f"({_exc_note(exc)}); patch not "
                "proven, original code kept",
                **{**base, "tests": tests})
        base = {**base, "tests": tests}
        self.audit.record("test_result", repair_id=repair_id, **tests)
        if self._killed():
            return RepairOutcome("killed",
                                 "kill switch after tests; not "
                                 "promoted", **base)
        if not proven:
            return RepairOutcome(
                "rejected_tests",
                "patch did not pass targeted+golden tests; original "
                "code kept. " + _redact(result.output[-500:], 500),
                **base)
        if base["consequential"] and self.require_approval:
            try:
                approved = self.approve is not None \
                    and self.approve(
                    {"repair_id": repair_id,
                     "patch_hash": proposal.patch_hash,
                     "files": sorted(proposal.files),
                     "rationale": _redact(proposal.rationale, 2000),
                     "tests": tests,
                     "diagnosis": diagnosis.to_dict(),
                     "phase": "promote"}) is True
            except Exception as exc:  # noqa: BLE001
                self.audit.record(
                    "approve_to_promote_error", repair_id=repair_id,
                    error=_exc_note(exc))
                approved = False
            if not approved:
                self.audit.record("needs_approval",
                                  repair_id=repair_id)
                return RepairOutcome(
                    "needs_approval",
                    "tests pass but patch is consequential; human "
                    "approval required before promotion", **base)
        # promote: atomic per file, verify, rollback on any failure
        try:
            hook = self.hooks.get("before_promote_file")
            for rel, content in proposal.files.items():
                if self._killed():
                    raise InterruptedError("kill switch during promote")
                if hook:
                    hook(rel)
                if _has_symlink_component(
                        self.source, _safe_rel(rel) or ""):
                    raise OSError(
                        f"refusing to promote through symlink: {rel}")
                dst = self.source / rel
                if content is None:
                    if dst.exists():
                        dst.unlink()
                else:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    tmp = _unique_tmp(dst)
                    _write_exact(tmp, content)
                    _replace(tmp, dst)
                    if _sha_file(dst) != _sha(
                            content.encode("utf-8")):
                        raise OSError(f"verify failed for {rel}")
        except (OSError, InterruptedError) as exc:
            rolled = self.rollback(repair_id)
            self.audit.record(
                "promote_failed", repair_id=repair_id,
                error=_exc_note(exc),
                rolled_back=rolled)
            status = "killed" if isinstance(exc, InterruptedError) \
                else "failed_rolled_back"
            return RepairOutcome(
                status,
                f"promotion failed ({_exc_note(exc)}); "
                f"rollback "
                f"{'succeeded' if rolled else 'INCOMPLETE'}", **base)
        self.audit.record("promoted", repair_id=repair_id,
                          files=sorted(proposal.files))
        shutil.rmtree(copy_root, ignore_errors=True)
        return RepairOutcome(
            "promoted",
            "patch passed targeted+golden tests and was promoted; "
            f"rollback snapshot {repair_id} retained", **base)

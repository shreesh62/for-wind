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
    # Credential injection, key routing, the operator that
    # types secrets and holds the kill switch, the approval
    # binding, the wiring that constructs gate/kill/repair,
    # and profile persistence decide security verdicts for
    # every other surface: none auto-promotes on tests alone.
    "vault", "signin", "sign_in", "friday/human/",
    "friday/router/", "friday/conversation/",
    "friday/mechanisms", "friday/wiring", "friday/windows/",
    "friday/profile/", "friday/models/", "friday/shell/",
    "friday/config/", "friday/executor", "friday/operator",
    "friday/core.py",
    # Verdict/delivery/execution/personal-data surfaces decide
    # whether work is proven, sent, typed or remembered: a
    # patch weakening them must not auto-promote on tests alone.
    "friday/verification/", "friday/verdict", "friday/actions/",
    "friday/bridge", "friday/onboarding/", "friday/memory",
    "friday/cloudqueue/", "friday/overlay/privacy",
    "friday/planner/_constraints", "token_store", "tokenstore",
    # Composite CI actions, git/editor hooks and compose files
    # execute outside the test sandbox with repo/user rights.
    ".github/actions/", ".githooks/", ".husky/",
    ".vscode/tasks.json", "docker-compose",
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
    "cookie_jar*",
    # Profile/memory/API-key data files and browser stores
    # under their everyday names (code modules such as
    # friday/memory/stores.py are not matched by these):
    "profile.json", "profile.yaml", "profile.yml",
    "memory.json", "memory.yaml", "memory.yml",
    "api_keys.*", "apikeys.*", "api-keys.*",
    "keys.json", "keys.yaml", "keys.yml",
    "private_keys.*", "Cookies", "cookies",
    "Login Data", "Web Data", "Local State",
    "*.bak", "*.backup", "backups", "*.keychain", "keychain*",
    ".history", "history.json", "browser_history*",
    "chrome_profile*", "browser_profile*", "user_data",
    "personal_data*", "private_data*", "sessionstore*",
    ".coverage", "htmlcov")
# Personal-data directories at the SOURCE ROOT only: the same
# names deeper in the tree are code packages (friday/memory/)
# the proof copy legitimately needs.
_ROOT_DATA_DIRS = frozenset({
    "memory", "profile", "profiles", "user_data",
    "personal", "private", "friday_data", "jarvis_memory",
})
_MAX_PATCH_BYTES = 2_000_000
_MAX_PATCH_FILES = 200
# Rollback snapshots retained (newest first). Unbounded
# retention grew the work dir by one source copy per repair
# forever; the current repair snapshot is always protected.
_MAX_SNAPSHOTS_KEPT = 20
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


_DATA_COMPONENTS = frozenset({
    "profiles", "friday_data", "jarvis_memory", "user_data",
    ".ssh", ".aws", ".gnupg", ".kube", ".docker", ".azure",
})
_DATA_BASENAMES = frozenset({
    ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    "auth.json", "logins.json", "kubeconfig", "wallet.dat",
    "cookies", "login data", "web data", "local state",
    "profile.json", "profile.yaml", "profile.yml",
    "memory.json", "memory.yaml", "memory.yml",
    "keys.json", "keys.yaml", "keys.yml",
})
_DATA_SUFFIXES = (
    ".pem", ".key", ".p12", ".pfx", ".keystore", ".ppk",
    ".kdbx", ".db", ".sqlite", ".sqlite3", ".secret",
)


def _is_data_path(safe: str) -> bool:
    """Secret/profile/memory DATA path (never patchable, even
    with approval: self-repair repairs code, it does not rewrite
    the user's secrets or personal data). Code about those
    topics (friday/memory/stores.py, friday/secrets_text.py)
    stays patchable under the consequential gate."""
    parts = [p.casefold() for p in PurePosixPath(safe).parts]
    if not parts:
        return False
    if any(part in _DATA_COMPONENTS for part in parts[:-1]):
        return True
    if parts[0] in _ROOT_DATA_DIRS or parts[0] == "security":
        return True
    base = parts[-1]
    if base.endswith(".py") and not base.startswith(".env"):
        return False  # code module, gated as consequential
    if base.startswith(".env") or base in _DATA_BASENAMES:
        return True
    if base.startswith(("credentials", "api_keys", "apikeys",
                        "api-keys", "private_keys", "id_rsa",
                        "id_ed25519", "id_ecdsa", "id_dsa")):
        return True
    # Key/database material under any name; a .py module is code.
    return base.endswith(_DATA_SUFFIXES) \
        and not base.endswith(".py")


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
            if _is_data_path(safe):
                problems.append(
                    "refuses to patch secret/profile/memory "
                    f"data: {safe}")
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
                             ".bash", ".zsh", ".pyw", ".vbs",
                             ".jse", ".wsf", ".wsh", ".hta",
                             ".exe", ".dll", ".so", ".dylib",
                             ".com", ".scr", ".msi", ".cpl",
                             ".pyc", ".pyo", ".pth", ".jar",
                             ".reg", ".lnk")):
                # Executable scripts/binaries/bytecode (and
                # .pth startup hooks) run with the user's
                # privileges outside the test sandbox.
                return True
            if "/" not in low and base_name.endswith(".py"):
                stem = base_name[:-3]
                # Entrypoints execute the whole system; a
                # root module named like the stdlib or the
                # test runner shadows it for every import.
                if base_name in ("main.py", "start_friday.py",
                                 "start_jarvis.py",
                                 "start_remote_server.py") \
                        or stem in ("pytest", "friday", "tests",
                                    "jarvis") \
                        or stem in getattr(
                            sys, "stdlib_module_names", ()):
                    return True
            if base_name.startswith("requirements") \
                    and base_name.endswith(".txt") or \
                    base_name in ("constraints.txt",
                                  "environment.yml",
                                  "environment.yaml") or \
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


def _neighbour_tests(source_root: Path,
                     modules: List[str]) -> List[str]:
    """Existing tests importing a patched module, directly or
    through a test helper/conftest/dynamic import. The guessed
    test_<stem>.py name alone let a patch pass golden while
    breaking a neighbour that imports the module under a
    different name, via a helper, as *_test.py, through a
    conftest fixture, or with importlib.import_module. Bounded
    scan of the isolated copy only: symlinks never followed,
    file count/size capped, AST import names (a mention in a
    string is not an import; an import_module string is)."""
    import ast
    root = Path(source_root)
    tests_root = root / "tests"
    if tests_root.is_symlink() or not tests_root.is_dir() \
            or not modules:
        return []
    wanted = set(modules)

    def _matches(name):
        return any(name == mod or name.startswith(mod + ".")
                   or mod.startswith(name + ".")
                   for mod in wanted)

    # rel -> (imported names, module aliases for this file)
    graph = {}
    scanned = 0
    for path in sorted(tests_root.rglob("*.py")):
        if scanned >= 2000:
            break
        if path.is_symlink() or not path.is_file():
            continue
        scanned += 1
        try:
            if path.stat().st_size > 262144:
                continue
            tree = ast.parse(path.read_text(
                encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError):
            continue
        rel = path.relative_to(root).as_posix()
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    # Relative import inside the tests tree:
                    # resolve against this file's package.
                    pkg = rel.split("/")[:-node.level]
                    base = ".".join(pkg)
                    mod = ".".join(
                        x for x in (base, node.module) if x)
                else:
                    mod = node.module or ""
                if mod:
                    imported.add(mod)
                    imported.update(
                        f"{mod}.{a.name}" for a in node.names)
            elif isinstance(node, ast.Call):
                func = node.func
                fname = getattr(func, "attr", "") or \
                    getattr(func, "id", "")
                if fname in ("import_module", "__import__") \
                        and node.args and isinstance(
                            node.args[0], ast.Constant) \
                        and isinstance(node.args[0].value, str):
                    imported.add(node.args[0].value)
        dotted = rel[:-3].replace("/", ".")
        aliases = {dotted, path.stem}
        if dotted.endswith(".__init__"):
            aliases.add(dotted[:-len(".__init__")])
        graph[rel] = (imported, aliases)
    # Transitive closure: a file depends on the patch when it
    # imports a patched module or a tests-tree file that does.
    depends = {rel for rel, (imported, _a) in graph.items()
               if any(_matches(name) for name in imported)}
    changed = True
    while changed:
        changed = False
        dep_aliases = set()
        for rel in depends:
            dep_aliases.update(graph[rel][1])
        for rel, (imported, _a) in graph.items():
            if rel not in depends and imported & dep_aliases:
                depends.add(rel)
                changed = True
    out: List[str] = []

    def _add(rel):
        safe = _safe_test_target(rel)
        if safe and safe not in out and len(out) < 100:
            out.append(safe)

    for rel in sorted(depends):
        name = rel.rsplit("/", 1)[-1]
        if name.startswith("test_") or name.endswith("_test.py"):
            _add(rel)
        elif name == "conftest.py":
            # pytest loads it for every test under its
            # directory: those tests are the proof surface.
            prefix = rel.rsplit("/", 1)[0] + "/"
            for other in sorted(graph):
                other_name = other.rsplit("/", 1)[-1]
                if other.startswith(prefix) and (
                        other_name.startswith("test_")
                        or other_name.endswith("_test.py")):
                    _add(other)
    return out

def targeted_tests_for(proposal: PatchProposal,
                       diagnosis: Diagnosis,
                       source_root: Optional[Path] = None
                       ) -> List[str]:
    targets = [t for t in (
        _safe_test_target(t)
        for t in (diagnosis.failing_tests or [])[:100])
        if t and t.startswith("tests/")]
    files = proposal.files if isinstance(proposal.files, dict) \
        else {}
    modules: List[str] = []
    for rel in files:
        p = PurePosixPath(str(rel).replace("\\", "/"))
        if p.suffix == ".py" and p.parts \
                and p.parts[0] != "tests":
            # Any package/top-level module, not only friday/:
            # jarvis/calc.py and widget.py have neighbours too.
            guess = "tests/" + (
                "/".join(p.parts[:-1]) + "/" if len(p.parts) > 1
                else "") + f"test_{p.stem}.py"
            if guess not in targets:
                targets.append(guess)
            dotted = ".".join(p.with_suffix("").parts)
            if dotted.endswith(".__init__"):
                dotted = dotted[:-len(".__init__")]
            modules.append(dotted)
    if source_root is not None:
        for neighbour in _neighbour_tests(
                Path(source_root), modules):
            if neighbour not in targets:
                targets.append(neighbour)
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


_AUDIT_LOCKS: Dict[str, threading.RLock] = {}
_AUDIT_LOCKS_GUARD = threading.Lock()


def _audit_lock_for(path: Path) -> threading.RLock:
    """One lock per audit path across instances in this
    process: panel + pipeline AuditTrail objects on the same
    file each held only their own lock, so concurrent records
    read the same prev hash and forked the chain."""
    key = str(Path(path).absolute())
    with _AUDIT_LOCKS_GUARD:
        lock = _AUDIT_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _AUDIT_LOCKS[key] = lock
        return lock


class AuditTrail:
    """Append-only hash-chained JSONL. Tampering breaks verify()."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = _audit_lock_for(self.path)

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
        with self._lock:
            return self._entries_locked(limit)

    def _entries_locked(self, limit: int = 5000) -> List[dict]:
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
        with self._lock:
            return self._verify_locked()

    def _verify_locked(self) -> bool:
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
    # What the proposal actually was, on every outcome: an
    # outcome that cannot name its files/patch hash cannot be
    # audited against the approval that authorised it.
    files: List[str] = field(default_factory=list)
    patch_hash: str = ""

    def to_dict(self) -> dict:
        return {"status": self.status, "detail": self.detail,
                "repair_id": self.repair_id,
                "snapshot_id": self.snapshot_id,
                "diagnosis": self.diagnosis, "tests": self.tests,
                "consequential": self.consequential,
                "files": list(self.files),
                "patch_hash": self.patch_hash}


_PROOF_RELEVANT_SUFFIXES = frozenset({
    ".py", ".pyi", ".pyw", ".pth", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".txt", ".sh", ".bat", ".cmd",
    ".ps1", ".js", ".ts", ".pyc",
})


def _proof_relevant(rel: str) -> bool:
    return rel.startswith(("friday/", "tests/")) \
        or PurePosixPath(rel).suffix.lower() \
        in _PROOF_RELEVANT_SUFFIXES


def _tree_fingerprint(root: Path, keep=frozenset()) -> dict:
    """{rel: (kind, digest, hardlinked)} for a tree, with the
    same exclusions the isolated copy uses (secrets/data/
    caches never enter it, root personal-data dirs excluded).
    ``keep`` paths (the patch targets) are always recorded.
    Symlinks/other types are recorded, never followed/read."""
    root = Path(root)
    entries: dict = {}
    if not root.is_dir() or root.is_symlink():
        return entries
    for dirpath, dirnames, filenames in os.walk(
            root, followlinks=False):
        here = Path(dirpath)
        rel_dir = here.relative_to(root).as_posix()
        if rel_dir == ".":
            rel_dir = ""
        kept_dirs = []
        for name in sorted(dirnames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            candidate = here / name
            if candidate.is_symlink():
                if rel in keep or _proof_relevant(rel) \
                        or not rel_dir:
                    try:
                        entries[rel] = ("link",
                                        os.readlink(candidate),
                                        False)
                    except OSError:
                        entries[rel] = ("link", "", False)
                continue
            if not rel_dir and (
                    name in _ROOT_DATA_DIRS
                    or name in (".repair-sandbox-home",
                                ".repair-sandbox-tmp")):
                continue
            if _IGNORE(dirpath, [name]) and not any(
                    k.startswith(rel + "/") for k in keep):
                continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if rel not in keep and _IGNORE(dirpath, [name]):
                continue
            candidate = here / name
            try:
                if candidate.is_symlink():
                    entries[rel] = ("link",
                                    os.readlink(candidate), False)
                elif candidate.is_file():
                    entries[rel] = (
                        "file", _sha_file(candidate),
                        candidate.stat().st_nlink > 1)
                else:
                    entries[rel] = ("other", "", False)
            except OSError as exc:
                entries[rel] = ("unreadable",
                                type(exc).__name__, False)
    return entries


class RepairPipeline:
    def __init__(self, source_root: Path, work_root: Path, *,
                 golden_tests: Optional[List[str]] = None,
                 test_runner: Callable = default_test_runner,
                 approve: Optional[Callable[[dict], bool]] = None,
                 kill_switch: Any = None,
                 max_attempts_per_fingerprint: int = 3,
                 budget_window_seconds: float = 86400.0,
                 require_approval_consequential: bool = True,
                 pause_checker: Optional[Callable[[], bool]] = None,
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
        self.pause_checker = pause_checker
        self._work_lock_token = ""
        self._active_promoted = ("", [])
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

    def _paused(self) -> bool:
        """Paused (or unreadable pause state) blocks repair
        exactly like kill: autonomous self-repair must not run
        or promote while the user paused the daemon."""
        if self.pause_checker is None:
            return False
        try:
            return self.pause_checker() is not False
        except Exception as exc:  # noqa: BLE001
            logger.warning("repair pause-state check failed "
                           "(%s); treating as paused",
                           type(exc).__name__)
            return True

    # Cross-instance/process lock: the threading lock alone let
    # two pipelines sharing a work root (daemon + panel, or a
    # restart overlap) run concurrently, fork the audit chain
    # and promote interleaved. A token lockfile in the work
    # root serialises repair and rollback across instances; a
    # lock older than any bounded test run is stale (crashed
    # holder) and may be stolen, a symlinked lock never is.
    _WORK_LOCK_STALE_SECONDS = 7200.0

    def _acquire_work_lock(self) -> bool:
        lock_path = self.work / "repair.lock"
        token = uuid.uuid4().hex
        for _attempt in range(2):
            try:
                fd = os.open(lock_path,
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    if lock_path.is_symlink() or \
                            time.time() - lock_path.stat() \
                            .st_mtime \
                            < self._WORK_LOCK_STALE_SECONDS:
                        return False
                    lock_path.unlink()  # stale: crashed holder
                except OSError:
                    return False
                continue
            except OSError:
                return False
            try:
                os.write(fd, json.dumps(
                    {"pid": os.getpid(), "token": token,
                     "ts": _now()}).encode())
                os.fsync(fd)
            finally:
                os.close(fd)
            self._work_lock_token = token
            return True
        return False

    def _release_work_lock(self) -> None:
        token, self._work_lock_token = self._work_lock_token, ""
        if not token:
            return
        lock_path = self.work / "repair.lock"
        try:
            if lock_path.is_symlink():
                return
            data = _strict_json_loads(lock_path.read_text(
                encoding="utf-8"))
            if isinstance(data, dict) and \
                    data.get("token") == token:
                lock_path.unlink()
        except (OSError, ValueError):
            pass  # someone else's lock now; never delete it

    def _audit_scan(self, fingerprint: str):
        attempts, awaiting, _same, _global, _hashes = \
            self._audit_scan_full(fingerprint, "")
        return attempts, awaiting

    def _audit_scan_full(self, fingerprint: str,
                         patch_hash: str):
        """(attempts, awaiting_ids, same_hash_attempts,
        global_attempt_count, awaiting_hashes) streamed over
        the whole audit file: a tail-only read let >5000 filler
        entries push real attempts out of the window and reset
        the repair budget/loop prevention. Same-hash and global
        counts close the churn evasion: rewording the error (new
        fingerprint) or tweaking the patch (new hash) must not
        reset loop prevention or the attempt budget."""
        now = _now()
        cutoff = now - self.window
        out = []
        same_hash = []
        global_count = 0
        awaiting = set()
        # needs_approval exemption is single-use: it arms on
        # the waiting repair's patch hash and is CONSUMED by
        # the next attempt with that hash (the approved
        # retry). Without consumption one approval wait made
        # the identical patch loop-exempt forever.
        _hash_by_id = {}
        _awaiting_hash = {}
        if not self.audit.path.exists():
            return out, awaiting, same_hash, global_count, set()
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
            if e.get("event") == "attempt" and \
                    isinstance(e.get("repair_id"), str) and \
                    isinstance(e.get("patch_hash"), str):
                _hash_by_id[e["repair_id"]] = e["patch_hash"]
                _armed = _awaiting_hash.get(e["patch_hash"])
                if _armed is not None and \
                        _armed != e["repair_id"]:
                    del _awaiting_hash[e["patch_hash"]]
            if e.get("event") == "needs_approval" and \
                    isinstance(e.get("repair_id"), str):
                _hash = _hash_by_id.get(e["repair_id"])
                if _hash is not None:
                    _awaiting_hash[_hash] = e["repair_id"]
            ts = e.get("ts", 0)
            try:
                ts_value = float(ts)
            except (TypeError, ValueError, OverflowError):
                continue
            # A far-future attempt would never leave the window
            # and would exhaust the budget forever.
            if e.get("event") == "attempt" \
                    and isinstance(ts, (int, float)) \
                    and not isinstance(ts, bool) \
                    and math.isfinite(ts_value) \
                    and cutoff <= ts_value <= now + 300:
                global_count += 1
                if e.get("fingerprint") == fingerprint:
                    out.append(e)
                if patch_hash and \
                        e.get("patch_hash") == patch_hash:
                    same_hash.append(e)
        awaiting = set(_awaiting_hash.values())
        return out, awaiting, same_hash, global_count, \
            set(_awaiting_hash)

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
                manifest[rel] = {
                    "sha256": digest.hexdigest(),
                    "existed": True,
                    "mode": stat.S_IMODE(
                        src.stat().st_mode)}
            else:
                manifest[rel] = {"sha256": None, "existed": False}
        (snap / "manifest.json").write_text(
            json.dumps(manifest, indent=1), encoding="utf-8",
            newline="")
        return snap

    def _snapshot_state(self, child: Path):
        """(valid, promoted) for one snapshot dir. Valid means
        the manifest parses and every stored copy hash-verifies
        (rollback preflight would accept it); promoted means a
        patch actually landed from it (the last-good rollback
        point). A corrupt snapshot proves nothing."""
        manifest_file = child / "manifest.json"
        if manifest_file.is_symlink() \
                or not manifest_file.is_file():
            return False, False
        try:
            from friday.bounded_io import read_text_capped
            manifest = _strict_json_loads(read_text_capped(
                manifest_file, 4 * 1024 * 1024))
        except Exception:  # noqa: BLE001 - corrupt manifest
            return False, False
        if not isinstance(manifest, dict) or not manifest \
                or len(manifest) > _MAX_PATCH_FILES:
            return False, False
        promoted = False
        for rel, info in manifest.items():
            safe = _safe_rel(rel)
            if safe is None or not isinstance(info, dict) \
                    or not isinstance(info.get("existed"), bool):
                return False, False
            if "promoted_sha256" in info:
                promoted = True
            if info["existed"]:
                stored = child / "files" / safe
                if stored.is_symlink() or not stored.is_file():
                    stored = child / safe
                try:
                    if stored.is_symlink() \
                            or not stored.is_file() \
                            or _sha_file(stored) \
                            != info.get("sha256"):
                        return False, False
                except OSError:
                    return False, False
        return True, promoted

    def _prune_snapshots(self, protect: str = "") -> int:
        """Bounded snapshot retention. The newest valid
        snapshots are kept up to _MAX_SNAPSHOTS_KEPT, ``protect``
        and the newest valid *promoted* snapshot (last good
        rollback point) are always kept, and corrupt snapshots
        never consume the quota: 25 newer corrupt dirs once
        pruned the last good snapshot and kept the corruption.
        A few newest corrupt dirs stay for forensics. Symlinked
        entries are never followed or deleted through."""
        root = self.work / "snapshots"
        if root.is_symlink() or not root.is_dir():
            return 0
        entries = []
        try:
            children = list(root.iterdir())
        except OSError:
            return 0
        for child in children:
            if child.is_symlink() or not child.is_dir():
                continue
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",
                                child.name):
                continue
            try:
                stamp = child.stat().st_mtime
                manifest = child / "manifest.json"
                if manifest.is_file() \
                        and not manifest.is_symlink():
                    stamp = max(stamp, manifest.stat().st_mtime)
            except OSError:
                continue
            valid, promoted = self._snapshot_state(child)
            entries.append((stamp, child.name, child,
                            valid, promoted))
        entries.sort(key=lambda item: (item[0], item[1]),
                     reverse=True)
        last_good = next(
            (name for _s, name, _c, valid, promoted in entries
             if valid and promoted), "")
        kept_valid = 0
        kept_corrupt = 0
        removed = 0
        for _stamp, name, child, valid, _promoted in entries:
            if name == protect or name == last_good:
                kept_valid += 1 if valid else 0
                continue
            if not valid:
                if kept_corrupt < 5:
                    kept_corrupt += 1
                    continue
            elif kept_valid < _MAX_SNAPSHOTS_KEPT:
                kept_valid += 1
                continue
            # Re-check at delete time: a path swapped for a
            # symlink since the scan must not be followed.
            if child.is_symlink() or not child.is_dir():
                continue
            shutil.rmtree(child, ignore_errors=True)
            if not child.exists():
                removed += 1
        return removed

    def rollback(self, snapshot_id: str) -> bool:
        """Public rollback serialises with any running repair
        (same instance or another sharing the work root):
        restoring files mid-promote left a mixed tree neither
        side proved. Busy is False, never a partial restore.
        Kill/pause block a public rollback exactly like a
        repair (the panel already refuses it then); the
        internal promote-failure rollback bypasses this gate
        because restoring last-good is part of stopping."""
        if self._killed() or self._paused():
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if not self._acquire_work_lock():
                return False
            try:
                return self._rollback_locked(snapshot_id)
            finally:
                self._release_work_lock()
        finally:
            self._lock.release()

    def _rollback_locked(self, snapshot_id: str,
                         only=None) -> bool:
        # ``only`` restores a subset (files this promotion
        # actually wrote): a concurrent edit to a not-yet-
        # promoted file must neither be clobbered nor block
        # restoring the files that did land.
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
        if only is not None:
            wanted = set(only)
            if not wanted:
                return True  # nothing landed; nothing to undo
            manifest = {rel: info for rel, info in manifest.items()
                        if rel in wanted}
            if set(manifest) != wanted:
                return False

        def _audit(ok):
            try:
                self.audit.record(
                    "rollback", snapshot_id=snapshot_id, ok=ok)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "repair rollback audit failed (%s)",
                    type(exc).__name__)

        # Preflight EVERY entry before mutating any file:
        # restoring a.txt then discovering b.txt's stored
        # copy is corrupt left a mixed tree that was neither
        # the patch nor the original.  All-or-nothing keeps
        # the current state intact for a human when the
        # snapshot cannot prove a complete restore.
        # Duplicate effective paths (case/NFC variants) in a
        # tampered manifest are likewise refused whole.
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
        def _plan_entry(rel, info):
            safe = _safe_rel(rel)
            if safe is None or not isinstance(info, dict) \
                    or not isinstance(info.get("existed"), bool):
                return None
            if unicodedata.normalize(
                    "NFC", safe).casefold() in _dup_folded:
                return None
            dst = self.source / safe
            stored_rel = f"files/{safe}"
            stored = snap / "files" / safe
            if not stored.exists() and (snap / safe).exists():
                stored_rel, stored = safe, snap / safe
            try:
                if _has_symlink_component(self.source, safe) \
                        or _has_symlink_component(
                            snap, stored_rel):
                    return None
                if info["existed"]:
                    digest = info.get("sha256")
                    if not isinstance(digest, str) \
                            or not stored.is_file() \
                            or _sha_file(stored) != digest:
                        return None
                mode = info.get("mode")
                if mode is not None and (
                        isinstance(mode, bool)
                        or not isinstance(mode, int)
                        or not 0 <= mode <= 0o7777):
                    return None
                if "promoted_sha256" in info:
                    # Newer-edit guard: current bytes must be
                    # the original or the promoted patch.
                    # A third state is work done after the
                    # repair; rollback must not clobber it.
                    promoted = info.get("promoted_sha256")
                    if promoted is not None and not isinstance(
                            promoted, str):
                        return None
                    if dst.is_symlink():
                        return None
                    current = _sha_file(dst) \
                        if dst.is_file() else None
                    original = info.get("sha256") \
                        if info["existed"] else None
                    if current not in (original, promoted):
                        return None
            except OSError as exc:
                logger.warning(
                    "repair rollback preflight failed (%s)",
                    type(exc).__name__)
                return None
            return (safe, info, dst, stored)
        plan = []
        _skipped = False
        for rel, info in manifest.items():
            entry = _plan_entry(rel, info)
            if entry is None:
                if only is None:
                    # Public rollback is all-or-nothing.
                    _audit(False)
                    return False
                # Selective promote-failure rollback: a
                # third-state file is kept, the rest still
                # restore, and the result reports incomplete.
                _skipped = True
                continue
            plan.append(entry)
        ok = not _skipped
        for safe, info, dst, stored in plan:
            try:
                if info["existed"]:
                    dst.parent.mkdir(
                        parents=True, exist_ok=True)
                    if _has_symlink_component(
                            self.source, safe):
                        ok = False
                        continue
                    tmp = _unique_tmp(dst)
                    with open(stored, "rb") as fin, \
                            open(tmp, "wb") as fout:
                        for chunk in iter(
                                lambda: fin.read(65536), b""):
                            fout.write(chunk)
                    # mkstemp is 0600: restoring through it
                    # stripped the exec/read mode the file
                    # had before the repair.
                    mode = info.get("mode")
                    if isinstance(mode, int) and not isinstance(
                            mode, bool):
                        tmp.chmod(mode)
                    elif dst.is_file():
                        tmp.chmod(stat.S_IMODE(
                            dst.stat().st_mode))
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
        _audit(ok)
        return ok

    def _target_problems(self, proposal: PatchProposal) -> List[str]:
        """Patch shapes that can never be a proven repair:
        targeting a directory, deleting a file that does not
        exist, creating under a regular file, or changing
        nothing at all. Refused before any test executes or
        budget is consumed, never promoted as a fake fix."""
        problems: List[str] = []
        all_noop = bool(proposal.files)
        for rel, content in proposal.files.items():
            safe = _safe_rel(rel)
            if safe is None or _has_symlink_component(
                    self.source, safe):
                all_noop = False
                continue  # validate/snapshot refusals own these
            dst = self.source / safe
            ancestor = self.source
            blocked = False
            for part in safe.split("/")[:-1]:
                ancestor = ancestor / part
                if ancestor.exists() and not ancestor.is_dir():
                    problems.append(
                        f"patch parent is not a directory: {safe}")
                    blocked = True
                    break
            if blocked:
                all_noop = False
                continue
            if dst.exists() and not dst.is_file():
                problems.append(
                    f"patch target is not a regular file: {safe}")
                all_noop = False
            elif content is None:
                all_noop = False
                if not dst.is_file():
                    problems.append(
                        f"delete target does not exist: {safe}")
            elif dst.is_file():
                try:
                    if _sha_file(dst) != _sha(
                            content.encode("utf-8")):
                        all_noop = False
                except OSError:
                    all_noop = False
            else:
                all_noop = False
        if all_noop and not problems:
            problems.append(
                "patch changes nothing; not a repair")
        return problems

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
                    consequential=proposal.is_consequential(),
                    files=sorted(str(r) for r in proposal.files),
                    patch_hash=proposal.patch_hash)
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
        if self._paused():
            return RepairOutcome(
                "paused", "daemon paused; repair not run", **base)
        target_problems = self._target_problems(proposal)
        if target_problems:
            self.audit.record("invalid_patch", repair_id=repair_id,
                              problems=target_problems)
            return RepairOutcome(
                "invalid_patch", "; ".join(target_problems), **base)
        # loop prevention + budget
        attempts, awaiting, same_hash, global_count, \
            awaiting_hashes = self._audit_scan_full(
                diagnosis.fingerprint, proposal.patch_hash)
        # A patch that only waited for approval is not a loop
        # when re-submitted after approval, and its waiting
        # attempt must not burn the budget that then blocks the
        # approved retry (max_attempts=1 made approval useless).
        awaiting_retry = proposal.patch_hash in awaiting_hashes
        # Identical patch under a reworded error is still the
        # same loop: fingerprint churn does not reset it.
        if any(a.get("repair_id") not in awaiting
               for a in same_hash):
            self.audit.record("loop_detected", repair_id=repair_id,
                              fingerprint=diagnosis.fingerprint)
            return RepairOutcome(
                "loop_detected",
                "identical patch already tried; "
                "a different fix is required", **base)
        if not awaiting_retry and (
                len(attempts) >= self.max_attempts
                or global_count >= max(10, self.max_attempts * 5)):
            return RepairOutcome(
                "budget_exhausted",
                f"{len(attempts)} attempts for this error "
                f"({global_count} total) in window; "
                "human review required", **base)
        # Broken audit blocks BEFORE patch code executes, not
        # only before promotion: running unapproved patch tests
        # on a tampered chain is unaudited execution. Loop/
        # budget refusals above still win so a flooded chain
        # reports the budget it was flooded to evade.
        try:
            audit_ok = self.audit.verify() is True
        except Exception:  # noqa: BLE001 - unverifiable = broken
            audit_ok = False
        if not audit_ok:
            return RepairOutcome(
                "failed_rolled_back",
                "audit chain is corrupt or tampered; repair "
                "refused before any patch code executed and "
                "the original kept untouched", **base)
        if not self._lock.acquire(blocking=False):
            return RepairOutcome(
                "busy", "another repair is already running", **base)
        if not self._acquire_work_lock():
            self._lock.release()
            return RepairOutcome(
                "busy", "another repair is already running "
                "(shared work root)", **base)
        try:
            return self._repair_locked(repair_id, diagnosis, proposal,
                                       base)
        except Exception as exc:
            # Self-repair must absorb its own failures (runner
            # crash, hook/approve error, IO mid-promote): an
            # audited outcome, never an exception to the panel.
            snap = self.work / "snapshots" / repair_id
            _active_id, _active_rels = getattr(
                self, "_active_promoted", ("", []))
            if (snap / "manifest.json").is_file():
                # Mid-promote failure: restore only what this
                # promotion wrote, never clobber a concurrent
                # edit to a file it had not reached.
                rolled = self._rollback_locked(
                    repair_id,
                    only=list(_active_rels)
                    if _active_id == repair_id else None)
            else:
                rolled = None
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
            # Bounded retention: the isolated copy is proof
            # scratch, removed on EVERY terminal outcome
            # (needs_approval/rejected/killed/...), not only
            # promotion. The rollback snapshot is retained.
            shutil.rmtree(self.work / "worktrees" / repair_id,
                          ignore_errors=True)
            try:
                self._prune_snapshots(protect=repair_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "repair snapshot prune failed (%s)",
                    type(exc).__name__)
            self._active_promoted = ("", [])
            self._release_work_lock()
            self._lock.release()

    def _change_summary(self, proposal) -> List[dict]:
        """What approval is actually approving, per file:
        create/modify/delete with sizes, not just file names."""
        changes = []
        for rel in sorted(proposal.files):
            content = proposal.files[rel]
            safe = _safe_rel(rel)
            dst = self.source / safe if safe else None
            existed = bool(dst is not None and dst.is_file()
                           and not dst.is_symlink())
            changes.append({
                "path": rel,
                "action": ("delete" if content is None
                           else "modify" if existed else "create"),
                "bytes": (len(content.encode("utf-8"))
                          if isinstance(content, str) else 0),
                "before_bytes": (dst.stat().st_size
                                 if existed else 0),
            })
        return changes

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
        # Proof baseline: the exact source tree the isolated
        # copy is made from. Promotion later refuses if the
        # source or the copy diverged from it (concurrent task
        # edit, runner/approve mutation), because then the
        # tests proved a different tree than the one promoted.
        keep = frozenset(
            _safe_rel(rel) or rel for rel in proposal.files)
        baseline = _tree_fingerprint(self.source, keep)
        copy_root = self.work / "worktrees" / repair_id
        try:
            if copy_root.exists():
                shutil.rmtree(copy_root)
            def _ignore(directory, names):
                ignored = set(_IGNORE(directory, names))
                if Path(directory) == self.source:
                    # Root personal-data dirs never enter the
                    # copy unapproved patch code runs in; the
                    # same names deeper are code packages.
                    ignored.update(
                        n for n in names
                        if n in _ROOT_DATA_DIRS)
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
                     "changes": self._change_summary(proposal),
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
        if self._paused():
            self.audit.record("paused", repair_id=repair_id,
                              stage="before_tests")
            return RepairOutcome("paused",
                                 "paused mid-repair; original "
                                 "untouched", **base)
        targets = targeted_tests_for(proposal, diagnosis,
                                     source_root=copy_root)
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
        if self._paused():
            return RepairOutcome("paused",
                                 "paused after tests; not "
                                 "promoted", **base)
        if not proven:
            return RepairOutcome(
                "rejected_tests",
                f"patch did not pass tests in "
                f"{tests.get('targets', [])}; original "
                "code kept. " + _redact(result.output[-500:], 500),
                **base)
        if base["consequential"] and self.require_approval:
            try:
                approved = self.approve is not None \
                    and self.approve(
                    {"repair_id": repair_id,
                     "patch_hash": proposal.patch_hash,
                     "files": sorted(proposal.files),
                     "changes": self._change_summary(proposal),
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
        # Audit-chain gate: promotion on a tampered/corrupt
        # audit chain would claim an audited repair that cannot
        # be verified. Refuse before writing any file; rollback
        # of earlier snapshots stays available for recovery.
        try:
            audit_ok = self.audit.verify() is True
        except Exception:  # noqa: BLE001 - unverifiable = broken
            audit_ok = False
        if not audit_ok:
            try:
                self.audit.record(
                    "promote_refused_audit_broken",
                    repair_id=repair_id)
            except Exception:  # noqa: BLE001 - outcome stands
                pass
            return RepairOutcome(
                "failed_rolled_back",
                "audit chain is corrupt or tampered; promotion "
                "refused and the original kept untouched",
                **base)
        # Source-changed guard: the proof ran against the
        # snapshot taken at attempt start. A concurrent edit to
        # a patched file during the (long) test window must not
        # be clobbered by promotion -- nor by a rollback to the
        # stale snapshot. Check every file before writing any.
        _snap_manifest = self.work / "snapshots" / repair_id \
            / "manifest.json"
        try:
            _manifest = _strict_json_loads(
                _snap_manifest.read_text(encoding="utf-8"))
        except Exception:
            _manifest = None
        # The manifest IS the rollback proof: corrupt, missing
        # a patched file, or carrying a snapshot copy whose
        # hash does not verify means promotion could not be
        # undone.  Refuse before writing any file; the source
        # is untouched, so no rollback is owed or attempted.
        _proof_ok = isinstance(_manifest, dict) and \
            set(_manifest) == set(proposal.files)
        if _proof_ok:
            for _rel, _info in _manifest.items():
                _safe = _safe_rel(_rel)
                if _safe is None or not isinstance(_info, dict) \
                        or not isinstance(
                            _info.get("existed"), bool):
                    _proof_ok = False
                    break
                if _info["existed"]:
                    _stored = self.work / "snapshots" / \
                        repair_id / "files" / _safe
                    if not _stored.is_file() or _sha_file(
                            _stored) != _info.get("sha256"):
                        _proof_ok = False
                        break
        if not _proof_ok:
            self.audit.record(
                "promote_refused_no_rollback_proof",
                repair_id=repair_id)
            return RepairOutcome(
                "failed_rolled_back",
                "rollback snapshot proof is corrupt or "
                "incomplete; promotion refused and the "
                "original kept untouched", **base)
        if isinstance(_manifest, dict):
            for _rel, _info in _manifest.items():
                _safe = _safe_rel(_rel)
                if _safe is None or not isinstance(_info, dict):
                    continue
                _dst = self.source / _safe
                _changed = (
                    (_info.get("existed") is True and (
                        not _dst.is_file()
                        or _sha_file(_dst) != _info.get("sha256")))
                    or (_info.get("existed") is False
                        and _dst.exists()))
                if _changed:
                    self.audit.record(
                        "promote_refused_source_changed",
                        repair_id=repair_id, file=_safe)
                    return RepairOutcome(
                        "failed_rolled_back",
                        "source changed during proof "
                        f"({_safe}); promotion refused and the "
                        "intervening edit kept, original not "
                        "rolled back over it", **base)
        # Neighbour/golden source guard: the proof ran in the
        # copy. If a test file that formed the proof changed
        # in the real source during the test window, the proof
        # no longer describes the tree being promoted into.
        for _target in (base.get("tests") or {}).get(
                "targets", []):
            _rel = str(_target).split("::")[0]
            _safe = _safe_rel(_rel)
            if _safe is None or _safe in proposal.files:
                continue
            _src_file = self.source / _safe
            _copy_file = copy_root / _safe
            try:
                _differs = _src_file.is_file() != \
                    _copy_file.is_file() or (
                        _src_file.is_file()
                        and _sha_file(_src_file)
                        != _sha_file(_copy_file))
            except OSError:
                _differs = True
            if _differs:
                self.audit.record(
                    "promote_refused_source_changed",
                    repair_id=repair_id, file=_safe)
                return RepairOutcome(
                    "failed_rolled_back",
                    "proof test changed in source during "
                    f"proof ({_safe}); promotion refused and "
                    "the intervening edit kept", **base)
        # Whole-tree proof exactness: the tests proved the
        # baseline tree plus this patch. A concurrent edit to
        # any proof-relevant source file (dependency, new
        # shadow module), or a runner/approve mutation of the
        # copy (patched file rewritten mid-test, dependency
        # swapped), means the proof no longer describes the
        # tree being promoted into. Refuse, keep intervening
        # edits, original untouched.
        _source_now = _tree_fingerprint(self.source, keep)
        _copy_now = _tree_fingerprint(copy_root, keep)
        _expected_copy = {
            rel: entry for rel, entry in baseline.items()
            if entry[0] == "file" and not entry[2]}
        for _rel, _content in proposal.files.items():
            _safe = _safe_rel(_rel) or _rel
            if _content is None:
                _expected_copy.pop(_safe, None)
            else:
                _expected_copy[_safe] = (
                    "file", _sha(_content.encode("utf-8")), False)
        _diverged = ""
        for _rel in sorted(set(baseline) | set(_source_now)):
            if baseline.get(_rel) != _source_now.get(_rel) and (
                    _rel in keep or _proof_relevant(_rel)):
                _diverged = _rel
                break
        if not _diverged:
            for _rel in sorted(set(_expected_copy)
                               | set(_copy_now)):
                if _expected_copy.get(_rel) == _copy_now.get(_rel):
                    continue
                # A brand-new non-code artifact a test wrote
                # into the copy is not promoted and does not
                # invalidate the proof; changed/deleted files
                # and new code/config always do.
                if _rel not in _expected_copy and not (
                        _rel in keep or _proof_relevant(_rel)):
                    continue
                _diverged = _rel
                break
        if _diverged:
            self.audit.record(
                "promote_refused_proof_diverged",
                repair_id=repair_id, file=_diverged)
            return RepairOutcome(
                "failed_rolled_back",
                "proof tree diverged during testing "
                f"({_diverged}); promotion refused, "
                "intervening edits kept and the original "
                "not rolled back over them", **base)
        # Record the intended promoted bytes in the manifest
        # BEFORE writing any: rollback's newer-edit guard
        # then knows original-vs-patched-vs-third-state even
        # if promotion dies halfway.
        if isinstance(_manifest, dict):
            try:
                for _rel, _content in proposal.files.items():
                    if isinstance(_manifest.get(_rel), dict):
                        _manifest[_rel]["promoted_sha256"] = \
                            _sha(_content.encode("utf-8")) \
                            if _content is not None else None
                _snap_manifest.write_text(
                    json.dumps(_manifest, indent=1),
                    encoding="utf-8", newline="")
            except OSError as exc:
                # Not a promote block, but the rollback
                # newer-edit guard is now absent: name it.
                logger.warning(
                    "repair manifest guard write failed (%s); "
                    "rollback newer-edit guard absent",
                    type(exc).__name__)
        # promote: atomic per file, verify, rollback on any
        # failure. Each file is rechecked against the snapshot
        # immediately before writing (a concurrent edit during
        # the loop must not be clobbered), kill/pause are
        # rechecked after the hook, and rollback restores only
        # files this promotion actually wrote.
        promoted_rels: List[str] = []
        self._active_promoted = (repair_id, promoted_rels)
        try:
            hook = self.hooks.get("before_promote_file")
            for rel, content in proposal.files.items():
                if self._killed():
                    raise InterruptedError("kill switch during promote")
                if self._paused():
                    raise InterruptedError("paused during promote")
                if hook:
                    hook(rel)
                if self._killed():
                    raise InterruptedError("kill switch during promote")
                if self._paused():
                    raise InterruptedError("paused during promote")
                if _has_symlink_component(
                        self.source, _safe_rel(rel) or ""):
                    raise OSError(
                        f"refusing to promote through symlink: {rel}")
                _info = (_manifest or {}).get(rel) or {}
                _dst_now = self.source / rel
                _current = (_sha_file(_dst_now)
                            if _dst_now.is_file() else None)
                _original = (_info.get("sha256")
                             if _info.get("existed") else None)
                if _current != _original:
                    raise OSError(
                        f"source changed during promote ({rel}); "
                        "intervening edit kept")
                promoted_rels.append(rel)
                dst = self.source / rel
                if content is None:
                    if dst.exists():
                        dst.unlink()
                else:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    tmp = _unique_tmp(dst)
                    _write_exact(tmp, content)
                    # mkstemp is 0600: promoting through it
                    # stripped exec/read mode from scripts.
                    tmp.chmod(
                        stat.S_IMODE(dst.stat().st_mode)
                        if dst.is_file() else 0o644)
                    _replace(tmp, dst)
                    if _sha_file(dst) != _sha(
                            content.encode("utf-8")):
                        raise OSError(f"verify failed for {rel}")
            # Post-promote exactness: every promoted file must
            # still hold the proven bytes, the stop switches
            # must still be clear, and the audit chain must
            # still verify, before "promoted" is claimed.
            if self._killed():
                raise InterruptedError("kill switch during promote")
            if self._paused():
                raise InterruptedError("paused during promote")
            for rel, content in proposal.files.items():
                dst = self.source / rel
                if content is None:
                    if dst.exists():
                        raise OSError(
                            f"promoted delete reappeared ({rel})")
                elif not dst.is_file() or _sha_file(dst) != _sha(
                        content.encode("utf-8")):
                    raise OSError(
                        f"promoted file changed before claim "
                        f"({rel}); intervening edit kept")
            try:
                _audit_ok = self.audit.verify() is True
            except Exception:  # noqa: BLE001
                _audit_ok = False
            if not _audit_ok:
                raise OSError(
                    "audit chain broken during promote; "
                    "promotion not claimed")
        except (OSError, InterruptedError) as exc:
            rolled = self._rollback_locked(
                repair_id, only=promoted_rels)
            try:
                self.audit.record(
                    "promote_failed", repair_id=repair_id,
                    error=_exc_note(exc),
                    rolled_back=rolled)
            except Exception as audit_exc:  # noqa: BLE001
                logger.warning(
                    "promote_failed audit failed (%s)",
                    type(audit_exc).__name__)
            status = ("paused" if isinstance(exc, InterruptedError)
                      and "paused" in str(exc)
                      else "killed" if isinstance(
                          exc, InterruptedError)
                      else "failed_rolled_back")
            return RepairOutcome(
                status,
                f"promotion failed ({_exc_note(exc)}); "
                f"rollback "
                f"{'succeeded' if rolled else 'INCOMPLETE'}", **base)
        self.audit.record("promoted", repair_id=repair_id,
                          files=sorted(proposal.files),
                          patch_hash=proposal.patch_hash)
        try:
            _audit_ok = self.audit.verify() is True
        except Exception:  # noqa: BLE001
            _audit_ok = False
        if not _audit_ok:
            rolled = self._rollback_locked(
                repair_id, only=promoted_rels)
            return RepairOutcome(
                "failed_rolled_back",
                "audit chain broken at promotion claim; "
                f"rollback {'succeeded' if rolled else 'INCOMPLETE'}",
                **base)
        shutil.rmtree(copy_root, ignore_errors=True)
        _tests = base.get("tests") or {}
        return RepairOutcome(
            "promoted",
            f"patch passed {_tests.get('passed', 0)} test(s) in "
            f"{_tests.get('targets', [])} and was promoted; "
            f"rollback snapshot {repair_id} retained", **base)

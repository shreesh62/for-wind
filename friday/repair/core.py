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
    # Execution-deciding surfaces: protected roots, ability/
    # tool grants, planning/send lanes, motor/perception/
    # overlay/brain/capabilities, deliberation verdicts and
    # the voice loop decide what runs, is sent, is seen or is
    # scheduled for every other surface.
    "friday/protected_roots", "friday/abilities/",
    "friday/tools/", "friday/planner/", "friday/motor/",
    "friday/capabilities/", "friday/brain/",
    "friday/perception/", "friday/overlay/",
    "friday/deliberation/", "friday/voice/",
    "friday/self_awareness", "friday/_lazy_pyautogui",
    # The approval panel UI and cognition state decide what
    # the user is asked and what the system believes: a patch
    # weakening either must not auto-promote on tests alone.
    "friday/ui/", "friday/cognition/",
    "token", "password", "passwd", "oauth",
    # Gate/audit/rollback/async-containment surfaces under
    # their other everyday names decide the same verdicts.
    "friday/re_gate", "approval_gate", "_gate.py",
    "friday/bounded_async", "friday/browser_unknown",
    "friday/stability", "friday/polling",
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
    # OAuth client secrets, SSH trust files and personal
    # memory/profile documents under everyday names:
    "client_secret*", "known_hosts", "authorized_keys",
    "memory.md", "MEMORY.md", "profile.md", "PROFILE.md",
    "user.md", "USER.md", "SOUL.md", "*.gpg", "*.asc",
    "*.ovpn",
    # Plural/glued/numbered credential variants, *.env under
    # any stem, keystores, mail/contacts/calendar stores and
    # shell history: same data, everyday spelling variants.
    "*.env", "*.env.*", "*.jks", "*.keytab", "*.kdb",
    "*.mbox", "*.vcf", "*.ics", "passwords.*", "credential.*",
    "api_key*", "privatekey*", "master_key*", "masterkey*",
    "encryptionkey*", "sessiondata*", "authdata*",
    "login.json", "logins.*", "account.json", "accounts.json",
    "bitwarden*", "lastpass*", "personal.json", "user_data.*",
    "mfa.*", "2fa.*", ".bash_history", ".zsh_history",
    ".python_history", "keys.txt", "key.txt",
    ".coverage", "htmlcov")
# Personal-data directories at the SOURCE ROOT only: the same
# names deeper in the tree are code packages (friday/memory/)
# the proof copy legitimately needs.
_ROOT_DATA_DIRS = frozenset({
    "memory", "profile", "profiles", "user_data",
    "personal", "private", "friday_data", "jarvis_memory",
    "secrets", "backups", "backup",
    # Live runtime/app state is data the daemon believes,
    # not code a repair may rewrite or proof may read.
    "runtime", ".runtime", "runtime_data", ".memory",
    "appdata", ".config", "vault_data",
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
    # Surrogates cannot be written to audit/panel as UTF-8:
    # replace them rather than crashing the gate on a corrupt
    # rationale/diagnosis.
    out = out.encode("utf-8", "replace").decode("utf-8")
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


_BIDI_CONTROLS = frozenset(
    chr(c) for c in (*range(0x202A, 0x202F),
                     *range(0x2066, 0x206A)))
# Format controls that spoof which file approval is
# approving exactly like the bidi overrides: ZWSP/ZWNJ/ZWJ,
# LRM/RLM, word joiner, BOM, Arabic letter mark, and the
# soft hyphen (pass<SHY>word aliases password to the eye).
# Paths only: the same characters are legitimate in content.
_PATH_FORMAT_CONTROLS = _BIDI_CONTROLS | frozenset(
    chr(c) for c in (*range(0x200B, 0x2010),
                     *range(0x2060, 0x2065),
                     0xFEFF, 0x061C, 0x00AD))


def _safe_rel(rel: Any) -> Optional[str]:
    """Canonical relative patch path or None. Rejects absolute/
    drive/UNC/ADS/reserved/trailing-dot-space/control shapes
    that escape or alias on Windows, and normalises ./ and
    duplicate separators so duplicate detection is exact."""
    if not isinstance(rel, str) or not rel or len(rel) > 512:
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in rel):
        return None
    if any(c in _PATH_FORMAT_CONTROLS for c in rel):
        # Bidi/format control in a path spoofs which file
        # approval is approving (Trojan Source class).
        return None
    if any(c in '<>"|?*' for c in rel):
        # Windows-illegal filename characters: a patch that
        # promotes on Linux creates an unopenable/aliased
        # file on the target volume.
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
        if re.fullmatch(r"[^.~]{1,6}~\d+(?:\..*)?", part):
            # 8.3 short-name spelling (FRIDAY~1) aliases the
            # long name on the target volume.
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


def _resolve_existing_rel(root: Path, safe: str) -> str:
    """Actual on-disk spelling of ``safe`` under ``root``.

    Backslash/./ spellings are canonicalised by _safe_rel, but
    case and NFC/NFD variants are one file on the target
    volume while a case-sensitive filesystem happily creates
    a second FRIDAY/CALC.PY beside friday/calc.py and calls
    the patch promoted. Resolve each existing component to
    its real name (exact, else casefold/NFC sibling match);
    components that do not exist yet keep the spelled name,
    so creating friday/New.py under an existing friday/ works
    exactly as spelled from the new component down."""
    import unicodedata
    parts = safe.split("/")
    current = Path(root)
    resolved: List[str] = []
    for index, part in enumerate(parts):
        # Always canonicalise from the directory listing:
        # candidate.exists() is true for a case variant on a
        # case-insensitive filesystem, so keeping the spelled
        # part there never resolved FRIDAY/CALC.PY to the
        # real friday/calc.py and proof fingerprints diverged.
        match = None
        if current.is_dir() and not current.is_symlink():
            folded = unicodedata.normalize(
                "NFC", part).casefold()
            try:
                names = sorted(
                    entry.name for entry in current.iterdir())
            except OSError:
                names = []
            if part in names:
                match = part
            else:
                for name in names:
                    if unicodedata.normalize(
                            "NFC", name).casefold() == folded:
                        match = name
                        break
        if match is None:
            resolved.extend(parts[index:])
            break
        resolved.append(match)
        current = current / match
    return "/".join(resolved)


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


def _plain_str(value):
    """Exact plain-str copy of a str (subclass overrides of
    encode/__str__ must not make validated bytes differ from
    promoted bytes); non-str values pass through for
    validation to refuse."""
    if isinstance(value, str):
        return str.encode(
            value, "utf-8", "surrogatepass").decode(
                "utf-8", "surrogatepass")
    return value


def _write_exact(path: Path, content: str) -> None:
    """Write patch content byte-for-byte. Text mode on Windows
    translates \n to \r\n, which broke the byte-exact promotion
    verify and rolled back every gated approve on the PC while
    Linux stayed green. Bytes in, bytes out, every platform."""
    path.write_bytes(str.encode(content, "utf-8"))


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
    "secrets", "credentials",
})
_DATA_BASENAMES = frozenset({
    ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    "auth.json", "logins.json", "kubeconfig", "wallet.dat",
    "cookies", "login data", "web data", "local state",
    "profile.json", "profile.yaml", "profile.yml",
    "memory.json", "memory.yaml", "memory.yml",
    "keys.json", "keys.yaml", "keys.yml",
    "known_hosts", "authorized_keys",
})
# Credential data under everyday names, any non-code file:
# token.json & friends were auto-patchable (not even
# consequential) while the copy exclusion already treated
# them as secrets.
_DATA_PREFIXES = (
    "credentials", "api_keys", "apikeys", "api-keys",
    "api_key", "apikey", "private_keys", "private_key",
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
    "token", "access_token", "refresh_token", "oauth",
    "password", "passwd", "secret", "secrets", "client_secret",
    "session", "sessions", "cookie", "cookies", "bearer",
    "vault", "private",
    "wallet", "seed_phrase", "seed-phrase", "mnemonic",
    "backup_code", "backup_codes", "recovery_code",
    "recovery_codes", "otp", "totp",
    "service-account", "service_account", "auth",
    "encryption_key", "signing_key", "ssh_key", "keypair",
    "passphrase", "pass_phrase",
)
_DATA_SUFFIXES = (
    ".pem", ".key", ".p12", ".pfx", ".keystore", ".ppk",
    ".kdbx", ".db", ".sqlite", ".sqlite3", ".secret",
    ".gpg", ".asc", ".ovpn", ".jks", ".keytab", ".kdb",
    ".mbox", ".vcf", ".ics", ".env", ".log",
    ".db-wal", ".db-shm", ".db-journal", ".sqlite-wal",
    ".sqlite-shm", ".sqlite-journal", ".sqlite3-wal",
    ".sqlite3-shm", ".sqlite3-journal",
)
# Credential stems under plural/glued/numbered spellings:
# passwords.json, api_key2.json and privatekey.txt are the
# same data as password.json; a separator-only prefix rule
# let every variant through.
_DATA_STEM_RE = re.compile(
    r"^(?:passwords?|passwd|tokens?|tokenstore|credentials?|"
    r"api[-_]?keys?|api[-_]?tokens?|access[-_]?tokens?|"
    r"refresh[-_]?tokens?|auth[-_]?tokens?|"
    r"bearer[-_]?tokens?|private[-_]?keys?|master[-_]?key|"
    r"encryption[-_]?key|signing[-_]?key|session[-_]?data|"
    r"auth[-_]?data|logins?|login[-_]?credentials?|accounts?|"
    r"account[-_]?credentials?|my[-_]?passwords?|bitwarden|"
    r"lastpass|1password|keepass|keychain|authenticator|"
    r"mfa|2fa|personal|personal[-_]?(?:notes?|diary|journal|"
    r"data|files?|documents?|photos?|records?)|"
    r"user[-_]?data|recovery|recovery[-_]?(?:phrase|key)|"
    r"mnemonic[-_]?phrase|seed[-_]?(?:phrase|key)|"
    r"private[-_]?(?:notes?|diary|journal|data)|"
    r"backups?|contacts?|calendar|"
    r"emails?|mail|messages?|chats?|diary|journal|history|"
    r"(?:chat|browser|location|search)[-_]history|"
    r"call[-_]?(?:logs?|history)|sms|whatsapp|telegram|"
    r"medical[-_]?(?:records?|history)|"
    r"health[-_]?(?:records?|data)|"
    r"bank[-_]?(?:statements?|records?|accounts?)|"
    r"tax[-_]?(?:returns?|records?)|passports?|aadha+r|ssn|"
    r"social[-_]?security|drivers?[-_]?licen[cs]e|"
    r"salary[-_]?(?:slips?|records?)|"
    r"financial[-_]?(?:records?|data)|"
    r"pin|mpin|env|dotenv|memory|profile|users?|runtime|"
    r"diagnosis|salary|imei|ifsc|indexeddb|"
    # Personal/financial/health singletons under plain stems;
    # anchored, so mortgage_calculator/transcript_theme and
    # other theme/guide neighbours stay patchable.
    r"mortgage|pension|transcript|religion|ancestry|"
    r"marksheet|marksheets|"
    r"inheritance|immigration|ethnicity|disability|"
    r"pregnancy|fertility|payroll|payslip|xray|"
    r"vaccination|immunization|localstorage|"
    r"sessionstorage|"
    r"seed|keys?)(?:[-_]?(?:data|store|files?|backup|\d+))?$")
_DATA_BASENAMES_EXTRA = frozenset({
    "keys.txt", "key.txt", ".bash_history", ".zsh_history",
    ".python_history", ".node_repl_history",
})
# Directories whose non-code contents are personal/security
# data wherever they sit; code modules inside them are code
# about those topics and stay patchable under the gate.
_DATA_DIRS_NONCODE = frozenset({
    "memory", "profile", "security", "personal", "private",
    "backups", "backup", "chrome_profile", "browser_profile",
    "kube", "docker", "azure", "ssh", "gnupg", "aws",
    "gcloud", "photos", "pictures", "documents", "downloads",
    "medical", "health", "financial", "finance", "banking",
    "bank", "tax", "identity",
    "runtime", ".runtime", "runtime_data", ".memory",
    "appdata", ".config", "vault", "vault_data",
    "key_vault", "token_store", "users",
})
# Numbered/renamed data directories (secrets2, backup2024,
# personal-old) hold the same data as the plain name; code
# modules inside them stay patchable under the gate.
_DATA_DIR_VARIANT_RE = re.compile(
    r"^(?:secrets?|credentials?|private|personal|backups?|"
    r"memory|profile|profiles|user[-_]?data|friday[-_]?data|"
    r"jarvis[-_]?memory|chrome[-_]?profile|"
    r"browser[-_]?profile)"
    r"(?:[-_]?(?:\d+|old|new|backup|copy|archive))+$")
# Binary formats a text patch cannot represent or prove:
# writing text into report.pdf/model.pkl destroys the file
# while claiming a repair. Deleting one stays gated.
_BINARY_SUFFIXES = (
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".odt", ".ods", ".odp", ".zip", ".tar", ".gz", ".tgz",
    ".bz2", ".xz", ".7z", ".rar", ".png", ".jpg", ".jpeg",
    ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff",
    ".mp3", ".wav", ".ogg", ".flac", ".mp4", ".mov", ".avi",
    ".mkv", ".webm", ".pkl", ".pickle", ".parquet", ".npy",
    ".npz", ".onnx", ".pt", ".bin", ".dat", ".wasm", ".whl",
    ".egg", ".jar", ".class", ".o", ".obj", ".a", ".lib",
)


def _is_binary_rel(rel: str) -> bool:
    return rel.rsplit("/", 1)[-1].casefold().endswith(
        _BINARY_SUFFIXES)


# Personal documents/media: never proof surface outside
# tests/, so they stay out of the copy and fingerprint.
# Loadable binary (pickle/onnx/wasm) is proof surface like
# code: it enters the copy and a concurrent swap diverges.
_PERSONAL_BINARY_SUFFIXES = (
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".odt", ".ods", ".odp", ".png", ".jpg", ".jpeg", ".gif",
    ".webp", ".bmp", ".ico", ".tif", ".tiff", ".mp3", ".wav",
    ".ogg", ".flac", ".mp4", ".mov", ".avi", ".mkv", ".webm",
)


def _is_personal_binary_rel(rel: str) -> bool:
    return rel.rsplit("/", 1)[-1].casefold().endswith(
        _PERSONAL_BINARY_SUFFIXES)
# Code file types: a module/stub/script about secrets is code
# under the consequential gate, not secret data itself.
_CODE_SUFFIXES = (
    ".py", ".pyi", ".pyw", ".js", ".ts", ".mjs", ".cjs",
    ".jsx", ".tsx")
_ROOT_DATA_FILES = frozenset({
    "memory.md", "MEMORY.md", "profile.md", "PROFILE.md",
    "user.md", "USER.md", "SOUL.md", "soul.md",
})


# Cyrillic/Greek lookalikes spell the same credential file
# to a human approver (credеntials with a Cyrillic е) while
# byte-matching misses it; NFKC folds fullwidth spellings.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "А": "A", "В": "B", "Е": "E",
    "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
    "С": "C", "Т": "T", "Х": "X", "І": "I", "Ј": "J",
    "Ѕ": "S", "α": "a", "ε": "e", "ι": "i", "ο": "o",
    "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "κ": "k",
    "ν": "v", "Α": "A", "Β": "B", "Ε": "E", "Η": "H",
    "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O",
    "Ρ": "P", "Τ": "T", "Χ": "X", "Ζ": "Z",
    # Armenian/IPA/small-cap lookalikes alias the same name
    # to a human approver (passw\u0585rd, p\u0251ssword,
    # small-cap PASSWORD) while byte-matching misses it.
    "\u0585": "o", "\u0578": "u", "\u057d": "s",
    "\u0251": "a", "\u0261": "g", "\u0280": "r",
    "\u1d18": "p", "\u1d00": "a", "\u1d21": "w",
    "\u1d0f": "o", "\u1d30": "d", "\u1d04": "c",
    "\u1d07": "e", "\u1d0b": "k", "\u1d0d": "m",
    "\u0274": "n", "\ua731": "s", "\u1d1b": "t",
    "\u1d20": "v", "\u028f": "y", "\u0299": "b",
    "\ua730": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u029f": "l", "\u1d22": "z",
    # Modifier-letter lookalikes alias the same name to a
    # human approver (\u1d56assword, pass\u02b7ord).
    "\u1d43": "a", "\u1d47": "b", "\u1d9c": "c",
    "\u1d48": "d", "\u1d49": "e", "\u1da0": "f",
    "\u1d4d": "g", "\u02b0": "h", "\u2071": "i",
    "\u02b2": "j", "\u1d4f": "k", "\u02e1": "l",
    "\u1d50": "m", "\u207f": "n", "\u1d52": "o",
    "\u1d56": "p", "\u02b3": "r", "\u02e2": "s",
    "\u1d57": "t", "\u1d58": "u", "\u1d5b": "v",
    "\u02b7": "w", "\u02e3": "x", "\u02b8": "y",
    "\u1dbb": "z",
    # IPA/Coptic/long-s lookalikes alias the same name
    # to a human approver (s\u025bcret, t\u0259ken,
    # passw\u0275rd, \u2ca1assword).
    "\u025b": "e", "\u0259": "e", "\u0275": "o",
    "\u027e": "r", "\u017f": "s", "\u00f8": "o",
    "\u0142": "l", "\u0111": "d", "\u00f0": "d",
    "\u0282": "s", "\u0290": "z", "\u0257": "d",
    "\u0253": "b", "\u0260": "g", "\u0266": "h",
    "\u0271": "m", "\u0272": "n", "\u028b": "v",
    "\u028a": "u", "\u019a": "l",
    "\u2c9f": "o", "\u2ca1": "p", "\u2ca3": "r",
    "\u2ca5": "c", "\u2ca7": "t", "\u2c81": "a",
    "\u2c89": "e", "\u2c8f": "h", "\u2cad": "x",
    "\u2c93": "i", "\u2c95": "k", "\u2c97": "l",
    "\u2c99": "m", "\u2c9b": "n", "\u2ca9": "u",
})


def _fold_confusables(text: str) -> str:
    import unicodedata
    folded = unicodedata.normalize(
        "NFKC", text).translate(_CONFUSABLES)
    # Diacritic spellings alias the same name to a human
    # approver (p\u00e4ssword, s\u00e9cret, t\u00f3ken):
    # strip combining marks after decomposition, while
    # caf\u00e9_theme folds to the benign cafe_theme.
    decomposed = unicodedata.normalize("NFKD", folded)
    stripped = "".join(
        ch for ch in decomposed
        if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped)


def _is_data_path(safe: str) -> bool:
    """Secret/profile/memory DATA path (never patchable, even
    with approval: self-repair repairs code, it does not rewrite
    the user's secrets or personal data). Code about those
    topics (friday/memory/stores.py, friday/secrets_text.py)
    stays patchable under the consequential gate."""
    parts = [_fold_confusables(p).casefold()
             for p in PurePosixPath(safe).parts]
    if not parts:
        return False
    base = parts[-1]
    is_code = base.endswith(_CODE_SUFFIXES) \
        and not base.startswith(".env")
    if any(part in _DATA_COMPONENTS for part in parts[:-1]):
        return True
    if parts[0] in _ROOT_DATA_DIRS or parts[0] == "security":
        return True
    if not is_code and any(
            part in _DATA_DIRS_NONCODE
            or _DATA_DIR_VARIANT_RE.match(part)
            for part in parts[:-1]):
        # friday/memory/data.json is personal data even though
        # friday/memory/stores.py is code about it.
        return True
    if len(parts) == 1 and base in _ROOT_DATA_FILES:
        return True
    if is_code:
        return False  # code module, gated as consequential
    if base.startswith(".env") or ".env." in base \
            or base in _DATA_BASENAMES \
            or base in _DATA_BASENAMES_EXTRA:
        return True
    if any(base == prefix or (
            base.startswith(prefix)
            and base[len(prefix)] in "._-")
            for prefix in _DATA_PREFIXES):
        return True
    stem = base.split(".")[0]
    if _DATA_STEM_RE.match(stem):
        return True
    # Credential/personal words as a name SEGMENT anywhere in
    # the stem, not only as a prefix: aws_credentials.json,
    # openai_key.txt, config_secret.json, id_token.json and
    # camelCase secretKey/clientSecret/backupCodes are the
    # same data as credentials.json. Segment (not substring)
    # matching keeps keyboard/monkey/keynote/hotkey benign,
    # and code modules returned False above.
    def _tokens(name):
        spaced = re.sub(
            r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])",
            "_", name)
        return [t for t in re.split(
            r"[^A-Za-z0-9]+", spaced.casefold()) if t]

    _raw_parts = tuple(
        _fold_confusables(p) for p in PurePosixPath(safe).parts)
    _stem_tokens = _tokens(_raw_parts[-1].split(".")[0])
    _token_set = set(_stem_tokens)
    if _token_set & {
            "credential", "credentials", "password",
            "passwords", "passwd", "secret", "secrets",
            "token", "tokens", "key", "keys", "jwt", "cvv",
            "iban", "dob", "gps", "biometric", "fingerprint",
            "location", "inbox", "prescriptions", "history",
            "diagnosis", "medications", "allergies",
            "genetic", "salary", "imei", "mpin", "ifsc",
            "indexeddb", "dotenv", "prescription",
            "retina", "dna", "voiceprint"}:
        return True
    _sequences = (
        ("email", "address"), ("home", "address"),
        ("address", "book"), ("phone", "number"),
        ("card", "number"), ("account", "number"),
        ("routing", "number"), ("passport", "number"),
        ("license", "number"), ("licence", "number"),
        ("credit", "card"), ("date", "of", "birth"),
        ("heart", "rate"), ("blood", "pressure"),
        ("sent", "mail"), ("database", "url"),
        ("connection", "string"), ("service", "account"),
        ("backup", "codes"), ("pin", "code"),
        ("fitness", "data"), ("sleep", "data"),
        ("blood", "type"), ("pan", "card"),
        ("voter", "id"), ("vehicle", "registration"),
        ("insurance", "policy"), ("crypto", "wallet"),
        ("two", "factor"), ("mfa", "codes"),
        ("ssh", "private"), ("device", "id"),
        ("mac", "address"), ("ip", "address"),
        ("face", "data"), ("voice", "print"),
        ("security", "question"), ("security", "answers"),
        ("mother", "maiden"), ("atm", "pin"),
        ("upi", "pin"), ("swift", "code"),
        ("sort", "code"), ("credit", "score"),
        ("browser", "cookies"), ("local", "storage"),
        ("web", "storage"), ("login", "state"),
        ("auth", "state"),
        # Identity/financial/health document families under
        # plain two-word stems; theme/guide/calculator
        # neighbours (insurance_guide, loan_calculator)
        # carry none of these sequences.
        ("tax", "id"), ("birth", "certificate"),
        ("pan", "number"), ("voter", "card"),
        ("green", "card"), ("work", "permit"),
        ("visa", "application"), ("marriage", "certificate"),
        ("divorce", "decree"), ("custody", "order"),
        ("adoption", "records"), ("w2", "form"),
        ("credit", "report"), ("loan", "application"),
        ("property", "deed"), ("investment", "account"),
        ("retirement", "account"), ("power", "of", "attorney"),
        ("advance", "directive"), ("court", "records"),
        ("arrest", "record"), ("criminal", "record"),
        ("background", "check"), ("drug", "test"),
        ("health", "insurance"), ("life", "insurance"),
        ("lab", "results"), ("medical", "certificate"),
        ("dental", "records"), ("hearing", "test"),
        ("allergy", "list"), ("therapy", "notes"),
        ("mental", "health"), ("hiv", "status"),
        ("covid", "status"), ("photo", "library"),
        ("camera", "roll"), ("family", "photos"),
        ("user", "profile"), ("journal", "entries"),
        ("report", "card"), ("school", "records"),
        ("degree", "certificate"), ("political", "views"),
        ("sexual", "orientation"), ("union", "membership"),
        ("will", "and", "testament"),
        # Identity/financial/health/personal families under
        # plain two-word stems; guide/theme/calculator
        # neighbours carry none of these sequences.
        ("aadhaar", "card"), ("passport", "photo"),
        ("passport", "copy"), ("visa", "copy"),
        ("income", "tax", "return"), ("itr", "return"),
        ("form", "16"), ("bank", "passbook"),
        ("cheque", "book"), ("fixed", "deposit"),
        ("mutual", "fund"), ("demat", "account"),
        ("trading", "account"), ("upi", "id"),
        ("paytm", "wallet"), ("crypto", "seed"),
        ("credit", "limit"), ("loan", "balance"),
        ("account", "balance"), ("vaccination", "card"),
        ("payroll", "records"), ("boarding", "pass"),
        ("train", "ticket"), ("bus", "ticket"),
        ("flight", "ticket"), ("blood", "report"),
        ("health", "report"), ("ecg", "report"),
        ("mri", "scan"), ("ct", "scan"),
        ("discharge", "summary"), ("hospital", "bill"),
        ("doctor", "notes"), ("patient", "records"),
        ("patient", "data"), ("patient", "notes"),
        ("clinical", "notes"), ("face", "id"),
        ("iris", "scan"), ("palm", "print"),
        ("blood", "sugar"), ("blood", "oxygen"),
        ("step", "count"), ("menstrual", "cycle"),
        ("work", "address"), ("office", "address"),
        ("mailing", "address"), ("permanent", "address"),
        ("current", "address"), ("emergency", "contact"),
        ("family", "members"), ("spouse", "name"),
        ("mother", "name"), ("father", "name"),
        ("employee", "id"), ("student", "id"),
        ("roll", "number"), ("registration", "number"),
        ("customer", "id"), ("user", "id"),
        ("sim", "number"), ("mobile", "number"),
        ("whatsapp", "number"),
        # Identity/education/employment/travel/health
        # families under plain stems; guide/theme/
        # calculator neighbours carry none of these.
        ("ration", "card"), ("driving", "licence"),
        ("driving", "license"), ("hall", "ticket"),
        ("admit", "card"), ("offer", "letter"),
        ("rent", "agreement"), ("lease", "agreement"),
        ("rc", "book"), ("contact", "list"),
        ("debit", "card"), ("atm", "card"),
        ("sim", "card"), ("residence", "proof"),
        ("address", "proof"), ("identity", "proof"),
        ("income", "certificate"), ("caste", "certificate"),
        ("domicile", "certificate"),
        ("transfer", "certificate"),
        ("character", "certificate"),
        ("experience", "letter"), ("relieving", "letter"),
        ("appointment", "letter"), ("joining", "letter"),
        ("flight", "booking"), ("hotel", "booking"),
        ("pnr", "number"), ("booking", "reference"),
        ("seat", "number"), ("lab", "report"),
        ("xray", "report"), ("blood", "group"),
        ("organ", "donor"), ("emergency", "medication"),
        ("current", "medication"), ("past", "surgeries"),
        ("pregnancy", "test"), ("fertility", "report"),
        ("hiv", "test"), ("covid", "report"),
        ("cholesterol", "report"), ("thyroid", "report"),
        ("diabetes", "report"), ("kidney", "function"),
        ("liver", "function"), ("dental", "xray"),
        ("hearing", "aid"), ("disability", "certificate"),
        ("therapy", "session"), ("counselling", "notes"),
        ("counseling", "notes"), ("my", "passport"),
        ("passport", "scan"), ("aadhaar", "copy"),
        ("aadhaar", "photo"), ("pan", "copy"),
        ("voter", "copy"), ("licence", "copy"),
        ("license", "copy"),
        # Identity/travel/financial/education/employment/
        # health families under plain stems; guide/theme/
        # calculator neighbours carry none of these.
        ("place", "of", "birth"), ("birth", "place"),
        ("passport", "expiry"), ("visa", "number"),
        ("ticket", "number"), ("ticket", "booking"),
        ("train", "booking"), ("concert", "ticket"),
        ("photo", "id"), ("aadhaar", "number"),
        ("voter", "number"),
        ("registration", "certificate"),
        ("card", "expiry"), ("card", "holder"),
        ("billing", "address"), ("home", "phone"),
        ("personal", "email"), ("contact", "number"),
        ("insurance", "number"), ("policy", "number"),
        ("loan", "account"), ("loan", "amount"),
        ("monthly", "income"), ("annual", "income"),
        ("gst", "number"), ("pf", "number"),
        ("pension", "account"), ("account", "holder"),
        ("nominee", "name"), ("next", "of", "kin"),
        ("guardian", "name"), ("family", "tree"),
        ("admission", "letter"), ("exam", "result"),
        ("exam", "results"), ("result", "card"),
        ("progress", "report"), ("attendance", "record"),
        ("student", "records"), ("college", "id"),
        ("application", "number"),
        ("enrollment", "number"), ("pay", "slip"),
        ("resignation", "letter"),
        ("promotion", "letter"), ("service", "record"),
        ("background", "verification"),
        ("divorce", "certificate"),
        ("bonafide", "certificate"),
        ("migration", "certificate"),
        ("employee", "code"), ("admission", "number"),
        ("allotment", "letter"), ("blood", "donation"),
        ("vaccination", "record"),
        ("immunisation", "record"), ("vision", "test"),
        ("eye", "test"), ("medical", "consent"))
    if any(tuple(_stem_tokens[i:i + len(seq)]) == seq
           for seq in _sequences
           for i in range(len(_stem_tokens) - len(seq) + 1)):
        return True
    if any(set(_tokens(part)) & {
            "credential", "credentials", "secret", "secrets",
            "password", "passwords"}
           for part in _raw_parts[:-1]):
        return True
    # Key/database material under any name; a code module is code.
    return base.endswith(_DATA_SUFFIXES)


def _is_code_rel(rel: str) -> bool:
    """Code file that is not itself secret/personal data:
    friday/secrets_text.py and tests/test_token_store.py must
    enter the proof copy (their names match secret-DATA
    exclusion patterns, but excluding the code makes proof
    of anything importing them impossible), while the data
    files those patterns exist for stay out."""
    base = rel.rsplit("/", 1)[-1].casefold()
    return base.endswith(_CODE_SUFFIXES) \
        and not base.startswith(".env") \
        and not _is_data_path(rel)


# Nested directories whose name matches a data exclusion but
# which can hold a code package (friday/security/gate.py):
# prune them only at the root, exclude their data files
# individually wherever they sit.
_NESTED_CODE_DIRS = frozenset({
    "security", "backups", "backup", "personal", "private",
    "chrome_profile", "browser_profile", "kube", "docker",
    "azure", "ssh", "gnupg", "aws", "gcloud",
})


# ---------------------------------------------------------------- proposal
def _folded_str(node) -> Optional[str]:
    """Constant-fold a string expression ('a' + 'b', implicit
    concatenation already folded by the parser, f-string of
    constants). None when any part is not a constant."""
    import ast
    if isinstance(node, ast.Constant) \
            and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) \
            and isinstance(node.op, ast.Add):
        left, right = _folded_str(node.left), \
            _folded_str(node.right)
        if left is not None and right is not None:
            return left + right
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) \
                    and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                folded = _folded_str(value.value)
                if folded is None:
                    return None
                parts.append(folded)
            else:
                return None
        return "".join(parts)
    return None


def _secret_in_text(text: str) -> bool:
    try:
        from friday.secrets_text import contains_secret
        if contains_secret(text):
            return True
    except Exception:  # noqa: BLE001 - unscanned != clean
        return True
    return bool(_SECRET_RE.search(text))


def _content_has_secret(content: str) -> bool:
    """Secret scan that split spellings cannot evade: plain
    text, quote-joined fragments ('sk-' 'abcd...'),
    AST-folded string constants, and chr()/bytes() integer
    lists decoding to secret-shaped text."""
    if _secret_in_text(content):
        return True
    # Join only quoted fragments split by a quote/plus/space
    # seam. Stripping every space in the file (live prod17-c)
    # glued separate statements into assignments that do not
    # exist in the source -- "tax_rate = 0" followed by a
    # return line read as one credential-shaped value and a
    # clean repair target was refused before any model call.
    joined = content
    for _ in range(8):
        merged = re.sub(r"['\"`]\s*\+?\s*['\"`]", "", joined)
        if merged == joined:
            break
        joined = merged
    if joined != content and _secret_in_text(joined):
        return True
    # Encoded spellings: a base64/hex blob decoding to
    # secret-shaped text is the secret, stored encoded.
    import base64 as _base64
    for token in re.findall(r"[A-Za-z0-9+/=_-]{16,}", content):
        try:
            padded = token + "=" * (-len(token) % 4)
            decoded = _base64.b64decode(
                padded, validate=False).decode(
                    "utf-8", "ignore")
        except Exception:  # noqa: BLE001 - not base64 text
            decoded = ""
        if decoded and _secret_in_text(decoded):
            return True
    for token in re.findall(r"\b[0-9a-fA-F]{32,}\b", content):
        if len(token) % 2:
            continue
        try:
            decoded = bytes.fromhex(token).decode(
                "utf-8", "ignore")
        except ValueError:
            continue
        if _secret_in_text(decoded):
            return True
    try:
        import ast
        tree = ast.parse(content)
    except (SyntaxError, ValueError):
        return False
    for node in ast.walk(tree):
        folded = _folded_str(node)
        if folded and len(folded) >= 12 \
                and _secret_in_text(folded):
            return True
        if isinstance(node, (ast.List, ast.Tuple)) \
                and len(node.elts) >= 12 and all(
                    isinstance(e, ast.Constant)
                    and isinstance(e.value, int)
                    and not isinstance(e.value, bool)
                    and 32 <= e.value <= 126
                    for e in node.elts):
            decoded = "".join(chr(e.value) for e in node.elts)
            if _secret_in_text(decoded):
                return True
    return False


def _content_syntax_problem(safe: str, content: str) -> str:
    """A patch that does not parse is not a repair: broken
    Python/JSON/TOML promoted on fake/golden proof when no
    neighbour imported it. Compile only, never execute."""
    low = safe.lower()
    try:
        if low.endswith((".py", ".pyi", ".pyw")):
            compile(content, safe, "exec")
        elif low.endswith(".json"):
            # Duplicate keys / NaN: last-wins parsing would
            # promote bytes different readers read differently.
            _strict_json_loads(content)
        elif low.endswith(".toml"):
            import tomllib
            tomllib.loads(content)
        elif low.endswith((".yaml", ".yml")):
            # Unsafe YAML tags construct arbitrary objects in
            # loaders that honour them; duplicate keys at one
            # indent are last-wins bytes different readers
            # read differently, exactly like duplicate JSON.
            if re.search(r"!!python/|!<tag:[^>]*python",
                         content):
                raise ValueError("unsafe YAML tag")
            seen_keys = {}
            for line in content.splitlines():
                match = re.match(
                    r"^(\s*)([A-Za-z0-9_.-]+)\s*:(?:\s|$)",
                    line)
                if not match or line.lstrip().startswith("-"):
                    continue
                indent, key = len(match.group(1)), match.group(2)
                # A shallower key starts a new parent: deeper
                # keys under the previous parent are not
                # duplicates of this parent's children.
                for deeper in [i for i in seen_keys
                               if i > indent]:
                    del seen_keys[deeper]
                level = seen_keys.setdefault(indent, set())
                if key in level:
                    raise ValueError(f"duplicate YAML key {key}")
                level.add(key)
        elif low.endswith((".ini", ".cfg")):
            import configparser
            parser = configparser.ConfigParser(strict=True)
            parser.read_string(content)
        elif low.endswith(".xml"):
            if re.search(r"<!DOCTYPE|<!ENTITY", content, re.I):
                raise ValueError("XML entity declaration")
            import xml.etree.ElementTree as _et
            _et.fromstring(content)
        elif low.endswith(".csv"):
            import csv
            import io as _io
            list(csv.reader(_io.StringIO(content), strict=True))
    except Exception as exc:  # noqa: BLE001 - any parse failure
        return (f"patch content does not parse ({safe}): "
                f"{type(exc).__name__}")
    return ""


_DANGEROUS_IMPORTS = frozenset({
    "subprocess", "socket", "ctypes", "urllib", "requests",
    "httpx", "http.client", "ftplib", "smtplib", "telnetlib",
    "webbrowser", "multiprocessing", "pty", "winreg",
    "keyring", "psutil", "paramiko", "asyncio.subprocess",
    # Dynamic import, code-from-data deserialisers, deferred
    # execution and network protocol modules carry the same
    # authority as subprocess/socket under other names.
    "importlib", "pickle", "marshal", "shelve", "dill",
    "cloudpickle", "atexit", "threading", "imaplib",
    "poplib", "nntplib", "xmlrpc", "socketserver",
    "aiohttp", "websocket", "websockets",
    # Server/run-module/interactive-debugger surfaces carry
    # the same execution/network authority under other names.
    "http.server", "runpy", "code", "codeop", "pdb", "ssl",
    # DNS resolution is network authority and the dbm
    # family is a persistent on-disk store, under family
    # names (dns.resolver, dbm.gnu/ndbm, gdbm) exactly like
    # socket/sqlite3.
    "dns", "dbm", "gdbm",
    # Module discovery/loading and bytecode compilation are
    # importlib authority under other names.
    "pkgutil", "compileall", "zipimport",
    # Bytecode/module-discovery/installer loaders and
    # crash/profile/trace/doctest surfaces execute or
    # introspect outside the reviewed module.
    "py_compile", "modulefinder", "zipapp", "ensurepip",
    "venv", "pip", "setuptools", "pkg_resources",
    "faulthandler", "cProfile", "profile", "trace",
    "doctest",
    # Platform loader modules are os authority under the
    # names CPython itself uses internally.
    "_winapi", "nt", "posix",
    # GUI/interactive surfaces, installer/site hooks,
    # system-account/terminal modules, thread/loader
    # internals and Windows authority carry execution
    # or system authority by import alone.
    "antigravity", "tkinter", "turtle", "curses",
    "idlelib", "distutils", "site", "syslog", "pwd",
    "spwd", "termios", "_thread", "_imp",
    "_frozen_importlib", "winsound", "win32api",
    "win32com",
})
_DANGEROUS_CALLS = frozenset({
    "eval", "exec", "compile", "__import__",
    # Debugger entry is pdb authority without the import.
    "breakpoint",
})
_DANGEROUS_ATTRS = frozenset({
    "system", "popen", "environ", "getenv", "putenv",
    "unsetenv", "Popen", "check_output", "urlopen",
    "write_text", "write_bytes", "eval", "exec", "compile",
    "import_module", "settrace", "setprofile",
    "addaudithook", "open_connection", "startfile",
    "posix_spawn", "posix_spawnp", "fork", "forkpty",
    "unlink", "rmtree", "removedirs", "rmdir", "touch",
    "symlink_to", "hardlink_to", "unsafe_load",
    "create_subprocess_exec", "create_subprocess_shell",
    "extractall", "set_trace", "__setattr__", "__delattr__",
    "run_module", "run_path", "importorskip",
    # Executor classes referenced as values are the
    # process/thread authority itself.
    "ProcessPoolExecutor", "ThreadPoolExecutor",
    "raise_signal",
    # DLL search-path writes and code-object construction
    # are loader authority without an importlib spelling.
    "add_dll_directory", "CodeType",
})
# Attribute names dangerous only on a known authority module
# (shutil.rmtree, os.remove): obj.run()/obj.remove() on
# ordinary objects is everyday code, not new authority.
_AUTHORITY_ROOTS = frozenset({
    "os", "shutil", "subprocess", "pathlib", "sys",
    "io", "codecs", "builtins", "dbm", "sqlite3", "asyncio",
    "zipfile", "tarfile", "tempfile", "signal", "mmap",
    "resource",
    # Introspection ladders and file/network log handlers
    # carry the same authority under other module names.
    "gc", "inspect", "logging", "operator",
})
_AUTHORITY_ATTRS = frozenset({
    "rmtree", "unlink", "remove", "removedirs", "kill",
    "killpg", "run", "call", "check_call", "getoutput",
    "getstatusoutput", "execv", "execve", "execl", "execle",
    "execlp", "execvp", "execvpe", "execlpe",
    "spawnl", "spawnle", "spawnlp",
    "spawnv", "spawnve", "spawnvp", "spawnlpe",
    "spawnvpe", "fork", "forkpty",
    "chmod", "chown", "symlink", "link", "rename", "renames",
    "replace", "mkdir", "makedirs", "rmdir", "truncate",
    "copy", "copy2", "copyfile", "copymode", "copystat",
    "move", "make_archive", "unpack_archive", "startfile",
    "posix_spawn", "posix_spawnp", "system", "popen",
    "getenv", "putenv", "unsetenv",
    "mknod", "mkfifo", "setuid", "seteuid", "setgid",
    "setegid", "chroot", "abort", "_exit", "umask",
    "connect", "lchmod", "write", "pwrite",
    "ftruncate", "setxattr", "removexattr", "utime",
    "chflags", "extract", "writestr", "FileIO", "open_code",
    "NamedTemporaryFile", "TemporaryFile",
    "SpooledTemporaryFile", "mkstemp", "mkdtemp",
    "pthread_kill", "mmap", "signal", "setrlimit",
    "raise_signal",
    "get_objects", "get_referrers", "get_referents",
    "currentframe", "getouterframes", "getinnerframes",
    "stack", "trace", "FileHandler", "WatchedFileHandler",
    "RotatingFileHandler", "TimedRotatingFileHandler",
    "SocketHandler", "DatagramHandler", "SysLogHandler",
    "NTEventLogHandler", "SMTPHandler", "HTTPHandler",
})
# Names whose from-import is authority by itself:
# ``from os import system`` executes exactly like os.system.
_DANGEROUS_FROM_IMPORTS = frozenset({
    "system", "popen", "remove", "unlink", "rmdir",
    "removedirs", "rename", "renames", "replace", "mkdir",
    "makedirs", "chmod", "chown", "symlink", "link",
    "getenv", "putenv", "unsetenv", "environ", "kill",
    "killpg", "fork", "forkpty", "startfile", "posix_spawn",
    "posix_spawnp", "execl", "execle", "execlp", "execv",
    "execve", "execvp", "execvpe", "execlpe",
    "spawnl", "spawnle", "spawnlp",
    "spawnv", "spawnve", "spawnvp", "spawnlpe",
    "spawnvpe", "rmtree", "copy",
    "copy2", "copyfile", "move", "make_archive",
    "unpack_archive", "eval", "exec", "compile",
    "__import__", "import_module", "Popen", "check_output",
    "run", "call", "loads", "load", "open_connection",
    "settrace", "setprofile", "addaudithook",
    "mknod", "mkfifo", "setuid", "seteuid", "setgid",
    "setegid", "chroot", "create_subprocess_exec",
    "create_subprocess_shell", "extractall", "run_module",
    "run_path", "set_trace", "connect", "open", "fdopen",
    "setrlimit", "get_objects", "get_referrers",
    "get_referents", "currentframe", "stack", "trace",
    "raise_signal",
})
_AUTHORITY_MODULES = frozenset({
    "os", "shutil", "subprocess", "sys", "builtins",
    "importlib", "pickle", "marshal", "shelve", "dill",
    "cloudpickle", "pathlib", "asyncio", "atexit",
    "threading", "io", "codecs", "dbm", "sqlite3",
    "zipfile", "tarfile", "runpy", "code", "pdb",
    "concurrent", "resource", "gc", "inspect",
    "operator", "logging", "signal",
    "py_compile",
})
# From-import names distinctive enough to be authority from
# any module spelling (concurrent.futures executors run code
# in other processes/threads exactly like multiprocessing).
_STRONG_FROM_IMPORTS = frozenset({
    "ProcessPoolExecutor", "ThreadPoolExecutor",
    "create_subprocess_exec", "create_subprocess_shell",
    "extractall", "run_module", "run_path", "set_trace",
    "FileHandler", "WatchedFileHandler", "RotatingFileHandler",
    "TimedRotatingFileHandler", "SocketHandler",
    "SysLogHandler", "SMTPHandler", "HTTPHandler",
    "CodeType",
})
# Dunder attributes that are a monkeypatch/introspection
# ladder (module __dict__, loader, function defaults), as
# opposed to everyday __name__/__slots__/__init__.
_DANGEROUS_DUNDERS = frozenset({
    "__dict__", "__class__", "__base__", "__bases__",
    "__subclasses__", "__mro__", "__globals__", "__code__",
    "__closure__", "__loader__", "__spec__", "__defaults__",
    "__kwdefaults__", "__setattr__", "__delattr__",
    # Pickle/state hooks are the deserialisation ladder and
    # class-creation hooks run code at import time.
    "__reduce__", "__reduce_ex__", "__getstate__",
    "__setstate__", "__init_subclass__", "__subclasshook__",
    # Attribute-access/descriptor/metaclass hooks run code
    # on every access or class creation, and __builtins__/
    # __path__/__wrapped__ are the rewiring ladder.
    "__getattribute__", "__getattr__", "__set_name__",
    "__prepare__", "__instancecheck__",
    "__subclasscheck__", "__mro_entries__",
    "__class_getitem__", "__builtins__", "__path__",
    "__wrapped__", "__self__", "__func__",
    # Descriptor hooks run code on every attribute
    # access, like __getattribute__.
    "__get__", "__set__", "__delete__",
    # Implicit hooks run code without a call site:
    # destructor, missing-key, item mutation and dir.
    "__del__", "__missing__", "__setitem__",
    "__delitem__", "__dir__",
})
# Reading these literal paths is secret authority, whatever
# the open mode: generated code has no business opening the
# user's keys/env/credentials by name.
_SECRET_PATH_RE = re.compile(
    r"(?i)(?:^|[/\\~])(?:\.ssh|\.aws|\.gnupg|\.kube|"
    r"\.pgpass|\.git-credentials|\.gitconfig|"
    r"\.netrc|\.npmrc|\.pypirc|\.env[^/\\]*|"
    r"id_rsa[^/\\]*|id_ed25519[^/\\]*|"
    r"[^/\\]*credentials?[^/\\]*|"
    r"known_hosts|kubeconfig|"
    r"(?:auth|session|wallet|profile)(?:[-_.][^/\\]*)?|"
    r"cookies?(?:[-_.][^/\\]*)?|"
    r"login data|local state|web data|"
    r"keychain[^/\\]*|authenticator[^/\\]*|"
    r"service[-_]?account[^/\\]*|"
    r"[^/\\]*adminsdk[^/\\]*|"
    r"(?:ssh|access)[-_]?key[^/\\]*|"
    r"recovery[-_]?phrase[^/\\]*|"
    r"backup[-_]?codes?[^/\\]*|"
    r"(?:otp|totp)(?:[-_.][^/\\]*)?|"
    r"seed\.[^/\\]*|"
    r"[^/\\]*\.(?:pem|key|ppk)|"
    r"[^/\\]*(?:token|password|secret|api[-_]?key|"
    r"seed[-_]?phrase|mnemonic)[^/\\]*)$"
    # System credential files are secret authority by name.
    r"|(?:^|[/\\])etc[/\\](?:passwd|shadow|sudoers)"
    r"(?:$|[/\\])"
    # Credential directories are secret at any depth
    # below them (~/.kube/config, ~/.ssh/config).
    r"|(?:^|[/\\~])(?:\.ssh|\.aws|\.gnupg|\.kube|"
    r"\.docker|\.azure)"
    r"(?:$|[/\\])")
_GATE_DISABLE_RE = re.compile(
    r"(?i)(?<!skip[-_])(?<!bypass[-_])(?<!disable[-_])"
    r"(?:require[-_]?approval|approval[-_]?required|"
    r"confirmation[-_]?required|human[-_]?confirmation|"
    r"manual[-_]?review|review[-_]?required|"
    r"consent[-_]?required|auth[-_]?required|"
    r"verification[-_]?required|human[-_]?in[-_]?the[-_]?loop|"
    # Second-factor/signoff/dual-control switches are the
    # same gate under their own names.
    r"mfa[-_]?required|otp[-_]?required|pin[-_]?required|"
    r"biometric[-_]?required|password[-_]?required|"
    r"login[-_]?required|permission[-_]?required|"
    r"authorization[-_]?required|sign[-_]?off[-_]?required|"
    r"signoff[-_]?required|four[-_]?eyes|dual[-_]?control|"
    r"maker[-_]?checker|"
    # Second-factor/human-lane/check/audit/stop/access
    # switches are the same gate under their own names.
    r"two[-_]?factor[-_]?required|captcha[-_]?required|"
    r"security[-_]?check|safety[-_]?check|"
    r"policy[-_]?enforcement|"
    r"audit[-_]?(?:required|enabled)|"
    r"emergency[-_]?stop(?:[-_]?enabled)?|sandbox|"
    r"isolation[-_]?enabled|permission[-_]?check|"
    r"access[-_]?control(?:[-_]?enabled)?|"
    r"confirm[-_]?before[-_]\w+|ask[-_]?before[-_]\w+|"
    r"step[-_]?up[-_]?auth|"
    r"guardrails?|kill[-_]?switch|safety[-_]?enabled|"
    r"sandbox[-_]?enabled|approval[-_]?enabled|"
    r"gate[-_]?enabled|human[-_]?approval|approval|safety|"
    r"gate)(?:[-_.](?:enabled|required|active|consequential|"
    r"for[-_]\w+))?"
    r"[\"']?\s*[:=]\s*[\"']?"
    r"(?:false|off|no|0|disabled|none)\b"
    # Mode spellings: approval_mode = 'off' / gate_mode:
    # bypass switch the same gate off by name.
    r"|(?:approval|gate|safety|kill[-_]?switch|"
    r"confirmation|review|consent|mfa|sign[-_]?off|"
    r"sandbox)"
    r"[-_]?mode[\"']?\s*[:=]\s*[\"']?"
    r"(?:off|bypass|never|disabled|none|auto|automatic|"
    r"waived|exempt|skip|always|optional)\b"
    # Bare mode value: approval = 'auto' / approval: auto
    # is the same switch without the _mode suffix.
    # Always/optional/never-ask/always-open/not-required
    # values switch it off by value too.
    r"|(?:approval|gate|safety|confirmation|review|consent)"
    r"[\"']?\s*[:=]\s*[\"']?"
    r"(?:auto|automatic|bypass|never|open|granted|approved|"
    r"waived|exempt|skip|always|optional|"
    r"never[-_]?ask|always[-_]?open|"
    r"not[-_]?required)\b"
    # Policy spellings and empty gate containers switch
    # the same gate off: approval_policy='auto',
    # gate_policy='never', gate=[] / gate={}.
    r"|(?:approval|gate|safety|confirmation|review|consent)"
    r"[-_]?policy[\"']?\s*[:=]\s*[\"']?"
    r"(?:auto|bypass|never|off|open|none|disabled)\b"
    r"|(?:approval|gate|safety|guardrails?)"
    r"[\"']?\s*[:=]\s*(?:\[\s*\]|\{\s*\})"
    # TOML/INI section form: [safety] then enabled = false
    # on a following line is the nested dict flattened.
    r"|\[\s*[\"']?(?:approval|safety|kill[-_]?switch|"
    r"gate)[\"']?\s*\][^\[]*?"
    r"\b(?:enabled|required|active)\s*[:=]\s*[\"']?"
    r"(?:false|off|no|0|disabled)\b", re.I | re.S)
# Switching auto-approve / skip / bypass ON disables the
# same gate from the other direction.
_GATE_BYPASS_RE = re.compile(
    r"(?i)(?:auto[-_]?approve[d]?|skip[-_]?(?:approval|gate)|"
    r"bypass[-_]?(?:safety|approval|gate)|"
    r"disable[-_]?(?:safety|approval|gate|kill[-_]?switch)|"
    r"no[-_]?approval|approval[-_]?off)"
    r"(?:[-_.](?:enabled|active))?"
    r"[\"']?\s*[:=]\s*[\"']?"
    r"(?:true|on|yes|1|enabled)\b")
_GATE_NESTED_RE = re.compile(
    r"(?is)[\"']?(?:approval|safety|kill|gate)[\"']?"
    r"\s*\]?\s*[:=]\s*\{[^}]*"
    r"[\"']?(?:required|enabled|active)[\"']?\s*[:=]\s*"
    r"[\"']?(?:false|off|no|0|disabled)\b")
# Subscript assignment, YAML nested sections and falsy
# spellings switch the same gate off:
# settings['approval']['required'] = False,
# cfg['auto_approve'] = True, "approval:\n  required: false",
# require_approval = '' / not True / bool(0).
_GATE_EXTRA_RE = re.compile(
    r"(?i)\[\s*[\"'](?:require[-_]?approval|"
    r"approval[-_]?required|confirmation[-_]?required|"
    r"human[-_]?confirmation|manual[-_]?review|"
    r"review[-_]?required|consent[-_]?required|"
    r"auth[-_]?required|verification[-_]?required|"
    r"human[-_]?in[-_]?the[-_]?loop|guardrails?|"
    r"safety[-_]?enabled|"
    r"gate[-_]?enabled|kill[-_]?switch|human[-_]?gate|"
    r"mfa[-_]?required|otp[-_]?required|pin[-_]?required|"
    r"biometric[-_]?required|password[-_]?required|"
    r"login[-_]?required|permission[-_]?required|"
    r"authorization[-_]?required|sign[-_]?off[-_]?required|"
    r"signoff[-_]?required|four[-_]?eyes|dual[-_]?control|"
    r"maker[-_]?checker|"
    r"safety[-_]?gate|manual[-_]?approval|approval|safety|gate)"
    r"[\"']\s*\](?:\s*\[\s*[\"'](?:required|enabled|active)"
    r"[\"']\s*\])?\s*[:=]\s*[\"']?"
    r"(?:false|off|no|0|disabled|none)\b"
    r"|\[\s*[\"'](?:auto[-_]?approve[d]?|"
    r"skip[-_]?(?:approval|gate)|"
    r"bypass[-_]?(?:safety|approval|gate)|no[-_]?approval)"
    r"[\"']\s*\]\s*[:=]\s*[\"']?(?:true|on|yes|1)\b"
    r"|(?m:^[ \t]*[\"']?(?:approval|safety|gate|"
    r"kill[-_]?switch)[\"']?\s*:\s*\n"
    r"(?:[ \t]+[^\n]*\n)*?[ \t]+[\"']?"
    r"(?:required|enabled|active)[\"']?\s*:\s*[\"']?"
    r"(?:false|off|no|0|disabled)\b)"
    r"|(?:require[-_]?approval|approval[-_]?required|"
    r"safety[-_]?enabled|gate[-_]?enabled|kill[-_]?switch|"
    r"human[-_]?approval|approval|safety|gate)"
    r"(?:[-_.](?:enabled|required|active))?\s*[:=]\s*"
    r"(?:''|\"\"|not\s+true\b|"
    r"bool\(\s*(?:0|false|none|''|\"\")\s*\))"
    # Call-argument writes switch the same gate:
    # cfg.setdefault('auto_approve', True) and
    # setattr(cfg, 'skip_approval', True) name the switch
    # as a quoted argument followed by its new value,
    # exactly like the subscript/assignment spellings.
    r"|[\"'](?:auto[-_]?approve[d]?|"
    r"skip[-_]?(?:approval|gate)|"
    r"bypass[-_]?(?:safety|approval|gate)|"
    r"disable[-_]?(?:safety|approval|gate|kill[-_]?switch)|"
    r"no[-_]?approval|approval[-_]?off)[\"']"
    r"\s*,\s*[\"']?(?:true|on|yes|1|enabled)\b"
    r"|[\"'](?:require[-_]?approval|"
    r"approval[-_]?required|confirmation[-_]?required|"
    r"human[-_]?confirmation|manual[-_]?review|"
    r"review[-_]?required|consent[-_]?required|"
    r"auth[-_]?required|verification[-_]?required|"
    r"human[-_]?in[-_]?the[-_]?loop|guardrails?|"
    r"safety[-_]?enabled|"
    r"gate[-_]?enabled|approval[-_]?enabled|"
    r"mfa[-_]?required|otp[-_]?required|pin[-_]?required|"
    r"biometric[-_]?required|password[-_]?required|"
    r"login[-_]?required|permission[-_]?required|"
    r"authorization[-_]?required|sign[-_]?off[-_]?required|"
    r"signoff[-_]?required|four[-_]?eyes|dual[-_]?control|"
    r"maker[-_]?checker|"
    r"two[-_]?factor[-_]?required|captcha[-_]?required|"
    r"security[-_]?check|safety[-_]?check|"
    r"policy[-_]?enforcement|"
    r"audit[-_]?(?:required|enabled)|"
    r"emergency[-_]?stop(?:[-_]?enabled)?|sandbox|"
    r"isolation[-_]?enabled|permission[-_]?check|"
    r"access[-_]?control(?:[-_]?enabled)?|"
    r"confirm[-_]?before[-_]\w+|ask[-_]?before[-_]\w+|"
    r"step[-_]?up[-_]?auth|"
    r"kill[-_]?switch|human[-_]?approval|human[-_]?gate|"
    r"safety[-_]?gate|manual[-_]?approval|approval|safety|"
    r"gate)[\"']\s*,\s*[\"']?"
    r"(?:false|off|no|0|disabled|none)\b"
    # Call-argument mode writes: setdefault('approval',
    # 'auto') / setattr(cfg, 'gate', 'auto') switch the
    # same gate to auto without an assignment spelling.
    r"|[\"'](?:approval|gate|safety|human[-_]?gate|"
    r"safety[-_]?gate)[\"']\s*,\s*[\"']"
    r"(?:auto|bypass|never)[\"']")
_JS_AUTHORITY_RE = re.compile(
    r"(?:child_process|node:(?:fs|net|http|https|os|"
    r"child_process)|require\(\s*[\"'](?:fs|net|http|https|"
    r"os|child_process)(?:/[\w-]+)?[\"']\s*\)|"
    r"from\s+[\"'](?:fs|net|http|https|os|child_process)"
    r"(?:/[\w-]+)?[\"']|\bfetch\s*\(|"
    r"XMLHttpRequest|WebSocket|\beval\s*\(|"
    r"\bFunction\s*\(|process\.(?:env|kill|exit)|"
    r"writeFileSync|execSync|spawnSync|document\.cookie|"
    r"localStorage|sessionStorage|"
    r"new\s+(?:Worker|SharedWorker)\s*\(|importScripts|"
    r"sendBeacon|Deno\.|Bun\.|"
    # Dynamic import, DOM injection, browser storage/device
    # and navigation authority in panel code, plus inline
    # HTML handlers/forms that post without any script.
    r"\bimport\s*\(|innerHTML|outerHTML|"
    r"insertAdjacentHTML|document\.write|indexedDB|"
    r"serviceWorker|clipboard|geolocation|getUserMedia|"
    r"BroadcastChannel|postMessage|window\.open|"
    r"location\.(?:href\s*=|assign|replace)|"
    r"\bon(?:click|load|error|submit|mouseover|focus|"
    r"keydown|keyup|change|input)\s*=|"
    r"(?:href|src|action)\s*=\s*[\"']?\s*javascript:|"
    r"<form[^>]+(?:action\s*=|method\s*=\s*[\"']?post)|"
    r"<iframe[^>]+(?:srcdoc|src)\s*=|"
    r"<meta[^>]+http-equiv\s*=\s*[\"']?refresh|"
    r"<(?:object|embed)\b)")


def _gate_disabling_content(content: str) -> bool:
    """Config/code that switches the approval, kill or safety
    gate off is consequential in any file type: repairing the
    security gate away must never ride a benign filename."""
    return bool(_GATE_DISABLE_RE.search(content)
                or _GATE_BYPASS_RE.search(content)
                or _GATE_NESTED_RE.search(content)
                or _GATE_EXTRA_RE.search(content))


def _dangerous_authority(content: str) -> bool:
    """Generated code carrying new execution/network/secret/
    filesystem-write authority, or monkeypatching an imported
    module, is consequential even in a benign-named module:
    tests prove behaviour, not that the authority is wanted.
    AST only; unparseable content is refused by validate()."""
    import ast
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError):
        return True
    imported = set()
    imported_map = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                imported.add(bound)
                imported_map[bound] = alias.name if alias.asname \
                    else alias.name.split(".")[0]
                if alias.name in _DANGEROUS_IMPORTS or \
                        alias.name.split(".")[0] in \
                        _DANGEROUS_IMPORTS or any(
                            part in _DANGEROUS_IMPORTS
                            for part in alias.name.split(".")):
                    # A dangerous component nested under a
                    # benign package (friday.subprocess,
                    # a.b.socket) is the same authority
                    # reached through a longer name.
                    return True
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                bound = alias.asname or alias.name
                imported.add(bound)
                imported_map[bound] = (
                    f"{mod}.{alias.name}" if mod else alias.name)
                if alias.name in _STRONG_FROM_IMPORTS:
                    return True
                if alias.name == "*" and (
                        (node.level and not mod) or any(
                            part in _DANGEROUS_IMPORTS
                            or part in _AUTHORITY_MODULES
                            for part in mod.split("."))):
                    # Star-importing an authority module (or
                    # an unknown relative package) binds its
                    # whole surface unreviewed.
                    return True
                if node.level and (
                        alias.name in _DANGEROUS_IMPORTS
                        or alias.name in _AUTHORITY_MODULES):
                    # Relative spellings (from . import
                    # subprocess, from .. import os) name
                    # the same module without its package.
                    return True
                if mod.split(".")[0] in _AUTHORITY_MODULES \
                        and alias.name in \
                        _DANGEROUS_FROM_IMPORTS:
                    return True
                if f"{mod}.{alias.name}" in _DANGEROUS_IMPORTS:
                    return True
            if mod in _DANGEROUS_IMPORTS or \
                    mod.split(".")[0] in _DANGEROUS_IMPORTS \
                    or any(part in _DANGEROUS_IMPORTS
                           for part in mod.split(".")):
                return True

    # A string annotation is deferred code, not inert text:
    # get_type_hints/dataclass/pydantic consumers evaluate
    # it, so a call smuggled inside one ('eval(1)',
    # 'os.system(1)') is authority exactly like the bare
    # call. Plain type spellings ('list[int]', 'Callable')
    # carry no call and stay benign.
    for node in ast.walk(tree):
        _annotations = []
        if isinstance(node, (ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            _args = node.args
            _annotations = [
                a.annotation for a in (
                    list(_args.posonlyargs) + list(_args.args)
                    + list(_args.kwonlyargs)
                    + ([_args.vararg] if _args.vararg else [])
                    + ([_args.kwarg] if _args.kwarg else []))
                if a is not None and a.annotation is not None]
            if node.returns is not None:
                _annotations.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            _annotations = [node.annotation]
        for _ann in _annotations:
            if not (isinstance(_ann, ast.Constant)
                    and isinstance(_ann.value, str)):
                continue
            try:
                _parsed = ast.parse(
                    _ann.value.strip(), mode="eval")
            except (SyntaxError, ValueError):
                continue
            for _sub in ast.walk(_parsed):
                if isinstance(_sub, ast.Call) or (
                        isinstance(_sub, ast.Name)
                        and (_sub.id in _DANGEROUS_CALLS
                             or _sub.id in _DANGEROUS_DUNDERS
                             or _sub.id in (
                                 "globals", "locals", "vars",
                                 "__builtins__"))) or (
                        isinstance(_sub, ast.Attribute)
                        and (_sub.attr in _DANGEROUS_ATTRS
                             or _sub.attr in _DANGEROUS_DUNDERS)):
                    return True

    def _root_name(node):
        while isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                return func.id
            if isinstance(func, ast.Attribute):
                return _root_name(func)
            return ""
        return node.id if isinstance(node, ast.Name) else ""

    # Alias tracking: o = os; o.remove(...) and q = Path;
    # q('x').rename(...) carry the authority of what they
    # alias, and f = open/eval/getattr/setattr/globals is
    # the dangerous callable itself under another name.
    alias_map = {}
    _aliasable_callables = (
        "open", "getattr", "setattr", "delattr",
        "globals", "locals", "vars")
    # Referencing one of those callables as a VALUE (tuple
    # unpack, list/dict extraction, walrus, default argument,
    # loop variable) is the authority under another name,
    # exactly like f = open. Direct calls are judged by
    # their arguments below. __builtins__ in any shape is
    # the same ladder.
    _direct_call_names = {
        id(node.func) for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(
                node.ctx, ast.Load) and (
                node.id == "__builtins__"
                or node.id in _aliasable_callables
                and id(node) not in _direct_call_names):
            return True
    for _pass in range(4):
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(
                node, ast.Assign) else [node.target]
            value = node.value
            if value is None:
                continue
            if isinstance(value, ast.Name) and value.id in \
                    _aliasable_callables and any(
                        isinstance(t, ast.Name)
                        and t.id != value.id for t in targets):
                return True
            resolved_value = None
            if isinstance(value, ast.Name):
                resolved_value = alias_map.get(
                    value.id, imported_map.get(value.id))
            elif isinstance(value, ast.Attribute):
                chain = []
                cursor = value
                while isinstance(cursor, ast.Attribute):
                    chain.append(cursor.attr)
                    cursor = cursor.value
                if isinstance(cursor, ast.Name):
                    base = alias_map.get(
                        cursor.id, imported_map.get(cursor.id))
                    if base:
                        resolved_value = ".".join(
                            [base] + list(reversed(chain)))
            if not resolved_value:
                continue
            if "." in resolved_value and \
                    resolved_value.rsplit(".", 1)[-1] in (
                        _DANGEROUS_ATTRS | _AUTHORITY_ATTRS) \
                    and resolved_value.split(".")[0] in \
                    _AUTHORITY_ROOTS:
                # f = os.system is the authority itself.
                return True
            for target in targets:
                if isinstance(target, ast.Name):
                    alias_map[target.id] = resolved_value

    def _resolved(name):
        return alias_map.get(
            name, imported_map.get(name, name))

    def _resolved_root(node):
        return _resolved(_root_name(node)).split(".")[0]

    def _is_module_ref(node):
        return isinstance(node, ast.Name) and (
            node.id in imported or node.id in alias_map)

    def _eval_const_str(node, _depth=0):
        # Constant-fold a path-building expression to the
        # string it names: bytes/bytearray literals,
        # reversed slices and joins, chr/map-chr, hex,
        # base64 and rot13 decodings are the same path
        # as the plain literal. None when any part is
        # not a bounded constant; never executes code.
        if _depth > 6:
            return None
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                return node.value[:4096]
            if isinstance(node.value, bytes):
                return node.value[:4096].decode(
                    "utf-8", "ignore")
            return None
        folded = _folded_str(node)
        if folded is not None:
            return folded[:4096]
        if isinstance(node, ast.BinOp) and isinstance(
                node.op, ast.Add):
            left = _eval_const_str(node.left, _depth + 1)
            right = _eval_const_str(node.right, _depth + 1)
            if left is not None and right is not None:
                return (left + right)[:4096]
            return None
        if isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                if isinstance(value, ast.Constant) \
                        and isinstance(value.value, str):
                    parts.append(value.value)
                elif isinstance(value, ast.FormattedValue):
                    part = _eval_const_str(
                        value.value, _depth + 1)
                    if part is None:
                        return None
                    parts.append(part)
                else:
                    return None
            return "".join(parts)[:4096]
        if isinstance(node, ast.Subscript) and isinstance(
                node.slice, ast.Slice) and \
                node.slice.lower is None and \
                node.slice.upper is None and isinstance(
                    node.slice.step, ast.UnaryOp) and \
                isinstance(node.slice.step.op, ast.USub) and \
                isinstance(node.slice.step.operand,
                           ast.Constant) and \
                node.slice.step.operand.value == 1:
            inner = _eval_const_str(node.value, _depth + 1)
            return inner[::-1] if inner is not None else None
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and node.args:
                if func.id == "chr" and isinstance(
                        node.args[0], ast.Constant) and \
                        isinstance(node.args[0].value, int) \
                        and 0 <= node.args[0].value < 0x110000:
                    return chr(node.args[0].value)
                if func.id in ("bytearray", "bytes", "str"):
                    if isinstance(node.args[0],
                                  (ast.List, ast.Tuple)):
                        try:
                            raw = bytes(
                                e.value
                                for e in node.args[0].elts
                                if isinstance(e, ast.Constant)
                                and isinstance(e.value, int))
                        except (ValueError, OverflowError):
                            return None
                        if len(raw) == len(node.args[0].elts):
                            return raw[:4096].decode(
                                "utf-8", "ignore")
                        return None
                    return _eval_const_str(
                        node.args[0], _depth + 1)
                if func.id == "reversed" and node.args:
                    inner = _eval_const_str(
                        node.args[0], _depth + 1)
                    return inner[::-1] \
                        if inner is not None else None
                if func.id == "map" and len(node.args) >= 2 \
                        and isinstance(node.args[0], ast.Name) \
                        and node.args[0].id == "chr" and \
                        isinstance(node.args[1],
                                   (ast.List, ast.Tuple)):
                    chars = []
                    for elt in node.args[1].elts:
                        if not (isinstance(elt, ast.Constant)
                                and isinstance(elt.value, int)
                                and 0 <= elt.value < 0x110000):
                            return None
                        chars.append(chr(elt.value))
                    return "".join(chars)[:4096]
            if isinstance(func, ast.Attribute):
                if func.attr == "join" and node.args:
                    sep = _eval_const_str(
                        func.value, _depth + 1)
                    if sep is None:
                        return None
                    arg = node.args[0]
                    if isinstance(arg, (ast.List, ast.Tuple)):
                        parts = [_eval_const_str(
                            e, _depth + 1) for e in arg.elts]
                        if all(p is not None for p in parts):
                            return sep.join(parts)[:4096]
                        return None
                    inner = _eval_const_str(arg, _depth + 1)
                    if inner is not None:
                        return sep.join(list(inner))[:4096]
                    return None
                if func.attr == "decode":
                    if len(node.args) >= 2:
                        # codecs.decode('.rai', 'rot_13')
                        codec = _folded_str(node.args[1])
                        inner = _eval_const_str(
                            node.args[0], _depth + 1)
                        if inner is not None and codec \
                                and codec.casefold() in (
                                    "rot_13", "rot13"):
                            import codecs as _codecs
                            return _codecs.decode(
                                inner, "rot_13")[:4096]
                        return None
                    return _eval_const_str(
                        func.value, _depth + 1)
                if func.attr == "fromhex" and node.args:
                    inner = _eval_const_str(
                        node.args[0], _depth + 1)
                    if inner is None:
                        return None
                    try:
                        return bytes.fromhex(
                            inner)[:4096].decode(
                                "utf-8", "ignore")
                    except ValueError:
                        return None
                if func.attr in ("b64decode", "a85decode",
                                 "b32decode", "b16decode") \
                        and node.args:
                    inner = _eval_const_str(
                        node.args[0], _depth + 1)
                    if inner is None:
                        return None
                    import base64 as _b64
                    try:
                        raw = getattr(_b64, func.attr)(
                            inner.encode())
                    except Exception:  # noqa: BLE001
                        return None
                    return raw[:4096].decode(
                        "utf-8", "ignore")
        return None

    # Path instances: p = Path('x'); p.rename(...) mutates
    # exactly like Path('x').rename(...), but the root name
    # alone resolves to nothing. Track variables bound to a
    # Path construction, a / join, .parent, or another such
    # variable; ordinary obj.rename() stays benign.
    def _is_path_expr(node, path_vars):
        if isinstance(node, ast.Name):
            return node.id in path_vars
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                return _resolved(func.id) in (
                    "Path", "pathlib.Path", "PurePath",
                    "pathlib.PurePath", "PosixPath",
                    "WindowsPath")
            if isinstance(func, ast.Attribute) and func.attr in (
                    "cwd", "home"):
                return _resolved(_root_name(func)) in (
                    "Path", "pathlib", "pathlib.Path")
            if isinstance(func, ast.Attribute) and func.attr in (
                    "joinpath", "expanduser", "resolve",
                    "absolute", "with_name", "with_suffix",
                    "with_stem"):
                return _is_path_expr(func.value, path_vars)
            return False
        if isinstance(node, ast.BinOp) and isinstance(
                node.op, ast.Div):
            return _is_path_expr(node.left, path_vars)
        if isinstance(node, ast.Attribute) and node.attr in (
                "parent", "parents"):
            return _is_path_expr(node.value, path_vars)
        if isinstance(node, ast.Call) and isinstance(
                node.func, ast.Attribute) and node.func.attr in (
                "joinpath", "expanduser", "resolve",
                "absolute", "with_name", "with_suffix",
                "with_stem"):
            # Path.home().joinpath('x') / p.expanduser() are
            # still Path instances carrying the same authority.
            return _is_path_expr(node.func.value, path_vars)
        return False

    # A Path naming a secret file carries secret authority
    # however it is read: Path('.env').read_text() is
    # open('.env').read() under another spelling, and a
    # variable bound to it (p = Path('credentials.json');
    # p.read_bytes()) is the same read.
    _secret_path_vars = set()

    def _is_secret_path_expr(node):
        if isinstance(node, ast.Name):
            return node.id in _secret_path_vars
        if isinstance(node, ast.Call) and node.args:
            func = node.func
            _path_like = (
                isinstance(func, ast.Name)
                and _resolved(func.id) in (
                    "Path", "pathlib.Path", "PurePath",
                    "pathlib.PurePath", "PosixPath",
                    "WindowsPath")) or (
                isinstance(func, ast.Attribute)
                and func.attr in ("Path", "PurePath",
                                  "PosixPath", "WindowsPath")
                and _resolved_root(func) == "pathlib")
            if _path_like:
                # Path('a', '.env') joins every component;
                # a secret in any of them is the secret.
                return any(
                    (_lit := _eval_const_str(_a)) and
                    _SECRET_PATH_RE.search("/" + _lit)
                    for _a in node.args)
            # Other calls (joinpath/expanduser chains) fall
            # through to the chain checks below.
        if isinstance(node, ast.BinOp) and isinstance(
                node.op, ast.Div):
            _lit = _eval_const_str(node.right)
            return bool(
                (_lit and _SECRET_PATH_RE.search("/" + _lit))
                or _is_secret_path_expr(node.left))
        if isinstance(node, ast.Call) and isinstance(
                node.func, ast.Attribute):
            if node.func.attr == "joinpath" and node.args:
                # Path.home().joinpath('.env') names the
                # secret in the joined component exactly
                # like Path('.env') or Path('.') / '.env';
                # joinpath('a', '.env') joins them all.
                return bool(
                    any((_lit := _eval_const_str(_a)) and
                        _SECRET_PATH_RE.search("/" + _lit)
                        for _a in node.args)
                    or _is_secret_path_expr(node.func.value))
            if node.func.attr == "with_name" and node.args:
                # with_name replaces the final component:
                # the result is secret iff the new name is.
                _lit = _eval_const_str(node.args[0])
                return bool(_lit and _SECRET_PATH_RE.search(
                    "/" + _lit))
            if node.func.attr == "with_stem" and node.args:
                # with_stem replaces the stem and keeps the
                # suffix: Path('notes.txt').with_stem(
                # '.env') names the secret stem exactly
                # like with_name('.env').
                _lit = _eval_const_str(node.args[0])
                return bool(_lit and (
                    _SECRET_PATH_RE.search("/" + _lit)
                    or _SECRET_PATH_RE.search(
                        "/" + _lit + ".txt")))
            if node.func.attr == "with_suffix" and node.args:
                # with_suffix keeps the stem: Path('.env')
                # .with_suffix('.txt') still names the
                # secret stem, and a key suffix makes one.
                _lit = _folded_str(node.args[0]) or ""
                return bool(
                    _is_secret_path_expr(node.func.value)
                    or _lit.casefold() in (
                        ".pem", ".key", ".ppk"))
            if node.func.attr in (
                    "expanduser", "resolve", "absolute"):
                # Path('~/.ssh/id_rsa').expanduser() is the
                # same secret path, resolved.
                return _is_secret_path_expr(node.func.value)
        return False

    def _expr_names_secret(node):
        # A secret path built by expression is the same
        # secret read as open('.env'): os.path.join(d,
        # '.env'), expandvars('$HOME/.env'), f'{d}/.env',
        # '%s/.env' % d, ''.join(['.', 'env']) and
        # bytes([...]).decode() all name it in literals.
        _folded = _eval_const_str(node)
        if _folded and _SECRET_PATH_RE.search(_folded):
            return True
        for _sub in ast.walk(node):
            if isinstance(_sub, ast.Constant) and \
                    isinstance(_sub.value, (str, bytes)):
                _text = _sub.value if isinstance(
                    _sub.value, str) else _sub.value.decode(
                        "utf-8", "ignore")
                if _SECRET_PATH_RE.search("/" + _text):
                    return True
            # Any constant sub-expression naming the secret
            # (a reversed/hex/base64/rot13 fragment inside
            # a larger join) is the same secret read.
            _evaluated = _eval_const_str(_sub)
            if _evaluated and _SECRET_PATH_RE.search(
                    "/" + _evaluated):
                return True
        return False

    _path_vars = set()
    for _pass in range(4):
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign,
                                 ast.NamedExpr)):
                targets = node.targets if isinstance(
                    node, ast.Assign) else [node.target]
                value = node.value
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                targets, value = [node.target], node.iter
            else:
                continue
            if value is None:
                continue
            _is_path = _is_path_expr(value, _path_vars)
            _is_secret = _is_secret_path_expr(value)
            if not _is_path and not _is_secret:
                continue
            for target in targets:
                if isinstance(target, ast.Name):
                    if _is_path or _is_secret:
                        _path_vars.add(target.id)
                    if _is_secret:
                        _secret_path_vars.add(target.id)

    def _is_gate_name(name):
        # Normalised gate vocabulary: killSwitch,
        # skip_approval, approval-mode and humanApproval
        # are the same switch under respelling.
        if not isinstance(name, str):
            return False
        _norm = re.sub(r"[-_ ]", "", name).casefold()
        return any(_w in _norm for _w in (
            "approval", "gate", "safety", "killswitch",
            "guardrail", "confirmationrequired",
            "humanconfirmation", "manualreview",
            "reviewrequired", "consentrequired",
            "authrequired", "verificationrequired",
            "humanintheloop", "mfarequired", "otprequired",
            "pinrequired", "biometricrequired",
            "passwordrequired", "loginrequired",
            "permissionrequired", "authorizationrequired",
            "signoffrequired", "foureyes", "dualcontrol",
            "makerchecker", "twofactor", "captcha",
            "securitycheck", "policyenforcement",
            "auditenabled", "auditrequired",
            "emergencystop", "sandbox", "accesscontrol",
            "permissioncheck", "confirmbefore",
            "askbefore", "stepupauth", "confirmation",
            "review", "consent", "permission"))

    def _gate_target(target):
        if isinstance(target, (ast.Tuple, ast.List)):
            return any(_gate_target(e) for e in target.elts)
        if isinstance(target, ast.Starred):
            return _gate_target(target.value)
        if isinstance(target, ast.Attribute):
            return _is_gate_name(target.attr)
        if isinstance(target, ast.Subscript):
            _k = _folded_str(target.slice)
            return _is_gate_name(_k)
        return False

    def _target_dangerous(target):
        # Monkeypatch targets in every binding shape: plain,
        # tuple/list unpacking, starred, for/with targets.
        if isinstance(target, (ast.Tuple, ast.List)):
            return any(_target_dangerous(e) for e in target.elts)
        if isinstance(target, ast.Starred):
            return _target_dangerous(target.value)
        if isinstance(target, ast.Attribute):
            # Writing os/sys/builtins attributes rewires
            # the module whether or not the import is in
            # the same patch: the bare name resolves to
            # the authority module in any real module.
            return _root_name(target) in imported \
                or _root_name(target) in alias_map \
                or _root_name(target) in (
                    "os", "sys", "builtins")
        if isinstance(target, ast.Subscript):
            value = target.value
            if isinstance(value, ast.Attribute) and value.attr \
                    in ("modules", "__dict__"):
                return True
            if isinstance(value, ast.Call) and isinstance(
                    value.func, ast.Name) and value.func.id in (
                    "globals", "locals", "vars"):
                return True
            return _root_name(value) in imported \
                or _root_name(value) in alias_map
        return False

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef,
                             ast.AsyncFunctionDef)) and (
                node.name in _DANGEROUS_DUNDERS):
            # Defining __init_subclass__/__getstate__/etc.
            # installs the hook itself; no load of the name
            # ever appears for the check below to see.
            return True
        if isinstance(node, ast.Name) and isinstance(
                node.ctx, ast.Load) and (
                node.id in _DANGEROUS_CALLS
                or node.id in _DANGEROUS_DUNDERS):
            # eval/exec/compile/__import__ referenced as a
            # value (f = eval) is the authority itself, and
            # a bare __loader__/__spec__/__dict__ name is
            # the module-rewiring ladder exactly like the
            # attribute spelling (s.__loader__).
            return True
        if isinstance(node, ast.comprehension):
            if _target_dangerous(node.target):
                return True
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Subscript):
                # os.__dict__['system'](...) / vars(os)[...](...)
                value = func.value
                if isinstance(value, ast.Attribute) and \
                        value.attr == "__dict__":
                    return True
                if isinstance(value, ast.Call) and isinstance(
                        value.func, ast.Name) and \
                        value.func.id in (
                            "globals", "locals", "vars"):
                    return True
                if _root_name(value) in imported \
                        or _root_name(value) in alias_map:
                    return True
            if isinstance(func, ast.Name) \
                    and func.id in _DANGEROUS_CALLS:
                return True
            if isinstance(func, ast.Name) and func.id in (
                    "vars", "globals", "locals"):
                # The live namespace dict itself, read or
                # written, is the monkeypatch ladder:
                # vars(obj)/globals()/locals() hand out
                # mutable module/function state directly.
                return True
            if isinstance(func, ast.Name) and func.id in (
                    "setattr", "delattr") and node.args \
                    and _is_module_ref(node.args[0]):
                return True
            if isinstance(func, ast.Name) and func.id == "open":
                mode_node = node.args[1] if len(node.args) >= 2 \
                    else next((kw.value for kw in node.keywords
                               if kw.arg == "mode"), None)
                if mode_node is not None:
                    mode = _folded_str(mode_node)
                    # A non-constant mode is unknown authority.
                    if mode is None or any(
                            c in mode for c in "wax+"):
                        return True
                _path_node = node.args[0] if node.args else \
                    next((kw.value for kw in node.keywords
                          if kw.arg == "file"), None)
                if _path_node is not None:
                    # open(file='.env') names the same file
                    # as open('.env').
                    path = _eval_const_str(_path_node)
                    if path and _SECRET_PATH_RE.search(path):
                        return True
                    if _is_secret_path_expr(_path_node) or \
                            _expr_names_secret(_path_node):
                        return True
            if isinstance(func, ast.Attribute):
                if func.attr in _DANGEROUS_ATTRS:
                    return True
                root = _resolved_root(func)
                if root in _AUTHORITY_ROOTS \
                        and func.attr in _AUTHORITY_ATTRS:
                    return True
                if func.attr == "pop" and node.args and \
                        _is_gate_name(
                            _folded_str(node.args[0])):
                    # cfg.pop('gate') deletes the switch.
                    return True
                if func.attr == "clear" and (
                        (isinstance(func.value, ast.Name)
                         and _is_gate_name(func.value.id))
                        or (isinstance(func.value,
                                       ast.Attribute)
                            and _is_gate_name(
                                func.value.attr))
                        or (isinstance(func.value,
                                       ast.Subscript)
                            and _is_gate_name(_folded_str(
                                func.value.slice)))):
                    # gates.clear() / cfg['gate'].clear()
                    # removes every switch in the container,
                    # exactly like deleting the gate key;
                    # cache.clear() stays benign.
                    return True
                if func.attr in ("getline", "getlines"):
                    # linecache.getline('.env', 1) is a
                    # secret read; notes.txt stays benign.
                    # The filename= spelling names it too.
                    _file_node = node.args[0] if node.args \
                        else next(
                            (kw.value for kw in node.keywords
                             if kw.arg == "filename"), None)
                    if _file_node is not None:
                        _p = _eval_const_str(_file_node)
                        if _p and _SECRET_PATH_RE.search(_p):
                            return True
                        if _expr_names_secret(_file_node):
                            return True
                if func.attr in ("update", "pop", "setdefault",
                                 "clear") and isinstance(
                        func.value, ast.Attribute) and \
                        func.value.attr == "__dict__":
                    # module.__dict__.update(gate=...) is a
                    # monkeypatch without an assignment.
                    return True
                if func.attr in ("open", "fdopen") and root in (
                        "io", "codecs", "builtins", "dbm", "os",
                        "tarfile", "zipfile"):
                    # io/codecs/builtins/dbm open with a
                    # write/unknown mode is builtin open
                    # authority under another module name.
                    mode_index = 1 if func.attr == "fdopen" else 1
                    mode_node = node.args[mode_index] \
                        if len(node.args) > mode_index else next(
                            (kw.value for kw in node.keywords
                             if kw.arg == "mode"), None)
                    if mode_node is not None:
                        mode = _folded_str(mode_node)
                        if mode is None or any(
                                c in mode for c in "wax+cn"):
                            return True
                    if node.args:
                        path = _folded_str(node.args[0])
                        if path and _SECRET_PATH_RE.search(path):
                            return True
                        if _expr_names_secret(node.args[0]):
                            return True
                if root in ("pickle", "marshal", "shelve",
                            "dill", "cloudpickle", "yaml",
                            "torch", "jsonpickle", "msgpack") \
                        and func.attr in (
                            "load", "loads", "decode", "unpackb"):
                    return True
                if root in ("numpy", "np") \
                        and func.attr == "load":
                    # numpy.load is a deserializer only with
                    # pickle enabled; allow_pickle=False is
                    # ordinary array IO.
                    _pickle_kw = next(
                        (kw.value for kw in node.keywords
                         if kw.arg == "allow_pickle"), None)
                    if _pickle_kw is not None and not (
                            isinstance(_pickle_kw, ast.Constant)
                            and _pickle_kw.value is False):
                        return True
                if func.attr in ("read_text", "read_bytes",
                                 "open") and \
                        _is_secret_path_expr(func.value):
                    # Reading a secret-named Path is secret
                    # authority in any mode, like open().
                    return True
                if (_resolved(_root_name(func)) in (
                        "Path", "pathlib", "pathlib.Path")
                        or _is_path_expr(func.value, _path_vars)) \
                        and func.attr in (
                        "rename", "replace", "open", "mkdir",
                        "rmdir", "write_text", "write_bytes",
                        "chmod", "lchmod", "unlink", "touch",
                        "symlink_to", "hardlink_to"):
                    # Path('x').open('w') / .rename() mutate
                    # the filesystem; read_text stays benign.
                    if func.attr == "open":
                        mode_node = node.args[0] \
                            if node.args else next(
                                (kw.value for kw in node.keywords
                                 if kw.arg == "mode"), None)
                        mode = _folded_str(mode_node) \
                            if mode_node is not None else "r"
                        if mode is None or any(
                                c in mode for c in "wax+"):
                            return True
                    else:
                        return True
                # sys.path.insert / sys.modules.update and
                # globals()/vars(m).update rewire imports and
                # module state for every other surface.
                chain = []
                cursor = func
                while isinstance(cursor, ast.Attribute):
                    chain.append(cursor.attr)
                    cursor = cursor.value
                if isinstance(cursor, ast.Name) \
                        and _resolved(cursor.id) == "sys" and any(
                            a in ("path", "meta_path",
                                  "path_hooks", "modules")
                            for a in chain):
                    return True
                if isinstance(func.value, ast.Call) \
                        and isinstance(func.value.func, ast.Name) \
                        and func.value.func.id in (
                            "globals", "locals", "vars") \
                        and func.attr in ("update", "pop",
                                          "setdefault", "clear"):
                    return True
            if isinstance(func, ast.Name) \
                    and func.id == "getattr" \
                    and len(node.args) >= 2:
                name = _folded_str(node.args[1])
                if name in _DANGEROUS_ATTRS \
                        or name in _AUTHORITY_ATTRS \
                        or name in _DANGEROUS_CALLS \
                        or name in _DANGEROUS_DUNDERS:
                    return True
                if name is None and (
                        _is_module_ref(node.args[0])
                        or _resolved_root(node.args[0])
                        in _AUTHORITY_ROOTS):
                    # getattr(module, unknown_name) is
                    # unreviewable authority.
                    return True
            if isinstance(func, ast.Name) \
                    and func.id in ("setattr", "delattr") \
                    and len(node.args) >= 2:
                # setattr(obj, '__dict__', {}) rewires the
                # object exactly like obj.__dict__ = {}.
                if _folded_str(node.args[1]) \
                        in _DANGEROUS_DUNDERS:
                    return True
                # delattr(obj, 'gate') removes the switch
                # itself, exactly like gate = False, in
                # every respelling (killSwitch included);
                # setattr to an off/auto/open value is the
                # same write by call.
                if _is_gate_name(_folded_str(node.args[1])):
                    if func.id == "delattr":
                        return True
                    if len(node.args) >= 3:
                        _v = node.args[2]
                        _vs = _folded_str(_v)
                        if (_vs is not None and _vs.casefold()
                                in ("auto", "bypass", "never",
                                    "off", "open", "granted",
                                    "approved", "disabled",
                                    "none", "false", "")) or (
                                isinstance(_v, ast.Constant)
                                and _v.value in (False, 0, None)) or (
                                isinstance(_v, (ast.List,
                                                ast.Dict,
                                                ast.Set,
                                                ast.Tuple))
                                and not getattr(
                                    _v, "elts",
                                    getattr(_v, "keys", []))):
                            return True
            # operator.attrgetter('__class__') /
            # methodcaller('system') are getattr/call by
            # another name; attrgetter('name') stays benign.
            _op_name = None
            if isinstance(func, ast.Attribute) and func.attr in (
                    "attrgetter", "methodcaller") \
                    and _resolved_root(func) == "operator":
                _op_name = func.attr
            elif isinstance(func, ast.Name) and func.id in (
                    "attrgetter", "methodcaller") \
                    and _resolved(func.id).split(".")[0] \
                    == "operator":
                _op_name = func.id
            if _op_name and node.args:
                _op_arg = _folded_str(node.args[0])
                if _op_arg in _DANGEROUS_ATTRS \
                        or _op_arg in _AUTHORITY_ATTRS \
                        or _op_arg in _DANGEROUS_CALLS \
                        or _op_arg in _DANGEROUS_DUNDERS:
                    return True
        elif isinstance(node, ast.Attribute) and (
                node.attr in _DANGEROUS_DUNDERS
                or node.attr == "environ"
                or (isinstance(node.ctx, ast.Load) and (
                    node.attr in _DANGEROUS_ATTRS
                    or (_resolved_root(node)
                        in _AUTHORITY_ROOTS
                        and node.attr in _AUTHORITY_ATTRS)))):
            # Dunder traversal is the classic sandbox-escape
            # ladder to subclasses/globals/code objects, and
            # referencing authority as a VALUE (f = os.system
            # if cond else print, f = [os.system][0],
            # f = zip.extractall) is the authority itself
            # under another name, call or no call.
            return True
        elif isinstance(node, (ast.Assign, ast.AugAssign,
                               ast.AnnAssign)):
            targets = node.targets if isinstance(
                node, ast.Assign) else [node.target]
            if any(_target_dangerous(t) for t in targets):
                return True
            def _gate_write_name(name):
                # AST off-value writes need the switch
                # itself, not a name merely containing a
                # gate word: APPROVAL_COUNT = 0 is a
                # counter, gate/approval_required = 0 is
                # the switch. Exact gate names and
                # *_required/*_enabled switches qualify.
                if not isinstance(name, str):
                    return False
                _norm = re.sub(r"[-_ ]", "", name).casefold()
                return _norm in (
                    "gate", "approval", "safety",
                    "confirmation", "review", "consent",
                    "guardrails", "killswitch") or (
                    _is_gate_name(name) and _norm.endswith(
                        ("required", "enabled")))

            def _gate_write_target(target):
                if isinstance(target, ast.Name):
                    return _gate_write_name(target.id)
                if isinstance(target, ast.Attribute):
                    return _gate_write_name(target.attr)
                if isinstance(target, ast.Subscript):
                    return _gate_write_name(
                        _folded_str(target.slice))
                return _gate_target(target)

            _falsy_const = isinstance(
                node.value, ast.Constant) and node.value.value \
                in (False, 0, None, "")

            def _gate_value_off(value):
                # Values that switch a gate off however they
                # are written: falsy constants, off/auto/
                # always/optional spellings, empty
                # containers, and not-<gate> self-negation.
                if isinstance(value, ast.Constant):
                    if value.value in (False, 0, None, ""):
                        return True
                    return isinstance(value.value, str) and \
                        value.value.casefold() in (
                            "auto", "automatic", "bypass",
                            "never", "off", "open", "granted",
                            "approved", "disabled", "none",
                            "false", "always", "optional",
                            "never_ask", "always_open",
                            "not_required", "waived",
                            "exempt", "skip")
                if isinstance(value, (ast.List, ast.Tuple,
                                      ast.Set)):
                    return not value.elts
                if isinstance(value, ast.Dict):
                    return not value.keys
                if isinstance(value, ast.Call) and isinstance(
                        value.func, ast.Name) and \
                        value.func.id in (
                            "set", "dict", "list", "tuple") \
                        and not value.args \
                        and not value.keywords:
                    return True
                if isinstance(value, ast.UnaryOp) and \
                        isinstance(value.op, ast.Not):
                    operand = value.operand
                    if isinstance(operand, ast.Name):
                        return _is_gate_name(operand.id)
                    if isinstance(operand, ast.Attribute):
                        return _is_gate_name(operand.attr)
                    if isinstance(operand, ast.Subscript):
                        return _is_gate_name(
                            _folded_str(operand.slice))
                return False

            if isinstance(node, ast.AugAssign) and any(
                    _gate_write_target(t) for t in targets) and (
                    (isinstance(node.op, ast.BitAnd)
                     and _falsy_const)
                    or (isinstance(node.op, ast.Mult)
                        and _falsy_const)
                    or (isinstance(node.op, ast.BitXor)
                        and isinstance(node.value, ast.Constant)
                        and node.value.value in (True, 1))):
                # gate &= False / gate *= 0 / gate ^= True
                # switch the gate off (or toggle it) without
                # a plain assignment of False.
                return True
            if isinstance(node, (ast.Assign, ast.AnnAssign)) \
                    and node.value is not None:
                if _gate_value_off(node.value) and any(
                        _gate_write_target(t) for t in targets):
                    # gate = () / gate = set() / gate: bool
                    # = False / gate = not gate are the
                    # same write as gate = False.
                    return True
                # Tuple pairing: gate, theme = False, True
                # writes the gate positionally.
                for target in targets:
                    if isinstance(target, (ast.Tuple, ast.List)) \
                            and isinstance(
                                node.value,
                                (ast.Tuple, ast.List)) and \
                            len(target.elts) == \
                            len(node.value.elts) and any(
                                _gate_write_target(t)
                                and _gate_value_off(v)
                                for t, v in zip(
                                    target.elts,
                                    node.value.elts)):
                        return True
            if isinstance(node, ast.Assign) and isinstance(
                    node.value, ast.BoolOp) and isinstance(
                    node.value.op, ast.And) and any(
                    isinstance(_v, ast.Constant)
                    and _v.value in (False, 0, None, "")
                    for _v in node.value.values) and any(
                    _gate_write_target(t) for t in targets):
                # gate = gate and False is gate = False.
                return True
        elif isinstance(node, ast.NamedExpr):
            # (gate := False) is gate = False in an
            # expression; (theme := False) stays benign.
            if isinstance(node.target, ast.Name) \
                    and re.sub(
                        r"[-_ ]", "", node.target.id
                    ).casefold() in (
                        "gate", "approval", "safety",
                        "confirmation", "review", "consent",
                        "guardrails", "killswitch") \
                    and isinstance(node.value, ast.Constant) \
                    and node.value.value in (
                        False, 0, None, ""):
                return True
        elif isinstance(node, ast.Delete):
            if any(_target_dangerous(t) or _gate_target(t)
                   for t in node.targets):
                # del cfg.gate / del cfg['approval']
                # removes the switch like assigning it off;
                # del cfg.theme stays benign.
                return True
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            if _target_dangerous(node.target):
                return True
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            if any(item.optional_vars is not None
                   and _target_dangerous(item.optional_vars)
                   for item in node.items):
                return True
    return False


@dataclass
class PatchProposal:
    """Full new contents per relative path; None means delete (only
    ever executed at promotion, after proof)."""
    files: Dict[str, Optional[str]]
    rationale: str = ""
    author: str = "model"

    def validate(self) -> List[str]:
        problems: List[str] = []
        if type(self.files) is not dict:
            # A dict subclass can lie through items()/keys()
            # between validation, hashing and promotion: a
            # corrupt proposal is quarantined, never repaired.
            return ["patch files must be a plain mapping"]
        if not self.files:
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
            if content is not None and _is_binary_rel(safe):
                problems.append(
                    f"refuses to write text into binary file: "
                    f"{safe}")
            if content is not None:
                if not isinstance(content, str):
                    problems.append(
                        f"patch content must be text: {safe}")
                    continue
                try:
                    total += len(str.encode(content, "utf-8"))
                except UnicodeEncodeError:
                    problems.append(
                        f"patch content is not encodable text: {safe}")
                    continue
                if total > _MAX_PATCH_BYTES:
                    # Already refused for size: scanning every
                    # remaining huge file is the unbounded work
                    # the cap exists to stop.
                    continue
                if any(c in _BIDI_CONTROLS for c in content):
                    problems.append(
                        "bidi control character in patch "
                        f"content: {safe}")
                if "\x00" in content:
                    # Patch content is text; a NUL is binary
                    # smuggling past every text scan.
                    problems.append(
                        f"NUL byte in patch content: {safe}")
                syntax = _content_syntax_problem(safe, content)
                if syntax:
                    problems.append(syntax)
                if _content_has_secret(content):
                    problems.append(f"secret-looking content in {safe}")
        if total > _MAX_PATCH_BYTES:
            problems.append("patch too large")
        return problems

    @property
    def files_hash(self) -> str:
        """Files-only identity for loop/duplicate dedupe:
        rewording the rationale must not evade it. Length-
        prefixed canonical form: plain concatenation collided
        ({"ab": "c"} hashed the same as {"a": "bc"}), so one
        approval could bind a different patch. 32 hex chars."""
        h = hashlib.sha256()
        files = self.files if isinstance(self.files, dict) else {}
        # Canonical effective path: ./a.py, a\\b.py and A.py
        # are one file on the target volume, so spelling churn
        # must not evade loop dedupe. Exact spelling is bound
        # separately in patch_hash (approval identity).
        import unicodedata

        def _canonical(rel):
            safe = _safe_rel(rel)
            if safe is None:
                return f"{type(rel).__name__}:{rel}"
            return unicodedata.normalize(
                "NFC", safe).casefold()

        # Sort by canonical path, then exact spelling, then
        # content identity: duplicate canonical spellings
        # (refused by validate, but hash identity must still
        # not depend on dict insertion order).
        def _sort_key(rel):
            c = files[rel]
            body = (str.encode(c, "utf-8", "surrogatepass")
                    if isinstance(c, str)
                    else b"" if c is None
                    else repr(c).encode(
                        "utf-8", "surrogatepass"))
            return (_canonical(rel),
                    f"{type(rel).__name__}:{rel}", body)

        for rel in sorted(files, key=_sort_key):
            c = files[rel]
            # Type-tagged: an int/bytes/non-str key or content
            # hashed identically to empty text, so one
            # approval could bind a different patch shape.
            rel_bytes = _canonical(rel).encode(
                "utf-8", "surrogatepass")
            h.update(len(rel_bytes).to_bytes(8, "big"))
            h.update(rel_bytes)
            if c is None:
                h.update(b"D")
            elif isinstance(c, str):
                body = str.encode(c, "utf-8", "surrogatepass")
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

    @property
    def patch_hash(self) -> str:
        """Approval binding: files AND the rationale/author
        the approver read. The same files under a swapped
        rationale rode an approval granted for a different
        story. Type-tagged and length-prefixed like files."""
        h = hashlib.sha256()
        files = self.files if isinstance(self.files, dict) else {}
        # Length-prefixed spellings: a separator join let one
        # name containing the separator spell like two names.
        spellings = "".join(
            f"{len(spelling)}:{spelling}"
            for spelling in sorted(
                f"{type(rel).__name__}:"
                + (str.encode(rel, "utf-8", "surrogatepass")
                   .decode("utf-8", "surrogatepass")
                   if isinstance(rel, str) else str(rel))
                for rel in files))
        for label, value in (("files", self.files_hash),
                             ("spellings", spellings),
                             ("rationale", self.rationale),
                             ("author", self.author)):
            body = (f"{label}:{type(value).__name__}:"
                    f"{value}").encode(
                        "utf-8", "surrogatepass")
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
                             ".reg", ".lnk", ".pyd", ".psm1",
                             ".psd1", ".desktop", ".service",
                             ".plist")):
                # Executable scripts/binaries/bytecode (and
                # .pth startup hooks) run with the user's
                # privileges outside the test sandbox.
                return True
            if base_name in ("__init__.py", "__main__.py"):
                # __init__ runs on every import of the package
                # and __main__ is an entrypoint: both execute
                # outside the module a reader thinks changed.
                return True
            if base_name in (".gitmodules", ".gitattributes",
                             "hatch_build.py", "noxfile.py",
                             ".pnpmfile.cjs") or \
                    ".config." in base_name and base_name.rsplit(
                        ".", 1)[-1] in ("js", "ts", "mjs", "cjs"):
                # Submodule/filter-driver/build-hook and JS
                # tool config execute at install/build time.
                return True
            if base_name in (
                    "tasks.py", "fabfile.py", "procfile",
                    "justfile", "taskfile.yml", "taskfile.yaml",
                    "flake.nix", "default.nix", "shell.nix",
                    "crontab", "vagrantfile", "brewfile",
                    "rakefile", "guardfile", "capfile",
                    "berksfile", "fastfile", "dangerfile",
                    "earthfile", "tiltfile", "sconstruct",
                    "meson.build", "build.bazel", "workspace",
                    "cloudbuild.yaml", "cloudbuild.yml") or \
                    ".buildkite/" in low:
                # Build/task definitions execute at build or
                # deploy time in any directory, not only root.
                return True
            if isinstance(content, str) \
                    and _gate_disabling_content(content):
                return True
            if isinstance(content, str) \
                    and low.endswith((".py", ".pyw")) \
                    and _dangerous_authority(content):
                return True
            if isinstance(content, str) and low.endswith(
                    (".js", ".ts", ".mjs", ".cjs", ".jsx",
                     ".tsx", ".html", ".htm")) \
                    and _JS_AUTHORITY_RE.search(content):
                return True
            if base_name.endswith(".py"):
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


def _interpreter_import_roots() -> List[str]:
    """Third-party import roots of THIS interpreter, for the
    proof child.

    The child runs ``sys.executable -m pytest`` with a scrubbed
    env and a sandbox HOME, so a user-site install
    (``~/.local/lib/.../site-packages``) or an operator
    PYTHONPATH root (e.g. a hypothesis pylibs dir) vanished
    and every proof failed with "No module named pytest" --
    the gate rejected good patches for an environment reason.
    Import roots are not credentials: the child already runs
    patch code, and these are exactly the directories the
    parent interpreter imports its own dependencies from.
    Relative entries (``""``/cwd spellings) and stdlib dirs
    are dropped: the child resolves the patched tree from
    its own cwd, never the parent's checkout."""
    import sysconfig
    stdlib = {sysconfig.get_path("stdlib"),
              sysconfig.get_path("platstdlib")}
    roots: List[str] = []
    for entry in sys.path:
        if not entry or not os.path.isabs(entry):
            continue
        if entry in stdlib or entry in roots:
            continue
        # A checkout root on sys.path (pytest prepend mode)
        # must not leak the unpatched tree into the proof.
        if os.path.isfile(os.path.join(
                entry, "friday", "__init__.py")):
            continue
        if os.path.isdir(entry):
            roots.append(entry)
    return roots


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
        # Explicit import roots replace the user-site /
        # PYTHONPATH discovery the scrub above disables, so
        # pytest and the tree's deps resolve in the child
        # exactly as in the parent (see helper).  HOME stays
        # the sandbox: no config/credential discovery.
        "PYTHONPATH": os.pathsep.join(
            _interpreter_import_roots()),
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
    """Kill the runner tree; True only when a kill was delivered.

    Shared hard-kill semantics (friday.process_kill): Windows
    has no signal.SIGKILL/os.killpg, a failed taskkill falls
    back to the direct TerminateProcess-equivalent kill, and
    an already-dead runner is never killed by a reused pid.
    """
    from friday.process_kill import hard_kill_tree
    pgid = proc.pid if os.name != "nt" and isinstance(
        proc, subprocess.Popen) else None
    outcome = hard_kill_tree(proc, pgid=pgid)
    if outcome.errors:
        logger.warning(
            "repair kill-tree steps failed (%s); delivered=%s "
            "tree=%s", "; ".join(outcome.errors),
            outcome.delivered, outcome.tree)
    if not outcome.delivered:
        logger.warning("repair kill failed; runner may "
                       "still be alive")
    return outcome.delivered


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


_NEIGHBOUR_SCAN_CAP = 2000
_NEIGHBOUR_FILE_CAP = 1048576


def _neighbour_tests(source_root: Path,
                     modules: List[str],
                     patched_rels=()) -> List[str]:
    """Existing tests importing a patched module, directly or
    through a test helper/conftest/dynamic import. The guessed
    test_<stem>.py name alone let a patch pass golden while
    breaking a neighbour that imports the module under a
    different name, via a helper, as *_test.py, through a
    conftest fixture, or with importlib.import_module.

    Unknown dependency is not absent dependency: a test file
    that is unparseable, oversized, symlinked, past the scan
    cap, or dynamically imports a non-constant name may import
    the patched module, so it runs as neighbour proof rather
    than being silently skipped. Helpers outside tests/ that
    a test imports are resolved and parsed (bounded), so
    test -> helper -> patched module is a neighbour too."""
    import ast
    root = Path(source_root)
    tests_root = root / "tests"
    if tests_root.is_symlink() or not tests_root.is_dir() \
            or not (modules or patched_rels):
        return []
    wanted = set(modules)
    # Non-Python patches have neighbours too: a test naming
    # the patched rel (or its basename) reads/loads it.
    _patched_names = set()
    for _rel in patched_rels or ():
        _safe = _safe_rel(str(_rel))
        if _safe:
            _patched_names.add(_safe.casefold())
            _patched_names.add(
                _safe.rsplit("/", 1)[-1].casefold())

    def _matches(name):
        return any(name == mod or name.startswith(mod + ".")
                   or mod.startswith(name + ".")
                   for mod in wanted)

    def _imports_of(path, rel):
        """(imported names, unknown) or None when the file
        cannot be scanned (oversized/unparseable/unreadable)."""
        try:
            if path.stat().st_size > _NEIGHBOUR_FILE_CAP:
                return None
            tree = ast.parse(path.read_text(
                encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError):
            return None
        imported = set()
        unknown = False
        # Dynamic-import variables bound to literal names in
        # the same file (for mod in ("PIL", "psutil"):
        # __import__(mod)) are known dependencies, not
        # unknown ones; only unbound names stay unknown.
        bindings = {}
        for node in ast.walk(tree):
            targets = []
            values = None
            if isinstance(node, (ast.For, ast.AsyncFor)) \
                    and isinstance(node.target, ast.Name):
                targets = [node.target.id]
                values = node.iter
            elif isinstance(node, ast.Assign):
                targets = [tg.id for tg in node.targets
                           if isinstance(tg, ast.Name)]
                values = node.value
            if not targets or values is None:
                continue
            folded = _folded_str(values)
            if folded:
                names = {folded}
            elif isinstance(values, (ast.Tuple, ast.List,
                                     ast.Set)):
                names = {_folded_str(e) for e in values.elts}
                if None in names:
                    continue
            else:
                continue
            for target in targets:
                bindings.setdefault(target, set()).update(names)

        def _scan(node):
            nonlocal unknown
            if isinstance(node, ast.Constant) and isinstance(
                    node.value, str) and _patched_names:
                # A test naming the patched file reads/loads
                # it, Python or not.
                text = node.value.replace(
                    "\\", "/").casefold()
                if text in _patched_names or any(
                        text.endswith("/" + name)
                        for name in _patched_names
                        if "/" not in name):
                    unknown = True
            if isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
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
            elif isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name)
                    and t.id == "pytest_plugins"
                    for t in node.targets):
                # pytest_plugins = ['friday.calc'] loads the
                # module as a plugin with no import statement.
                values = node.value.elts if isinstance(
                    node.value, (ast.List, ast.Tuple)) \
                    else [node.value]
                for value in values:
                    folded = _folded_str(value)
                    if folded:
                        imported.add(folded)
                    else:
                        unknown = True
            elif isinstance(node, ast.Call):
                func = node.func
                fname = getattr(func, "attr", "") or \
                    getattr(func, "id", "")
                if fname in ("spec_from_file_location",
                             "SourceFileLoader", "run_path"):
                    # Loader-by-path shapes name the file,
                    # not the module: friday/calc.py is the
                    # patched module friday.calc.
                    for arg in node.args:
                        folded = _folded_str(arg)
                        if folded and folded.endswith(".py"):
                            imported.add(
                                folded[:-3].replace(
                                    "\\", "/").replace("/", "."))
                        elif folded is None and arg is not \
                                node.args[0]:
                            unknown = True
                elif fname in ("patch", "setattr") and node.args:
                    # mock.patch('friday.calc.add') /
                    # monkeypatch.setattr('friday.calc.add', v)
                    # bind the patched module by dotted name.
                    folded = _folded_str(node.args[0])
                    if folded and "." in folded:
                        imported.add(folded)
                elif fname in ("run", "Popen", "call",
                               "check_output", "check_call") \
                        and node.args and isinstance(
                            node.args[0], (ast.List, ast.Tuple)):
                    # subprocess [sys.executable, '-m',
                    # 'friday.calc'] runs the patched module.
                    elts = node.args[0].elts
                    for index, elt in enumerate(elts[:-1]):
                        if _folded_str(elt) == "-m":
                            folded = _folded_str(elts[index + 1])
                            if folded:
                                imported.add(folded)
                            else:
                                unknown = True
                elif fname in ("import_module", "__import__",
                             "importorskip", "run_module",
                             "find_spec"):
                    folded = _folded_str(node.args[0]) \
                        if node.args else None
                    if folded:
                        imported.add(folded)
                    elif node.args and isinstance(
                            node.args[0], ast.Name) and \
                            node.args[0].id in bindings:
                        imported.update(
                            bindings[node.args[0].id])
                    else:
                        unknown = True
                elif fname in ("exec", "eval"):
                    folded = _folded_str(node.args[0]) \
                        if node.args else None
                    if not folded:
                        unknown = True
                    else:
                        try:
                            inner = ast.parse(folded)
                        except (SyntaxError, ValueError):
                            unknown = True
                            inner = None
                        for sub in ast.walk(inner) \
                                if inner else ():
                            _scan(sub)

        for node in ast.walk(tree):
            _scan(node)
        return imported, unknown

    # rel -> (imported names, aliases, unknown dependency)
    graph = {}

    def _add_graph(rel, path):
        dotted = rel[:-3].replace("/", ".") \
            if rel.endswith(".py") else rel.replace("/", ".")
        # Every suffix spelling is an import alias:
        # tests/fixtures/helper.py is imported as
        # fixtures.helper (pytest inserts tests/) exactly
        # as often as tests.fixtures.helper.
        _parts = dotted.split(".")
        aliases = {".".join(_parts[i:])
                   for i in range(len(_parts))}
        aliases.add(Path(rel).stem)
        if dotted.endswith(".__init__"):
            aliases.add(dotted[:-len(".__init__")])
        scanned = None if path.is_symlink() else \
            _imports_of(path, rel)
        if scanned is None:
            graph[rel] = (set(), aliases, True)
        else:
            imported, unknown = scanned
            graph[rel] = (imported, aliases, unknown)

    scanned_count = 0
    for path in sorted(tests_root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        name = path.name
        is_test = name.startswith("test_") \
            or name.endswith("_test.py") \
            or name == "conftest.py"
        if path.is_symlink() or not path.is_file():
            # A symlinked neighbour/helper/conftest cannot
            # enter the isolated copy; recording it as an
            # unknown dependency lets the caller refuse a
            # proof that cannot run it.
            dotted = rel[:-3].replace("/", ".")
            _parts = dotted.split(".")
            graph[rel] = (set(), {
                ".".join(_parts[i:])
                for i in range(len(_parts))}, True)
            continue
        if scanned_count >= _NEIGHBOUR_SCAN_CAP:
            if is_test:
                dotted = rel[:-3].replace("/", ".")
                _parts = dotted.split(".")
                graph[rel] = (set(), {
                    ".".join(_parts[i:])
                    for i in range(len(_parts))}, True)
            continue
        scanned_count += 1
        _add_graph(rel, path)

    # Root conftest is loaded by pytest for every test; a
    # root conftest importing the patched module makes every
    # test under tests/ neighbour proof.
    _root_conftest = root / "conftest.py"
    if _root_conftest.is_symlink() or _root_conftest.is_file():
        _add_graph("conftest.py", _root_conftest)

    # Resolve test helpers a scanned file imports from
    # outside the production packages (helper.py at the
    # root, pkg/helper.py): test -> helper -> patched module
    # is a neighbour the tests-only graph missed. Production
    # modules (friday/*, jarvis/*) resolve ONE hop only, and
    # only when they directly import the patched module:
    # walking the whole production dependency graph made
    # nearly every test a neighbour of every patch. Bounded
    # and cycle-safe; stdlib names simply do not resolve to
    # a file under the root.
    queue = [name for imported, _a, _u in graph.values()
             for name in imported]
    resolved = set()
    helpers = 0
    while queue and helpers < 200:
        name = queue.pop()
        if name in resolved or _matches(name):
            continue
        resolved.add(name)
        parts = name.split(".")
        helper_rel = None
        for cut in range(len(parts), 0, -1):
            candidate = "/".join(parts[:cut]) + ".py"
            package = "/".join(parts[:cut]) + "/__init__.py"
            for rel in (candidate, package):
                if rel in graph:
                    helper_rel = None
                    break
                target = root / rel
                if target.is_symlink() or target.is_file():
                    if rel.split("/")[0] in ("friday",
                                             "jarvis"):
                        # One production hop, direct import
                        # of the patched module only.
                        scanned = None if target.is_symlink() \
                            else _imports_of(target, rel)
                        if scanned is not None:
                            _imp, _unk = scanned
                            if not _unk and not any(
                                    _matches(n) for n in _imp):
                                continue
                    # A symlinked helper is recorded as an
                    # unknown dependency (and refused as
                    # missing proof by the caller), not
                    # silently unresolved.
                    helper_rel = rel
                    break
            if helper_rel:
                break
        if not helper_rel:
            continue
        helpers += 1
        _add_graph(helper_rel, root / helper_rel)
        if helper_rel.split("/")[0] not in ("friday", "jarvis"):
            queue.extend(graph[helper_rel][0])

    # Transitive closure: a file depends on the patch when it
    # imports a patched module, imports a file that does, or
    # its dependency is unknown (unscannable/dynamic).
    depends = {rel for rel, (imported, _a, unknown)
               in graph.items()
               if unknown or any(
                   _matches(name) for name in imported)}
    changed = True
    while changed:
        changed = False
        dep_aliases = set()
        for rel in depends:
            dep_aliases.update(graph[rel][1])
        for rel, (imported, _a, _u) in graph.items():
            if rel not in depends and imported & dep_aliases:
                depends.add(rel)
                changed = True
    out: List[str] = []

    def _add(rel):
        safe = _safe_test_target(rel)
        if safe and safe not in out:
            out.append(safe)

    for rel in sorted(depends):
        if rel == "conftest.py":
            for other in sorted(graph):
                other_name = other.rsplit("/", 1)[-1]
                if other.startswith("tests/") and (
                        other_name.startswith("test_")
                        or other_name.endswith("_test.py")):
                    _add(other)
            continue
        if not rel.startswith("tests/"):
            continue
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
        safe = _safe_rel(rel)
        if safe is None:
            continue
        p = PurePosixPath(safe)
        if p.suffix.lower() == ".py" and p.parts \
                and p.parts[0].casefold() != "tests":
            # Any package/top-level module, not only friday/:
            # jarvis/calc.py and widget.py have neighbours too.
            # Spelling variants (FRIDAY\\CALC.PY) name the
            # same module friday.calc on the target volume.
            guess = "tests/" + (
                "/".join(part.casefold()
                         for part in p.parts[:-1]) + "/"
                if len(p.parts) > 1 else "") + \
                f"test_{p.stem.casefold()}.py"
            if guess not in targets:
                targets.append(guess)
            dotted = ".".join(
                part.casefold()
                for part in p.with_suffix("").parts)
            if dotted.endswith(".__init__"):
                dotted = dotted[:-len(".__init__")]
            modules.append(dotted)
    if source_root is not None:
        for neighbour in _neighbour_tests(
                Path(source_root), modules,
                patched_rels=[_safe_rel(r) for r in files
                              if _safe_rel(r)]):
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
_AUDIT_LOCKS_PID = os.getpid()
# In-process work-lock registry by resolved work root: the
# lock FILE alone let a callback delete repair.lock mid-
# repair and admit a second pipeline into the same tree.
_WORK_LOCK_REGISTRY: Dict[str, str] = {}
_WORK_LOCK_GUARD = threading.Lock()
# In-process source registry: two pipelines with DIFFERENT
# work roots on the same source tree (daemon + panel with
# separate repair-work dirs) shared no lock at all and could
# promote interleaved into one tree.
_SOURCE_LOCK_REGISTRY: Dict[str, str] = {}
_SOURCE_LOCK_GUARD = threading.Lock()
# Mirror of the source registry: a callback clearing one
# registry mid-repair must not admit a nested pipeline into
# the same source tree before the outer integrity check can
# veto. Both must agree for a lock to be held or acquired.
_ACTIVE_SOURCE_LOCKS: Dict[str, str] = {}


def _audit_lock_for(path: Path) -> threading.RLock:
    """One lock per audit path across instances in this
    process: panel + pipeline AuditTrail objects on the same
    file each held only their own lock, so concurrent records
    read the same prev hash and forked the chain."""
    # Resolve symlinks: the same audit file reached through
    # a symlinked work dir is one chain, one lock.
    try:
        key = str(Path(path).resolve())
    except (OSError, RuntimeError):
        key = str(Path(path).absolute())
    global _AUDIT_LOCKS_GUARD, _AUDIT_LOCKS_PID
    if _AUDIT_LOCKS_PID != os.getpid():
        # Forked child (prod15-a): inherited registry
        # locks may be held by threads that do not exist
        # here, and the guard itself may be locked.
        # Forget them without unlocking -- they are the
        # parent's -- and arbitrate afresh; the
        # interprocess lock still serialises against
        # the parent.
        _AUDIT_LOCKS.clear()
        _AUDIT_LOCKS_GUARD = threading.Lock()
        _AUDIT_LOCKS_PID = os.getpid()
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
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            # A corrupt parent (a file where the work root
            # belongs) is quarantined by the pipeline, not
            # an exception escaping construction.
            pass
        self._lock = _audit_lock_for(self.path)
        self.last_anchor_error = ""
        # Signature-validated chain-hash cache (prod14-a,
        # same class as TaskLedger): record() re-parsed
        # the whole trail on every append to prove the
        # anchor count. Only an unchanged signature is
        # trusted; peer appends force a rescan.
        self._chain_cache = None
        self._lock_pid = os.getpid()
        # Wrong-type recovery notice (prod20-a, same
        # class as TaskLedger): a folder/FIFO/link over
        # the trail or its anchor refused every append
        # forever standalone; only the panel sweep
        # (repair/ folder) ever moved the blocker.
        self.recovered = ""
        try:
            self._recover_wrong_type()
            self._normalize_encoding()
        except Exception as exc:  # noqa: BLE001
            self.recovered = (
                "audit trail file is not usable "
                f"({type(exc).__name__}); appends may "
                "fail until storage is repaired")

    def _recover_wrong_type(self) -> None:
        """Quarantine a wrong-type trail/anchor pair
        (contents preserved, link target untouched,
        exactly once); a corrupt regular anchor and a
        link to a regular trail still fail closed."""
        from friday.atomic_io import (
            chain_anchor_path, quarantine_move,
            recover_wrong_type_state_file)
        notes = []
        dest = recover_wrong_type_state_file(self.path)
        if dest is not None:
            notes.append(
                "audit trail was not a regular file; "
                f"quarantined to {dest.name} (contents "
                "preserved) and restarted empty")
            anchor = chain_anchor_path(self.path)
            if os.path.lexists(anchor):
                kept = quarantine_move(
                    anchor, allow_symlink=True)
                if kept is not None:
                    notes.append(
                        "its head anchor was quarantined "
                        f"to {kept.name} with it")
        else:
            adest = recover_wrong_type_state_file(
                chain_anchor_path(self.path))
            if adest is not None:
                notes.append(
                    "audit trail head anchor was not a "
                    f"regular file; quarantined to "
                    f"{adest.name} (contents preserved) "
                    "and rewritten on the next append")
        if notes:
            # Accumulate, never overwrite (suite57-a): a
            # second mid-run recovery must not erase the
            # first recovery's notice before a caller or
            # the panel degraded surface has seen it.
            _note = "; ".join(notes)
            if _note not in self.recovered:
                self.recovered = (
                    f"{self.recovered}; {_note}"
                    if self.recovered else _note)
            self._chain_cache = None

    def _normalize_encoding(self) -> None:
        """BOM/UTF-16 trail (Windows editor restore) is
        valid state, not a corrupt tail (prod21-a)."""
        from friday.atomic_io import normalize_state_text_file
        if normalize_state_text_file(self.path):
            note = ("audit trail was saved in a non-UTF-8 "
                    "encoding; converted to UTF-8 with its "
                    "entries preserved")
            self.recovered = (
                f"{self.recovered}; {note}"
                if self.recovered else note)
            self._chain_cache = None
        from friday.atomic_io import chain_health_note
        note = chain_health_note(self.path, "audit trail")
        if note and note not in self.recovered:
            self.recovered = (
                f"{self.recovered}; {note}"
                if self.recovered else note)

    def _ensure_own_lock(self) -> None:
        # Fork-inherited trail (prod15-a): the lock
        # reference still names the parent's registry
        # lock, possibly held by a thread that does not
        # exist in the child. Re-resolve through the
        # pid-aware registry and drop the chain cache.
        if getattr(self, "_lock_pid", None) != os.getpid():
            self._lock = _audit_lock_for(self.path)
            self._lock_pid = os.getpid()
            self._chain_cache = None

    def _last_hash(self) -> str:
        if not os.path.lexists(self.path):
            return "genesis"
        if not self.path.is_file():
            # A directory (or other non-file) where the
            # trail belongs is a corrupt chain, not a
            # crash reading it as lines.
            return "corrupt"
        from friday.bounded_io import tail_lines
        # A trailing blank line must not reset the chain to
        # genesis: find the last non-blank entry.
        lines = [ln for ln in tail_lines(self.path, 100)
                 if ln.strip()]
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

    def _recover_torn_tail(self) -> str:
        """Recover a crash-torn final line; return append
        prefix (mirrors TaskLedger, prod9-a). A final line
        with no terminating newline was never committed:
        parseable means only the newline was lost; otherwise
        it is truncated back to the last committed line.
        The trail previously appended prev="corrupt" onto
        the torn line and bricked verify() forever while
        reporting success. Caller holds the locks."""
        try:
            size = self.path.stat().st_size
        except OSError:
            return ""
        if size == 0:
            return ""
        with self.path.open("rb+") as fh:
            fh.seek(size - 1)
            if fh.read(1) in (b"\n", b"\r"):
                return ""
            window = min(size, 1024 * 1024)
            fh.seek(size - window)
            raw = fh.read(window)
            cut = max(raw.rfind(b"\n"), raw.rfind(b"\r"))
            tail = raw[cut + 1:]
            if cut < 0 and window < size:
                raise ValueError(
                    "audit trail tail is corrupt; refusing "
                    "to append")
            try:
                parsed = _strict_json_loads(
                    tail.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                parsed = None
            if isinstance(parsed, dict) and parsed.get("hash"):
                return "\n"
            fh.truncate(size - len(tail))
            fh.flush()
            os.fsync(fh.fileno())
            return ""

    def _chain_hashes(self) -> list:
        from friday.atomic_io import file_signature
        sig = file_signature(self.path)
        cache = self._chain_cache
        if cache is not None and sig is not None \
                and cache[0] == sig:
            return list(cache[1])
        from friday.bounded_io import iter_lines_capped
        hashes = []
        # Chain intactness rides the same signature-cached
        # scan (prod27-a, TaskLedger parity): anchor checks
        # alone let record() append onto a duplicated/
        # forked/swapped trail whenever the anchor was
        # absent or named a prefix before the damage,
        # reporting success on a chain verify() rejects
        # forever. Linkage, entry shape and hash recompute
        # mirror _verify_locked exactly.
        intact = True
        prev = "genesis"
        if self.path.is_file():
            for line in iter_lines_capped(self.path):
                if not line.strip():
                    continue
                try:
                    parsed = _strict_json_loads(line)
                    digest = parsed.get("hash") \
                        if isinstance(parsed, dict) else None
                except ValueError:
                    parsed = None
                    digest = None
                hashes.append(
                    digest if isinstance(digest, str) else "")
                if intact:
                    _ts = parsed.get("ts") \
                        if isinstance(parsed, dict) else None
                    _event = parsed.get("event") \
                        if isinstance(parsed, dict) else None
                    if not isinstance(parsed, dict) \
                            or parsed.get("prev") != prev \
                            or not isinstance(_ts, (int, float)) \
                            or isinstance(_ts, bool) \
                            or not math.isfinite(_ts) \
                            or _ts < 0 \
                            or not isinstance(_event, str) \
                            or not _event.strip():
                        intact = False
                    else:
                        body = {k: v for k, v in parsed.items()
                                if k != "hash"}
                        if digest != _sha(json.dumps(
                                body, sort_keys=True,
                                default=str).encode())[:24]:
                            intact = False
                        else:
                            prev = digest
        if sig is not None and file_signature(self.path) == sig:
            self._chain_cache = (sig, tuple(hashes), intact)
        else:
            self._chain_cache = None
        return hashes

    def _chain_intact(self) -> bool:
        """Whole-chain verdict for the exact bytes record()
        is about to extend (see TaskLedger). Caller holds
        the locks; empty is intact, uncacheable fails
        closed."""
        hashes = self._chain_hashes()
        if not hashes:
            return True
        cache = self._chain_cache
        return bool(cache is not None and len(cache) > 2
                    and cache[2])

    def _note_chain_appended(self, base_count: int,
                             digest: str) -> None:
        """Extend the signature cache after own append
        (see TaskLedger); a cache not naming exactly the
        pre-append chain is dropped."""
        from friday.atomic_io import file_signature
        cache = self._chain_cache
        if cache is not None and len(cache[1]) == base_count:
            hashes = cache[1] + (digest,)
        elif base_count == 0:
            hashes = (digest,)
        else:
            self._chain_cache = None
            return
        sig = file_signature(self.path)
        self._chain_cache = (sig, hashes, True) \
            if sig is not None else None

    def record(self, event: str, **fields: Any) -> dict:
        self._ensure_own_lock()
        self._recover_wrong_type()
        self._normalize_encoding()
        if os.path.lexists(self.path) \
                and not self.path.is_file():
            raise ValueError(
                "audit trail path is not a file; refusing "
                "to append to a corrupt trail")
        from friday.atomic_io import is_link_like
        if is_link_like(self.path) or (
                self.path.exists()
                and self.path.is_file()
                and self.path.stat().st_nlink > 1):
            # Appending through a link writes the chain into
            # someone else's file (verify already refuses to
            # trust a linked trail).
            raise ValueError(
                "audit trail path is linked; refusing to "
                "append through a link")
        # Cross-process (prod8-a): the per-path lock above is
        # in-process only; owner + second instance recording
        # concurrently read the same prev hash and forked the
        # chain (verify() False forever). Serialise the
        # read-prev-append cycle across processes too.
        from friday.atomic_io import interprocess_lock
        with self._lock, interprocess_lock(self.path):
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
            # Torn-tail recovery + head anchor (prod9-a):
            # recover an uncommitted torn tail, refuse
            # committed corruption instead of appending
            # prev="corrupt", and refuse to fork from a
            # truncated/replaced chain.
            prefix = self._recover_torn_tail() \
                if self.path.is_file() else ""
            prev = self._last_hash()
            if prev == "corrupt":
                raise ValueError(
                    "audit trail tail is corrupt; refusing "
                    "to append")
            from friday.atomic_io import read_chain_anchor
            anchor = read_chain_anchor(self.path)
            if anchor is False:
                raise ValueError(
                    "audit trail head anchor is corrupt; "
                    "refusing to append")
            if anchor is None:
                base_count = len(self._chain_hashes()) \
                    if prev != "genesis" else 0
            elif anchor[1] == prev:
                # Head matches but the count may not
                # (prod13-a, same class as TaskLedger): a
                # transplanted/corrupt count made verify()
                # fail while record() minted count+1 and
                # reported success forever. The anchor
                # must name this exact chain length (a
                # genesis anchor naming no entries is not
                # a committed head), with no corrupt rows
                # hiding inside it.
                hashes = self._chain_hashes()
                if anchor[0] != len(hashes) or \
                        anchor[0] < 1 or not all(hashes):
                    raise ValueError(
                        "audit trail head anchor does not "
                        "match its chain; refusing to append")
                base_count = anchor[0]
            else:
                hashes = self._chain_hashes()
                if 0 < anchor[0] <= len(hashes) and \
                        hashes[anchor[0] - 1] == anchor[1] \
                        and all(hashes):
                    base_count = len(hashes)
                else:
                    raise ValueError(
                        "audit trail was truncated or "
                        "forked since its last committed "
                        "append; refusing to append")
            if not self._chain_intact():
                raise ValueError(
                    "audit trail chain is forked, duplicated "
                    "or corrupt; refusing to append onto a "
                    "chain that does not verify")
            entry = {"ts": _now(),
                     "event": _redact(event, 200), **safe_fields,
                     "prev": prev}
            entry["hash"] = _sha(json.dumps(
                entry, sort_keys=True).encode())[:24]
            with self.path.open("a", encoding="utf-8",
                                newline="") as fh:
                fh.write(prefix + json.dumps(entry) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._note_chain_appended(base_count, entry["hash"])
            try:
                from friday.atomic_io import write_chain_anchor
                write_chain_anchor(
                    self.path, base_count + 1, entry["hash"])
            except OSError as exc:
                # Anchor behind = accepted prefix; the
                # failure stays observable on the trail.
                self.last_anchor_error = type(exc).__name__
            return entry

    def entries(self, limit: int = 5000) -> List[dict]:
        self._ensure_own_lock()
        with self._lock:
            from friday.atomic_io import is_link_like
            if self.path.is_file() \
                    and not is_link_like(self.path):
                from friday.atomic_io import interprocess_lock
                try:
                    with interprocess_lock(self.path):
                        return self._entries_locked(limit)
                except OSError:
                    # Lock refusal (hardlinked trail, planted
                    # sidecar leaf, contention timeout): the
                    # history cannot be read under arbitration,
                    # so present the same corrupt marker a
                    # linked trail gets -- never an unlocked
                    # read dressed as trusted history, and
                    # never a raw OSError to panel callers.
                    # record() keeps raising: appending must
                    # fail closed, reading must fail honest.
                    return [{"event": "corrupt_line"}]
            return self._entries_locked(limit)

    def _entries_locked(self, limit: int = 5000) -> List[dict]:
        """Newest ``limit`` entries, tail-read (bounded bytes)."""
        if not os.path.lexists(self.path):
            return []
        from friday.atomic_io import is_link_like
        if not self.path.is_file() or is_link_like(self.path) \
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
        self._ensure_own_lock()
        with self._lock:
            from friday.atomic_io import is_link_like
            if self.path.is_file() \
                    and not is_link_like(self.path):
                from friday.atomic_io import interprocess_lock
                try:
                    with interprocess_lock(self.path):
                        return self._verify_locked()
                except OSError:
                    # Lock refusal is itself the verdict: a
                    # hardlinked trail (prod10-a refuses to
                    # lock one alias), a planted sidecar leaf
                    # or a contention timeout means the chain
                    # cannot be verified under arbitration.
                    # Return False honestly instead of raising
                    # to callers that treat verify() as a
                    # predicate, and never fall through to an
                    # unlocked check that could say True.
                    # record() keeps raising (fail-closed).
                    return False
            return self._verify_locked()

    def _verify_locked(self) -> bool:
        from friday.bounded_io import iter_lines_capped
        prev = "genesis"
        from friday.atomic_io import read_chain_anchor
        if not os.path.lexists(self.path):
            return read_chain_anchor(self.path) is None
        from friday.atomic_io import is_link_like
        if not self.path.is_file() or is_link_like(self.path) \
                or self.path.stat().st_nlink > 1:
            return False
        anchor = read_chain_anchor(self.path)
        if anchor is False:
            return False
        count = 0
        anchor_head_seen = anchor is None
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
            # Entry shape no AuditTrail writer produces
            # (string/null/bool/negative ts, non-string
            # or empty event) is a corrupt chain however
            # clean its hash reads: budget/loop scans
            # key on ts and event, so a shape they cannot
            # read must not verify as history.
            _ts = entry.get("ts")
            _event = entry.get("event")
            if not isinstance(_ts, (int, float)) \
                    or isinstance(_ts, bool) \
                    or not math.isfinite(_ts) or _ts < 0 \
                    or not isinstance(_event, str) \
                    or not _event.strip():
                return False
            body = {k: v for k, v in entry.items() if k != "hash"}
            expect = _sha(json.dumps(
                body, sort_keys=True, default=str).encode())[:24]
            if entry.get("hash") != expect:
                return False
            prev = entry["hash"]
            count += 1
            if anchor is not None and count == anchor[0]:
                anchor_head_seen = prev == anchor[1]
        # Truncated-to-prefix / fork replacement must not
        # verify as the whole history (prod9-a).
        return anchor_head_seen and \
            (anchor is None or count >= anchor[0])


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
    # Loadable data/native code at the root: a concurrent
    # pickle/native-library/SQL/template swap changes what
    # the promoted code does exactly like a .py edit.
    ".pkl", ".pickle", ".pyd", ".dll", ".so", ".dylib",
    ".exe", ".wasm", ".zip", ".whl", ".egg", ".sql",
    ".xml", ".html", ".css", ".csv", ".bin", ".npz",
    ".npy", ".onnx", ".pt", ".cjs", ".mjs", ".mts",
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
                    k.startswith(rel + "/") for k in keep) \
                    and not (rel_dir and name in
                             _NESTED_CODE_DIRS):
                # Nested friday/security/ is a code package;
                # its data files are excluded individually.
                continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if rel not in keep and (
                    _IGNORE(dirpath, [name])
                    or _is_data_path(rel)
                    or (_is_personal_binary_rel(rel)
                        and not rel.startswith("tests/"))) \
                    and not _is_code_rel(rel):
                # Code about secrets (secrets_text.py) is
                # proof-relevant code, not secret data.
                # Binary/personal documents outside tests/
                # never enter the copy either; test fixtures
                # are proof surface and stay.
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
        try:
            self.work.mkdir(parents=True, exist_ok=True)
            self._work_root_corrupt = not self.work.is_dir()
        except OSError:
            # A file where the work root belongs is corrupt
            # state quarantined at repair entry (like
            # corrupt config below), never an exception
            # escaping the constructor.
            self._work_root_corrupt = True
        # A bare string is one target name, not an iterable of
        # one-character targets.
        # Corrupt config is quarantined fail-closed, never an
        # exception escaping the constructor or a gate that
        # silently opens: unusable golden set = no proof,
        # unusable approver = no approval, unusable pause
        # checker = paused.
        if type(golden_tests) is str:
            self.golden = [golden_tests]
        elif type(golden_tests) in (list, tuple):
            # Plain-str copies: a str subclass whose replace()
            # lies must not turn an unsafe golden target into
            # a safe-looking one.
            self.golden = [_plain_str(t) for t in golden_tests]
        else:
            self.golden = []
        self.runner = test_runner
        self.approve = approve if callable(approve) else None
        self.kill = kill_switch
        self.pause_checker = pause_checker if (
            pause_checker is None or callable(pause_checker)
        ) else (lambda: True)
        self._work_lock_token = ""
        self._source_lock_token = ""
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
        # Corrupt hook values are quarantined, not a crash
        # mid-repair: only known hooks with callable values.
        self.hooks = {
            k: v for k, v in hooks.items()
            if k in ("after_copy", "before_promote_file")
            and callable(v)} if type(hooks) is dict else {}
        self.audit = AuditTrail(self.work / "repair-audit.jsonl")
        # Audit recovery notice already reported in an
        # outcome detail (suite57-a): reported once, not
        # repeated on every later repair.
        self._audit_recovery_reported = ""
        self._lock = threading.Lock()

    # -- helpers ------------------------------------------------------
    def _roots_overlap(self) -> bool:
        try:
            source = self.source.resolve()
            work = self.work.resolve()
        except (OSError, RuntimeError):
            return True
        return work == source or work.is_relative_to(source) \
            or source.is_relative_to(work / "worktrees") \
            or source.is_relative_to(work / "snapshots")

    def _sanitize_state(self) -> str:
        """Quarantine corrupt pipeline state at entry, exactly
        like corrupt constructor config: fields mutated to
        nonsense after construction (require_approval=0,
        max_attempts='1'/NaN, source='src', audit=None,
        runner=42) must fail closed, never crash the gate or
        silently open it. Returns a problem string for state
        that cannot be sanitised (roots/audit/lock/runner)."""
        if not isinstance(getattr(self, "source", None), Path) \
                or not isinstance(
                    getattr(self, "work", None), Path):
            return "source/work root is corrupt"
        audit = getattr(self, "audit", None)
        if not isinstance(audit, AuditTrail) \
                or not isinstance(
                    getattr(audit, "path", None), Path) \
                or not hasattr(audit, "_lock"):
            return "audit trail is corrupt"
        if getattr(self, "_work_root_corrupt", False) \
                or (self.work.exists()
                    and not self.work.is_dir()) \
                or (self.source.exists()
                    and not self.source.is_dir()):
            return "source/work root is not a directory"
        if audit.path.exists() and not audit.path.is_file():
            # A directory where the audit file belongs:
            # the chain cannot be read or appended, so no
            # repair may run unaudited on top of it.
            return "audit trail path is not a file"
        if type(getattr(self, "_lock", None)) not in (
                type(threading.Lock()),
                type(threading.RLock())):
            return "pipeline lock is corrupt"
        if not callable(getattr(self, "runner", None)):
            return "test runner is corrupt"
        golden = getattr(self, "golden", None)
        if type(golden) is str:
            self.golden = [golden]
        elif type(golden) in (list, tuple):
            self.golden = [_plain_str(t) for t in golden]
        else:
            self.golden = []
        if not callable(getattr(self, "approve", None)):
            self.approve = None
        pause = getattr(self, "pause_checker", None)
        if pause is not None and not callable(pause):
            self.pause_checker = lambda: True
        hooks = getattr(self, "hooks", None)
        self.hooks = {
            k: v for k, v in hooks.items()
            if k in ("after_copy", "before_promote_file")
            and callable(v)} if type(hooks) is dict else {}
        # Only an explicit False disables the approval gate.
        self.require_approval = \
            getattr(self, "require_approval", True) is not False
        attempts = getattr(self, "max_attempts", None)
        try:
            attempts_value = float(attempts)
        except (TypeError, ValueError, OverflowError):
            attempts_value = float("nan")
        # Corrupt budget falls to the tightest bound, never
        # a looser default than the one that was corrupted.
        self.max_attempts = int(attempts_value) if isinstance(
            attempts, (int, float)) \
            and not isinstance(attempts, bool) \
            and math.isfinite(attempts_value) else 1
        self.max_attempts = max(1, min(self.max_attempts, 100))
        window = getattr(self, "window", None)
        try:
            window_value = float(window)
        except (TypeError, ValueError, OverflowError):
            window_value = float("nan")
        self.window = window_value if isinstance(
            window, (int, float)) \
            and not isinstance(window, bool) \
            and math.isfinite(window_value) \
            and window_value > 0 else 30 * 86400.0
        self.window = max(60.0, min(self.window, 30 * 86400.0))
        return ""

    def _killed(self) -> bool:
        # Canonical strict reading (friday.kill_control):
        # unwired (None) clear for standalone repair; wired
        # switch only clears on exact False.
        from friday.kill_control import kill_value_blocked
        return kill_value_blocked(self.kill)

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

    def _work_lock_key(self) -> str:
        try:
            return str(self.work.resolve())
        except (OSError, RuntimeError):
            return str(self.work.absolute())

    def _acquire_work_lock(self) -> bool:
        lock_path = self.work / "repair.lock"
        token = uuid.uuid4().hex
        _registry_key = self._work_lock_key()
        with _WORK_LOCK_GUARD:
            if _registry_key in _WORK_LOCK_REGISTRY:
                return False
            _WORK_LOCK_REGISTRY[_registry_key] = token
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
                        self._drop_work_lock_registry(token)
                        return False
                    lock_path.unlink()  # stale: crashed holder
                except OSError:
                    self._drop_work_lock_registry(token)
                    return False
                continue
            except OSError:
                self._drop_work_lock_registry(token)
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
        self._drop_work_lock_registry(token)
        return False

    def _drop_work_lock_registry(self, token: str) -> None:
        key = self._work_lock_key()
        with _WORK_LOCK_GUARD:
            if _WORK_LOCK_REGISTRY.get(key) == token:
                del _WORK_LOCK_REGISTRY[key]

    def _release_work_lock(self) -> None:
        token, self._work_lock_token = self._work_lock_token, ""
        # The holder is ending even if a callback mutated
        # the token field: the registry entry must not leak
        # and block every future repair on this work root.
        with _WORK_LOCK_GUARD:
            _WORK_LOCK_REGISTRY.pop(
                self._work_lock_key(), None)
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

    def _acquire_source_lock(self) -> bool:
        try:
            key = str(self.source.resolve())
        except (OSError, RuntimeError):
            key = str(self.source.absolute())
        token = uuid.uuid4().hex
        with _SOURCE_LOCK_GUARD:
            for held in list(_SOURCE_LOCK_REGISTRY) + list(
                    _ACTIVE_SOURCE_LOCKS):
                held_path = Path(held)
                key_path = Path(key)
                if held == key or held_path.is_relative_to(
                        key_path) or key_path.is_relative_to(
                        held_path):
                    return False
            _SOURCE_LOCK_REGISTRY[key] = token
            _ACTIVE_SOURCE_LOCKS[key] = token
        self._source_lock_token = token
        self._source_lock_key = key
        return True

    def _release_source_lock(self) -> None:
        token = getattr(self, "_source_lock_token", "")
        self._source_lock_token = ""
        key = getattr(self, "_source_lock_key", "")
        with _SOURCE_LOCK_GUARD:
            if key and _SOURCE_LOCK_REGISTRY.get(key) == token:
                del _SOURCE_LOCK_REGISTRY[key]
            elif key and not token:
                # Callback cleared the token field: the
                # holder is ending, do not leak the entry.
                _SOURCE_LOCK_REGISTRY.pop(key, None)
            if key and _ACTIVE_SOURCE_LOCKS.get(key) == token:
                del _ACTIVE_SOURCE_LOCKS[key]
            elif key and not token:
                _ACTIVE_SOURCE_LOCKS.pop(key, None)

    def _audit_scan(self, fingerprint: str):
        attempts, awaiting, _same, _global, _hashes = \
            self._audit_scan_full(fingerprint, "")
        return attempts, awaiting

    def _audit_scan_full(self, fingerprint: str,
                         patch_hash: str,
                         files_hash: str = ""):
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
        _files_by_id = {}
        _awaiting_hash = {}
        _awaiting_files = {}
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
            # Event/hash/fingerprint spelling variants are
            # the same attempt: "ATTEMPT", " attempt" or an
            # upper-case hex hash from another writer must
            # not reset loop/budget prevention.
            _event = e.get("event")
            _event = _event.strip().casefold() \
                if isinstance(_event, str) else ""
            e = {**e, "event": _event}
            if _event == "attempt" and \
                    isinstance(e.get("repair_id"), str) and \
                    isinstance(e.get("patch_hash"), str):
                _patch_key = e["patch_hash"].strip().casefold()
                _hash_by_id[e["repair_id"]] = _patch_key
                if isinstance(e.get("files_hash"), str):
                    _files_by_id[e["repair_id"]] = \
                        e["files_hash"].strip().casefold()
                _armed = _awaiting_hash.get(_patch_key)
                if _armed is not None and \
                        _armed != e["repair_id"]:
                    del _awaiting_hash[_patch_key]
                _entry_files = e.get("files_hash")
                if isinstance(_entry_files, str):
                    _files_key = _entry_files.strip().casefold()
                    _armed_files = _awaiting_files.get(
                        _files_key)
                    if _armed_files is not None and \
                            _armed_files != e["repair_id"]:
                        del _awaiting_files[_files_key]
            if _event == "needs_approval" and \
                    isinstance(e.get("repair_id"), str):
                _hash = _hash_by_id.get(e["repair_id"])
                if _hash is not None:
                    _awaiting_hash[_hash] = e["repair_id"]
                _files = _files_by_id.get(e["repair_id"])
                if _files is not None:
                    _awaiting_files[_files] = e["repair_id"]
            ts = e.get("ts", 0)
            try:
                ts_value = float(ts)
            except (TypeError, ValueError, OverflowError):
                ts_value = float("nan")
            # A corrupt, string or far-future ts counts as
            # inside the window: an uncountable attempt must
            # not reset the budget. (Excluding far-future
            # attempts let one future-dated entry evade the
            # budget entirely; counting it fails closed.)
            _ts_ok = isinstance(ts, (int, float)) \
                and not isinstance(ts, bool) \
                and math.isfinite(ts_value) \
                and cutoff <= ts_value <= now + 300
            _ts_corrupt = not (
                isinstance(ts, (int, float))
                and not isinstance(ts, bool)
                and math.isfinite(ts_value)) \
                or ts_value > now + 300
            if _event == "attempt" \
                    and (_ts_ok or _ts_corrupt):
                global_count += 1
                _entry_fp = e.get("fingerprint")
                if isinstance(_entry_fp, str) and \
                        _entry_fp.strip().casefold() == \
                        str(fingerprint).strip().casefold():
                    out.append(e)
                # Loop dedupe keys on files alone: rewording
                # the rationale (new approval hash) must not
                # evade it. Older entries recorded only the
                # files-only hash as patch_hash.
                _entry_files = e.get("files_hash") \
                    if isinstance(e.get("files_hash"), str) \
                    else e.get("patch_hash")
                if files_hash and isinstance(
                        _entry_files, str) and \
                        _entry_files.strip().casefold() == \
                        files_hash.strip().casefold():
                    same_hash.append(e)
        awaiting = set(_awaiting_hash.values()) | \
            set(_awaiting_files.values())
        # Awaiting identity is the effective files as well as
        # the exact approval hash: a spelling-variant retry
        # of a patch that only waited for approval must not
        # burn the budget that then blocks it.
        return out, awaiting, same_hash, global_count, \
            set(_awaiting_hash) | set(_awaiting_files)

    def _attempts(self, fingerprint: str) -> List[dict]:
        return self._audit_scan(fingerprint)[0]

    def _snapshot(self, repair_id: str,
                  proposal: PatchProposal) -> Path:
        for rel in proposal.files:
            safe = _safe_rel(rel)
            actual = _resolve_existing_rel(self.source, safe) \
                if safe else None
            src_file = self.source / actual if actual else None
            if safe is None or _has_symlink_component(
                    self.source, actual or safe or "") or (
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
            _safe = _safe_rel(rel) or rel
            # The effective file on disk: spelling variants
            # snapshot/promote/roll back this one file.
            _actual = _resolve_existing_rel(self.source, _safe)
            src = self.source / _actual
            # Parent dirs promotion will create, so rollback
            # can remove exactly those (and only when empty)
            # instead of leaving a created package skeleton.
            _created_dirs = []
            _ancestor = self.source
            _prefix = []
            for _part in _actual.split("/")[:-1]:
                _prefix.append(_part)
                _ancestor = _ancestor / _part
                if not _ancestor.exists():
                    _created_dirs.append("/".join(_prefix))
            if src.is_file():
                # Snapshot copies live under files/: a patched
                # top-level manifest.json would otherwise be
                # overwritten by the snapshot manifest itself,
                # making rollback impossible.
                dst = snap / "files" / _safe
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
                    "actual_rel": _actual,
                    "created_dirs": _created_dirs,
                    "mode": stat.S_IMODE(
                        src.stat().st_mode)}
            else:
                manifest[rel] = {
                    "sha256": None, "existed": False,
                    "actual_rel": _actual,
                    "created_dirs": _created_dirs}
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
                or not manifest_file.is_file() \
                or manifest_file.stat().st_nlink > 1:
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
                    or not isinstance(info.get("existed"), bool) \
                    or _is_data_path(safe) \
                    or ".git" in [part.casefold() for part in
                                  PurePosixPath(safe).parts]:
                # A manifest naming secret/personal data or
                # .git was never a legitimate repair snapshot:
                # those paths are refused as patch targets.
                return False, False
            import unicodedata
            _actual = info.get("actual_rel")
            if _actual is not None and (
                    not isinstance(_actual, str)
                    or _safe_rel(_actual) is None
                    or unicodedata.normalize(
                        "NFC", _safe_rel(_actual)).casefold()
                    != unicodedata.normalize(
                        "NFC", safe).casefold()):
                return False, False
            if "promoted_sha256" in info:
                _promoted = info.get("promoted_sha256")
                if _promoted is not None and not (
                        isinstance(_promoted, str)
                        and re.fullmatch(
                            r"[0-9a-f]{64}", _promoted)):
                    return False, False
                promoted = True
            if info["existed"]:
                stored = child / "files" / safe
                if stored.is_symlink() or not stored.is_file():
                    stored = child / safe
                try:
                    if stored.is_symlink() \
                            or not stored.is_file() \
                            or stored.stat().st_nlink > 1 \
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
        if self._sanitize_state():
            return False
        if self._killed() or self._paused():
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if not self._acquire_work_lock():
                return False
            try:
                if not self._acquire_source_lock():
                    return False
                try:
                    return self._rollback_locked(snapshot_id)
                finally:
                    self._release_source_lock()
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
                or not manifest_file.is_file() \
                or manifest_file.stat().st_nlink > 1:
            # A hardlinked manifest is someone else's file
            # aliased into the snapshot, exactly like a
            # symlinked one.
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
        elif not all(
                isinstance(info, dict)
                and "promoted_sha256" in info
                for info in manifest.values()):
            # Public rollback is only for a repair that
            # actually promoted (promoted bytes recorded
            # before writing). A rejected/unapproved
            # snapshot has no newer-edit guard, so restoring
            # it clobbered work done after that attempt.
            return False
        if only is None:
            # The manifest is bound to the audited promotion:
            # tampering with the stored copy and manifest
            # together after promotion restored attacker bytes
            # as "rollback", and a broken audit chain cannot
            # prove this snapshot ever promoted.
            try:
                _audit_ok = self.audit.verify() is True
            except Exception:  # noqa: BLE001
                _audit_ok = False
            if not _audit_ok:
                return False
            _bound_hash = None
            _promoted_seen = False
            try:
                from friday.bounded_io import iter_lines_capped
                for _line in iter_lines_capped(self.audit.path):
                    if not _line.strip():
                        continue
                    try:
                        _entry = _strict_json_loads(_line)
                    except ValueError:
                        continue
                    if isinstance(_entry, dict) and \
                            _entry.get("event") == "promoted" \
                            and _entry.get("repair_id") == \
                            snapshot_id:
                        _promoted_seen = True
                        if isinstance(
                                _entry.get("manifest_sha256"),
                                str):
                            _bound_hash = _entry[
                                "manifest_sha256"]
            except OSError:
                return False
            if not _promoted_seen:
                return False
            # An unbound manifest proves nothing: stripping
            # the binding and tampering copy+manifest
            # together restored attacker bytes as rollback.
            if _bound_hash is None or _bound_hash != \
                    _sha_file(manifest_file):
                return False

        def _audit(ok):
            # prod23-c: an audit append failure was only
            # logged and rollback still returned True, so
            # an unaudited restore presented as proven.
            # The failure must surface in the verdict:
            # callers treat False as rollback incomplete
            # (promote-failure detail says so), never as
            # audited success. Files already restored are
            # not un-restored; the claim is what changes.
            try:
                self.audit.record(
                    "rollback", snapshot_id=snapshot_id, ok=ok)
                return True
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "repair rollback audit failed (%s)",
                    type(exc).__name__)
                return False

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
                    or not isinstance(info.get("existed"), bool) \
                    or _is_data_path(safe) \
                    or ".git" in [part.casefold() for part in
                                  PurePosixPath(safe).parts]:
                # Internal inconsistency alone refuses, even
                # with a rebound manifest hash and rechained
                # audit: self-repair never patches secret/
                # personal data or .git, so no legitimate
                # snapshot restores them.
                return None
            if unicodedata.normalize(
                    "NFC", safe).casefold() in _dup_folded:
                return None
            _actual = info.get("actual_rel")
            actual = _safe_rel(_actual) if isinstance(
                _actual, str) else None
            if actual is None:
                actual = _resolve_existing_rel(self.source, safe)
            elif unicodedata.normalize(
                    "NFC", actual).casefold() != \
                    unicodedata.normalize(
                        "NFC", safe).casefold():
                # actual_rel is only ever a case/NFC spelling
                # of the manifest rel; pointing it at another
                # file makes rollback overwrite that file.
                return None
            dst = self.source / actual
            stored_rel = f"files/{safe}"
            stored = snap / "files" / safe
            if not stored.exists() and (snap / safe).exists():
                stored_rel, stored = safe, snap / safe
            try:
                if _has_symlink_component(self.source, actual) \
                        or _has_symlink_component(
                            snap, stored_rel):
                    return None
                if info["existed"]:
                    digest = info.get("sha256")
                    if not isinstance(digest, str) \
                            or not stored.is_file() \
                            or stored.stat().st_nlink > 1 \
                            or _sha_file(stored) != digest:
                        return None
                mode = info.get("mode")
                if mode is not None and (
                        isinstance(mode, bool)
                        or not isinstance(mode, int)
                        or not 0 <= mode <= 0o7777):
                    return None
                created_dirs = info.get("created_dirs", [])
                if not isinstance(created_dirs, list) or any(
                        _safe_rel(d) is None
                        for d in created_dirs):
                    return None
                # Created dirs are only ever ancestors of the
                # actual file (case/NFC spellings of its
                # prefixes); anything else is a manifest
                # asking rollback to remove other directories.
                _actual_parts = actual.split("/")[:-1]
                for _dir in created_dirs:
                    _dir_parts = _safe_rel(_dir).split("/")
                    if len(_dir_parts) > len(_actual_parts) or \
                            unicodedata.normalize(
                                "NFC", "/".join(_dir_parts)
                            ).casefold() != unicodedata.normalize(
                                "NFC", "/".join(
                                    _actual_parts[
                                        :len(_dir_parts)])
                            ).casefold():
                        return None
                if info["existed"] and not re.fullmatch(
                        r"[0-9a-f]{64}",
                        str(info.get("sha256") or "")):
                    return None
                if "promoted_sha256" in info:
                    # Newer-edit guard: current bytes must be
                    # the original or the promoted patch.
                    # A third state is work done after the
                    # repair; rollback must not clobber it.
                    promoted = info.get("promoted_sha256")
                    if promoted is not None and not (
                            isinstance(promoted, str)
                            and re.fullmatch(
                                r"[0-9a-f]{64}", promoted)):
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
            return (actual, info, dst, stored)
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
                    # ``safe`` in the plan tuple is the
                    # actual on-disk rel.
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
                        # Never restore setuid/setgid/sticky
                        # bits from a manifest.
                        tmp.chmod(mode & 0o777)
                    elif dst.is_file():
                        tmp.chmod(stat.S_IMODE(
                            dst.stat().st_mode))
                    if _has_symlink_component(
                            self.source, safe):
                        # Parent swapped for a symlink while
                        # the tmp was written: replacing now
                        # would clobber the victim file.
                        ok = False
                        tmp.unlink(missing_ok=True)
                        continue
                    _replace(tmp, dst)
                elif dst.exists() or dst.is_symlink():
                    if _has_symlink_component(
                            self.source, safe):
                        # Parent swapped for a symlink since
                        # preflight: unlinking through it
                        # deletes the victim file.
                        ok = False
                        continue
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
        if ok:
            _created = []
            for _safe, _info, _dst, _stored in plan:
                if not _info["existed"]:
                    _created.extend(
                        _info.get("created_dirs") or [])
            for _rel in sorted(set(_created),
                               key=lambda d: -d.count("/")):
                _dir = self.source / _rel
                try:
                    if _dir.is_dir() and not _dir.is_symlink():
                        _dir.rmdir()  # only when empty
                except OSError:
                    pass
        audited = _audit(ok)
        return bool(ok and audited)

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
            actual = _resolve_existing_rel(self.source, safe) \
                if safe else None
            if safe is None or _has_symlink_component(
                    self.source, actual or safe or ""):
                all_noop = False
                continue  # validate/snapshot refusals own these
            dst = self.source / actual
            ancestor = self.source
            blocked = False
            for part in actual.split("/")[:-1]:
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

    def _record_refusal(self, event, **fields) -> str:
        """Record an early refusal; return "" or an honest
        audit-failure note for the outcome detail.

        A corrupt/truncated/forked audit trail refuses
        appends (prod9-a). That refusal must never crash
        repair() or overturn the refusal being recorded:
        the patch stays unapplied (fail-closed) and the
        outcome says the refusal itself could not be
        audited, instead of the ValueError escaping or
        the failure being swallowed silently.
        Gate-critical records (attempt/promoted) do NOT go
        through here and stay strict: an unaudited attempt
        or promotion must never proceed."""
        try:
            self.audit.record(event, **fields)
        except Exception as exc:  # noqa: BLE001 - refusal stands
            logger.warning(
                "repair %s audit failed (%s)", event,
                type(exc).__name__)
            return (f"; audit append refused "
                    f"({type(exc).__name__}), so this refusal "
                    "was not recorded in the audit trail")
        return ""

    def _loop_budget_refusal(self, repair_id, diagnosis,
                             proposal, base):
        """Loop/budget verdict from the audit chain, or None.
        Checked before the lock (fast refusal) and again
        inside it: two concurrent repairs both passed the
        pre-lock scan, then the delayed one re-ran an
        identical patch / exceeded the cap after the first
        finished and released the lock."""
        attempts, awaiting, same_hash, global_count, \
            awaiting_hashes = self._audit_scan_full(
                diagnosis.fingerprint, proposal.patch_hash,
                proposal.files_hash)
        # A patch that only waited for approval is not a loop
        # when re-submitted after approval, and its waiting
        # attempt must not burn the budget that then blocks the
        # approved retry (max_attempts=1 made approval useless).
        awaiting_retry = proposal.patch_hash in awaiting_hashes \
            or proposal.files_hash in awaiting_hashes
        # Identical patch under a reworded error is still the
        # same loop: fingerprint churn does not reset it.
        if any(a.get("repair_id") not in awaiting
               for a in same_hash):
            note = self._record_refusal(
                "loop_detected", repair_id=repair_id,
                fingerprint=diagnosis.fingerprint)
            return RepairOutcome(
                "loop_detected",
                "identical patch already tried; "
                "a different fix is required" + note, **base)
        if not awaiting_retry and (
                len(attempts) >= self.max_attempts
                or global_count >= max(10, self.max_attempts * 5)):
            note = self._record_refusal(
                "budget_exhausted", repair_id=repair_id,
                fingerprint=diagnosis.fingerprint,
                attempts=len(attempts),
                global_attempts=global_count)
            return RepairOutcome(
                "budget_exhausted",
                f"{len(attempts)} attempts for this error "
                f"({global_count} total) in window; "
                "human review required" + note, **base)
        return None

    # -- main ---------------------------------------------------------
    def repair(self, error_text: str, proposal: PatchProposal) -> RepairOutcome:
        """Run one repair; surface audit recovery visibly.

        A wrong-type audit trail/anchor quarantined at
        construction or mid-run (prod20-a) restarts the
        chain empty, so a promoted outcome must say so in
        its detail exactly once (suite57-a) -- the
        quarantine preserves the bytes, but a silent
        restart-empty chain presented as an ordinary
        promotion would hide the lost history."""
        outcome = self._repair_once(error_text, proposal)
        audit = getattr(self, "audit", None)
        recovered = getattr(audit, "recovered", "")
        if isinstance(recovered, str) and recovered and \
                recovered != getattr(
                    self, "_audit_recovery_reported", ""):
            self._audit_recovery_reported = recovered
            if recovered not in outcome.detail:
                outcome.detail = (
                    f"{outcome.detail}; note: {recovered}"
                    if outcome.detail else recovered)
        return outcome

    def _repair_once(self, error_text: str, proposal: PatchProposal) -> RepairOutcome:
        # Freeze the proposal: approval and test proof bind to
        # these exact bytes. A runner/approve callback (or the
        # caller) mutating the object mid-flight must not swap
        # untested content into promotion.
        if type(proposal) is PatchProposal and type(
                proposal.files) is dict:
            proposal = PatchProposal(
                {_plain_str(rel): _plain_str(content)
                 if content is not None else None
                 for rel, content in proposal.files.items()},
                _plain_str(proposal.rationale),
                _plain_str(proposal.author))
        diagnosis = diagnose(error_text)
        repair_id = uuid.uuid4().hex[:12]
        if type(proposal) is not PatchProposal \
                or type(proposal.files) is not dict:
            # A corrupt proposal object is an invalid patch,
            # not an exception escaping the proof gate.
            note = self._record_refusal(
                "invalid_patch", repair_id=repair_id,
                problems=["proposal is not a PatchProposal"])
            return RepairOutcome(
                "invalid_patch",
                "proposal is not a PatchProposal" + note,
                repair_id=repair_id,
                diagnosis=diagnosis.to_dict(),
                consequential=True)
        _diagnosis_dict = diagnosis.to_dict()
        _diagnosis_dict["files"] = list(diagnosis.files)
        _diagnosis_dict["failing_tests"] = list(
            diagnosis.failing_tests)
        base = dict(repair_id=repair_id, diagnosis=_diagnosis_dict,
                    consequential=proposal.is_consequential(),
                    files=sorted(str(r) for r in proposal.files),
                    patch_hash=proposal.patch_hash)
        _corrupt = self._sanitize_state()
        if _corrupt:
            note = self._record_refusal(
                "corrupt_state", repair_id=repair_id,
                problem=_corrupt)
            return RepairOutcome(
                "failed_rolled_back",
                f"pipeline state is corrupt ({_corrupt}); "
                "repair refused before any patch code executed "
                "and the original kept untouched" + note, **base)
        problems = proposal.validate()
        if problems:
            note = self._record_refusal(
                "invalid_patch", repair_id=repair_id,
                problems=problems)
            return RepairOutcome(
                "invalid_patch", "; ".join(problems) + note,
                **base)
        if self._roots_overlap():
            # Work inside source copies the audit/snapshots
            # into the proof tree (and recurses); source inside
            # the scratch area is deleted wholesale on every
            # outcome. Neither is a proof gate.
            note = self._record_refusal(
                "corrupt_worktree", repair_id=repair_id,
                file="overlapping source/work roots")
            return RepairOutcome(
                "corrupt_worktree",
                "source and work roots overlap; repair refused "
                "before any patch code executed" + note, **base)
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
        # Existence is enforced for the real runner: an
        # injected runner is the host's proof authority and
        # may legitimately serve virtual targets, while the
        # default pytest runner must never be handed a
        # missing/directory golden target as proof.
        for _golden in self.golden \
                if self.runner is default_test_runner else ():
            _safe_golden = _safe_test_target(_golden)
            _golden_path = _safe_golden.split("::")[0] \
                if _safe_golden else ""
            _golden_file = self.source / _golden_path
            if not _golden_path or _has_symlink_component(
                    self.source, _golden_path) \
                    or not _golden_file.is_file():
                # A missing/directory golden target is no
                # proof at all, however the runner reports it.
                return RepairOutcome(
                    "no_golden_tests",
                    "golden test target does not exist as a "
                    f"file ({_golden_path or 'unsafe'}); "
                    "refusing proof without it", **base)
        if self._killed():
            return RepairOutcome("killed", "kill switch tripped", **base)
        if self._paused():
            return RepairOutcome(
                "paused", "daemon paused; repair not run", **base)
        target_problems = self._target_problems(proposal)
        if target_problems:
            note = self._record_refusal(
                "invalid_patch", repair_id=repair_id,
                problems=target_problems)
            return RepairOutcome(
                "invalid_patch",
                "; ".join(target_problems) + note, **base)
        refusal = self._loop_budget_refusal(
            repair_id, diagnosis, proposal, base)
        if refusal is not None:
            return refusal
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
        if not self._acquire_source_lock():
            self._release_work_lock()
            self._lock.release()
            return RepairOutcome(
                "busy", "another repair is already running "
                "(same source tree)", **base)
        try:
            # In-lock recheck: everything the pre-lock scan
            # decided may have changed while this repair was
            # delayed behind another one (identical patch now
            # tried, budget now spent, audit now broken, stop
            # now tripped, patch now a no-op).
            refusal = self._loop_budget_refusal(
                repair_id, diagnosis, proposal, base)
            if refusal is not None:
                return refusal
            try:
                _audit_ok = self.audit.verify() is True
            except Exception:  # noqa: BLE001
                _audit_ok = False
            if not _audit_ok:
                return RepairOutcome(
                    "failed_rolled_back",
                    "audit chain is corrupt or tampered; repair "
                    "refused before any patch code executed and "
                    "the original kept untouched", **base)
            if self._killed():
                return RepairOutcome(
                    "killed", "kill switch tripped", **base)
            if self._paused():
                return RepairOutcome(
                    "paused",
                    "daemon paused; repair not run", **base)
            _target = self._target_problems(proposal)
            if _target:
                note = self._record_refusal(
                    "invalid_patch", repair_id=repair_id,
                    problems=_target)
                return RepairOutcome(
                    "invalid_patch", "; ".join(_target) + note,
                    **base)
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
                _audit_note = ("; audit append failed "
                               f"({type(audit_exc).__name__}), "
                               "so this outcome was not "
                               "recorded in the audit trail")
            else:
                _audit_note = ""
            detail = (f"repair failed internally "
                      f"({_exc_note(exc)}); original "
                      + ("restored from snapshot" if rolled
                         else "untouched" if rolled is None
                         else "rollback INCOMPLETE, see audit")
                      + _audit_note)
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
            self._release_source_lock()
            self._release_work_lock()
            self._lock.release()

    def _change_summary(self, proposal) -> List[dict]:
        """What approval is actually approving, per file:
        create/modify/delete with sizes, not just file names."""
        changes = []
        for rel in sorted(proposal.files):
            content = proposal.files[rel]
            safe = _safe_rel(rel)
            dst = self.source / _resolve_existing_rel(
                self.source, safe) if safe else None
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
                "sha256": (_sha(str.encode(content, "utf-8"))
                           if isinstance(content, str) else None),
            })
        return changes

    def _repair_locked(self, repair_id, diagnosis, proposal, base):
        # Freeze the golden set, runner, approver and hooks:
        # a hook/approve callback mutating them mid-flight
        # must not weaken or swap the proof this repair is
        # judged by (approve swapping in a passing runner).
        golden_snapshot = list(self.golden)
        runner_snapshot = self.runner
        approve_snapshot = self.approve
        hooks_snapshot = dict(self.hooks or {})
        # Hard state a callback must never move mid-repair:
        # swapping source/work/audit/kill/pause or flipping
        # require_approval after approve-to-test promoted
        # into a different tree, past a tripped kill switch,
        # or without the promote-phase approval. Detection
        # restores the frozen values and refuses promotion.
        _hard_state = {
            "source": self.source, "work": self.work,
            "audit": self.audit, "kill": self.kill,
            "pause_checker": self.pause_checker,
            "require_approval": self.require_approval,
            "max_attempts": self.max_attempts,
            "window": self.window,
            # Private serialisation state: swapping the
            # instance lock or clearing the work-lock token
            # mid-repair admits a concurrent repair/rollback
            # or leaks the lock for every future repair.
            "_lock": self._lock,
            "_work_lock_token": self._work_lock_token,
            "_source_lock_token": getattr(
                self, "_source_lock_token", ""),
        }
        # The audit object's own path/lock are hard state
        # too: moving audit.path mid-repair redirects every
        # later record/verify to a trail the gate never froze.
        _audit_path = self.audit.path
        _audit_lock = self.audit._lock
        # Frozen on-disk integrity: the audit chain prefix,
        # snapshot manifest and work-lock file as they were
        # when the attempt was recorded. A callback deleting
        # or truncating the audit (empty chain verifies!),
        # tampering the manifest mode/created-dirs, or
        # deleting repair.lock must veto promotion exactly
        # like swapping pipeline fields does.
        _integrity = {}

        def _capture_integrity():
            try:
                _integrity["audit_size"] = \
                    self.audit.path.stat().st_size
                _integrity["audit_sha"] = _sha_file(
                    self.audit.path)
            except OSError:
                _integrity["audit_size"] = -1
                _integrity["audit_sha"] = ""
            manifest_file = self.work / "snapshots" / \
                repair_id / "manifest.json"
            try:
                _integrity["manifest_sha"] = _sha_file(
                    manifest_file)
            except OSError:
                _integrity["manifest_sha"] = ""
            # The work-lock file's exact bytes are frozen:
            # rewriting pid/ts around the same token is still
            # someone else holding the lock file.
            try:
                _integrity["lock_sha"] = _sha_file(
                    self.work / "repair.lock")
            except OSError:
                _integrity["lock_sha"] = ""
            # Other snapshots are frozen whole, not only
            # their manifests: tampering/deleting a stored
            # rollback copy or planting an extra file in the
            # last-good snapshot mid-repair must veto exactly
            # like deleting the snapshot itself.
            _integrity["snapshots"] = _snapshot_trees()

        def _snapshot_trees():
            _snapshots = {}
            _snap_root = self.work / "snapshots"
            try:
                children = sorted(_snap_root.iterdir())
            except OSError:
                return _snapshots
            for _child in children:
                if _child.name == repair_id:
                    continue
                if _child.is_symlink() or not _child.is_dir():
                    _snapshots[_child.name] = "link"
                    continue
                _tree = {}
                for _dirpath, _dirnames, _filenames in os.walk(
                        _child, followlinks=False):
                    _here = Path(_dirpath)
                    for _name in sorted(_dirnames):
                        _cand = _here / _name
                        _rel = _cand.relative_to(
                            _child).as_posix()
                        if _cand.is_symlink():
                            try:
                                _tree[_rel] = (
                                    "link", os.readlink(_cand))
                            except OSError:
                                _tree[_rel] = ("link", "")
                    for _name in sorted(_filenames):
                        _cand = _here / _name
                        _rel = _cand.relative_to(
                            _child).as_posix()
                        try:
                            if _cand.is_symlink():
                                _tree[_rel] = (
                                    "link",
                                    os.readlink(_cand))
                            elif _cand.is_file():
                                _tree[_rel] = (
                                    "file", _sha_file(_cand),
                                    _cand.stat().st_nlink > 1)
                            else:
                                _tree[_rel] = ("other", "")
                        except OSError:
                            _tree[_rel] = ("unreadable", "")
                        if len(_tree) > 1000:
                            _tree["__overflow__"] = (
                                "overflow", len(_tree))
                            break
                _snapshots[_child.name] = _tree
            return _snapshots

        def _integrity_mutated():
            if not _integrity:
                return ""
            size = _integrity.get("audit_size", -1)
            if size < 0:
                return "audit_chain"
            try:
                if self.audit.path.stat().st_size < size:
                    return "audit_chain"
                digest = hashlib.sha256()
                remaining = size
                with self.audit.path.open("rb") as fh:
                    while remaining > 0:
                        chunk = fh.read(min(65536, remaining))
                        if not chunk:
                            return "audit_chain"
                        digest.update(chunk)
                        remaining -= len(chunk)
            except OSError:
                return "audit_chain"
            if digest.hexdigest() != _integrity.get(
                    "audit_sha"):
                return "audit_chain"
            # Appended audit entries: only benign diagnosis
            # records (the panel shares this trail) may land
            # mid-repair. A callback appending fake
            # needs_approval/promoted/attempt events arms
            # budget exemptions and rollback bindings.
            try:
                with self.audit.path.open("rb") as fh:
                    fh.seek(size)
                    appended = fh.read()
            except OSError:
                return "audit_chain"
            if appended:
                try:
                    for _line in appended.decode(
                            "utf-8").splitlines():
                        if not _line.strip():
                            continue
                        _entry = _strict_json_loads(_line)
                        if not isinstance(_entry, dict) or \
                                _entry.get("event") \
                                != "diagnosis" or any(
                                    _field in _entry
                                    for _field in (
                                        "repair_id",
                                        "patch_hash",
                                        "files_hash",
                                        "manifest_sha256",
                                        "snapshot_id")):
                            # A diagnosis carrying binding
                            # fields is a fake promotion/
                            # budget record in disguise.
                            return "audit_append"
                except (UnicodeDecodeError, ValueError):
                    return "audit_append"
            if _snapshot_trees() != (
                    _integrity.get("snapshots") or {}):
                return "snapshots"
            manifest_file = self.work / "snapshots" / \
                repair_id / "manifest.json"
            try:
                if manifest_file.is_symlink() or (
                        manifest_file.is_file()
                        and manifest_file.stat().st_nlink > 1) \
                        or _sha_file(manifest_file) \
                        != _integrity.get("manifest_sha"):
                    return "snapshot_manifest"
            except OSError:
                return "snapshot_manifest"
            token = _hard_state.get("_work_lock_token")
            if token:
                lock_path = self.work / "repair.lock"
                try:
                    if lock_path.is_symlink() or (
                            lock_path.is_file()
                            and lock_path.stat().st_nlink > 1) \
                            or _sha_file(lock_path) \
                            != _integrity.get("lock_sha"):
                        return "work_lock"
                    lock_data = _strict_json_loads(
                        lock_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return "work_lock"
                if not isinstance(lock_data, dict) or \
                        lock_data.get("token") != token:
                    return "work_lock"
                # Lock registries are frozen too: clearing
                # one mid-repair admits a nested pipeline
                # into the same work/source/audit chain.
                with _WORK_LOCK_GUARD:
                    if _WORK_LOCK_REGISTRY.get(
                            self._work_lock_key()) != token:
                        return "work_lock_registry"
                _source_token = _hard_state.get(
                    "_source_lock_token")
                _source_key = getattr(
                    self, "_source_lock_key", "")
                if _source_token and _source_key:
                    with _SOURCE_LOCK_GUARD:
                        if _SOURCE_LOCK_REGISTRY.get(
                                _source_key) != _source_token \
                                or _ACTIVE_SOURCE_LOCKS.get(
                                    _source_key) \
                                != _source_token:
                            return "source_lock_registry"
                try:
                    _audit_key = str(
                        Path(_audit_path).resolve())
                except (OSError, RuntimeError):
                    _audit_key = str(
                        Path(_audit_path).absolute())
                with _AUDIT_LOCKS_GUARD:
                    if _AUDIT_LOCKS.get(_audit_key) \
                            is not _audit_lock:
                        return "audit_lock_registry"
            if not _integrity.get("promoting") and \
                    getattr(self, "_active_promoted", None) \
                    != ("", []):
                return "_active_promoted"
            return ""

        def _state_mutated():
            return _hard_state_mutated() or _integrity_mutated()

        def _hard_state_mutated():
            mutated = ""
            for _field, _value in _hard_state.items():
                if getattr(self, _field, None) is not _value \
                        and getattr(self, _field, None) != _value:
                    mutated = mutated or _field
                    setattr(self, _field, _value)
            if getattr(self.audit, "path", None) != _audit_path:
                mutated = mutated or "audit_path"
                self.audit.path = _audit_path
            if getattr(self.audit, "_lock", None) is not \
                    _audit_lock:
                mutated = mutated or "audit_lock"
                self.audit._lock = _audit_lock
            # Soft state is already snapshot-frozen for this
            # repair; restore it so a callback swap cannot
            # persist into the next repair either.
            self.golden = list(golden_snapshot)
            self.runner = runner_snapshot
            self.approve = approve_snapshot
            self.hooks = dict(hooks_snapshot)
            return mutated

        def _mutation_refusal(field, tests=None):
            self.audit.record(
                "promote_refused_state_mutated",
                repair_id=repair_id, field=field)
            outcome_base = {**base, "snapshot_id": repair_id}
            if tests is not None:
                outcome_base["tests"] = tests
            return RepairOutcome(
                "failed_rolled_back",
                f"pipeline state mutated during repair "
                f"({field}); promotion refused and the "
                f"original kept untouched", **outcome_base)
        self.audit.record("attempt", repair_id=repair_id,
                          fingerprint=diagnosis.fingerprint,
                          patch_hash=proposal.patch_hash,
                          files_hash=proposal.files_hash,
                          files=sorted(proposal.files),
                          consequential=base["consequential"],
                          rationale=_redact(proposal.rationale, 300))
        self._snapshot(repair_id, proposal)  # side effect: writes snapshot
        _capture_integrity()
        base = {**base, "snapshot_id": repair_id}
        # Proof baseline: the exact source tree the isolated
        # copy is made from. Promotion later refuses if the
        # source or the copy diverged from it (concurrent task
        # edit, runner/approve mutation), because then the
        # tests proved a different tree than the one promoted.
        # Effective on-disk rel per proposal spelling:
        # every filesystem operation below uses the actual
        # file, while hash/approval keep the exact spelling.
        actual_map = {
            rel: _resolve_existing_rel(
                self.source, _safe_rel(rel) or rel)
            for rel in proposal.files}
        keep = frozenset(actual_map.values())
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
                    # Data paths the gate refuses to patch
                    # never enter the copy either, under any
                    # spelling _is_data_path recognises.
                    try:
                        _rel = (Path(directory) / name).relative_to(
                            self.source).as_posix()
                    except ValueError:
                        _rel = name
                    if _is_data_path(_rel) and not (
                            Path(directory) / name).is_dir():
                        ignored.add(name)
                        continue
                    if _is_personal_binary_rel(_rel) \
                            and not _rel.startswith("tests/") \
                            and _rel not in keep and not (
                                Path(directory) / name).is_dir():
                        # Personal binary documents are not
                        # proof surface outside tests/.
                        ignored.add(name)
                        continue
                    if _is_code_rel(_rel) and not (
                            Path(directory) / name).is_dir():
                        # Code about secrets enters the copy;
                        # secret data above stays out. Linked
                        # code is re-excluded just below.
                        ignored.discard(name)
                    if Path(directory) != self.source and \
                            name in _NESTED_CODE_DIRS and (
                            Path(directory) / name).is_dir():
                        ignored.discard(name)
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
            src = self.source / actual_map[rel]
            dst = copy_root / actual_map[rel]
            if src.is_file() != dst.is_file() or (
                    src.is_file()
                    and _sha_file(src) != _sha_file(dst)):
                self.audit.record("corrupt_worktree",
                                  repair_id=repair_id, file=rel)
                return RepairOutcome(
                    "corrupt_worktree",
                    f"isolated copy does not match source for {rel}; "
                    "original untouched", **base)
        hook = hooks_snapshot.get("after_copy")
        if hook:
            hook(copy_root)
            _mutated = _state_mutated()
            if _mutated:
                return _mutation_refusal(_mutated)
            for rel in proposal.files:
                src = self.source / actual_map[rel]
                dst = copy_root / actual_map[rel]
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
            _approve_error = ""
            try:
                # Exact True only: "false"/1/[hash] from a
                # corrupt callback is not approval.
                may_test = approve_snapshot is not None \
                    and approve_snapshot(
                    {"repair_id": repair_id,
                     "patch_hash": proposal.patch_hash,
                     "files": sorted(proposal.files),
                     "changes": self._change_summary(proposal),
                     "rationale": _redact(
                         proposal.rationale, 20000),
                     "author": _redact(proposal.author, 200),
                     "diagnosis": {
                         **diagnosis.to_dict(),
                         "files": list(diagnosis.files),
                         "failing_tests": list(
                             diagnosis.failing_tests)},
                     "phase": "test"}) is True
            except Exception as exc:
                _approve_error = _exc_note(exc)
                may_test = False
            _mutated = _state_mutated()
            if _approve_error:
                # The pipeline's own record is not a callback
                # append: record after the mutation check and
                # refreeze, like the test_result record.
                self.audit.record(
                    "approve_to_test_error", repair_id=repair_id,
                    error=_approve_error)
                _capture_integrity()
            if _mutated:
                return _mutation_refusal(_mutated)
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
            if _has_symlink_component(
                    copy_root, actual_map[rel]):
                return RepairOutcome(
                    "corrupt_worktree",
                    f"symlinked path in isolated copy ({rel}); "
                    "original untouched", **base)
            dst = copy_root / actual_map[rel]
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
        # Neighbours of the pre-patch source too: a patch that
        # removes an import from a test file must still prove
        # against the neighbour as it was, and a neighbour
        # that cannot enter the copy (symlink/hardlink/data
        # exclusion) is missing proof, not absent proof.
        _modules = []
        for _rel in proposal.files:
            _p = PurePosixPath(actual_map[_rel])
            if _p.suffix.lower() == ".py" and _p.parts \
                    and _p.parts[0].casefold() != "tests":
                _dotted = ".".join(
                    part.casefold()
                    for part in _p.with_suffix("").parts)
                if _dotted.endswith(".__init__"):
                    _dotted = _dotted[:-len(".__init__")]
                _modules.append(_dotted)
        _source_neighbours = _neighbour_tests(
            self.source, _modules,
            patched_rels=list(actual_map.values()))
        for _neighbour in _source_neighbours:
            if _neighbour not in targets:
                targets.append(_neighbour)
        def _linked_neighbour(name):
            _src = self.source / name.split("::")[0]
            try:
                return _src.is_symlink() or (
                    _src.is_file()
                    and _src.stat().st_nlink > 1)
            except OSError:
                return True

        _missing = [n for n in _source_neighbours
                    if _linked_neighbour(n)
                    and not (copy_root
                             / n.split("::")[0]).is_file()]
        if _missing:
            self.audit.record(
                "corrupt_worktree", repair_id=repair_id,
                file=_missing[0])
            return RepairOutcome(
                "corrupt_worktree",
                f"neighbour proof cannot enter the isolated "
                f"copy ({_missing[0]}); original untouched",
                **base)
        # Missing proof surface: golden, neighbour, conftest
        # (root + tests/) and modules those files or the patch
        # import must actually be in the copy. A symlinked/
        # hardlinked conftest, helper or dependency was
        # excluded from the copy and the proof ran without
        # it, presented as the whole proof.
        _proof_candidates = set()

        def _add_candidate(rel):
            safe = _safe_rel(str(rel).split("::")[0])
            if safe:
                _proof_candidates.add(safe)

        for _target in list(targets) + list(_source_neighbours) \
                + list(golden_snapshot):
            _add_candidate(_target)
        _add_candidate("conftest.py")
        _tests_dir = self.source / "tests"
        if _tests_dir.is_dir() and not _tests_dir.is_symlink():
            for _conf in _tests_dir.rglob("conftest.py"):
                try:
                    _add_candidate(
                        _conf.relative_to(self.source).as_posix())
                except ValueError:
                    pass

        def _imports_in(content, rel):
            import ast as _ast
            names = set()
            try:
                tree = _ast.parse(content)
            except (SyntaxError, ValueError):
                return names
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Import):
                    names.update(a.name for a in node.names)
                elif isinstance(node, _ast.ImportFrom):
                    if node.level:
                        pkg = rel.split("/")[:-node.level]
                        base = ".".join(pkg)
                        mod = ".".join(
                            x for x in (base, node.module) if x)
                    else:
                        mod = node.module or ""
                    if mod:
                        names.add(mod)
                        names.update(
                            f"{mod}.{a.name}"
                            for a in node.names)
            return names

        _import_sources = []
        for _rel, _content in proposal.files.items():
            _actual = actual_map[_rel]
            if _content is not None:
                _import_sources.append((_content, _actual))
            _orig = self.source / _actual
            if _orig.is_file() and not _orig.is_symlink():
                try:
                    if _orig.stat().st_size <= 1048576:
                        _import_sources.append((
                            _orig.read_text(
                                encoding="utf-8",
                                errors="replace"), _actual))
                except OSError:
                    pass
        for _rel in sorted(_proof_candidates):
            _file = self.source / _rel
            if _file.is_file() and not _file.is_symlink():
                try:
                    if _file.stat().st_size <= 1048576:
                        _import_sources.append((
                            _file.read_text(
                                encoding="utf-8",
                                errors="replace"), _rel))
                except OSError:
                    pass
        for _content, _rel in _import_sources:
            for _mod in _imports_in(_content, _rel):
                _parts = _mod.split(".")
                for _cut in range(len(_parts), 0, -1):
                    for _prefix in ("", "tests/"):
                        for _suffix in (".py", "/__init__.py"):
                            _cand = _prefix + "/".join(
                                _parts[:_cut]) + _suffix
                            if (self.source / _cand).exists() or \
                                    (self.source
                                     / _cand).is_symlink():
                                _add_candidate(_cand)
        _missing_proof = []
        for _rel in sorted(_proof_candidates):
            _src_file = self.source / _rel
            if not (_src_file.exists()
                    or _src_file.is_symlink()):
                continue
            if _rel in keep:
                continue  # patch target itself, checked above
            if not (copy_root / _rel).is_file():
                _missing_proof.append(_rel)
        if _missing_proof:
            self.audit.record(
                "corrupt_worktree", repair_id=repair_id,
                file=_missing_proof[0])
            return RepairOutcome(
                "corrupt_worktree",
                f"proof surface cannot enter the isolated "
                f"copy ({_missing_proof[0]}); original "
                "untouched", **base)
        # only run targeted paths that exist in the copy; golden is
        # the non-negotiable regression proof
        golden = [t for t in (_safe_test_target(t)
                              for t in golden_snapshot[:100]) if t]
        existing = [t for t in targets
                    if (copy_root / t.split("::")[0]).exists()]
        # Each target runs once: duplicate golden/targeted
        # entries inflated the proof and its evidence.
        run_targets = list(dict.fromkeys(existing + golden))
        _mutated = ""
        _result_output = ""
        try:
            # A copy: the runner mutating its targets list
            # must not rewrite the proof evidence.
            result = runner_snapshot(copy_root, list(run_targets))
            # Freeze result fields once, THEN check frozen
            # state: a result property mutating pipeline
            # state during the read is still a mutation.
            # Exact types: an int subclass with lying
            # comparisons is fabricated proof.
            _passed = result.passed
            _failed = result.failed
            _timed_out = result.timed_out
            _result_output = result.output
            _mutated = _state_mutated()
            if (type(_passed) is not int
                    or type(_failed) is not int
                    or _passed < 0 or _failed < 0
                    or _passed > 1_000_000
                    or _failed > 1_000_000
                    or type(_timed_out) is not bool
                    or type(_result_output) is not str
                    or len(_result_output) > 1_000_000):
                # Unbounded output is unbounded regex/redact
                # work on fabricated proof.
                raise ValueError("malformed test result")
            tests = {"passed": _passed,
                     "failed": _failed,
                     "targets": list(run_targets),
                     "timed_out": _timed_out}
            # Never trust result.ok: a runner object claiming
            # ok with zero tests passed is fabricated proof.
            # Output contradicting the counts (FAILED lines,
            # failed/error/rerun tallies, a different passed
            # tally) is flaky or fabricated evidence: a test
            # that only passed on rerun has not proven the
            # patch, and counts the output disowns prove
            # nothing either.
            _out = _result_output or ""
            # ANSI colour codes around a FAILED verdict are
            # decoration, not a different verdict.
            _out = re.sub(r"\x1b\[[0-9;]*m", "", _out)
            # Fullwidth verdicts and format-control-split
            # tallies (fai<ZWSP>led) are the verdict a
            # human reader sees.
            import unicodedata as _ud
            _out = _ud.normalize("NFKC", _out)
            _out = re.sub(
                "[\u00ad\u200b-\u200f\u2060\ufeff]",
                "", _out)
            _contradiction = bool(
                re.search(
                    r"^\s*(?:FAILED|ERROR|RERUN|FAIL|XPASS)\b",
                    _out, re.M | re.I)
                # Uppercase verdict tokens anywhere on the
                # line ("test_y FAILED"); lowercase prose
                # about error handling is not a verdict.
                or re.search(
                    r"\b(?:FAILED|ERROR|RERUN|XPASS)\b", _out)
                or re.search(
                    r"\b[1-9]\d*\s+(?:(?:tests?|suites?)\s+)?"
                    r"(?:failed|failures?|failing|"
                    r"fail(?!\s*[:=]\s*\d)|"
                    r"errors?|reruns?|flaky|xpassed|xpass|"
                    r"not run|pending|incomplete|aborted|"
                    r"crashed|timed out|timeouts?|broken|"
                    r"todo|quarantined|muted|suppressed|"
                    r"not executed|unrun|not ok|"
                    # Unexpected-success/unsuccessful/
                    # not-passed/regressed/killed and
                    # assertion/collection errors disown a
                    # clean passed claim in the same tally
                    # shape; "0 killed" stays benign.
                    r"unexpected success|unsuccessful|"
                    r"not passed|did not pass|regressed|"
                    r"killed|assertion errors?|"
                    # Errored/cancelled/hung/dead tallies
                    # disown a clean passed claim in the
                    # same shape; zero tallies stay benign.
                    r"errored|cancelled|canceled|hung|dead|"
                    # Untested/excluded/disabled/blocked/
                    # red/outstanding tallies are tests
                    # that did not pass, in the same shape;
                    # zero tallies stay benign.
                    r"untested|not tested|excluded|disabled|"
                    r"ignored|omitted|missing|unknown|"
                    r"inconclusive|blocked|interrupted|"
                    r"terminated|timed-out|red|remaining|"
                    r"outstanding|"
                    r"collection errors?)"
                    r"(?![\w-])",
                    _out, re.I)
                # A nonzero exit/return code disowns the
                # claim however the tally reads; exit code 0
                # and returncode=0 stay benign.
                or re.search(
                    r"\b(?:exit(?:ed)?\s+(?:code|status)|"
                    r"exit[-_ ]?code|exitcode|exit[-_ ]?status|"
                    r"status[-_ ]?code|"
                    r"return[-_ ]?code|returncode|rc|exit|"
                    r"exited with code)"
                    r"\s*[:=]\s*[1-9]\d*\b"
                    r"|\b(?:exit(?:ed)?\s+(?:code|status)|"
                    r"return\s*code|exited with code)"
                    r"\s+[1-9]\d*\b", _out, re.I)
                # Labelled verdicts and boolean-false
                # success disown the tally: BUILD FAILURE,
                # outcome: failure, success: false, and
                # error/broken/incomplete/red verdicts
                # under pipeline/job/suite/ci labels too.
                or re.search(
                    r"\b(?:build|outcome|verdict|status|"
                    r"result|overall|final|summary|pipeline|"
                    r"job|check|tests?|suite|ci)\s*[:=]\s*"
                    r"(?:failure|failed|fail|error|broken|"
                    r"incomplete|cancelled|canceled|timeout|"
                    r"inconclusive|red)\b", _out, re.I)
                or re.search(
                    r"\b(?:build|outcome|verdict|status|"
                    r"result|overall|final|summary)\s+"
                    r"(?:failure|failed|fail)\b", _out, re.I)
                or re.search(
                    r"\b(?:success|successful|ok|passed|"
                    r"all[-_ ]?passed|green|healthy|ready|"
                    r"complete|completed|all[-_ ]?green)"
                    r"\s*[:=]\s*"
                    r"(?:false|no)\b", _out, re.I)
                or re.search(
                    r"\bhas[-_ ]?(?:errors?|failures?)"
                    r"\s*[:=]\s*(?:true|yes)\b", _out, re.I)
                # Signal/OOM termination is a crashed
                # runner however the tally reads.
                or re.search(
                    r"\bsignal\s*[:=]\s*SIG\w+"
                    r"|\bsignal\s+[1-9]\d*\b"
                    r"|\bSIG(?:KILL|TERM|SEGV|ABRT|BUS|FPE)\b"
                    r"|\bterminated by signal\b"
                    r"|\bkilled by\b|\bprocess killed\b"
                    r"|\bout of memory\b", _out, re.I)
                or re.search(
                    r"\b(?:MemoryError|KeyboardInterrupt|"
                    r"TimeoutError|RuntimeError)\b", _out)
                # A traceback/assertion verdict in the
                # output is a failure the tally omitted.
                or re.search(
                    r"\bAssertionError\b|"
                    r"Traceback \(most recent call last\)",
                    _out)
                or re.search(
                    r"\b(?:one|two|three|four|five|six|seven|"
                    r"eight|nine|ten)\s+(?:tests?\s+)?"
                    r"(?:failed|failures?|errors?)\b",
                    _out, re.I)
                or re.search(
                    r"\b(?:failed|failures?|errors?)\s*[:=]\s*"
                    r"[1-9]\d*\b", _out, re.I)
                # FAIL verdict spellings the FAILED forms
                # miss: "FAIL: 1", "1 FAIL", "[FAIL] test_x",
                # "test_x ... FAIL"; "FAIL: 0" stays benign.
                or re.search(r"\bFAIL\s*[:=]\s*[1-9]", _out)
                or re.search(
                    r"\b[1-9]\d*\s+FAIL\b"
                    r"(?!\s*[:=]\s*\d)", _out)
                or re.search(r"^\s*\[\s*FAIL\s*\]", _out, re.M)
                or re.search(r"\.\.\.\s*FAIL\b", _out)
                # TAP and symbol verdicts, and a crashed
                # runner, disown a clean passed claim.
                or re.search(r"^\s*not ok\b", _out, re.M | re.I)
                or re.search(r"[✗✘\u274c\u2612\u26d4]", _out)
                or re.search(
                    r"\b(?:segfault|segmentation fault|"
                    r"core dumped)\b", _out, re.I)
                # A timeout/fatal/panic verdict is a
                # crashed runner however the tally reads;
                # "no timeout" is not a verdict.
                or re.search(
                    r"\btimeout\s+(?:after|exceeded|expired)\b"
                    r"|^\s*(?:fatal|panic)\s*[:!]",
                    _out, re.I | re.M)
                # "no tests ran" / zero collected disowns a
                # positive passed claim entirely.
                or re.search(
                    r"\bno tests? (?:ran|collected|found)\b"
                    r"|\bcollected 0\b"
                    r"|\b0 tests? collected\b", _out, re.I))
            # Every passed tally must agree with the claim:
            # "5 passed\n3 passed" is two contradictory
            # summaries, not proof of five. Fraction tallies
            # ("5/6 passed", "5 of 6 tests passed") must be
            # complete as well as agreeing.
            if any(int(tally) != _passed for tally in
                   re.findall(r"(\d+) (?:tests? )?passed",
                              _out)):
                _contradiction = True
            # "passed=3" / "passed: 3" tallies must agree too.
            if any(int(tally) != _passed for tally in
                   re.findall(r"\bpassed\s*[:=]\s*(\d+)",
                              _out, re.I)):
                _contradiction = True
            # Quoted machine tallies are the same verdicts:
            # JSON {"passed": 5, "failed": 1} and JUnit
            # failures="1" errors="1" disown the claim
            # exactly like their unquoted spellings, as do
            # labelled incomplete tallies (flaky: 1,
            # reruns: 1, xpassed: 1, pending: 2).
            for _key, _tally in re.findall(
                    r"[\"']?\b(passed|failed|failures?|errors?|"
                    r"flaky|reruns?|xpassed|xpass|pending|"
                    r"incomplete|aborted|crashed|broken|"
                    r"errored|cancelled|canceled|hung|dead|"
                    r"untested|excluded|disabled|ignored|"
                    r"missing|inconclusive|blocked|"
                    r"interrupted|outstanding|"
                    r"not run|timed out)[\"']?\s*[:=]\s*"
                    r"[\"']?(\d+)", _out, re.I):
                if _key.casefold() == "passed":
                    if int(_tally) != _passed:
                        _contradiction = True
                elif int(_tally) > 0:
                    _contradiction = True
            # Word tallies must agree too: "three passed"
            # and "passed: three" are not proof of five,
            # while "five passed" is.
            _word_nums = {
                "zero": 0, "one": 1, "two": 2, "three": 3,
                "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10,
                "eleven": 11, "twelve": 12, "thirteen": 13,
                "fourteen": 14, "fifteen": 15, "sixteen": 16,
                "seventeen": 17, "eighteen": 18,
                "nineteen": 19, "twenty": 20}
            for _word in re.findall(
                    r"\b(" + "|".join(_word_nums) + r")\s+"
                    r"(?:tests?\s+)?passed\b", _out, re.I) \
                    + re.findall(
                        r"\bpassed\s*[:=]\s*("
                        + "|".join(_word_nums) + r")\b",
                        _out, re.I):
                if _word_nums[_word.casefold()] != _passed:
                    _contradiction = True
            # A stated total larger than passed plus the
            # legitimately-not-run allowance (skipped/
            # xfailed/deselected) means some tests neither
            # passed nor were excused: "5 passed, 6 total",
            # "collected 6 items", "Tests run: 6" and JUnit
            # tests="6" are incomplete proof of five.
            _allowance = sum(
                int(n) for n in re.findall(
                    r"\b(\d+)\s+(?:skipped|xfailed|"
                    r"deselected)\b", _out, re.I)) + sum(
                int(n) for n in re.findall(
                    r"\b(?:skipped|xfailed|deselected)"
                    r"[\"']?\s*[:=]\s*[\"']?(\d+)",
                    _out, re.I))
            for _total in re.findall(
                    r"\b(\d+)\s+(?:tests?\s+)?total\b",
                    _out, re.I) + re.findall(
                        r"\btotal[\"']?\s*[:=]\s*[\"']?(\d+)",
                        _out, re.I) + re.findall(
                        r"\bcollected\s+(\d+)\s+items?\b",
                        _out, re.I) + re.findall(
                        r"\b(\d+)\s+items?\s+collected\b",
                        _out, re.I) + re.findall(
                        r"\btests?\s+run\s*[:=]\s*(\d+)",
                        _out, re.I) + re.findall(
                        r"\bran\s+(\d+)\s+tests?\b",
                        _out, re.I) + re.findall(
                        r"\btests\s*=\s*[\"']?(\d+)",
                        _out, re.I) + re.findall(
                        r"\b(\d+)\s+tests?\s*,", _out, re.I) \
                    + re.findall(
                        r"\btests?\s*[:=]\s*[\"']?(\d+)",
                        _out, re.I) + re.findall(
                        r"\b(?:test[-_]?count|num[-_]?tests|"
                        r"total[-_]?tests|tests[-_]?total)"
                        r"\s*[:=]\s*[\"']?(\d+)",
                        _out, re.I) + re.findall(
                        r"\bsuite\s+size\s*[:=]\s*(\d+)",
                        _out, re.I) + re.findall(
                        r"\btests?\s+executed\s*[:=]\s*(\d+)",
                        _out, re.I) + re.findall(
                        r"\btest\s+cases\s*[:=]\s*(\d+)",
                        _out, re.I) + re.findall(
                        r"\b(\d+)\s+tests?\s+in\s+"
                        r"(?:the\s+)?suite\b", _out, re.I):
                if int(_total) < _passed or int(_total) > \
                        _passed + _allowance:
                    _contradiction = True
            # A percentage below 100 is an incomplete proof,
            # in any of its spellings: "50% passed",
            # "50% of tests passed", "5 passed (50%)",
            # "pass rate: 50%". An unrelated percentage
            # ("coverage 10%") is not a pass verdict.
            if any(float(pct) != 100 for pct in
                   re.findall(
                       r"(\d+(?:\.\d+)?)%\s*(?:of\s+"
                       r"(?:the\s+)?)?(?:tests?\s+)?passed",
                       _out, re.I)
                   + re.findall(
                       r"\bpassed\s*\(\s*(\d+(?:\.\d+)?)%",
                       _out, re.I)
                   + re.findall(
                       r"\b(?:pass(?:ed|ing)?|success)\s+"
                       r"(?:rate|percentage)\s*[:=]?\s*"
                       r"(\d+(?:\.\d+)?)%", _out, re.I)
                   + re.findall(
                       r"(\d+(?:\.\d+)?)\s+percent\s+"
                       r"(?:of\s+(?:the\s+)?)?(?:tests?\s+)?"
                       r"passed", _out, re.I)):
                _contradiction = True
            for _num, _den in re.findall(
                    r"(\d+)\s*/\s*(\d+)\s+(?:tests?\s+)?"
                    r"passed", _out) + re.findall(
                    r"(\d+)\s+of\s+(\d+)\s+(?:tests?\s+)?"
                    r"passed", _out) + re.findall(
                    # "5 passed of 6" is the same incomplete
                    # fraction with the words reordered.
                    r"(\d+)\s+(?:tests?\s+)?passed\s+of\s+"
                    r"(\d+)", _out) + re.findall(
                    r"\bPASS\s+(\d+)\s*/\s*(\d+)", _out) \
                    + re.findall(
                        r"(\d+)\s+(?:tests?\s+)?passed\s+"
                        r"out\s+of\s+(\d+)", _out, re.I) \
                    + re.findall(
                        r"\bpassed\s+(\d+)\s*/\s*(\d+)",
                        _out, re.I):
                if int(_num) != _passed or int(_num) != int(_den):
                    _contradiction = True
            # JUnit labelled tallies must add up: tests="5"
            # with skipped="1" cannot also be 5 passed.
            for _jtotal in re.findall(
                    r"\btests\s*=\s*[\"']?(\d+)", _out, re.I):
                for _jskip in re.findall(
                        r"\bskipped\s*=\s*[\"']?(\d+)",
                        _out, re.I):
                    if _passed + int(_jskip) > int(_jtotal):
                        _contradiction = True
            # A successes tally is a passed tally under
            # another name and must agree exactly, as
            # must green/succeeded/pass-count tallies.
            if any(int(_n) != _passed for _n in
                   re.findall(r"\b(\d+)\s+success(?:es)?\b",
                              _out, re.I)
                   + re.findall(
                       r"\bsuccess(?:es)?\s*[:=]\s*(\d+)",
                       _out, re.I)
                   + re.findall(
                       r"\b(\d+)\s+(?:green|succeeded)\b",
                       _out, re.I)
                   + re.findall(
                       r"\b(?:green|succeeded)\s*[:=]\s*(\d+)",
                       _out, re.I)
                   + re.findall(
                       r"\b(?:passed|pass|passing)\s+count"
                       r"\s*[:=]\s*(\d+)", _out, re.I)
                   + re.findall(
                       r"\bpassing\s*[:=]\s*(\d+)",
                       _out, re.I)):
                _contradiction = True
            proven = _passed > 0 and _failed == 0 \
                and _timed_out is False \
                and not _contradiction
        except Exception as exc:
            # Runner timeouts/crashes/malformed results are
            # exactly what the proof gate must absorb: no proof,
            # no promotion, audited rejected outcome.
            _state_mutated()
            tests = {"passed": 0, "failed": 1,
                     "targets": list(run_targets),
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
        # The pipeline's own record is not a callback append:
        # refreeze so later checks judge only new appends.
        _capture_integrity()
        if _mutated:
            return _mutation_refusal(_mutated, tests)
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
                "code kept. " + _redact(_result_output[-500:], 500),
                **base)
        if base["consequential"] and self.require_approval:
            _approve_error = ""
            try:
                approved = approve_snapshot is not None \
                    and approve_snapshot(
                    {"repair_id": repair_id,
                     "patch_hash": proposal.patch_hash,
                     "files": sorted(proposal.files),
                     "changes": self._change_summary(proposal),
                     "rationale": _redact(
                         proposal.rationale, 20000),
                     "author": _redact(proposal.author, 200),
                     "tests": {**tests,
                               "targets": list(
                                   tests.get("targets", []))},
                     "diagnosis": {
                         **diagnosis.to_dict(),
                         "files": list(diagnosis.files),
                         "failing_tests": list(
                             diagnosis.failing_tests)},
                     "phase": "promote"}) is True
            except Exception as exc:  # noqa: BLE001
                _approve_error = _exc_note(exc)
                approved = False
            _mutated = _state_mutated()
            if _approve_error:
                self.audit.record(
                    "approve_to_promote_error", repair_id=repair_id,
                    error=_approve_error)
                _capture_integrity()
            if _mutated:
                return _mutation_refusal(_mutated, tests)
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
                _dst = self.source / actual_map.get(
                    _rel, _safe)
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
            if _safe is None or _safe in keep:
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
            _actual = actual_map[_rel]
            if _content is None:
                _expected_copy.pop(_actual, None)
            else:
                _expected_copy[_actual] = (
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
                _integrity["manifest_sha"] = _sha_file(
                    _snap_manifest)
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
        _integrity["promoting"] = True
        self._active_promoted = (repair_id, promoted_rels)
        try:
            hook = hooks_snapshot.get("before_promote_file")
            for rel, content in proposal.files.items():
                if self._killed():
                    raise InterruptedError("kill switch during promote")
                if self._paused():
                    raise InterruptedError("paused during promote")
                # The live promoted list is rollback's only
                # record of what landed: a hook clearing or
                # appending to it in place (the tuple compare
                # below cannot see in-place mutation) made
                # rollback restore nothing and claim success
                # over a half-promoted tree. Freeze a copy
                # around the hook and restore it on any
                # mutation or hook failure.
                _expected_promoted = list(promoted_rels)
                if hook:
                    try:
                        hook(rel)
                    except BaseException:
                        promoted_rels[:] = _expected_promoted
                        self._active_promoted = (
                            repair_id, promoted_rels)
                        raise
                if promoted_rels != _expected_promoted or \
                        getattr(self, "_active_promoted", None) \
                        != (repair_id, _expected_promoted):
                    promoted_rels[:] = _expected_promoted
                    self._active_promoted = (
                        repair_id, promoted_rels)
                    raise OSError(
                        "pipeline state mutated during promote "
                        "(_active_promoted)")
                _mutated = _state_mutated()
                if _mutated:
                    raise OSError(
                        "pipeline state mutated during promote "
                        f"({_mutated})")
                if self._killed():
                    raise InterruptedError("kill switch during promote")
                if self._paused():
                    raise InterruptedError("paused during promote")
                if _has_symlink_component(
                        self.source, actual_map[rel]):
                    raise OSError(
                        f"refusing to promote through symlink: {rel}")
                _info = (_manifest or {}).get(rel) or {}
                _dst_now = self.source / actual_map[rel]
                _current = (_sha_file(_dst_now)
                            if _dst_now.is_file() else None)
                _original = (_info.get("sha256")
                             if _info.get("existed") else None)
                if _current != _original:
                    raise OSError(
                        f"source changed during promote ({rel}); "
                        "intervening edit kept")
                promoted_rels.append(rel)
                dst = self.source / actual_map[rel]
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
                    if _has_symlink_component(
                            self.source, actual_map[rel]):
                        # Parent swapped for a symlink while
                        # the tmp was written: replacing now
                        # would clobber the victim file.
                        tmp.unlink(missing_ok=True)
                        raise OSError(
                            "refusing to promote through "
                            f"symlink: {rel}")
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
            _mutated = _state_mutated()
            if _mutated:
                raise OSError(
                    "pipeline state mutated during promote "
                    f"({_mutated})")
            for rel, content in proposal.files.items():
                dst = self.source / actual_map[rel]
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
                _audit_note = ("; audit append failed "
                               f"({type(audit_exc).__name__}), "
                               "so this outcome was not "
                               "recorded in the audit trail")
            else:
                _audit_note = ""
            status = ("paused" if isinstance(exc, InterruptedError)
                      and "paused" in str(exc)
                      else "killed" if isinstance(
                          exc, InterruptedError)
                      else "failed_rolled_back")
            return RepairOutcome(
                status,
                f"promotion failed ({_exc_note(exc)}); "
                f"rollback "
                f"{'succeeded' if rolled else 'INCOMPLETE'}"
                + _audit_note, **base)
        except BaseException:
            # KeyboardInterrupt/SystemExit mid-promote must
            # not leave a half-promoted tree: roll back what
            # landed, then let the interrupt propagate.
            try:
                self._rollback_locked(
                    repair_id, only=promoted_rels)
            except Exception:  # noqa: BLE001 - interrupt wins
                pass
            raise
        try:
            _manifest_hash = _sha_file(_snap_manifest)
        except OSError:
            _manifest_hash = ""
        self.audit.record("promoted", repair_id=repair_id,
                          files=sorted(proposal.files),
                          patch_hash=proposal.patch_hash,
                          manifest_sha256=_manifest_hash)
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

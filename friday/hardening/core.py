"""Hardening (slice 8): latency/idle budgets, offline drill, kill
switch, audit hash-chain verification, profile backup/export/import.

Everything fails safe and says so: offline work queues honestly,
the kill switch stops mid-task, a tampered audit chain fails
verification, and profile backups exclude secrets, carry a hash
manifest, and import only into a fresh folder with traversal and
quota guards.
"""
from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from friday.exc_note import exc_note

SECRET_NAME_HINTS = ("credential", "secret", "password", "passwd",
                     "token", "api_key", "apikey", "keychain",
                     ".key", ".pem", ".p12", ".pfx", ".keystore",
                     "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
                     ".env", ".netrc", ".npmrc", ".pypirc",
                     "privatekey", "private_key", "ssh_key",
                     "encryption_key", "signing_key", "oauth",
                     "bearer", "vault", "kubeconfig",
                     "backup_code", "backup-code", "recovery_code",
                     "recovery-code", "totp", "passphrase",
                     "keystore", "wallet", "seedphrase",
                     "logins.json", "login data", "key4.db",
                     "service-account", "auth.json",
                     ".jks", ".keytab", ".ppk", ".kdbx", "2fa",
                     "security_answer", "secret_answer",
                     "encryptionkey", "signingkey",
                     "accesskey", "sshkey", "keypair",
                     "keyring", "pass_phrase", "seed_phrase",
                     "mnemonic_phrase", "recovery_phrase",
                     # crazy246: Firebase admin SDK keys
                     # are service-account credentials.
                     "adminsdk", ".gnupg",
                     # crazy302: mfa/authenticator stores,
                     # browser Web Data/cert9/places/
                     # history/localstorage and password-
                     # manager exports carry credentials
                     # or browsing state.
                     "mfa.json", "authenticator", "web data",
                     "cert9.db", "places.sqlite",
                     "history.db", "localstorage",
                     ".1pux", ".kdb",
                     # crazy338: passkey/webauthn and
                     # password-manager/authenticator exports,
                     # saml/kerberos tickets and rc files that
                     # carry stored passwords are credential
                     # stores like the above.
                     "passkey", "webauthn", "bitwarden",
                     "keepass", "authy", "saml", "kerberos",
                     "krb5cc", ".k5login", ".rhosts",
                     ".pgpass", ".my.cnf", ".curlrc",
                     ".wgetrc", ".dockercfg", ".boto",
                     ".s3cfg",
                     # deep-gaps2 C code family filenames.
                     "confirmation_code", "confirmation-code",
                     "activation_code", "activation-code",
                     "two_factor_code", "two-factor-code",
                     "unlock_code", "unlock-code",
                     "door_code", "door-code",
                     "garage_code", "garage-code",
                     "gate_code", "gate-code",
                     "alarm_code", "alarm-code",
                     "safe_code", "safe-code",
                     "locker_code", "locker-code",
                     "entry_code", "entry-code",
                     "pass_code", "pass-code", "authcode",
                     "reset_code", "reset-code",
                     "restore_code", "restore-code")
_SECRET_NAME_PARTS = {"auth", "cookie", "cookies", "session",
                      "private", "passwd", "jwt", "seed",
                      "mnemonic", "otp", "totp", "shadow",
                      "passphrase", "netrc", "kubeconfig", "cvv",
                      # crazy338: sso as a whole name part
                      # (sso-config) is a credential store;
                      # a substring would eat "assortment".
                      "cvc", "sso"}
MAX_BACKUP_FILES = 5000
MAX_BACKUP_BYTES = 1024 * 1024 * 1024


@dataclass
class LatencyBudgets:
    fastpath_ms: float = 50.0
    routing_ms: float = 5.0
    recall_ms: float = 250.0
    panel_ms: float = 300.0
    idle_cpu_percent_one_core: float = 5.0
    idle_ram_mb: float = 300.0

    @staticmethod
    def _finite(value, default=None):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        try:
            value = float(value)
        except OverflowError:
            return default
        return value if math.isfinite(value) else default

    def check(self, op: str, elapsed_ms: float) -> dict:
        op = op if isinstance(op, str) else ""
        budget = self._finite(getattr(self, f"{op}_ms", None))
        elapsed = self._finite(elapsed_ms)
        if budget is None or budget <= 0:
            return {"op": op[:50], "ok": False,
                    "detail": "no valid budget set; unknown, not ok"}
        if elapsed is None or elapsed < 0:
            return {"op": op[:50], "ok": False, "budget_ms": budget,
                    "detail": "elapsed time invalid; unknown, not ok"}
        return {"op": op[:50], "ok": elapsed <= budget,
                "elapsed_ms": round(elapsed, 2), "budget_ms": budget,
                "detail": "within budget" if elapsed <= budget
                else f"{op[:50]} took {elapsed:.0f}ms over "
                     f"{budget:.0f}ms budget; profile before adding "
                     "features"}

    def check_idle(self, cpu_percent: float, ram_mb: float) -> dict:
        cpu = self._finite(cpu_percent)
        ram = self._finite(ram_mb)
        cpu_budget = self._finite(self.idle_cpu_percent_one_core)
        ram_budget = self._finite(self.idle_ram_mb)
        ok = (cpu is not None and ram is not None
              and cpu_budget is not None and ram_budget is not None
              and 0 <= cpu <= cpu_budget and 0 <= ram <= ram_budget)
        return {"ok": ok, "cpu_percent": cpu, "ram_mb": ram,
                "detail": "idle buddy budget held" if ok else
                "idle budget breached: unload models, defer "
                "background work"}

    def measure(self, op: str, fn: Callable):
        started = time.perf_counter()
        result = fn()
        elapsed = (time.perf_counter() - started) * 1000.0
        return result, self.check(op, elapsed)


def offline_drill(*, local_model: bool, queue_available: bool,
                  escalation_needed: bool = False) -> dict:
    """What still works with the network cable pulled. Honest list."""
    checks = [
        {"capability": "fastpath commands", "works": True,
         "detail": "deterministic, no network"},
        {"capability": "profile memory recall", "works": True,
         "detail": "local SQLite/FTS"},
        {"capability": "local model reasoning",
         "works": local_model is True,
         "detail": "on-device model" if local_model is True else
         "no local model installed; reasoning queues"},
        {"capability": "free-tier cloud models", "works": False,
         "detail": "offline; requests queue, never fake an answer"},
        {"capability": "big-AI escalation", "works": False,
         "detail": "needs Chrome + network; "
         + ("this task queues until back online"
            if escalation_needed is True else "not needed right now")},
        {"capability": "laptop-off cloud queue sync",
         "works": False,
         "detail": "local outbox keeps tasks safely"
         if queue_available is True else "queue not configured"},
        {"capability": "GUI work on local apps", "works": True,
         "detail": "desktop apps do not need the network"},
    ]
    return {"offline": True, "checks": checks,
            "summary": f"{sum(c['works'] for c in checks)}/"
                       f"{len(checks)} capabilities work offline; "
                       "the rest queue honestly"}


def verify_audit_chain(path: Path) -> dict:
    """Verify a hash-chained JSONL audit trail (repair format)."""
    from friday.repair import AuditTrail
    import stat as _stat
    from friday.atomic_io import is_link_like
    _path = Path(path)
    try:
        _st = _path.lstat()
    except FileNotFoundError:
        _st = None
    except OSError:
        _st = False
    if _st is False or (_st is not None and (
            is_link_like(_path, _st)
            or not _stat.S_ISREG(_st.st_mode)
            or _st.st_nlink > 1)):
        # A linked audit trail verifies someone else's
        # file; a folder/junction/broken link standing
        # where the trail belongs is damaged history,
        # not an intact empty chain.  Judging here --
        # before AuditTrail construction -- also keeps
        # a verify call from quarantining the evidence
        # and reporting the restarted-empty chain intact
        # (run64 audit directory/symlink class).
        return {"ok": False, "entries": 0,
                "detail": "audit trail is linked or not a "
                          "regular file; refusing to trust "
                          "or silently restart it"}
    try:
        trail = AuditTrail(_path)
        # Exact streamed count: entries() is a 5000-tail, so
        # reporting its length understated long histories.
        from friday.bounded_io import iter_lines_capped
        count = sum(1 for line in iter_lines_capped(_path)
                    if line.strip()) if _path.exists() else 0
        # A pure encoding conversion preserved every
        # entry and stays intact; any other recovery
        # note (quarantined anchor, corrupt tail, linked)
        # means the history as found was not intact.
        _notes = [n for n in trail.recovered.split("; ")
                  if n and "converted to UTF-8" not in n]
        ok = trail.verify() is True and not _notes
        if _notes:
            return {"ok": False, "entries": min(count, 10 ** 9),
                    "detail": "; ".join(_notes)}
    except Exception as exc:  # noqa: BLE001 - unknown is not intact
        return {"ok": False, "entries": 0,
                "detail": f"audit chain could not be verified "
                          f"({exc_note(exc)}); do not trust history"}
    return {"ok": ok, "entries": min(count, 10 ** 9),
            "detail": "hash chain intact" if ok else
            "AUDIT TAMPERED or corrupt: chain does not verify; "
            "investigate before trusting history"}


# ---------------------------------------------------------------- backup
def _is_secret_name(name: str) -> bool:
    import unicodedata
    # Fullwidth/zero-width spellings name the same file on
    # the filesystems that matter; judge the normalised name.
    lowered = "".join(
        c for c in unicodedata.normalize("NFKC", name)
        if unicodedata.category(c) != "Cf").lower()
    if any(hint in lowered for hint in SECRET_NAME_HINTS):
        return True
    parts = set(re.split(r"[^a-z0-9]+", lowered))
    return bool(parts & _SECRET_NAME_PARTS)


_WINDOWS_RESERVED = {"con", "prn", "aux", "nul",
                     "conin$", "conout$"} | \
    {f"com{i}" for i in range(1, 10)} | \
    {f"lpt{i}" for i in range(1, 10)}


def _unsafe_member_name(name: str) -> Optional[str]:
    """Windows-unsafe zip member: traversal, drive, ADS colon,
    reserved device name, trailing dot/space component."""
    if not name or name.endswith("/"):
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in name):
        return "control character in name"
    normalized = name.replace("\\", "/")
    pure = PurePosixPath(normalized)
    if pure.is_absolute() or ".." in pure.parts or \
            re.match(r"^[A-Za-z]:", name):
        return "path traversal/drive"
    for part in pure.parts:
        if ":" in part:
            return "alternate data stream"
        if part.rstrip(". ") != part:
            return "trailing dot/space component"
        if part.split(".")[0].lower() in _WINDOWS_RESERVED:
            return "Windows reserved device name"
    return None


_SECRET_TRIGGERS = (
    b"password", b"passwd", b"pwd", b"passcode", b"pin",
    b"otp", b"secret", b"passphrase", b"pass phrase",
    b"token", b"bearer", b"private", b"seed",
    b"mnemonic", b"recovery", b"cvv", b"cvc", b"card",
    b"cookie", b"session", b"credential", b"auth",
    b"totp", b"2fa", b"mfa", b"key", b"security",
    b"verification", b"login", b"sign", b"one-time",
    b"one time", b"confirmation", b"activation",
    b"two-factor", b"two factor", b"unlock", b"door",
    b"garage", b"gate", b"alarm", b"safe", b"locker",
    b"entry code", b"pass code", b"authcode",
    b"combination", b"reset code", b"restore code",
    b"sk-",
    b"sk_", b"ghp_", b"gho_", b"github_pat", b"nvapi",
    b"xox", b"akia", b"aiza", b"xai-", b"eyj",
    "पासवर्ड".encode())


def _data_has_secret(data: bytes) -> bool:
    """Chunked credential scan for any file size; a scanner
    failure fails closed. Credential-focused on purpose:
    ``leak_scan`` also flags emails/phone numbers, which are
    profile data a backup exists to preserve, not secrets.
    ``contains_secret`` detects actual credential values."""
    # Small pieces: a short trigger word occurs by chance
    # in ~half of 100k random-binary pieces, but rarely
    # in 16k ones, so most binary data skips the regex
    # scan entirely. Overlap covers label+value spans.
    chunk = 16_384
    overlap = 2048
    try:
        from friday.secrets_text import contains_secret
        for start in range(0, max(len(data), 1), chunk):
            piece = data[start:start + chunk + overlap]
            # Fast byte prefilter: contains_secret is regex-
            # heavy on binary garbage (~0.5s/100k), and every
            # credential form it knows needs one of these
            # trigger words/prefixes present first.
            lowered = piece.lower()
            if not any(t in lowered for t in _SECRET_TRIGGERS):
                if start + chunk >= len(data):
                    break
                continue
            text = piece.decode("utf-8", errors="replace")
            printable = sum(
                1 for b in piece
                if 32 <= b < 127 or b in (9, 10, 13))
            if printable < 0.85 * max(len(piece), 1) \
                    and "\ufffd" in text:
                # Binary piece: credential values stored in it
                # are text runs; scanning raw noise only
                # false-positives on random digit sequences.
                text = "\n".join(re.findall(
                    r"[ -~\t]{8,}", text))
                if not text:
                    if start + chunk >= len(data):
                        break
                    continue
            if contains_secret(text):
                return True
            if start + chunk >= len(data):
                break
    except Exception:  # noqa: BLE001 - unscanned is not clean
        return True
    return False


# ------------------------------------------------------- profile backup
# Archive format v1: a zip whose members are profile-relative
# POSIX paths plus MANIFEST_NAME (JSON: format/version, per-file
# size + sha256, exclusions). Secrets, credential stores and
# runtime state never enter the archive; restore refuses any
# archive that tries to smuggle them back in.
BACKUP_FORMAT = "jarvis-profile-backup"
BACKUP_VERSION = 1
MANIFEST_NAME = "jarvis-backup-manifest.json"
_MAX_MANIFEST_BYTES = 8 * 1024 * 1024

# Runtime/browser/model state: large, machine-bound, or unsafe
# to resurrect on another install (a restored kill-switch or
# pending-approval file would silently change safety state).
_RUNTIME_DIRS = {"chrome-jarvis", "models", "daemon",
                 "repair-work", "__pycache__", ".git",
                 "venv", ".venv", ".github", ".vscode", ".Muse",
                 ".cursor", ".muse", "node_modules",
                 # Credential/tool state dirs (crazy230):
                 # docker/kube configs carry registry and
                 # cluster credentials, direnv/terraform
                 # execute or hold state on open.
                 ".docker", ".kube", ".direnv",
                 ".terraform", ".gnupg", ".ssh", ".aws",
                 # crazy246: cloud/VCS/build-cache state
                 # dirs carry credentials or resurrect
                 # machine-bound state the same way.
                 ".azure", "gcloud", ".svn", ".hg",
                 ".tox", ".next", ".cache", ".idea",
                 ".circleci",
                 # crazy264: devcontainer config runs
                 # lifecycle commands on open.
                 ".devcontainer",
                 # crazy302: browser indexeddb/cache and
                 # crashpad dirs are machine-bound runtime
                 # state like .cache above.
                 "indexeddb", "cache", "gpu-cache",
                 "code-cache", "crashpad",
                 # crazy320: browser service-worker and
                 # leveldb stores and editor autosave dirs
                 # are machine-bound runtime state too.
                 "service worker", "leveldb", "autosave",
                 # crazy338: the rest of the browser
                 # storage/cache dirs, editor local history
                 # and OS trash/index dirs are machine-bound
                 # runtime state too.
                 "local storage", "blob_storage",
                 "databases", "sync data", "webstorage",
                 "gpucache", "shadercache", "dawncache",
                 "component_crx_cache",
                 "extensions_crx_cache", ".history",
                 ".fseventsd", ".spotlight-v100", ".trashes",
                 "system volume information", "$recycle.bin",
                 "recycler",
                 # Crazy356: macOS revision, crash/sentry,
                 # tool-cache, build-output, ansible/
                 # vagrant/gcloud/m2, browser cache-storage
                 # and Windows prefetch/WER/IIS dirs are
                 # machine-bound runtime/credential state.
                 ".documentrevisions-v100",
                 ".temporaryitems", "crash-reports",
                 ".crashpad", "sentry", ".sentry",
                 ".pytest_cache", ".mypy_cache",
                 ".ruff_cache", ".nox", ".eggs", "dist",
                 "build", "target", ".gradle", ".vs",
                 ".ansible", ".vagrant", ".gcloud", ".m2",
                 "serviceworker", "cache-storage",
                 "code cache", "grshadercache",
                 "application cache", "jump list",
                 "prefetch", "superfetch", "wer",
                 "windows error reporting", "inetsrv"}
_RUNTIME_FILES = {"kill-switch.state", "provider-status.json",
                  "router-health.json", "approvals-tasks.json",
                  "unknown-ui-cache.json", "active-profile.txt",
                  # crazy302: registry hives, thumbnail/OS
                  # caches and journal logs are runtime
                  # state, never profile data.
                  "ntuser.dat", "usrclass.dat",
                  "registry.hiv", "system.hiv",
                  "thumbcache.db", "iconcache.db",
                  "fontcache.dat", "thumbs.db", ".ds_store",
                  "desktop.ini", "ehthumbs.db",
                  "journal.log", "core.dump", "memory.dump",
                  "heapdump.hprof",
                  # crazy320: a bare lockfile is runtime
                  # state like its .lock suffix spelling.
                  "lockfile",
                  # Crazy356: macOS apdisk/timemachine,
                  # ftp rc and gradle/local properties
                  # (signing/credential-bearing) likewise.
                  ".apdisk",
                  ".com.apple.timemachine.donotpresent",
                  ".ftpconfig", "gradle.properties",
                  "local.properties"}
_RUNTIME_SUFFIXES = (".lock", ".tmp", ".part", ".pyc",
                     "-wal", "-shm", "-journal",
                     # crazy302: crash dumps, pid/socket/
                     # fifo/pipe, trace/etl/evtx, group-
                     # policy and certificate members are
                     # runtime/credential state.
                     ".dmp", ".mdmp", ".hprof", ".pid",
                     ".sock", ".fifo", ".pipe", ".journal",
                     ".trace", ".etl", ".evtx", ".pol",
                     ".admx", ".adml", ".cat", ".cer",
                     ".crt", ".der", ".hiv",
                     # crazy320: temp/swap/leveldb/sqlite
                     # wal-shm/backup-copy/autosave/partial-
                     # download/torrent/icon members are
                     # runtime state, never profile data.
                     ".temp", ".swp", ".swo", ".ldb",
                     ".wal", ".shm", ".bak", ".old",
                     ".orig", ".sav", ".crdownload",
                     ".download", ".torrent", ".icon",
                     ".icns",
                     # crazy338: generic dump/core/crash
                     # and profiler snapshot members are
                     # runtime state like .dmp above.
                     ".dump", ".core", ".stackdump",
                     ".crash", ".minidump", ".heapsnapshot",
                     ".cpuprofile",
                     # Crazy356: VS user/suo, prefetch and
                     # profiler/heap-dump members likewise.
                     ".user", ".suo", ".pf", ".prof",
                     ".heapprofile", ".memdump")
# Executable/script members never belong in a profile
# backup: a restored profile must not plant code that a
# later routine/open could run. Shared exclusion means
# backup excludes+reports them and restore refuses the
# whole archive, however consistent its manifest hashes.
_EXECUTABLE_SUFFIXES = (
    ".exe", ".dll", ".com", ".scr", ".bat", ".cmd", ".ps1",
    ".msi", ".jar", ".vbs", ".js", ".jse", ".wsf", ".hta",
    ".lnk", ".reg", ".pif", ".cpl", ".ocx", ".sys",
    # Script/installer/script-bearing members: a restored
    # profile must not plant code a later routine/open
    # could run, whatever the interpreter or OS.
    ".py", ".pyw", ".sh", ".bash", ".zsh", ".fish", ".mjs",
    ".cjs", ".mts", ".cts", ".psm1", ".psd1", ".vbe", ".ws",
    ".wsh", ".scf", ".inf", ".url", ".website",
    ".application", ".gadget", ".msc", ".msp", ".mst",
    ".apk", ".dmg", ".pkg", ".deb", ".rpm", ".appimage",
    ".elf", ".so", ".dylib", ".rb", ".pl", ".pm", ".php",
    ".jsp", ".asp", ".aspx", ".html", ".htm", ".xhtml",
    ".svg", ".chm", ".iso", ".img", ".cab", ".vhd", ".vhdx",
    ".jnlp", ".xbap", ".desktop", ".service", ".timer",
    ".socket", ".command", ".workflow", ".action",
    # Macro-bearing documents, package/extension archives
    # and source/script suffixes for other interpreters
    # and build systems (crazy210): a restored profile
    # must not plant code a later open/build could run.
    ".docm", ".xlsm", ".pptm", ".dotm", ".xltm", ".potm",
    ".sldm", ".war", ".ear", ".drv", ".xsl", ".xslt",
    ".mht", ".mhtml", ".swf", ".xap", ".air", ".crx",
    ".xpi", ".vsix", ".nupkg", ".whl", ".egg", ".gem",
    ".phar", ".tcl", ".lua", ".awk", ".groovy", ".scala",
    ".kt", ".kts", ".swift", ".go", ".rs", ".c", ".h",
    ".cpp", ".cc", ".cxx", ".hpp", ".java", ".cs",
    ".fs", ".fsx", ".ipy", ".ipynb", ".r", ".jl",
    ".ex", ".exs", ".erl", ".hs", ".ml", ".clj", ".cljs",
    ".lisp", ".cl", ".el", ".vim", ".au3", ".ahk",
    ".nsi", ".iss", ".wxs", ".targets", ".props",
    ".csproj", ".fsproj", ".vbproj", ".sln", ".tf",
    ".tfvars", ".pyo", ".pyd", ".node", ".wasm",
    # Mobile/bytecode/package formats, frontend source,
    # shell/plist/sql entry points and code-executing
    # model serialisations (crazy230). Data-only model
    # formats (safetensors/onnx) stay allowed.
    ".ipa", ".dex", ".class", ".snap", ".flatpak",
    ".wsc", ".ts", ".tsx", ".jsx", ".vue", ".svelte",
    ".cgi", ".sql", ".plist", ".pickle", ".pkl",
    ".joblib", ".pt", ".pth", ".tfstate",
    # crazy246: makeself installers, kernel modules,
    # disk images, URL shortcuts and systemd units
    # execute or mount on open like the shapes above.
    ".run", ".ko", ".vmdk", ".qcow2", ".webloc",
    ".mount", ".path", ".automount",
    # crazy264: remaining systemd unit suffixes, cron
    # schedules, kernel/boot code and mailbox stores
    # execute or carry credential-bearing state.
    ".slice", ".scope", ".device", ".swap", ".nspawn",
    ".link", ".netdev", ".network", ".cron", ".kext",
    ".efi", ".pst", ".ost", ".truststore",
    # crazy285: VM descriptors, the remaining systemd
    # target unit, crontab files and gpg key material
    # mount/execute or carry credentials like the above.
    ".ovf", ".target", ".crontab", ".gpg", ".asc",
    ".kbx")
# Build/editor entry points with no suffix: opening the
# folder in an editor/CI runs them.
_EXECUTABLE_NAMES = {"makefile", "dockerfile",
                     "jenkinsfile", "vagrantfile",
                     "rakefile", "gemfile", "podfile",
                     "brewfile", "justfile", "taskfile",
                     # Shell rc / ssh trust / cron and
                     # package-script manifests (crazy230):
                     # restoring them plants code or trust
                     # a later shell/install would run.
                     "authorized_keys", "known_hosts",
                     ".bashrc", ".zshrc", ".profile",
                     ".bash_profile", ".zprofile",
                     "crontab", "package.json",
                     "composer.json", "pipfile",
                     # crazy246: container/CI/build entry
                     # points run code on open/build.
                     "docker-compose.yml",
                     "docker-compose.yaml",
                     ".gitlab-ci.yml", "cmakelists.txt",
                     "meson.build", "build.bazel",
                     "workspace.bazel", "berksfile",
                     "build.gradle", "settings.gradle",
                     # crazy264: CI/deploy/build entry
                     # points, git driver/submodule config
                     # and plugin-loading tool rc files run
                     # code on open/build like the above.
                     ".travis.yml", "azure-pipelines.yml",
                     ".drone.yml", "bitbucket-pipelines.yml",
                     "appveyor.yml", ".appveyor.yml",
                     "procfile", ".gitpod.yml", ".replit",
                     "fly.toml", "vercel.json", "netlify.toml",
                     ".gitattributes", ".gitmodules",
                     ".babelrc", ".eslintrc",
                     ".eslintrc.json", ".yarnrc",
                     ".yarnrc.yml", "cargo.toml", "pom.xml",
                     "build.xml", ".crontab",
                     # crazy285: compose/wrapper/lockfile/
                     # go/pyproject/tsconfig/angular entry
                     # points and terraform rc run or pin
                     # code on open/build/install.
                     "compose.yml", "compose.yaml",
                     "docker-compose.override.yml",
                     "docker-compose.override.yaml",
                     "gradlew", "mvnw", "package-lock.json",
                     "pnpm-lock.yaml", "pnpm-workspace.yaml",
                     "go.mod", "go.sum", "go.work",
                     "requirements.txt", "pyproject.toml",
                     "tsconfig.json", "jsconfig.json",
                     "angular.json", ".terraformrc"}


def _fold_member(name: str) -> str:
    """Collision fold: case + Unicode normalisation.

    NFC and NFD spellings of one name are one file on
    case/normalisation-insensitive filesystems; treating
    them as two members lands one over the other.
    """
    import unicodedata
    return unicodedata.normalize(
        "NFKC", name).casefold()


def _member_exclusion(rel: str) -> Optional[str]:
    """Why ``rel`` (POSIX profile-relative) must not be in a
    backup, or None if it may. Shared by backup (exclude +
    report) and restore (refuse the whole archive)."""
    # Judge the normalised name: fullwidth/zero-width
    # spellings (evil\uff0eexe, evil.exe\u200b) name the
    # same member on the filesystems that matter.
    import unicodedata
    rel = "".join(
        c for c in unicodedata.normalize("NFKC", rel)
        if unicodedata.category(c) != "Cf")
    parts = rel.split("/")
    if rel == MANIFEST_NAME:
        return "reserved manifest name"
    for part in parts:
        if _is_secret_name(part):
            return "secret-named path"
    if any(part.lower() in _RUNTIME_DIRS for part in parts):
        # Nested runtime state (memory/models/, a/daemon/)
        # resurrects the same machine-bound state as the
        # top-level folder.
        return "runtime/browser/model state"
    if parts[-1].lower() in _RUNTIME_FILES:
        return "runtime state"
    # crazy320: Office owner-lock files (~$name) and
    # numbered thumbnail caches (thumbs320.db) are the
    # same runtime state as thumbs.db above.
    _leaf = parts[-1].lower()
    if _leaf.startswith("~$") or (
            _leaf.startswith("thumbs")
            and _leaf.endswith(".db")):
        return "runtime state"
    # Crazy356: JVM fatal-error/replay logs are crash
    # runtime state like the dump suffixes above.
    if re.fullmatch(r"(?:hs_err_pid|replay_pid)\d+\.log",
                    _leaf):
        return "runtime state"
    if rel.lower().endswith(_RUNTIME_SUFFIXES):
        return "runtime/lock/temp file"
    # crazy285: the gh CLI credential store is a
    # secret-bearing path whatever folder it sits under.
    if [p.lower() for p in parts[-2:]] == ["gh", "hosts.yml"]:
        return "secret-named path"
    if parts[-1].lower() in _EXECUTABLE_NAMES:
        return "executable/script file"
    if parts[-1].lower().endswith(_EXECUTABLE_SUFFIXES):
        return "executable/script file"
    return None


class _SecretScanner:
    """Streaming credential scan with chunk-boundary overlap."""

    def __init__(self) -> None:
        self._tail = b""
        self.hit = False

    def feed(self, chunk: bytes) -> bool:
        if self.hit:
            return True
        data = self._tail + chunk
        self._tail = data[-8192:]
        self.hit = _data_has_secret(data)
        return self.hit


def _sqlite_snapshot(src: Path, scratch: Path) -> Optional[Path]:
    """Consistent snapshot of a live SQLite db (WAL included)
    via the backup API; None if ``src`` is not SQLite."""
    try:
        with open(src, "rb") as fh:
            if fh.read(16) != b"SQLite format 3\x00":
                return None
    except OSError:
        return None
    import hashlib
    import sqlite3
    # Unique per source path: two same-named databases in
    # different folders (memory/brain.db, brain/brain.db)
    # must not snapshot onto each other, or both archive
    # entries would carry the second database's bytes.
    _tag = hashlib.sha256(
        str(src.resolve()).encode()).hexdigest()[:12]
    snap = scratch / f"{src.name}.{_tag}.snapshot"
    try:
        # as_uri percent-encodes spaces/#/%/? and renders a
        # Windows drive path as file:///C:/...; a raw
        # f"file:{src}" URI breaks on all of those.
        source = sqlite3.connect(
            src.resolve().as_uri() + "?mode=ro",
            uri=True, timeout=5.0)
        try:
            dest = sqlite3.connect(snap)
            try:
                source.backup(dest)
            finally:
                dest.close()
        finally:
            source.close()
    except Exception as exc:  # noqa: BLE001
        raise ValueError(
            f"could not snapshot database {src.name} "
            f"({exc_note(exc)}); backup aborted rather than "
            "copying a torn database") from exc
    return snap


def _stripped_profile_toml(folder: Path):
    """(bytes, user_name) for profile.toml with secrets
    stripped exactly as profile export strips them, or
    (None, None) when missing/corrupt."""
    target = folder / "profile.toml"
    if not target.is_file() or target.is_symlink():
        return None, None
    from friday.atomic_io import is_hardlinked_file
    if is_hardlinked_file(target):
        # Hardlinked profile.toml aliases a foreign
        # identity (prod29-a); backup excludes
        # hardlinks, profile.toml included.
        return None, None
    try:
        from friday.bounded_io import (
            loads_state_toml, read_bytes_capped)
        from friday.profile.store import _strip_secrets, dumps_toml
        raw = read_bytes_capped(target, 1024 * 1024)
        data = loads_state_toml(raw)
        identity = data.get("identity")
        name = (identity or {}).get("user_name") \
            if isinstance(identity, dict) else None
        name = name or data.get("user_name")
        if not (isinstance(name, str) and name.strip()):
            return None, None
        return dumps_toml(_strip_secrets(data)).encode(), name
    except Exception:  # noqa: BLE001 - reported as warning
        return None, None


def backup_profile(profile_dir, dest, *, overwrite: bool = False) -> dict:
    """Write a secret-free backup archive of one profile folder.

    Excludes (and reports) secret-named paths, credential
    stores, browser/model/runtime state, symlinks, hardlinks,
    Windows-unsafe names, case-colliding names and any file
    whose contents carry a credential value. ``profile.toml``
    is stored secret-stripped, as in profile export. The
    archive is written to a temp file beside ``dest`` and
    atomically replaced into place only after every included
    byte has passed the secret scan again during the write, so
    a failed backup never truncates a previous archive.
    """
    import hashlib
    import os
    import tempfile
    import zipfile
    from datetime import datetime, timezone

    if not isinstance(overwrite, bool):
        raise ValueError("overwrite must be a boolean")
    folder = Path(profile_dir)
    dest = Path(dest)
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("profile folder does not exist")
    if dest.is_symlink():
        raise ValueError("backup destination is a symlink; "
                         "refusing to write through it")
    try:
        dest_resolved = dest.resolve()
        folder_resolved = folder.resolve()
    except OSError as exc:
        raise ValueError(
            f"backup paths unresolvable ({exc_note(exc)})") from exc
    if dest_resolved == folder_resolved or \
            folder_resolved in dest_resolved.parents:
        raise ValueError("backup destination is inside the "
                         "profile being backed up")
    if dest.exists() and not overwrite:
        raise FileExistsError(f"backup already exists: {dest}")
    if dest.exists() and not dest.is_file():
        raise ValueError("backup destination is not a file")

    excluded: list = []
    warnings: list = []
    candidates: list = []  # (rel_posix, source_path|None, bytes|None)
    seen_casefold: set = set()
    total = 0

    toml_bytes, profile_name = _stripped_profile_toml(folder)
    if toml_bytes is None:
        warnings.append(
            "profile.toml missing or corrupt; archive has no "
            "identity and restore will refuse it")
        excluded.append({"path": "profile.toml",
                         "reason": "missing or corrupt"})
    else:
        candidates.append(("profile.toml", None, toml_bytes))
        seen_casefold.add("profile.toml")
        total += len(toml_bytes)

    with tempfile.TemporaryDirectory(
            prefix="jarvis-backup-scratch-") as scratch:
        scratch = Path(scratch)
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames.sort()
            keep = []
            for d in dirnames:
                full = Path(dirpath) / d
                rel = full.relative_to(folder).as_posix()
                reason = _member_exclusion(rel + "/x")
                if full.is_symlink():
                    reason = "symlinked directory"
                elif _unsafe_member_name(rel):
                    reason = _unsafe_member_name(rel)
                if reason:
                    excluded.append({"path": rel, "reason": reason})
                else:
                    keep.append(d)
            dirnames[:] = keep
            for name in sorted(filenames):
                full = Path(dirpath) / name
                rel = full.relative_to(folder).as_posix()
                if rel == "profile.toml":
                    continue  # handled stripped, above
                reason = _unsafe_member_name(rel) \
                    or _member_exclusion(rel)
                if reason is None and _fold_member(rel) \
                        in seen_casefold:
                    reason = "case-colliding name"
                if reason is None:
                    try:
                        st = full.lstat()
                    except OSError:
                        reason = "unreadable"
                    else:
                        import stat as _stat
                        if full.is_symlink():
                            reason = "symlink"
                        elif not _stat.S_ISREG(st.st_mode):
                            reason = "not a regular file"
                        elif st.st_nlink > 1:
                            reason = "hardlinked file"
                if reason:
                    excluded.append({"path": rel, "reason": reason})
                    continue
                source = full
                if full.suffix.lower() in (
                        ".db", ".sqlite", ".sqlite3"):
                    snap = _sqlite_snapshot(full, scratch)
                    if snap is not None:
                        source = snap
                # Pre-scan: one credential-carrying file is
                # excluded and reported, not fatal.
                scanner = _SecretScanner()
                size = 0
                try:
                    with open(source, "rb") as fh:
                        while chunk := fh.read(262144):
                            size += len(chunk)
                            if scanner.feed(chunk):
                                break
                except OSError:
                    excluded.append({"path": rel,
                                     "reason": "unreadable"})
                    continue
                if scanner.hit:
                    excluded.append(
                        {"path": rel,
                         "reason": "contents carry a credential "
                                   "value"})
                    continue
                if len(candidates) + 1 > MAX_BACKUP_FILES:
                    raise ValueError(
                        f"profile has more than {MAX_BACKUP_FILES} "
                        "files; backup refused")
                total += size
                if total > MAX_BACKUP_BYTES:
                    raise ValueError(
                        "profile backup exceeds "
                        f"{MAX_BACKUP_BYTES} bytes; refused")
                seen_casefold.add(_fold_member(rel))
                candidates.append((rel, source, None))

        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            # Wrong-type destination parent (a file where
            # the folder belongs, prod20-a) is a refused
            # backup with a reason, not a raw errno; the
            # user's file is never quarantined to make
            # room for an archive they chose the path of.
            raise ValueError(
                "backup destination folder is not usable "
                f"({exc_note(exc)}); backup refused") from exc
        fd, tmp_name = tempfile.mkstemp(
            prefix=".jarvis-backup-", suffix=".tmp",
            dir=dest.parent)
        os.close(fd)
        tmp = Path(tmp_name)
        entries = []
        try:
            with zipfile.ZipFile(
                    tmp, "w", zipfile.ZIP_DEFLATED) as zf:
                for rel, source, data in sorted(candidates):
                    digest = hashlib.sha256()
                    scanner = _SecretScanner()
                    size = 0
                    info = zipfile.ZipInfo(rel)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o100600 << 16
                    with zf.open(info, "w") as out:
                        chunks = [data] if data is not None else None
                        if chunks is None:
                            fh = open(source, "rb")
                            chunks = iter(
                                lambda: fh.read(262144), b"")
                        try:
                            for chunk in chunks:
                                # Gate: bytes are re-scanned as
                                # written; a file that changed
                                # since the pre-scan aborts the
                                # whole backup, dest untouched.
                                if rel != "profile.toml" and \
                                        scanner.feed(chunk):
                                    raise ValueError(
                                        "secret scan gate: "
                                        f"{rel} carries a "
                                        "credential value; "
                                        "backup aborted")
                                digest.update(chunk)
                                size += len(chunk)
                                out.write(chunk)
                        finally:
                            if data is None:
                                fh.close()
                    entries.append({"path": rel, "size": size,
                                    "sha256": digest.hexdigest()})
                manifest = {
                    "format": BACKUP_FORMAT,
                    "version": BACKUP_VERSION,
                    "created_at": datetime.now(
                        timezone.utc).isoformat(),
                    "profile_name": profile_name,
                    "files": entries,
                    "excluded": excluded,
                }
                import json as _json
                zf.writestr(MANIFEST_NAME,
                            _json.dumps(manifest, indent=1))
            # "r+b", not "rb": fsync on a read-only fd is
            # EBADF on Windows (_commit needs write access),
            # which killed every backup there (run2 cluster
            # A); POSIX accepts either.
            with open(tmp, "r+b") as fh:
                os.fsync(fh.fileno())
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            if overwrite:
                from friday.atomic_io import replace_atomic
                replace_atomic(tmp, dest)
            else:
                # Exactly once without overwrite
                # (prod20-a): check-then-replace let two
                # concurrent backups both pass the exists
                # check and the later silently overwrite
                # the earlier archive. A hardlink claim is
                # atomic no-clobber on the same folder;
                # the loser refuses with the archive the
                # winner landed untouched.
                try:
                    os.link(tmp, dest)
                except FileExistsError:
                    raise FileExistsError(
                        f"backup already exists: {dest}")
                tmp.unlink(missing_ok=True)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    return {"dest": str(dest), "profile_name": profile_name,
            "files": len(entries),
            "bytes": sum(e["size"] for e in entries),
            "excluded": excluded, "warnings": warnings}


def restore_profile(archive, profiles_root, *,
                    on_collision: str = "refuse") -> dict:
    """Restore a backup archive as a NEW profile folder.

    Never overwrites a live profile: an identity/folder
    collision refuses (default) or, with
    ``on_collision="rename"``, lands in ``<slug>-restored``
    (then ``-2``, ...). The archive is fully validated before
    anything lands: format/version, manifest hashes, member
    names (traversal/absolute/drive/ADS/reserved/symlink),
    secret-named or runtime members, credential values in
    contents, and file/byte quotas. Extraction happens in a
    staging folder inside the root and is renamed into place
    only when complete, so a refused/corrupt archive leaves
    no partial profile. The restored ``profile.toml`` passes
    through the same authority stripping as profile import
    (standing rules, limitless preset, mic opt-in and consent
    settings never survive), and the active-profile pointer
    is never touched.
    """
    import hashlib
    import json
    import os
    import shutil
    import uuid
    import zipfile

    if on_collision not in ("refuse", "rename"):
        raise ValueError(
            'on_collision must be "refuse" or "rename"')
    archive = Path(archive)
    root = Path(profiles_root)
    if archive.is_symlink() or not archive.is_file():
        raise ValueError("backup archive does not exist")
    if root.exists() and not root.is_dir():
        raise ValueError("profiles root is not a folder")
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(
            "profiles root is not usable "
            f"({exc_note(exc)}); restore refused") from exc

    try:
        zf = zipfile.ZipFile(archive)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(
            f"not a readable backup archive ({exc_note(exc)})"
        ) from exc
    with zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        if len(names) != len(set(names)):
            raise ValueError("archive has duplicate members; "
                             "refusing")
        if MANIFEST_NAME not in names:
            raise ValueError("archive has no backup manifest; "
                             "refusing")
        manifest_info = zf.getinfo(MANIFEST_NAME)
        if manifest_info.file_size > _MAX_MANIFEST_BYTES:
            raise ValueError("backup manifest too large; refusing")
        def _no_dupes(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    # Last-key-wins would hide a second
                    # identity/file-list claim.
                    raise ValueError(
                        "duplicate JSON key in manifest")
                obj[key] = value
            return obj
        try:
            manifest = json.loads(
                zf.read(MANIFEST_NAME),
                object_pairs_hook=_no_dupes)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(
                f"backup manifest unreadable ({exc_note(exc)})"
            ) from exc
        if not isinstance(manifest, dict) or \
                manifest.get("format") != BACKUP_FORMAT:
            raise ValueError("not a JARVIS profile backup "
                             "(format mismatch); refusing")
        version = manifest.get("version")
        if not isinstance(version, int) or isinstance(version, bool) \
                or version < 1 or version > BACKUP_VERSION:
            raise ValueError(
                f"unsupported backup version {version!r}; "
                f"this build reads up to v{BACKUP_VERSION}")
        entries = manifest.get("files")
        if not isinstance(entries, list) or \
                len(entries) > MAX_BACKUP_FILES:
            raise ValueError("backup manifest file list invalid "
                             "or over quota; refusing")
        declared = {}
        declared_total = 0
        for entry in entries:
            if not isinstance(entry, dict) or \
                    not isinstance(entry.get("path"), str) or \
                    not isinstance(entry.get("size"), int) or \
                    isinstance(entry.get("size"), bool) or \
                    entry["size"] < 0 or \
                    not isinstance(entry.get("sha256"), str) or \
                    not re.fullmatch(r"[0-9a-f]{64}",
                                     entry["sha256"]):
                raise ValueError("backup manifest entry invalid; "
                                 "refusing")
            if entry["path"] in declared:
                raise ValueError("backup manifest lists a file "
                                 "twice; refusing")
            declared[entry["path"]] = entry
            declared_total += entry["size"]
        if declared_total > MAX_BACKUP_BYTES:
            raise ValueError("backup exceeds byte quota; refusing")
        members = {}
        for info in infos:
            name = info.filename
            if name == MANIFEST_NAME:
                continue
            if name.endswith("/"):
                if _unsafe_member_name(name[:-1]) or \
                        _member_exclusion(name[:-1]):
                    raise ValueError(
                        f"unsafe directory member {name!r}; "
                        "refusing")
                continue
            reason = _unsafe_member_name(name) \
                or _member_exclusion(name)
            if reason:
                raise ValueError(
                    f"archive member {name!r} refused: {reason}")
            if "\\" in name:
                raise ValueError(
                    f"archive member {name!r} refused: "
                    "backslash path")
            if info.flag_bits & 0x1:
                raise ValueError("archive member is encrypted; "
                                 "refusing")
            # A symlink/device mode is refused whatever
            # create_system claims: a crafted archive set
            # it to 0 to dodge the Unix-only check.
            import stat as _stat
            mode = info.external_attr >> 16
            if _stat.S_IFMT(mode) and not _stat.S_ISREG(mode):
                raise ValueError(
                    f"archive member {name!r} is not a "
                    "regular file (link/device); refusing")
            members[name] = info
        folded = [_fold_member(n) for n in members]
        if len(folded) != len(set(folded)):
            raise ValueError(
                "archive has case-colliding members; refusing")
        if set(members) != set(declared):
            raise ValueError(
                "archive members do not match its manifest; "
                "refusing (tampered or corrupt)")
        if "profile.toml" not in members:
            raise ValueError("archive has no profile.toml "
                             "identity; refusing")
        for name, info in members.items():
            if info.file_size != declared[name]["size"]:
                raise ValueError(
                    f"archive member {name!r} size does not "
                    "match manifest; refusing")

        staging = root / f".jarvis-restore-{uuid.uuid4().hex[:12]}"
        staged_profile = staging / "profile"
        try:
            staged_profile.mkdir(parents=True)
            try:
                os.chmod(staging, 0o700)
            except OSError:
                pass
            written_total = 0
            for name in sorted(members):
                target = staged_profile.joinpath(
                    *PurePosixPath(name).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                scanner = _SecretScanner()
                size = 0
                try:
                    src = zf.open(members[name])
                except Exception as exc:  # noqa: BLE001
                    raise ValueError(
                        f"archive member {name!r} unreadable "
                        f"({exc_note(exc)}); refusing") from exc
                with src, open(target, "wb") as out:
                    while chunk := src.read(262144):
                        size += len(chunk)
                        written_total += len(chunk)
                        if written_total > MAX_BACKUP_BYTES or \
                                size > declared[name]["size"]:
                            raise ValueError(
                                "archive expands past its "
                                "declared size/quota; refusing")
                        if name != "profile.toml" and \
                                scanner.feed(chunk):
                            raise ValueError(
                                f"archive member {name!r} "
                                "carries a credential value; "
                                "refusing")
                        digest.update(chunk)
                        out.write(chunk)
                if size != declared[name]["size"] or \
                        digest.hexdigest() != \
                        declared[name]["sha256"]:
                    raise ValueError(
                        f"archive member {name!r} fails its "
                        "manifest hash; refusing (tampered "
                        "or corrupt)")
                try:
                    os.chmod(target, 0o600)
                except OSError:
                    pass

            # Authority stripping identical to profile import:
            # import into a throwaway store and keep its
            # sanitised profile.toml + identity.
            from friday.profile.model import slugify
            from friday.profile.store import ProfileStore
            probe = ProfileStore(staging / "import-probe")
            try:
                profile = probe.import_profile(
                    staged_profile / "profile.toml")
            except Exception as exc:  # noqa: BLE001
                raise ValueError(
                    "archived profile.toml is not a valid "
                    f"profile ({exc_note(exc)}); refusing"
                ) from exc
            _manifest_name = manifest.get("profile_name")
            if not isinstance(_manifest_name, str) \
                    or not _manifest_name.strip() \
                    or _manifest_name != profile.user_name:
                # The manifest is the archive's identity
                # claim; a name that disagrees with the
                # profile inside is a tampered/corrupt
                # archive, not a rename.
                raise ValueError(
                    "backup manifest profile_name does not "
                    "match the archived profile; refusing")
            # A .db member that is not a readable SQLite
            # database is a corrupt/partial restore: landing
            # it would boot the restored profile onto torn
            # memory/brain state. Validate staged copies
            # before anything is renamed into place.
            for _name in sorted(members):
                if not _name.lower().endswith(
                        (".db", ".sqlite", ".sqlite3")):
                    continue
                _target = staged_profile.joinpath(
                    *PurePosixPath(_name).parts)
                with open(_target, "rb") as _fh:
                    _header = _fh.read(16)
                if _header != b"SQLite format 3\x00":
                    raise ValueError(
                        f"archive member {_name!r} is not a "
                        "SQLite database; refusing corrupt "
                        "restore")
                import sqlite3 as _sqlite3
                try:
                    _conn = _sqlite3.connect(
                        _target.resolve().as_uri()
                        + "?mode=ro", uri=True,
                        timeout=5.0)
                    try:
                        _check = _conn.execute(
                            "PRAGMA quick_check(1)").fetchone()
                    finally:
                        _conn.close()
                except Exception as exc:  # noqa: BLE001
                    raise ValueError(
                        f"archive member {_name!r} fails "
                        f"SQLite validation ({exc_note(exc)}); "
                        "refusing corrupt restore") from exc
                if not _check or _check[0] != "ok":
                    raise ValueError(
                        f"archive member {_name!r} fails "
                        "SQLite quick_check; refusing "
                        "corrupt restore")
            stripped = list(getattr(
                profile, "import_stripped", []) or [])
            sanitised = probe.profile_dir(
                profile.user_name) / "profile.toml"
            if not sanitised.is_file():
                # Slug-collision hashed folder inside probe.
                found = [p / "profile.toml" for p in
                         (staging / "import-probe").iterdir()
                         if (p / "profile.toml").is_file()]
                if len(found) != 1:
                    raise ValueError(
                        "could not sanitise archived profile; "
                        "refusing")
                sanitised = found[0]
            shutil.copyfile(
                sanitised, staged_profile / "profile.toml")

            slug = slugify(profile.user_name) or "profile"
            # Concurrent restores (prod20-a): candidate
            # selection and rename are not one atomic
            # claim, so two rename-mode restores picked
            # the same free folder and the loser refused
            # with a raw collision instead of landing in
            # the next restored folder. Retry selection
            # on a lost race; refuse mode keeps refusing.
            n = 0
            while True:
                if n == 0:
                    final = root / slug
                else:
                    final = root / (
                        f"{slug}-restored" if n == 1
                        else f"{slug}-restored-{n}")
                if final.exists() or final.is_symlink():
                    if on_collision == "refuse":
                        raise FileExistsError(
                            f"profile already exists: "
                            f"{slug}; restore never "
                            "overwrites a live profile "
                            "(use on_collision='rename')")
                    n += 1
                    if n > 100:
                        raise FileExistsError(
                            "too many restored profile "
                            f"folders for {slug}; refusing")
                    continue
                try:
                    os.rename(staged_profile, final)
                    break
                except OSError:
                    if not (final.exists()
                            or final.is_symlink()):
                        raise
                    if on_collision == "refuse":
                        raise FileExistsError(
                            f"profile already exists: "
                            f"{slug}; restore never "
                            "overwrites a live profile "
                            "(use on_collision='rename')")
                    n += 1
                    if n > 100:
                        raise FileExistsError(
                            "too many restored profile "
                            f"folders for {slug}; refusing")
        except FileExistsError as exc:
            if exc.errno is None:
                raise  # our collision refusal, not an FS error
            raise ValueError(
                f"backup archive could not be restored "
                f"({exc_note(exc)}); refusing") from exc
        except (OSError, RuntimeError,
                zipfile.BadZipFile) as exc:
            # CRC failure, dir/file member conflict, torn
            # archive: a refusal, never a partial profile
            # (staging is removed in finally).
            raise ValueError(
                f"backup archive could not be restored "
                f"({exc_note(exc)}); refusing") from exc
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return {"profile_name": profile.user_name,
            "folder": final.name,
            "files": len(members),
            "bytes": declared_total,
            "stripped_authority": stripped,
            "note": "active profile unchanged; switch to the "
                    "restored profile to use it"}


class HardeningController:
    """Kill switch + budgets + drill, one status surface."""

    def __init__(self, profile_dir: Path, kill=None,
                 drill_facts_fn=None) -> None:
        from friday.human import KillSwitch
        self.profile_dir = Path(profile_dir)
        self.kill = kill or KillSwitch()
        self.budgets = LatencyBudgets()
        # Live facts for the offline drill:
        # () -> {enabled, local_model, queue_available}. The
        # panel supplies real values; standalone defaults keep
        # the historical status shape.
        self.drill_facts_fn = drill_facts_fn
        self.last_drill: Optional[dict] = None
        self.last_drill_at: float = 0.0

    def drill_facts(self) -> dict:
        facts = {"enabled": True, "local_model": False,
                 "queue_available": True}
        if self.drill_facts_fn is not None:
            try:
                supplied = self.drill_facts_fn()
                if not isinstance(supplied, dict):
                    raise TypeError("drill facts not a dict")
                facts.update(supplied)
            except Exception as exc:
                # Unknown facts are not the optimistic
                # defaults (queue available etc.).
                facts.update({
                    "enabled": True, "local_model": False,
                    "queue_available": False,
                    "facts_error": type(exc).__name__})
        return facts

    def run_offline_drill(self) -> dict:
        """Run the drill now, unless the user turned it off
        (hardening.offline_drill_enabled)."""
        facts = self.drill_facts()
        if facts.get("facts_error"):
            return {"status": "unknown", "offline": None,
                    "checks": [],
                    "summary": "offline drill facts could "
                               "not be read "
                               f"({facts['facts_error']}); "
                               "readiness unknown, not ready"}
        if facts.get("enabled", True) is not True:
            return {"status": "disabled", "offline": None,
                    "checks": [],
                    "summary": "offline drill is off in "
                               "Settings (hardening."
                               "offline_drill_enabled)"}
        result = offline_drill(
            local_model=facts.get("local_model") is True,
            queue_available=facts.get("queue_available") is True)
        self.last_drill = result
        self.last_drill_at = time.time()
        return result

    def status_view(self) -> dict:
        import copy
        audit_path = self.profile_dir / "repair" / "repair-audit.jsonl"
        # Canonical strict reading: unknown kill state
        # (None/"false"/1/raising) fails closed as killed,
        # never "not killed".
        from friday.kill_control import kill_switch_blocked
        _killed = kill_switch_blocked(self.kill)
        return {
            "killed": _killed,
            # Copies: vars()/last_drill aliased live state, so
            # a status consumer could rewrite budgets/drill.
            "budgets": dict(vars(self.budgets)),
            # A broken symlink is a planted link, not "no
            # trail yet": exists() follows it to nothing and
            # reported a clean empty history.
            "audit": verify_audit_chain(audit_path)
            if os.path.lexists(audit_path) else
            {"ok": True, "entries": 0, "detail": "no audit trail yet"},
            # Disabled wins over a stale earlier result.
            "offline_drill": copy.deepcopy(
                self.run_offline_drill()
                if self.drill_facts().get(
                    "enabled", True) is not True
                else self.last_drill
                if self.last_drill is not None
                else self.run_offline_drill()),
            "offline_drill_at": self.last_drill_at or None,
        }

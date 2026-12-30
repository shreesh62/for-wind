"""JARVIS First-Run Setup Wizard.

Interactive configuration for new installations. Handles:
- Dependency validation
- .env creation from template
- Local panel key generation/prompting (provider keys go to
  the OS keychain via the panel, never into .env)
- Readiness check

Run: python packaging/first_run.py [--no-input]
Source-tree setup only. The frozen sidecar has no --setup
mode; installed builds onboard in the panel instead.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
_PLACEHOLDERS = {
    "", "change-me", "changeme", "change_me", "your-key-here",
    "your_key_here", "your-api-key", "your_api_key",
    "placeholder", "todo", "example", "example-key",
    "insert-key-here", "replace-me", "replace_me", "none",
    "null", "...", "xxx", "xxxx",
}


_WEAK_KEYS = {"password", "password123", "password123456",
              "smoke-test-key", "live-session-key", "letmein",
              "admin", "secret", "test", "testing"}


def _is_placeholder(value: str) -> bool:
    """Placeholder OR too weak to be a panel/provider key.

    A one-character or dictionary panel key is a 401 dead-end
    waiting to be guessed; setup replaces it with a generated
    key instead of reporting ready.
    """
    if not isinstance(value, str):
        return True
    text = value.strip().strip("\"'")
    if len(text) < 8 or text.lower() in _WEAK_KEYS:
        return True
    low = text.lower()
    if low in _PLACEHOLDERS:
        return True
    if (text.startswith("<") and text.endswith(">")) or \
            (text.startswith("${") and text.endswith("}")):
        return True
    if len(text) >= 3 and set(text) <= {"x", "X", "*", ".", "0"}:
        return True
    # Repeated / sequential / keyboard-walk keys are guessable
    # even at length >= 8.
    if len(set(text.lower())) <= 2:
        return True
    low_text = text.lower()
    if low_text in ("12345678", "123456789", "87654321",
                    "abcd1234", "qwerty123", "qwertyui",
                    "letmein123", "admin123", "welcome1"):
        return True
    if low_text.startswith("gsk_"):
        return True  # Groq is not a JARVIS provider (owner rule)
    # Sequential / keyboard-walk / dictionary+padding keys are
    # guessable at any length the wizard would accept.
    _core = low_text.strip("!@#$%^&*._-")
    if _core in ("1234567890", "0123456789", "0987654321",
                 "abcdefghij", "qwerty1234", "qwertyuiop",
                 "password123", "password1234", "letmein1234",
                 "admin12345", "welcome123", "iloveyou1"):
        return True
    if len(_core) >= 8 and (
            all(ord(b) - ord(a) == 1
                for a, b in zip(_core, _core[1:]))
            or all(ord(a) - ord(b) == 1
                   for a, b in zip(_core, _core[1:]))):
        return True
    # Repeated short patterns / keyboard walks / dates are
    # guessable at any length the wizard would accept.
    for _period in range(1, 6):
        _unit = _core[:_period]
        if _unit and len(_core) >= 8 and (
                _unit * (len(_core) // _period + 1)
        )[:len(_core)] == _core:
            return True
    if any(walk in _core for walk in (
            "asdfgh", "zxcvbn", "qwerty", "1q2w3e", "qazwsx",
            "abcd1234")):
        return True
    if len(_core) >= 8 and _core[:8].isdigit() and (
            _core[:2] in ("19", "20")):
        return True
    if len(_core) >= 10 and len(set(_core)) <= 3:
        return True
    for prefix in ("nvapi-", "sk-or-", "sk-"):
        if low_text.startswith(prefix):
            tail = text[len(prefix):].lower()
            return len(tail) < 16 or tail.startswith((
                "x", "*", ".", "your", "example", "placeholder",
                "insert", "replace", "change")) or \
                len(set(tail)) <= 3
    return False


def _python_supported(version_info, pointer_bits: int):
    """(supported, detail) for the interpreter running setup.

    3.12 64-bit is the tested install. Older than 3.11 and
    32-bit interpreters cannot run the pinned dependency set
    (no wheels for the Windows capture stack), so setup must
    refuse instead of reporting ready; other 64-bit versions
    proceed with the untested note stated plainly."""
    # Exact ints only: "3"/True are corrupt facts, not a
    # version setup may report ready from.
    if isinstance(pointer_bits, bool) or not isinstance(
            pointer_bits, int):
        return False, "Python architecture could not be determined"
    try:
        major, minor = version_info[0], version_info[1]
    except (TypeError, IndexError):
        return False, "Python version could not be determined"
    if isinstance(major, bool) or isinstance(minor, bool) \
            or not isinstance(major, int) \
            or not isinstance(minor, int):
        return False, "Python version could not be determined"
    if (major, minor) < (3, 11):
        return False, (f"Python {major}.{minor} too old; install "
                       "Python 3.12, then: py -3.12 -m venv "
                       ".venv312")
    if pointer_bits != 64:
        return False, (f"Python {major}.{minor} is "
                       f"{pointer_bits}-bit; JARVIS needs the "
                       "64-bit Python 3.12 install")
    if (major, minor) == (3, 12):
        return True, "Python 3.12"
    return True, (f"Python {major}.{minor} "
                  "(3.12 is the tested install)")


def _read_env_text(path: Path) -> str:
    """UTF-8 text of an env/template file, or OSError.

    A corrupt/binary .env is a setup state to report, not a
    UnicodeDecodeError traceback."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise OSError(
            f"{path} is not valid UTF-8 text ({exc}); fix or "
            "rename it, then run setup again") from exc


def check_dependencies() -> tuple[bool, list]:
    """Validate that required Python packages are importable."""
    required = [
        ("fastapi", "FastAPI web framework", "FastAPI"),
        ("uvicorn", "ASGI server", "run"),
        ("pydantic", "Data validation", "BaseModel"),
        ("httpx", "HTTP client (NVIDIA API)", "Client"),
        ("dotenv", "Environment config", "load_dotenv"),
    ]
    missing = []
    for module, desc, attr in required:
        try:
            imported = __import__(module)
            # A stub/shadow module that merely imports is
            # not the dependency: setup once reported ready
            # over an empty fastapi.py.
            if not callable(getattr(imported, attr, None)):
                missing.append(
                    (module, f"{desc} (no {attr}; broken or "
                             "shadowed install)"))
        except Exception as exc:  # broken install, not just absent
            missing.append((module, f"{desc} ({type(exc).__name__})"))
    return len(missing) == 0, missing


def check_optional() -> dict:
    """Check optional dependencies and report status."""
    status = {}
    optional = ["mss", "pytesseract", "pyautogui", "uiautomation"]
    for module in optional:
        try:
            __import__(module)
            status[module] = True
        except Exception:
            status[module] = False
    return status


def _restrict(path: Path) -> None:
    """Best-effort 0600 on .env (no-op where unsupported)."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _env_value(text: str, key: str) -> str:
    """Value of KEY in .env text (last wins, quotes stripped).

    Reads the file, never os.environ: a stale exported variable
    must not mask a blank/missing value in the file the daemon
    will actually load."""
    value = ""
    text = text.lstrip("\ufeff")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if stripped.startswith(("export ", "export\t")):
            stripped = stripped[len("export"):].lstrip()
        # KEY = value is valid dotenv; missing it here made
        # setup overwrite a real key with a generated one.
        name, sep, raw = stripped.partition("=")
        if not sep or name.strip() != key:
            continue
        value = raw.strip()
        if len(value) >= 2 and value[0] in "\"'":
            end = value.find(value[0], 1)
            if end > 0 and value[end + 1:].strip() not in (
                    "",) and not value[end + 1:].strip().startswith("#"):
                value = ""  # quoted value + junk is not a key
            elif end > 0:
                # Quoted value, optionally followed by a comment:
                # KEY="real" # note parses as real, not '"real" #'.
                value = value[1:end]
            elif " #" in value:
                value = value.split(" #", 1)[0].rstrip()
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
    return value


_FILE_ATTRIBUTE_REPARSE_POINT = 0x400

# Reparse tags that redirect path resolution to another
# object: symlink, mount point/junction, WSL symlink and
# app-exec link. Other reparse flavours (cloud-file
# placeholder, dedup, WOF/compression) do not redirect:
# a plain directory under OneDrive carries the reparse
# bit with a cloud tag and is still the folder named.
_LINK_REPARSE_TAGS = frozenset({
    0xA000000C,  # IO_REPARSE_TAG_SYMLINK
    0xA0000003,  # IO_REPARSE_TAG_MOUNT_POINT (junction)
    0xA000001D,  # IO_REPARSE_TAG_LX_SYMLINK (WSL)
    0x8000001B,  # IO_REPARSE_TAG_APPEXECLINK
})
# Known non-redirecting tags: cloud placeholders and
# storage optimisation. Unknown tags with the reparse
# bit still refuse (identity unproven).
_NONLINK_REPARSE_TAGS = frozenset({
    0x9000001A,  # IO_REPARSE_TAG_CLOUD
    0x9000101A, 0x9000201A, 0x9000301A,
    0x9000401A, 0x9000501A, 0x9000601A,
    0x9000701A, 0x9000801A, 0x9000901A,
    0x9000A01A, 0x9000B01A, 0x9000C01A,
    0x9000D01A, 0x9000E01A, 0x9000F01A,
    0x80000013,  # IO_REPARSE_TAG_DEDUP
    0x80000017,  # IO_REPARSE_TAG_WOF
    0x80000018,  # IO_REPARSE_TAG_WCI
})


def _is_link_or_reparse(path) -> bool:
    """True when path itself redirects elsewhere: a
    symlink, junction or other link-like reparse point.

    One lstat decides. Path.is_symlink()/isjunction()
    alone are not the verdict: isjunction reads only
    st_reparse_tag, so a plain directory whose tag field
    is stale/absent-but-reported (and every directory
    on some win32 reports) read as a junction and setup
    refused a normal folder (run52:
    FILE_ATTRIBUTE_DIRECTORY|ARCHIVE, no reparse bit).
    The reparse attribute is the gate: no reparse bit,
    no redirect, whatever the tag field says; reparse
    bit with a link-like or unknown tag refuses; a
    known non-redirecting tag (OneDrive cloud
    placeholder, dedup/WOF) is the named object itself.
    POSIX lstat has no attributes and the symlink mode
    carries there. A path that cannot be lstat'ed for a
    reason other than absence counts as refused: setup
    must not write through a path whose identity it
    could not establish, and must say so plainly instead
    of leaking a raw Errno to the user."""
    import stat as _stat
    try:
        result = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if _stat.S_ISLNK(getattr(result, "st_mode", 0)):
        return True
    attrs = getattr(result, "st_file_attributes", 0) or 0
    if not attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    tag = getattr(result, "st_reparse_tag", 0) or 0
    if tag in _NONLINK_REPARSE_TAGS:
        return False
    return True


def _has_link_ancestor(path: Path) -> bool:
    """True when any ancestor component of path is a
    symlink/junction/reparse point.

    Checking only the immediate parent let link/sub/.env
    write into real/sub through the grandparent link, so
    the whole chain is checked (the resolved production
    ROOT has no link components to trip over)."""
    return any(_is_link_or_reparse(parent)
               for parent in path.parents)


_has_symlink_ancestor = _has_link_ancestor


def _write_env(env_path: Path, text: str) -> None:
    """Atomic .env write (temp + replace), restricted after.

    A symlinked .env is never followed for writing: writing
    through a link could overwrite an unrelated file."""
    if _is_link_or_reparse(env_path) \
            or _has_link_ancestor(env_path):
        raise OSError(f"{env_path} is a symlink/junction; "
                      "refusing to write through it")
    if env_path.is_dir():
        raise OSError(
            f"{env_path} is a folder, not a file; rename that "
            "folder, then run setup again")
    # Unique temp created 0600: a fixed .env.tmp could be a
    # pre-planted symlink (write-through) or world-readable
    # while it holds the generated panel key.
    import tempfile
    env_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(env_path.parent), prefix=".env.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        _restrict(tmp)
        os.replace(tmp, env_path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    _restrict(env_path)


_TEMPLATE_KEYS = {
    "REMOTE_API_KEY", "FRIDAY_REQUIRE_REAL_CHROME",
    "FRIDAY_CHROME_PROFILE", "FRIDAY_CHROME_USER_DATA_DIR",
    "FRIDAY_SEARCH_ENGINE", "CHROME_REMOTE_DEBUG_PORT",
    "FRIDAY_DRY_RUN",
}


def _validate_template(text: str) -> None:
    """Template identity: only shipped keys, once each, no
    provider/secret values or shell substitution. A planted
    template must not seed .env with keys setup then trusts."""
    seen = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(("export ", "export\t")):
            stripped = stripped[len("export"):].lstrip()
        name, sep, raw = stripped.partition("=")
        name = name.strip()
        if not sep or name not in _TEMPLATE_KEYS:
            raise OSError(
                ".env.example names a key setup does not "
                f"ship ({name or stripped[:40]}); refusing "
                "to copy it into .env")
        if name in seen:
            raise OSError(
                f".env.example repeats {name}; refusing "
                "to copy an ambiguous template into .env")
        seen.add(name)
        value = raw.strip()
        # Template values are setup identity too: a planted
        # template must not seed dry-run, a non-real-Chrome
        # fallback, a bogus debug port or a foreign search
        # engine into the .env setup then trusts.
        _plain = value.strip("\"'").lower()
        if name == "FRIDAY_DRY_RUN" and _plain not in (
                "", "0", "false", "no", "off"):
            raise OSError(
                ".env.example enables FRIDAY_DRY_RUN; "
                "refusing to copy it into .env")
        if name == "FRIDAY_REQUIRE_REAL_CHROME" and \
                _plain not in ("", "1", "true", "yes", "on"):
            raise OSError(
                ".env.example disables the real-Chrome "
                "requirement; refusing to copy it into .env")
        if name == "CHROME_REMOTE_DEBUG_PORT" and value:
            try:
                _port = _parse_port(value.strip("\"'"))
            except ValueError:
                raise OSError(
                    ".env.example has a malformed "
                    "CHROME_REMOTE_DEBUG_PORT; refusing to "
                    "copy it into .env")
        if name == "FRIDAY_SEARCH_ENGINE" and _plain not in (
                "", "duckduckgo", "google", "bing"):
            raise OSError(
                ".env.example names an unknown search "
                "engine; refusing to copy it into .env")
        if "$(" in value or "`" in value or "${" in value:
            raise OSError(
                ".env.example contains shell substitution; "
                "refusing to copy it into .env")
        if name == "REMOTE_API_KEY" and value and \
                not _is_placeholder(value):
            raise OSError(
                ".env.example carries a real-looking panel "
                "key; refusing to copy it into .env")
        # Chrome profile identity: a profile is a plain
        # display/directory name, and a user-data override
        # is a plain absolute local path. Traversal, UNC
        # shares, drive-relative spellings and invisible
        # text point the browser lane at a profile the
        # reviewer never read.
        import unicodedata as _ud
        if any(_ud.category(c) == "Cf"
               or c in "\u034f\u180e" for c in value):
            raise OSError(
                ".env.example contains invisible text; "
                "refusing to copy it into .env")
        _unquoted = value.strip("\"'")
        if name == "FRIDAY_CHROME_PROFILE" and _unquoted and (
                "/" in _unquoted or "\\" in _unquoted
                or _unquoted in (".", "..")
                or len(_unquoted) > 200):
            raise OSError(
                ".env.example names a Chrome profile path, "
                "not a plain profile; refusing to copy it")
        if name == "FRIDAY_CHROME_USER_DATA_DIR" \
                and _unquoted:
            import re as _re
            if _unquoted.startswith(("\\\\", "//")) or not (
                    _re.match(r"^[A-Za-z]:[\\/]", _unquoted)
                    or _unquoted.startswith("/")) \
                    or ".." in _re.split(
                        r"[/\\]+", _unquoted):
                raise OSError(
                    ".env.example Chrome user-data dir is "
                    "not a plain absolute local path; "
                    "refusing to copy it")



def _env_lock(env_path: Path):
    """Cross-process setup lock for one .env file.

    Two setup runs at once (installer + manual wizard, or
    a double-clicked shortcut) each saw the placeholder,
    generated a different panel key, and the later write
    silently invalidated the key the first run had just
    told the user to use; concurrent _set_env_value calls
    likewise erased each other's lines (prod7-a). The
    read-check-write cycle serialises on the same
    interprocess lock as the runtime state files. If the
    package is unavailable (standalone copy), setup
    proceeds unlocked with a warning rather than bricking.
    """
    # Validate before the lock file exists: acquiring the
    # lock creates .env.lock beside .env, so locking first
    # and refusing second still wrote into the real folder
    # behind a symlinked setup path (crazy200). Callers
    # preflight their own refusals too; this guard keeps
    # any present or future caller from creating the lock
    # through a link.
    if _is_link_or_reparse(env_path) \
            or _has_link_ancestor(env_path):
        raise OSError(f"{env_path} is a symlink/junction; "
                      "refusing to create the setup lock "
                      "through it")
    # The lock leaf itself (prod9-d): a pre-planted
    # .env.lock symlink/junction/reparse point, or a
    # folder/FIFO wearing that name, is not a lock setup
    # may open -- the interprocess lock checks is_symlink
    # only, which misses a junction/reparse leaf exactly
    # as it missed junction parents before run51.  Refuse
    # cleanly here, before any lock byte is written
    # through it; a regular existing lock file is the
    # normal settled state and proceeds.
    lock_path = env_path.with_name(env_path.name + ".lock")
    if _is_link_or_reparse(lock_path) or (
            lock_path.exists()
            and not lock_path.is_file()):
        raise OSError(
            f"{lock_path} is a symlink/junction or not a "
            "regular file; refusing to lock through it -- "
            "remove it, then run setup again")
    import contextlib
    try:
        try:
            from friday.atomic_io import interprocess_lock
        except ImportError:
            project = Path(__file__).resolve().parent.parent
            if str(project) not in sys.path:
                sys.path.insert(0, str(project))
            from friday.atomic_io import interprocess_lock
        return interprocess_lock(env_path)
    except Exception:  # noqa: BLE001 - setup must not brick
        print("[⚠] setup lock unavailable; if another setup "
              "is running, let it finish first")
        return contextlib.nullcontext()


def _validate_ensure_env():
    """Refusal / no-op half of ensure_env, lock-free.

    Returns the .env path when setup is already settled
    (existing or symlinked .env: nothing to create, so no
    lock is taken and no .env.lock appears), or None when
    .env still has to be created under the lock. Raises
    the same OSError the locked path would, but before any
    lock file is created: locking first left .env.lock in
    the real folder behind a symlinked ROOT even though
    setup then refused (crazy200). Run again under the
    lock, because the folder can change between the
    preflight and lock acquisition."""
    env_path = ROOT / ".env"
    example_path = ROOT / ".env.example"
    if _is_link_or_reparse(ROOT) \
            or _has_link_ancestor(ROOT):
        raise OSError(
            "setup folder is a symlink/junction; refusing "
            "to write .env through it")

    if _is_link_or_reparse(example_path):
        # A planted template link is a setup integrity failure
        # even when .env already exists: the next fresh setup
        # would copy whatever it points at into .env.
        raise OSError(
            ".env.example is a symlink/junction; refusing "
            "to copy it "
            "into .env")
    if _is_link_or_reparse(env_path):
        print(f"[⚠] .env is a symlink/junction at "
              f"{env_path}; leaving "
              "it untouched")
        return env_path
    if env_path.is_dir():
        raise OSError(
            f"{env_path} is a folder, not a file; rename that "
            "folder, then run setup again")
    if env_path.exists():
        if not env_path.is_file():
            raise OSError(
                f"{env_path} is not a regular file; replace "
                "it with a real file, then run setup again")
        print(f"[✓] .env exists at {env_path}")
        _restrict(env_path)
        return env_path

    if example_path.exists():
        if not example_path.is_file():
            raise OSError(
                ".env.example is not a regular file; "
                "refusing to copy it into .env")
        if example_path.stat().st_size > 1_000_000:
            raise OSError(".env.example is implausibly large")
        # Template identity is settled before the lock too:
        # a refused template must leave the folder exactly
        # as it was, .env.lock included.
        _validate_template(_read_env_text(example_path))
    return None


def ensure_env() -> Path:
    """Create .env from .env.example if it doesn't exist."""
    settled = _validate_ensure_env()
    if settled is not None:
        return settled
    with _env_lock(ROOT / ".env"):
        return _ensure_env_locked()


def _ensure_env_locked() -> Path:
    settled = _validate_ensure_env()
    if settled is not None:
        return settled
    env_path = ROOT / ".env"
    example_path = ROOT / ".env.example"
    if example_path.exists():
        if _is_link_or_reparse(example_path) \
                or not example_path.is_file():
            raise OSError(
                ".env.example is a symlink/junction or not "
                "a regular "
                "file; refusing to copy it into .env")
        if example_path.stat().st_size > 1_000_000:
            raise OSError(".env.example is implausibly large")
        _template = _read_env_text(example_path)
        _validate_template(_template)
        _write_env(env_path, _template)
        print("[✓] Created .env from template")
    else:
        _write_env(env_path,
                   "# JARVIS Configuration\nREMOTE_API_KEY=\n")
        print("[✓] Created minimal .env")
    return env_path


def _set_env_value(env_path: Path, key: str, value: str) -> None:
    import re as _re
    if not isinstance(key, str) or not _re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError(f"invalid env key {key!r}")
    if not isinstance(value, str) or any(
            c in value for c in "\r\n\x00") or value != value.strip() \
            or any(c.isspace() for c in value) \
            or any(c in value for c in
                   "\u200b\u200c\u200d\u200e\u200f\ufeff;|") \
            or value[:1] in ("#", '"', "'", "$") or "#" in value \
            or "${" in value or "`" in value:
        # Such a value parses back as a different (or empty)
        # value in dotenv; refuse instead of writing a key the
        # daemon will never read back.
        raise ValueError("env value must be single-line text "
                         "that round-trips through dotenv")
    # Path identity before lock creation, same rule as
    # ensure_env: a refused target (symlink chain, folder,
    # missing, non-regular, non-UTF-8) must not gain a
    # .env.lock on its way to the refusal.
    _validate_env_file(env_path)
    with _env_lock(env_path):
        _set_env_value_locked(env_path, key, value)


def _validate_env_file(env_path: Path) -> None:
    """Existing-.env identity, checked before any lock.

    Re-run under the lock: the file can be swapped between
    preflight and lock acquisition."""
    if _is_link_or_reparse(env_path) \
            or _has_link_ancestor(env_path):
        raise OSError(f"{env_path} is a symlink/junction; "
                      "refusing to write through it")
    if env_path.is_dir():
        raise OSError(
            f"{env_path} is a folder, not a file; rename that "
            "folder, then run setup again")
    if not env_path.exists():
        raise FileNotFoundError(
            f"{env_path} does not exist; run setup again")
    if not env_path.is_file():
        raise OSError(
            f"{env_path} is not a regular file; replace it "
            "with a real file, then run setup again")
    _read_env_text(env_path)


def _env_path_refused(env_path: Path) -> bool:
    """Symlink (file or any ancestor) or not a regular file:
    setup never reads, locks or writes through such a path."""
    return _is_link_or_reparse(env_path) \
        or _has_link_ancestor(env_path) \
        or not env_path.is_file()


def _set_env_value_locked(env_path: Path, key: str,
                          value: str) -> None:
    _validate_env_file(env_path)
    lines = _read_env_text(env_path).lstrip(
        "\ufeff").splitlines()

    def _is_key_line(line: str) -> bool:
        stripped = line.strip()
        if stripped.startswith("#"):
            return False
        if stripped.startswith(("export ", "export\t")):
            stripped = stripped[len("export"):].lstrip()
        name, sep, _raw = stripped.partition("=")
        return bool(sep) and name.strip() == key

    lines = [line for line in lines if not _is_key_line(line)]
    lines.append(f"{key}={value}")
    _write_env(env_path, "\n".join(lines) + "\n")


def prompt_keys(env_path: Path, interactive: bool = True) -> bool:
    """Ensure a real local panel key exists in .env.

    Returns True when REMOTE_API_KEY is set to a non-placeholder
    value in the file afterwards. Provider keys are NOT
    collected here and never written to .env: paste them once
    in the panel (Settings -> Model providers) where they go
    to the OS keychain."""
    if type(interactive) is not bool:
        raise TypeError("interactive must be a bool")
    if _env_path_refused(env_path):
        # Never read (or report ready from) a symlinked .env:
        # ensure_env leaves it untouched for the owner to fix.
        print("[!] .env is a symlink/junction or not a "
              "regular file; "
              "replace it with a real file, then run setup again")
        return False
    if env_path.stat().st_size > 1_000_000:
        print("[!] .env is implausibly large; refusing to parse it")
        return False
    try:
        text = _read_env_text(env_path)
    except OSError as exc:
        print(f"[!] {exc}")
        return False
    current = _env_value(text, "REMOTE_API_KEY")
    if current and not _is_placeholder(current) and (
            len(current) > 512 or any(
            c.isspace() or c in "#\"'`" for c in current)):
        # A key the panel/bridge cannot accept (oversized or
        # whitespace-bearing) is not a ready key, and silently
        # rotating a key the owner set would break their panel
        # sign-in: report not-ready, leave the file untouched.
        print("[!] Existing REMOTE_API_KEY cannot be accepted "
              "by the panel (oversized/whitespace); replace it, "
              "then run setup again")
        return False
    if not _is_placeholder(current):
        print("[i] Model keys: paste a free NVIDIA/OpenRouter "
              "key in the panel, Settings -> Model providers, "
              "then Test.")
        return True

    value = ""
    generated = False
    if interactive:
        import getpass
        try:
            value = getpass.getpass(
                "Set a panel API key (REMOTE_API_KEY, hidden; "
                "blank = generate one): ").strip()
        except (EOFError, KeyboardInterrupt):
            value = ""  # no tty: generate, never dead-end
    if not value or len(value) > 512 or _is_placeholder(value) \
            or value[:1] in ("#", '"', "'", "$") or any(
            c.isspace() or c in "#\"'`" for c in value):
        # A typed key with spaces/# would parse back as a
        # different value in dotenv; generate instead of
        # writing a key the panel will never accept.
        if value and not _is_placeholder(value):
            print("[i] That key has spaces or symbols .env "
                  "cannot store safely; generating one instead")
        import secrets as _secrets
        value = _secrets.token_urlsafe(32)
        generated = True
    # Re-validate before lock creation: the path may have
    # been swapped for a symlink while prompting, and the
    # lock file must not land in the real folder behind it.
    if _env_path_refused(env_path):
        print("[!] .env is a symlink/junction or not a "
              "regular file; "
              "replace it with a real file, then run setup again")
        return False
    with _env_lock(env_path):
        if _env_path_refused(env_path):
            print("[!] .env is a symlink/junction or not a "
                  "regular "
                  "file; replace it with a real file, then "
                  "run setup again")
            return False
        try:
            if env_path.stat().st_size > 1_000_000:
                print("[!] .env is implausibly large; "
                      "refusing to parse it")
                return False
        except OSError:
            return False
        # A concurrent setup may have set a real key while
        # this one prompted/generated: keep theirs, never
        # rotate a key another run just handed the user.
        try:
            now_text = _read_env_text(env_path)
        except OSError as exc:
            print(f"[!] {exc}")
            return False
        now_current = _env_value(now_text, "REMOTE_API_KEY")
        if not _is_placeholder(now_current):
            if len(now_current) > 512 or any(
                    c.isspace() or c in "#\"'`" for c in now_current):
                print("[!] Existing REMOTE_API_KEY cannot be "
                      "accepted by the panel (oversized/"
                      "whitespace); replace it, then run "
                      "setup again")
                return False
            print("[✓] REMOTE_API_KEY already set by another "
                  "setup run; keeping it")
            return True
        _set_env_value(env_path, "REMOTE_API_KEY", value)
        if generated:
            print("[✓] Generated REMOTE_API_KEY in .env "
                  "(panel auth box)")
    print("[i] Model keys: paste a free NVIDIA/OpenRouter key "
          "in the panel, Settings -> Model providers, then Test.")
    if _env_path_refused(env_path):
        return False
    return not _is_placeholder(_env_value(
        _read_env_text(env_path), "REMOTE_API_KEY"))


def test_connectivity() -> dict:
    """Report provider keys visible in ROOT/.env.

    Honest scope: this does not call any provider. The normal
    path is a panel keychain key, which this check cannot see,
    so any_provider=False only means "no key in .env", and a
    placeholder value never counts as configured. Reads
    ROOT/.env, not whatever .env is in the caller's cwd."""
    env_path = ROOT / ".env"
    text = ""
    if not _env_path_refused(env_path) \
            and env_path.stat().st_size <= 1_000_000:
        try:
            text = _read_env_text(env_path)
        except OSError:
            text = ""   # corrupt .env: no key is visible
    def _configured(key):
        value = _env_value(text, key)
        return (not _is_placeholder(value)
                and len(value) <= 512
                and not any(c.isspace() or c in "#\"'`"
                            for c in value))
    nvidia = _configured("NVIDIA_API_KEY")
    openrouter = _configured("OPENROUTER_API_KEY")
    return {"nvidia_configured": nvidia,
            "openrouter_configured": openrouter,
            "any_provider": nvidia or openrouter}


def _parse_port(raw: str) -> int:
    """Strict JARVIS_PORT: decimal digits only, 1..65535.

    int() alone accepts '+8801', '88_01' and surrounding space,
    none of which the daemon's own parser should be assumed to
    read the same way.
    """
    if raw == "":
        return 8801
    if not isinstance(raw, str) or not raw.isascii() \
            or not raw.isdigit() \
            or (len(raw) > 1 and raw.startswith("0")):
        # Leading zeros read as octal to some parsers:
        # "08801" is not the plain port the daemon binds.
        raise ValueError(f"invalid port {raw!r}")
    port = int(raw)
    if not 1 <= port <= 65535:
        raise ValueError(f"port out of range {raw!r}")
    return port


def run_wizard(interactive: bool = True) -> bool:
    """Run the full first-run wizard. Returns True if ready."""
    if type(interactive) is not bool:
        raise TypeError("interactive must be a bool")
    def _dry(name):
        return (os.environ.get(name) or "").strip(
            " \t\r\n\f\v\ufeff\u200b\u200c\u200d"
        ).lower() in ("1", "true", "yes", "on")
    if _dry("FRIDAY_DRY_RUN") or _dry("JARVIS_DRY_RUN"):
        print("[abort] FRIDAY_DRY_RUN=1: setup writes .env and "
              "probes ports; refusing under dry-run")
        return False
    print("=" * 55)
    print("  JARVIS First-Run Setup")
    print("=" * 55)
    print()

    # 0. Python version/architecture (3.14 wheels missing for
    # some pins; 3.12 64-bit is the supported install).
    import struct as _struct
    _supported, _detail = _python_supported(
        sys.version_info, _struct.calcsize("P") * 8)
    if not _supported:
        print(f"[✗] {_detail}")
        return False
    print(f"[✓] {_detail}")
    # 1. Dependencies
    ok, missing = check_dependencies()
    if not ok:
        print("[✗] Missing required dependencies:")
        for mod, desc in missing:
            print(f"    - {mod} ({desc})")
        print("\nInstall with (quote paths with spaces):\n"
              "    pip install -c constraints.txt "
              "-r requirements.txt -r requirements-windows.txt")
        return False
    print("[✓] Required dependencies present")

    # 2. Optional
    optional = check_optional()
    print("\nOptional capabilities:")
    cap_map = {
        "mss": "Fast screen capture",
        "pytesseract": "OCR text extraction",
        "pyautogui": "Desktop automation",
        "uiautomation": "Windows UI Automation",
    }
    for mod, available in optional.items():
        mark = "✓" if available else "○"
        print(f"  [{mark}] {cap_map.get(mod, mod)}")

    # 3. Env + local panel key (ready requires a real key in
    # the file, or the panel is a 401 dead-end)
    print()
    try:
        env_path = ensure_env()
        key_ok = prompt_keys(env_path, interactive=interactive)
    except OSError as exc:
        print(f"[✗] Could not write .env: {exc}")
        return False
    if not key_ok:
        print("[✗] REMOTE_API_KEY still not set in .env")
        return False

    # 4. Provider key visibility (keychain keys are invisible
    # here by design; absence is a next step, not a failure)
    print()
    conn = test_connectivity()
    if conn["any_provider"]:
        _names = [name for name, key in (
            ("NVIDIA NIM", "nvidia_configured"),
            ("OpenRouter", "openrouter_configured"))
            if conn.get(key)]
        print("[✓] Model providers configured: "
              + ", ".join(_names))
    else:
        print("[i] Paste a free model key in the panel after start.")

    # 4b. Port + Chrome (clear next steps, never Chromium).
    # Probe the port the daemon will actually use.
    raw_port = os.getenv("JARVIS_PORT", "")
    try:
        port = _parse_port(raw_port)
    except ValueError:
        # Never echo the value: a secret pasted into the
        # wrong variable must not land in setup logs.
        print("[✗] JARVIS_PORT is not a valid port "
              "(1-65535); unset it or set a port number")
        return False
    import socket as _socket
    _probe = _socket.socket()
    if sys.platform != "win32":
        # Same bind semantics as the server probe/uvicorn:
        # TIME_WAIT from a just-stopped JARVIS is not "port
        # in use" (POSIX reuse still refuses a live
        # listener). Windows reuse can shadow a live bind,
        # so the strict probe stays there.
        _probe.setsockopt(_socket.SOL_SOCKET,
                          _socket.SO_REUSEADDR, 1)
    port_free = False
    try:
        _probe.bind(("127.0.0.1", port))
        port_free = True
        print(f"[✓] Port {port} free")
    except OSError:
        nxt = (f" or start with JARVIS_PORT={port + 1}"
               if port < 65535 else "")
        print(f"[⚠] Port {port} in use: JARVIS may already be "
              f"running (open http://127.0.0.1:{port}/panel){nxt}")
    finally:
        _probe.close()
    added_path = str(ROOT) not in sys.path
    try:
        if added_path:
            sys.path.insert(0, str(ROOT))
        from friday.actions.chrome_profiles import (
            find_chrome_executable)
        chrome_found = bool(find_chrome_executable())
        print("[✓] Real Google Chrome found"
              if chrome_found else
              "[✗] Google Chrome not found: install Chrome "
              "and open it once; JARVIS never uses Chromium")
    except Exception:
        chrome_found = False
        print("[✗] Chrome check could not run; install/open "
              "Google Chrome, then run setup again")
    finally:
        if added_path and str(ROOT) in sys.path:
            sys.path.remove(str(ROOT))
    # 5. Ready
    print()
    print("=" * 55)
    # Ready to start = dependencies present + panel key in
    # .env. A model key is pasted in the panel after start
    # (keychain), so its absence here is a next step, not a
    # setup failure.
    ready = bool(ok and key_ok and chrome_found and port_free)
    if ready:
        print("  Setup complete. Start JARVIS with:")
        print("    python start_jarvis.py")
        print(f"  Panel: http://127.0.0.1:{port}/panel")
        print("  Then: wizard -> paste free key -> Test -> "
              "say 'setup status'")
    else:
        print("  Setup incomplete. Address the [✗] items "
              "above, then run this again. Re-running setup "
              "keeps your existing key and profile.")
    print("=" * 55)
    return ready


if __name__ == "__main__":
    unknown = [a for a in sys.argv[1:] if a != "--no-input"]
    if unknown:
        # Never echo the values (prod4-a): a secret pasted
        # on the command line must not land in setup logs.
        print("usage: first_run.py [--no-input] "
              "(unknown argument(s))")
        sys.exit(2)
    interactive = "--no-input" not in sys.argv
    success = run_wizard(interactive=interactive)
    sys.exit(0 if success else 1)

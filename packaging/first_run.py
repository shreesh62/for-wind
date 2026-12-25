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
        if text.startswith(prefix):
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
    try:
        major, minor = int(version_info[0]), int(version_info[1])
    except (TypeError, ValueError, IndexError):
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
        ("fastapi", "FastAPI web framework"),
        ("uvicorn", "ASGI server"),
        ("pydantic", "Data validation"),
        ("httpx", "HTTP client (NVIDIA API)"),
        ("dotenv", "Environment config"),
    ]
    missing = []
    for module, desc in required:
        try:
            __import__(module)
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
        if stripped.startswith("export "):
            stripped = stripped[len("export "):].lstrip()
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


def _write_env(env_path: Path, text: str) -> None:
    """Atomic .env write (temp + replace), restricted after.

    A symlinked .env is never followed for writing: writing
    through a link could overwrite an unrelated file."""
    if env_path.is_symlink():
        raise OSError(f"{env_path} is a symlink; refusing to "
                      "write through it")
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


def ensure_env() -> Path:
    """Create .env from .env.example if it doesn't exist."""
    env_path = ROOT / ".env"
    example_path = ROOT / ".env.example"

    if example_path.is_symlink():
        # A planted template link is a setup integrity failure
        # even when .env already exists: the next fresh setup
        # would copy whatever it points at into .env.
        raise OSError(
            ".env.example is a symlink; refusing to copy it "
            "into .env")
    if env_path.is_symlink():
        print(f"[⚠] .env is a symlink at {env_path}; leaving "
              "it untouched")
        return env_path
    if env_path.is_dir():
        raise OSError(
            f"{env_path} is a folder, not a file; rename that "
            "folder, then run setup again")
    if env_path.exists():
        print(f"[✓] .env exists at {env_path}")
        _restrict(env_path)
        return env_path

    if example_path.exists():
        if example_path.stat().st_size > 1_000_000:
            raise OSError(".env.example is implausibly large")
        _write_env(env_path, _read_env_text(example_path))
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
            or value[:1] in ("#", '"', "'", "$") or "#" in value \
            or "${" in value or "`" in value:
        # Such a value parses back as a different (or empty)
        # value in dotenv; refuse instead of writing a key the
        # daemon will never read back.
        raise ValueError("env value must be single-line text "
                         "that round-trips through dotenv")
    lines = _read_env_text(env_path).lstrip(
        "\ufeff").splitlines()

    def _is_key_line(line: str) -> bool:
        stripped = line.strip()
        if stripped.startswith("#"):
            return False
        if stripped.startswith("export "):
            stripped = stripped[len("export "):].lstrip()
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
    if env_path.is_symlink() or not env_path.is_file():
        # Never read (or report ready from) a symlinked .env:
        # ensure_env leaves it untouched for the owner to fix.
        print("[!] .env is a symlink or not a regular file; "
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
        print("[✓] Generated REMOTE_API_KEY in .env "
              "(panel auth box)")
    _set_env_value(env_path, "REMOTE_API_KEY", value)
    print("[i] Model keys: paste a free NVIDIA/OpenRouter key "
          "in the panel, Settings -> Model providers, then Test.")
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
    if env_path.is_file() and not env_path.is_symlink() \
            and env_path.stat().st_size <= 1_000_000:
        try:
            text = _read_env_text(env_path)
        except OSError:
            text = ""   # corrupt .env: no key is visible
    nvidia = not _is_placeholder(
        _env_value(text, "NVIDIA_API_KEY"))
    openrouter = not _is_placeholder(
        _env_value(text, "OPENROUTER_API_KEY"))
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
            or not raw.isdigit():
        raise ValueError(f"invalid port {raw!r}")
    port = int(raw)
    if not 1 <= port <= 65535:
        raise ValueError(f"port out of range {raw!r}")
    return port


def run_wizard(interactive: bool = True) -> bool:
    """Run the full first-run wizard. Returns True if ready."""
    if type(interactive) is not bool:
        raise TypeError("interactive must be a bool")
    if (os.environ.get("FRIDAY_DRY_RUN") or "").strip().lower() \
            in ("1", "true", "yes", "on") or \
            (os.environ.get("JARVIS_DRY_RUN") or "").strip().lower() \
            in ("1", "true", "yes", "on"):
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
        print(f"[✗] JARVIS_PORT={raw_port!r} is not a valid port")
        return False
    import socket as _socket
    _probe = _socket.socket()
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
        print(f"usage: first_run.py [--no-input] "
              f"(unknown: {' '.join(unknown)})")
        sys.exit(2)
    interactive = "--no-input" not in sys.argv
    success = run_wizard(interactive=interactive)
    sys.exit(0 if success else 1)

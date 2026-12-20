"""JARVIS First-Run Setup Wizard.

Interactive configuration for new installations. Handles:
- Dependency validation
- .env creation from template
- API key prompting
- Provider connectivity test
- Readiness check

Run: python packaging/first_run.py
Or bundled: jarvis-daemon.exe --setup
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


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
        except ImportError:
            missing.append((module, desc))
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


def ensure_env() -> Path:
    """Create .env from .env.example if it doesn't exist."""
    env_path = ROOT / ".env"
    example_path = ROOT / ".env.example"

    if env_path.exists():
        print(f"[✓] .env exists at {env_path}")
        _restrict(env_path)
        return env_path

    if example_path.exists():
        env_path.write_text(example_path.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"[✓] Created .env from template")
    else:
        # Minimal template
        env_path.write_text(
            "# JARVIS Configuration\n"
            "REMOTE_API_KEY=change-me\n",
            encoding="utf-8",
        )
        print(f"[✓] Created minimal .env")
    _restrict(env_path)
    return env_path


def prompt_keys(env_path: Path, interactive: bool = True) -> None:
    """Prompt for required API keys if missing."""
    if not interactive:
        # Never dead-end at 401: generate a local panel key.
        import secrets as _secrets
        lines = env_path.read_text(encoding="utf-8").splitlines()
        cur = [l.split("=",1)[1].strip() for l in lines
               if l.startswith("REMOTE_API_KEY=")]
        if not cur or cur[0] in ("", "change-me"):
            key = _secrets.token_urlsafe(32)
            lines = [l for l in lines if not l.startswith("REMOTE_API_KEY=")]
            lines.append(f"REMOTE_API_KEY={key}")
            env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            print("[✓] Generated REMOTE_API_KEY in .env (panel auth box)")
        return

    from dotenv import load_dotenv
    load_dotenv(env_path)

    lines = env_path.read_text(encoding="utf-8").splitlines()

    def get_current(key: str) -> str:
        return os.getenv(key, "")

    updates = {}

    if not get_current("REMOTE_API_KEY") or get_current("REMOTE_API_KEY") == "change-me":
        import getpass
        val = getpass.getpass(
            "Set a panel API key (REMOTE_API_KEY, hidden; "
            "blank = generate one): ").strip()
        if not val:
            import secrets as _secrets
            val = _secrets.token_urlsafe(32)
            print("[✓] Generated REMOTE_API_KEY in .env "
                  "(panel auth box)")
        updates["REMOTE_API_KEY"] = val
    # Provider keys are NOT collected here and never written to
    # .env: paste them once in the panel (Settings -> Model
    # providers) where they go to the OS keychain.
    print("[i] Model keys: paste a free NVIDIA/OpenRouter key in "
          "the panel, Settings -> Model providers, then Test.")

    if updates:
        new_lines = []
        seen = set()
        for line in lines:
            updated = False
            for key, val in updates.items():
                if line.startswith(f"{key}="):
                    new_lines.append(f"{key}={val}")
                    seen.add(key)
                    updated = True
                    break
            if not updated:
                new_lines.append(line)
        for key, val in updates.items():
            if key not in seen:
                new_lines.append(f"{key}={val}")
        env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        print("[✓] Updated .env")


def test_connectivity() -> dict:
    """Test provider connectivity."""
    from dotenv import load_dotenv
    load_dotenv()

    results = {}
    nvidia_key = os.getenv("NVIDIA_API_KEY", "")

    results["nvidia_configured"] = bool(nvidia_key)
    # Honest: any_provider means a key is actually present in
    # .env. The normal path is a panel keychain key, which this
    # check cannot see, so "ready to start" below does not
    # require it -- but it must never print "providers
    # configured:" with an empty list (Stream A fresh sim).
    results["any_provider"] = bool(nvidia_key)
    return results


def run_wizard(interactive: bool = True) -> bool:
    """Run the full first-run wizard. Returns True if ready."""
    print("=" * 55)
    print("  JARVIS First-Run Setup")
    print("=" * 55)
    print()

    # 0. Python version (3.14 wheels missing for some pins;
    # 3.12 is the supported install).
    if sys.version_info < (3, 11):
        print(f"[✗] Python {sys.version_info.major}."
              f"{sys.version_info.minor} too old; install "
              "Python 3.12, then: py -3.12 -m venv .venv312")
        return False
    print(f"[✓] Python {sys.version_info.major}."
          f"{sys.version_info.minor}"
          + ("" if sys.version_info[:2] == (3, 12) else
             " (3.12 is the tested install)"))
    # 1. Dependencies
    ok, missing = check_dependencies()
    if not ok:
        print("[✗] Missing required dependencies:")
        for mod, desc in missing:
            print(f"    - {mod} ({desc})")
        print("\nInstall with (quote paths with spaces):\n    pip install -r requirements.txt -r requirements-windows.txt")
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

    # 3. Env
    print()
    env_path = ensure_env()
    prompt_keys(env_path, interactive=interactive)

    # 4. Connectivity
    print()
    conn = test_connectivity()
    if conn["any_provider"]:
        providers = []
        if conn["nvidia_configured"]:
            providers.append("NVIDIA NIM")
        print(f"[✓] Model providers configured: {', '.join(providers)}")
    else:
        print("[i] Paste a free model key in the panel after start.")

    # 4b. Port + Chrome (clear next steps, never Chromium)
    import socket as _socket
    _probe = _socket.socket()
    try:
        _probe.bind(("127.0.0.1", 8801))
        print("[✓] Port 8801 free")
    except OSError:
        print("[⚠] Port 8801 in use: JARVIS may already be "
              "running (open http://127.0.0.1:8801/panel) or "
              "start with JARVIS_PORT=8802")
    finally:
        _probe.close()
    try:
        sys.path.insert(0, str(ROOT))
        from friday.actions.chrome_profiles import (
            find_chrome_executable)
        print("[✓] Real Google Chrome found"
              if find_chrome_executable() else
              "[⚠] Google Chrome not found: install Chrome; "
              "JARVIS never uses Chromium")
    except Exception:
        print("[i] Chrome check skipped")
    # 5. Ready
    print()
    print("=" * 55)
    # Ready to start = dependencies present. A model key is
    # pasted in the panel after start (keychain), so its absence
    # here is a next step, not a setup failure.
    ready = ok
    if ready:
        print("  Setup complete. Start JARVIS with:")
        print("    python start_jarvis.py")
        print("  Panel: http://127.0.0.1:8801/panel")
        print("  Then: wizard -> paste free key -> Test -> "
              "say 'setup status'")
    else:
        print("  Setup incomplete. Address warnings above.")
    print("=" * 55)
    return ready


if __name__ == "__main__":
    interactive = "--no-input" not in sys.argv
    success = run_wizard(interactive=interactive)
    sys.exit(0 if success else 1)

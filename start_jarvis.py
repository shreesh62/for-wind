"""Start JARVIS (public entrypoint).

    python start_jarvis.py

Legacy start_friday.py still works; both start the same JARVIS.
No code editing needed: host/port come from JARVIS_HOST/JARVIS_PORT
environment variables, everything else is in the panel.
"""
import os
import socket
import sys


def _fail(message: str) -> None:
    print(f"JARVIS could not start: {message}")
    print("Next steps (no code editing): see docs/QUICKSTART.md, "
          "or say 'setup status' in the panel once it opens.")
    raise SystemExit(2)


def main() -> None:
    if sys.version_info < (3, 11):
        _fail(f"Python {sys.version_info.major}."
              f"{sys.version_info.minor} is too old; JARVIS needs "
              "Python 3.12 (3.11 minimum). Install Python 3.12, "
              "then run: py -3.12 -m venv .venv312 and "
              ".venv312\\Scripts\\activate on Windows.")
    host = os.getenv("JARVIS_HOST") or os.getenv(
        "FRIDAY_HOST", "127.0.0.1")
    raw_port = os.getenv("JARVIS_PORT") or os.getenv(
        "FRIDAY_PORT", "8801")
    try:
        port = int(raw_port)
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        _fail(f"JARVIS_PORT={raw_port!r} is not a valid port "
              "(1-65535). Unset it to use the default 8801, or "
              "set JARVIS_PORT=8802.")
    # Port-in-use is the commonest fresh-install failure (JARVIS
    # already running): say so plainly instead of a traceback.
    probe = socket.socket()
    try:
        probe.bind((host, port))
    except OSError:
        _fail(f"port {port} on {host} is already in use. JARVIS "
              f"may already be running: open "
              f"http://{host}:{port}/panel first. Otherwise "
              f"close the other app or start with "
              f"JARVIS_PORT={port + 1}.")
    finally:
        probe.close()
    os.environ.setdefault("JARVIS_USE_KERNEL_EXECUTION", "1")
    os.environ.setdefault("FRIDAY_USE_KERNEL_EXECUTION", "1")
    try:
        from friday.api.server import start_server
    except ImportError as exc:
        _fail(f"a dependency is missing ({exc.name or exc}). "
              "Install with: pip install -r requirements.txt "
              "(on Windows also -r requirements-windows.txt), "
              "using Python 3.12, then run this again.")
    print(f"JARVIS panel: http://{host}:{port}/panel")
    print("First run: finish the wizard, paste a free NVIDIA or "
          "OpenRouter key in Settings -> Model providers, press "
          "Test (saved is not green).")
    start_server(host=host, port=port)


if __name__ == "__main__":
    main()

"""JARVIS entrypoint (PyInstaller entry script).

Delegates to the one launcher in friday.api.server: same
host/port validation, kernel decision and singular wiring as
start_jarvis.py and python -m jarvis.api.server.
"""
from friday.api.server import main, start_server  # noqa: F401

if __name__ == "__main__":
    raise SystemExit(main())

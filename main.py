"""JARVIS entrypoint (source-tree launcher; the PyInstaller
sidecar entry is friday/daemon/__main__.py, see
packaging/jarvis-daemon.spec).

Delegates to the one launcher in friday.api.server: same
host/port validation, kernel decision and singular wiring as
start_jarvis.py and python -m jarvis.api.server.
"""
import sys

from friday.api.server import main, start_server  # noqa: F401

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""Start JARVIS (public entrypoint).

    python start_jarvis.py

Thin wrapper over friday.api.server.main so every launcher
behaves identically. Host/port come from JARVIS_HOST/
JARVIS_PORT; everything else is in the panel.
"""
import sys

from friday.api.server import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

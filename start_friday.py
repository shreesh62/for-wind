"""Legacy launcher name, quarantined.

FRIDAY is retired as a product; this file only delegates to
the singular JARVIS launcher so old shortcuts keep working
with identical behaviour. No separate kernel/memory/browser
wiring lives here anymore.
"""
import sys

from friday.api.server import main

if __name__ == "__main__":
    print("[legacy] start_friday.py is retired; starting "
          "JARVIS (same as start_jarvis.py).")
    sys.exit(main(sys.argv[1:]))

"""Retired legacy remote server — quarantined, will not start.

The old server/ tree drove legacy action paths behind a
hard-coded API key. It is not part of JARVIS. Use
start_jarvis.py; remote access goes through the authenticated
JARVIS API (REMOTE_API_KEY) only.
"""
import sys

if __name__ == "__main__":
    print("[BLOCKED] start_remote_server.py is retired and "
          "will not start. Run start_jarvis.py instead; the "
          "JARVIS API requires REMOTE_API_KEY for non-local "
          "access.")
    sys.exit(2)

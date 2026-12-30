"""JARVIS API server entrypoint: python -m jarvis.api.server

Delegates to friday.api.server.main (identical validation,
kernel decision and singular wiring for every launcher).
"""
import sys

from friday.api.server import create_app, main, start_server

__all__ = ["create_app", "main", "start_server"]

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""JARVIS API server entrypoint: python -m jarvis.api.server"""
import os

from friday.api.server import create_app, start_server  # noqa: F401

if __name__ == "__main__":
    host = os.getenv("JARVIS_HOST") or os.getenv("FRIDAY_HOST",
                                                  "127.0.0.1")
    port = int(os.getenv("JARVIS_PORT")
               or os.getenv("FRIDAY_PORT", "8801"))
    start_server(host=host, port=port)

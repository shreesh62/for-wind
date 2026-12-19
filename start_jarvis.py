"""Start JARVIS (public entrypoint).

    python start_jarvis.py

Legacy start_friday.py still works; both start the same JARVIS.
"""
import os

os.environ.setdefault("JARVIS_USE_KERNEL_EXECUTION", "1")
os.environ.setdefault("FRIDAY_USE_KERNEL_EXECUTION", "1")

from friday.api.server import start_server

if __name__ == "__main__":
    host = os.getenv("JARVIS_HOST") or os.getenv("FRIDAY_HOST",
                                                  "127.0.0.1")
    port = int(os.getenv("JARVIS_PORT")
               or os.getenv("FRIDAY_PORT", "8801"))
    start_server(host=host, port=port)

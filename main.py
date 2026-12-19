"""JARVIS entrypoint. The legacy single-file assistant is retired;
production wiring lives in friday.api.server (panel + paste-key
router + surface factory). No Groq, no hard-coded profile."""
from friday.api.server import start_server

if __name__ == "__main__":
    start_server()

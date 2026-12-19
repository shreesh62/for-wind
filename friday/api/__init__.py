"""JARVIS API layer — FastAPI backend for desktop and mobile.

Endpoints include POST /api/panel/command (speak-vs-act),
GET /api/panel/capabilities, profile/toggles/approvals/router,
memory, jobs, and WS /api/ws. Auth: X-API-Key header (REST) or
?token= (WebSocket). Docs at /docs.
"""

from friday.api.app import create_friday_api, create_jarvis_api

__all__ = ["create_jarvis_api", "create_friday_api"]

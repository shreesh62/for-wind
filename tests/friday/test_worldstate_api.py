"""Legacy /api/worldstate retired (overlay79): authenticated
410, no perception work, no private fields. The old snapshot
came from a parallel legacy stack the operator never uses
and reported a sparse/blind state in production."""
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.bridge import FridayBridge


def _client():
    bridge = FridayBridge()
    calls = []
    bridge.engine.perceive = lambda: calls.append(1)
    app = create_jarvis_api(bridge=bridge, api_key="k")
    return TestClient(app), calls


def test_worldstate_requires_auth():
    client, calls = _client()
    assert client.get("/api/worldstate").status_code == 401
    assert client.get(
        "/api/worldstate",
        headers={"X-API-Key": "wrong"}).status_code == 401
    assert calls == []


def test_worldstate_retired_410_no_perception_no_private_fields():
    client, calls = _client()
    r = client.get("/api/worldstate", headers={"X-API-Key": "k"})
    assert r.status_code == 410
    assert calls == []  # no perception work dispatched
    body = r.text
    for field in ("window", "focused", "browser_url",
                  "cursor", "state_hash"):
        assert field not in body
    assert "/api/orb" in body


def test_worldstate_panel_only_also_410():
    app = create_jarvis_api(api_key="k")
    client = TestClient(app)
    r = client.get("/api/worldstate", headers={"X-API-Key": "k"})
    assert r.status_code == 410

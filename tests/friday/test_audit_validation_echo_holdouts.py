"""Validation errors must never echo submitted input."""
import os

os.environ.setdefault("JARVIS_DISABLE_VOICE_AUTOSTART", "1")

from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api


def _client():
    return TestClient(create_jarvis_api(api_key="testkey"),
                      raise_server_exceptions=False)


def test_oversized_input_not_echoed():
    marker = "UNSEENMARKER" * 3000
    r = _client().post("/api/panel/command",
                       json={"text": marker},
                       headers={"X-API-Key": "testkey"})
    assert r.status_code == 422
    assert "UNSEENMARKER" not in r.text
    assert len(r.text) < 1000


def test_missing_field_not_echoed():
    r = _client().post("/api/panel/command", json={},
                       headers={"X-API-Key": "testkey"})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "text"]

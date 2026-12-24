"""Actual-work round 6: validation errors never echo oversize
input verbatim (API lane defect, 2026-12-23)."""
import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")


def test_oversize_validation_echo_truncated(tmp_path):
    profile = Profile(user_name="Test", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    client = TestClient(create_jarvis_api(panel=panel),
                        raise_server_exceptions=False)
    r = client.post("/api/panel/command",
                    json={"text": "SECRET-MARKER-79 " + "x" * 25000})
    assert r.status_code == 422
    assert len(r.text) < 2000
    assert "x" * 500 not in r.text
    assert "SECRET-MARKER-79" not in r.text
    r = client.post("/api/panel/command",
                    json={"text": "what is 19+23"})
    assert r.status_code == 200 and "42" in r.text

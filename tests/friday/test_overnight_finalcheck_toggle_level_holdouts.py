"""Final spec-gap check holdouts: per-toggle autonomy level is
settable from the panel API/UI, not only via preset/conversation.

Mechanism: POST /api/panel/toggles/{toggle} accepts exactly one of
{enabled: bool} (simple switch) or {level: 0..3} (explicit
per-toggle override, same set_level the conversation lane uses).
Strict typing: "2"/True/2.9 are never a level. Voice level>0 via
the panel is the user's own opt-in record; level 0 revokes it.
Gate floors (payments ASK) are downstream and unchanged.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    AutonomyLevel, CredentialBroker, InMemoryBackend, Profile,
    ProfileStore)

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    profile = Profile(user_name="Level Tester")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        c.panel = panel  # type: ignore[attr-defined]
        yield c


def _toggle_view(body, key):
    return next(t for t in body["toggles"] if t["key"] == key)


def test_level_set_via_panel_api_persists(client):
    r = client.post("/api/panel/toggles/browser", json={"level": 1})
    assert r.status_code == 200, r.text
    assert _toggle_view(r.json(), "browser")["level"] == 1
    assert client.panel.profile.level("browser") is AutonomyLevel.ASK
    # Survives a fresh PanelState over the same store (restart).
    panel2 = PanelState(store=ProfileStore(
        client.panel.store.root))
    assert panel2.profile.level("browser") is AutonomyLevel.ASK


def test_level_zero_turns_toggle_off(client):
    r = client.post("/api/panel/toggles/email", json={"level": 0})
    assert r.status_code == 200, r.text
    view = _toggle_view(r.json(), "email")
    assert view["level"] == 0 and view["enabled"] is False


def test_enabled_switch_still_works(client):
    r = client.post("/api/panel/toggles/browser",
                    json={"enabled": False})
    assert r.status_code == 200, r.text
    assert _toggle_view(r.json(), "browser")["enabled"] is False


@pytest.mark.parametrize("body", [
    {}, {"enabled": True, "level": 2}, {"level": "2"},
    {"level": True}, {"level": 2.9}, {"level": 4}, {"level": -1},
    {"enabled": "yes"}, {"level": 2, "extra": 1},
])
def test_toggle_update_refuses_ambiguous_or_loose(client, body):
    before = dict(client.panel.profile.toggle_levels)
    r = client.post("/api/panel/toggles/browser", json=body)
    assert r.status_code == 422, r.text
    assert client.panel.profile.toggle_levels == before


def test_voice_level_is_explicit_opt_in_and_revokes(client):
    assert not client.panel.profile.explicitly_enabled(
        "voice_listening")
    r = client.post("/api/panel/toggles/voice_listening",
                    json={"level": 2})
    assert r.status_code == 200, r.text
    assert client.panel.profile.explicitly_enabled(
        "voice_listening")
    r = client.post("/api/panel/toggles/voice_listening",
                    json={"level": 0})
    assert r.status_code == 200, r.text
    assert not client.panel.profile.explicitly_enabled(
        "voice_listening")


def test_level_save_failure_rolls_back(client, monkeypatch):
    def boom():
        raise OSError("disk full")
    monkeypatch.setattr(client.panel, "save", boom)
    r = client.post("/api/panel/toggles/browser", json={"level": 3})
    assert r.status_code == 503, r.text
    assert "browser" not in client.panel.profile.toggle_levels


def test_panel_ui_wires_level_selector():
    html = (ROOT / "friday" / "ui" / "panel.html").read_text(
        encoding="utf-8")
    assert "data-toggle-level" in html
    assert "{level: Number(el.value)}" in html

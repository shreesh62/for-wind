"""Slice 2: panel API + UI + voice pipeline (fakes, no models/mic)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_friday_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker,
    InMemoryBackend,
    Profile,
    ProfileStore,
)
from friday.voice import OrbState, VoicePipeline
from friday.voice.interfaces import VoiceDependencyError, sentence_chunks

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    profile = Profile(user_name="Test User", autonomy_preset="balanced")
    store = ProfileStore(tmp_path)
    store.create(profile)
    broker = CredentialBroker(profile, InMemoryBackend())
    panel = PanelState(profile=profile, store=store, broker=broker)
    app = create_friday_api(api_key="", panel=panel)
    with TestClient(app) as c:
        c.panel = panel  # type: ignore[attr-defined]
        yield c


def test_profile_get_update_and_persist(client):
    r = client.get("/api/panel/profile")
    assert r.status_code == 200
    body = r.json()
    assert len(body["toggles"]) == 9
    assert body["onboarded"] is True
    r = client.put("/api/panel/profile",
                   json={"assistant_name": "Friday", "language": "hinglish"})
    assert r.json()["assistant_name"] == "Friday"
    assert client.panel.store.load("Test User").language == "hinglish"


def test_toggle_and_preset(client):
    r = client.post("/api/panel/toggles/email", json={"enabled": False})
    email = [t for t in r.json()["toggles"] if t["key"] == "email"][0]
    assert email["enabled"] is False
    assert client.post("/api/panel/toggles/nope",
                       json={"enabled": True}).status_code == 404
    r = client.post("/api/panel/preset", json={"preset": "limitless"})
    assert r.json()["autonomy_preset"] == "limitless"
    assert client.post("/api/panel/preset",
                       json={"preset": "yolo"}).status_code == 422


def test_approvals_once_always_deny(client):
    # payments always need approval -> inbox entry
    r = client.post("/api/panel/approvals", json={
        "toggle": "shopping_payments", "action": "pay",
        "detail": "Book", "amount": 499})
    approval = r.json()["approval"]
    assert approval["status"] == "pending"
    assert client.get("/api/panel/orb").json()["state"] == "waiting"
    r = client.post(f"/api/panel/approvals/{approval['id']}/decide",
                    json={"decision": "always", "cap": 1000})
    assert r.json()["approval"]["status"] == "always"
    rules = r.json()["standing_rules"]
    assert len(rules) == 1
    assert rules[0]["toggle"] == "shopping_payments"
    # capped standing rule now auto-allows within cap, no inbox entry
    r = client.post("/api/panel/approvals", json={
        "toggle": "shopping_payments", "action": "pay",
        "detail": "Book", "amount": 500})
    assert r.json()["approval"] is None
    assert r.json()["decision"]["allowed"] is True
    # deny path
    r = client.post("/api/panel/approvals", json={
        "toggle": "shopping_payments", "action": "pay",
        "detail": "Book", "amount": 5000})
    aid = r.json()["approval"]["id"]
    r = client.post(f"/api/panel/approvals/{aid}/decide",
                    json={"decision": "deny"})
    assert r.json()["approval"]["status"] == "denied"
    assert client.get("/api/panel/approvals").json()["approvals"] == []


def test_credentials_handles_only_never_values(client):
    client.panel.broker.store("gmail", "user@example.com", "s3cr3t-value")
    r = client.get("/api/panel/credentials")
    assert r.status_code == 200
    assert "s3cr3t-value" not in r.text
    assert r.json()["handles"][0]["service"] == "gmail"


def test_command_fastpath_and_operator_task(client):
    r = client.post("/api/panel/command", json={"text": "open gmail"})
    assert r.json()["path"] == "fast"
    assert r.json()["routine"] == "open_gmail"
    # Research/compare is the answer lane (tough A5), never a
    # desktop queue; real desktop work still queues as operator.
    r = client.post("/api/panel/command",
                    json={"text": "research colleges and compare fees"})
    assert r.json()["path"] == "answer"
    r = client.post("/api/panel/command",
                    json={"text": "organise my downloads folder"})
    assert r.json()["path"] == "operator"
    task_id = r.json()["task"]["id"]
    r = client.get(f"/api/panel/tasks/{task_id}")
    assert r.json()["task"]["status"] == "queued"  # no bridge in tests


def test_auth_fail_closed_without_local_optin(tmp_path, monkeypatch):
    monkeypatch.delenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", raising=False)
    monkeypatch.delenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", raising=False)
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(profile=profile, store=store,
                       broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_friday_api(api_key="", panel=panel)) as c:
        assert c.get("/api/panel/profile").status_code == 401
    with TestClient(create_friday_api(api_key="k", panel=panel)) as c:
        assert c.get("/api/panel/profile").status_code == 401
        assert c.get("/api/panel/profile",
                     headers={"X-API-Key": "k"}).status_code == 200


def test_panel_ui_served_no_cdn(client):
    r = client.get("/panel")
    assert r.status_code == 200
    html = r.text
    for marker in ("orb", "approvals", "toggles", "wizard",
                   "Approve once", "Always allow"):
        assert marker in html
    assert "http://" not in html and "https://" not in html


# -- voice pipeline with fakes -------------------------------------------

class FakeWake:
    def detect(self, frame): return frame == b"wake"


class FakeVAD:
    def is_speech(self, frame): return frame.startswith(b"s")


class FakeSTT:
    def transcribe(self, audio, *, language="en"):
        assert language == "en"
        return "open gmail"


class FakeTTS:
    def synthesize(self, text): return b"audio:" + text.encode()


def _pipeline(profile=None, **kw):
    profile = profile or Profile(user_name="T")
    if profile.level("voice_listening").value == 0 and \
            "voice_listening" not in profile.toggle_levels:
        profile.set_enabled("voice_listening", True)
    played = []
    pipe = VoicePipeline(profile, wake=FakeWake(), vad=FakeVAD(),
                         stt=FakeSTT(), tts=FakeTTS(),
                         play=played.append, **kw)
    return pipe, played


def test_voice_wake_listen_transcribe_speak():
    seen = []
    pipe, played = _pipeline(on_command=lambda t: seen.append(t) or "Opening Gmail.")
    assert pipe.feed_frame(b"noise") is None
    assert pipe.state == OrbState.IDLE
    pipe.feed_frame(b"wake")
    pipe.feed_frame(b"wake")  # wake confirmation
    assert pipe.state == OrbState.LISTENING
    import struct as _st
    speech = b"s" + _st.pack("<511h", *([6000] * 511))
    quiet = _st.pack("<512h", *([0] * 512))
    for i in range(10):
        pipe.feed_frame(speech)
    out = None
    for _ in range(25):  # ~640ms hangover ends the turn
        out = pipe.feed_frame(quiet) or out
    assert out == "open gmail"
    assert seen == ["open gmail"]
    assert played == [b"audio:Opening Gmail."]
    assert pipe.state == OrbState.IDLE


def test_voice_toggle_off_is_inert():
    profile = Profile(user_name="T")
    profile.set_enabled("voice_listening", False)
    pipe, _ = _pipeline(profile)
    assert pipe.enabled is False
    assert pipe.feed_frame(b"wake") is None
    assert pipe.speak("hello") is False
    assert pipe.state == OrbState.IDLE


def test_voice_barge_in_interrupts_speaking():
    pipe, played = _pipeline()
    pipe._speaking = True
    pipe._set(OrbState.ACTING)
    for _ in range(6):  # sustained speech = barge-in (echo guard)
        pipe.feed_frame(b"stop please")
    assert pipe.state == OrbState.IDLE  # hard stop, fresh wake required
    assert pipe._speaking is False


def test_voice_lazy_adapters_raise_clear_error():
    from friday.voice.interfaces import LiveKitWakeDetector
    with pytest.raises(VoiceDependencyError):
        LiveKitWakeDetector().detect(b"x")
    assert sentence_chunks("One. Two! Three?") == ["One.", "Two!", "Three?"]

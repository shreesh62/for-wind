"""Actual-work holdouts: standalone negation answer must only
report toggle state for state-change negations, never for
service mentions.  Found by VM end-to-end actual-work testing:
"do not open gmail" answered "email abhi on hai"."""
import os

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.conversation.parser import parse
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


@pytest.mark.parametrize("text", [
    "do not open gmail",
    "gmail mat kholo",
    "don't play spotify",
    "whatsapp mat kholo abhi",
    "never open chrome",
])
def test_service_mention_negation_has_no_toggle_slot(text):
    p = parse(text)
    assert p.slots.get("answer_intent") == "negated_noop", text
    assert "toggle" not in p.slots, text


@pytest.mark.parametrize("text,toggle", [
    ("email band mat karo", "email"),
    ("don't turn off email", "email"),
    ("voice listening band mat karo", "voice_listening"),
])
def test_state_change_negation_keeps_toggle_slot(text, toggle):
    p = parse(text)
    assert p.slots.get("answer_intent") == "negated_noop", text
    assert p.slots.get("toggle") == toggle, text


def test_negated_open_answer_does_not_claim_toggle_state(tmp_path):
    profile = Profile(user_name="AW", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        r = c.post("/api/panel/command",
                   json={"text": "do not open gmail"})
        assert r.status_code == 200
        body = r.json()
        assert "abhi on hai" not in body["answer"]
        assert body["task"] is None
        cards = c.get("/api/panel/progress").json()["tasks"]
        assert all(t["state"] == "done" for t in cards)
        assert c.get("/api/panel/tasks").json()["tasks"] == []


def test_panel_css_braces_balanced():
    """Unclosed @media block swallowed .taskcard/.pill/.skip
    rules on desktop (skip link visible, cards unstyled)."""
    from pathlib import Path
    html = (Path(__file__).resolve().parents[2]
            / "friday" / "ui" / "panel.html").read_text(
                encoding="utf-8")
    css = html.split("<style>", 1)[1].split("</style>", 1)[0]
    assert css.count("{") == css.count("}")

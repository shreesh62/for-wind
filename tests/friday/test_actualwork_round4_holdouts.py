"""Actual-work round 4 holdouts (2026-12-23, VM): Hinglish
percent/square arithmetic deterministic; memory-ask wrapper
stripping so stored facts recall cross-phrasing."""
import os

import pytest

from friday.api.routes.panel import PanelState
from friday.conversation.parser import parse
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


@pytest.mark.parametrize("text,result", [
    ("250 ka 12 percent kitna hai", 30.0),
    ("1000 ki 7.5 pratishat kitni hai", 75.0),
    ("12 percent of 250 kitna hai", 30.0),
    ("9 ka square kitna hai", 81.0),
    ("square of 12", 144.0),
    ("7 squared", 49.0),
    ("5 ka cube kitna hai", 125.0),
    ("cube of 4", 64.0),
    ("square root of 81", 9.0),
])
def test_hinglish_arithmetic_deterministic(text, result):
    p = parse(text)
    assert p.slots.get("answer_intent") == "arithmetic", text
    assert p.slots["result"] == result


def test_percent_battery_not_arithmetic():
    # "battery 12 percent hai" is a status claim, not percent-of.
    p = parse("battery 12 percent hai")
    assert p.slots.get("answer_intent") != "arithmetic"


def test_memory_recall_remember_about_wrapper(tmp_path):
    panel = make_panel(tmp_path)
    say = panel.conversation.handle
    say("yaad rakho mera favourite colour blue hai")
    out = say("what do you remember about favourite colour")
    assert "blue" in out["answer"]
    out = say("do you remember my favourite colour")
    assert "blue" in out["answer"]
    out = say("what do you remember about passport number")
    assert "blue" not in out["answer"]

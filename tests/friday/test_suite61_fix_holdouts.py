"""Suite61 fix holdouts: expiry readiness is relative to
today (yesterday expired, today/tomorrow ready), and the
doctor degraded detail carries its notice count."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from friday.api.routes.panel import PanelState
from friday.human.forms import submit_readiness
from friday.human.perception import Element, Observation
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore,
)


def el(ref, name, value):
    return Element(ref, "textbox", name, "", value, True,
                   None, {"required": "true"})


def obs(elements):
    return Observation("browser", "Form", "https://x.test/f",
                       tuple(elements), "")


def iso(days):
    return (date.today() + timedelta(days=days)).isoformat()


@pytest.mark.parametrize("expiry_days,want", [
    (-365, "not_ready"), (-1, "not_ready"),
    (0, "ready"), (1, "ready"), (3650, "ready"),
])
def test_expiry_relative_to_today(expiry_days, want):
    elements = [el("e1", "Issue date", iso(-30)),
                el("e2", "Expiry date", iso(expiry_days))]
    assert submit_readiness(obs(elements)) == want


@pytest.mark.parametrize("issue_days,expiry_days,want", [
    (10, 5, "not_ready"), (5, 10, "ready"),
    (-5, -10, "not_ready"), (-10, -5, "not_ready"),
])
def test_issue_expiry_ordering_relative(issue_days,
                                        expiry_days, want):
    elements = [el("e1", "Manufacturing date",
                   iso(issue_days)),
                el("e2", "Expiry date", iso(expiry_days))]
    assert submit_readiness(obs(elements)) == want


def test_doctor_degraded_detail_counts_notices(
        tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))

    def boom():
        raise RuntimeError("discovery exploded")

    monkeypatch.setattr(panel.router_service,
                        "providers_view", boom)
    report = panel.doctor_view()
    install = {c["name"]: c
               for c in report["checks"]}["install"]
    assert install["status"] == "warn"
    assert install["detail"].startswith(
        "Jarvis started in a degraded state "
        "(1 notice(s)): model provider discovery failed "
        "(RuntimeError: discovery exploded)")
    assert json.dumps(report).count(
        "model provider discovery failed") == 1

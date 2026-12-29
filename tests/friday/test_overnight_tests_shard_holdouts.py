"""Overnight tests-shard holdouts: exact numeric answers.

The actual-work holdout files assert arithmetic with substring
checks (``"= 5" in answer``), which also match a wrong answer
of 50, 500 or 5.5.  These unseen variations assert the exact
numeric token instead, so a place-value or decimal slip in
the deterministic calculator cannot false-pass.  General
mechanism only: no production code is shaped to these cases.
"""
import re

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")


@pytest.fixture()
def client(tmp_path):
    profile = Profile(user_name="AW", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        yield c
    panel.close()


def cmd(c, text):
    r = c.post("/api/panel/command", json={"text": text})
    assert r.status_code == 200, text
    return r.json()["answer"]


def assert_exact_result(answer, expected):
    # "= <expected>" as a whole numeric token: not followed by
    # another digit or a decimal fraction (50 / 5.5 must not
    # satisfy an expected 5), and not preceded by a digit.
    pattern = r"(?<!\d)= " + re.escape(expected) + r"(?!\d)(?!\.\d)"
    assert re.search(pattern, answer), (expected, answer)


@pytest.mark.parametrize("text,expected", [
    ("9 minus 4 kitna hai", "5"),
    ("25 ka 20 percent kitna hai", "5"),
    ("60 minus 48 kitna hai", "12"),
    ("3 guna 4 kitna hai", "12"),
    ("50 me se 38 gaya bacha kitna", "12"),
    ("100 minus 100 kitna hai", "0"),
    ("12 ka aadha kitna hai", "6"),
    ("200 ka 3 percent kitna hai", "6"),
    ("7 minus 2 kitna hai", "5"),
    ("10 me se 5 gaya bacha kitna", "5"),
])
def test_arithmetic_exact_numeric_token(client, text, expected):
    assert_exact_result(cmd(client, text), expected)


def test_exact_token_rejects_place_value_slips():
    # The matcher itself: substring checks accept these wrong
    # answers, the exact-token check must not.
    for wrong in ("(9-4) = 50.", "(9-4) = 5.5.", "(9-4) = 500."):
        with pytest.raises(AssertionError):
            assert_exact_result(wrong, "5")
    assert_exact_result("(9-4) = 5. (Deterministic)", "5")
    assert_exact_result("(100-100) = 0 (approx 0).", "0")

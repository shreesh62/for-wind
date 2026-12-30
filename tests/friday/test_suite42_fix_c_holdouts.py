"""Suite42 lane C holdouts: high-precision equivalent
amounts are one double-submit, not a secret and not two
tasks.

Root: "buy369 2589988.110336 sqm" (1 square mile) read
as a 13-digit card run across its decimal point, so the
secret lane denied/redacted it before dedupe; float
conversion also made one amount two identities by path
(2.589988110336 square km -> 2589988.1103359996 sqm).
Unseen equivalents here: reversed order, multiples and
halves of a square mile, square-km/hectare/acre paths,
western and Indian comma grouping, scientific notation,
pi-precision kg/g, a neighbouring count beside a gallon
decimal, leading-dot and signed-temperature spellings.
Distinct neighbours differing in the last typed digit,
in unit, or in count must stay distinct tasks, and real
card shapes (bare, space/hyphen/dot grouped, labelled
with a single dot) must stay secret. Fakes only; voice
off, T21 gated.
"""
from __future__ import annotations

import pytest

H = {"X-API-Key": "testkey123"}


def _mk(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    client = TestClient(
        create_jarvis_api(panel=panel, api_key="testkey123"),
        raise_server_exceptions=False)
    return panel, client


def _task_id(client, text):
    resp = client.post("/api/panel/tasks", headers=H,
                       json={"text": text})
    assert resp.status_code == 200, resp.text
    return resp.json()["task"]["id"]


def test_high_precision_equivalents_dedupe(tmp_path):
    _panel, client = _mk(tmp_path)
    groups = [
        # Reversed: the high-precision side first.
        ("buy901 2589988.110336 sqm",
         "buy901 1 square mile"),
        ("buy902 2 square miles",
         "buy902 5179976.220672 sqm"),
        ("buy903 half square mile",
         "buy903 1294994.055168 sqm"),
        # Same amount by other conversion paths.
        ("buy904 2.589988110336 square km",
         "buy904 1 square mile"),
        ("buy905 258.9988110336 hectare",
         "buy905 1 square mile"),
        ("buy906 640 acre", "buy906 1 square mile"),
        # Grouped and scientific spellings of the amount.
        ("buy907 2,589,988.110336 sqm",
         "buy907 1 square mile"),
        ("buy908 25,89,988.110336 sqm",
         "buy908 1 square mile"),
        ("buy909 2.589988110336e6 sqm",
         "buy909 1 square mile"),
        # Pi-precision mass, and a neighbouring count
        # beside a gallon decimal.
        ("buy910 3.141592653589 kg",
         "buy910 3141.592653589 g"),
        ("buy911 369 3785.411784 ml",
         "buy911 369 1 gallon"),
        ("buy912 .5 kg", "buy912 500 g"),
        ("buy913 0.83612736 sqm",
         "buy913 1 square yard"),
    ]
    for group in groups:
        ids = {_task_id(client, text) for text in group}
        assert len(ids) == 1, (group, ids)


def test_distinct_amounts_stay_distinct(tmp_path):
    _panel, client = _mk(tmp_path)
    base = _task_id(client, "buy920 1 square mile")
    for text in (
            # Last typed digit differs: a different
            # amount, never rounded into the base.
            "buy920 2589988.110337 sqm",
            "buy920 2589988.110336 sqcm",
            "buy920 2 square miles",
            "buy921 1 square mile"):
        assert _task_id(client, text) != base, text
    precise = _task_id(
        client, "buy922 1.000000000000001 kg")
    assert _task_id(
        client, "buy922 1.000000000000002 kg") != precise


def test_signed_and_repeating_conversions_norm():
    from friday.api.routes.panel import _dedupe_norm
    assert _dedupe_norm("set930 -40 celsius") == \
        _dedupe_norm("set930 -40 fahrenheit")
    assert _dedupe_norm("set931 1 sec") == \
        _dedupe_norm("set931 0.016666666666666666 min")
    assert _dedupe_norm("set932 90 sec") == \
        _dedupe_norm("set932 1.5 min")


@pytest.mark.parametrize("text", [
    "buy369 2589988.110336 sqm",
    "area 2589988.110336 sqm",
    "buy 369 3785.411784 ml",
    "order 42 123456.123456 sqm",
    "pi is 3.141592653589793",
    "2589988.110336 1234567.123456",
    "12345678901234567890",
])
def test_decimal_quantity_not_secret(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is False, text
    assert redact(text) == text


@pytest.mark.parametrize("text", [
    "4111.1111.1111.1111",
    "3782.822463.10005",
    "4111111111111111",
    "4111 1111 1111 1111",
    "4111-1111-1111-1111",
    "4111.1111.1111 1111",
    "card 41111111.11111111",
    "my card is 4111.111111111111",
    "card 4111 1111.1111 1111",
    "card number 2589988.110336",
    "password 2589988.110336",
])
def test_card_shapes_stay_secret(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True, text
    assert "4111" not in redact(text), text


def test_decimal_beside_card_masks_only_card():
    from friday.secrets_text import contains_secret, redact
    text = "area 2589988.110336 sqm card 4111111111111111"
    assert contains_secret(text) is True
    out = redact(text)
    assert "2589988.110336" in out, out
    assert "4111111111111111" not in out, out

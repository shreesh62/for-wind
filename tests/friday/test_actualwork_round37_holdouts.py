"""Actual-work rounds 37-39 holdouts (sleeping VM, unseen):
EN median/mode/range of-list, product first N, circumference
radius order, supplementary/complementary, triangle third
angle, gb/mb conversion, mbps download time, battery mah
percent and charge points, dozen/unit/per-litre price,
ratio aur-form, spelling/reverse Hinglish capture,
kal/parso date offset, sleep/lock gates, sab-cancel,
confirm karo.
"""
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


def cmd(c, text):
    r = c.post("/api/panel/command", json={"text": text})
    assert r.status_code == 200, text
    return r.json()["answer"]


@pytest.mark.parametrize("text,expected", [
    ("median of 3 7 9 15 21", "= 9"),
    ("mode of 2 4 4 6 4 8", "= 4"),
    ("range of 15 42 8 30", "= 34"),
    ("product of first 5 natural numbers", "= 120"),
    ("circle circumference radius 7", "43.98"),
    ("90 degree ke supplementary angle kitna", "= 90"),
    ("complementary angle 35 degree ka", "= 55"),
    ("triangle angles 50 60 teesra kitna", "= 70"),
    ("1 gb kitne mb", "1,024"),
    ("500 mb kitne gb", "0.488"),
    ("100 mbps download 800 mb file kitne second", "= 64"),
    ("battery 4000 mah ka 75 percent kitna mah", "3,000"),
    ("phone battery 20 se 80 percent kitna charge hua", "= 60"),
    ("dozen ande 72 rupay 5 ande kitne ke", "= 30"),
    ("5 pen 100 rupay ek pen kitne ka", "= 20"),
    ("petrol 105 rupay litre 20 litre total", "2,100"),
    ("4 aur 6 ka ratio simple", "2:3"),
    ("spelling batao necessary ki", "N-E-C-E-S-S-A-R-Y"),
    ("reverse karo hello ko", "olleh"),
    ("hello ko reverse karo", "olleh"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "sleep mode me daal do",
    "lock kar do laptop",
])
def test_power_gated(client, text):
    out = cmd(client, text)
    assert "Confirm karo" in out or "approval" in out, text
    cmd(client, "nahi")


def test_kal_date_is_tomorrow(client):
    out = cmd(client, "kal ki date kya hai")
    assert out.startswith("Kal"), out
    out = cmd(client, "parso ki date kya hai")
    assert out.startswith("Parso"), out


def test_sab_cancel_and_confirm_karo(client):
    out = cmd(client, "sab cancel kar do")
    assert "On it" not in out and "Samjha nahi" not in out
    out = cmd(client, "confirm karo")
    assert "On it" not in out

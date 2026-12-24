"""Actual-work rounds 55-57 holdouts (sleeping VM, unseen):
missing-average general, discount price vs amount, marks
total, maa/beti age ratio, sharbat mixture, reverse linear,
speed-distance, metre/km, median/mode/range nikalo,
rectangle, pythagoras, gst-included base, zero-interest
emi, attendance, percent-of-unit, chhati emergency,
haath-sun health, feeling variants, good-night-so-jao,
cancel word order, samajh-nahi-aaya, tez bolo, hotel
booking gate.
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
    ("chaar numbers ka average 25 hai teen numbers 10 20 30 "
     "hai chautha kitna", "= 40"),
    ("paanch numbers ka average 20 hai 10 15 25 30 hai "
     "paanchva kitna", "= 20"),
    ("ek kitab 450 ki 10 percent discount ke baad kitni",
     "= 405"),
    ("450 par 10 percent discount kitna milega", "= 45"),
    ("marks 5 subject 80 90 70 85 75 total aur percent",
     "Total = 400, percent = 80"),
    ("maa ki umar beti se 3 guna hai dono ka sum 48 hai "
     "beti kitni", "= 12"),
    ("sharbat 60 litre hai cheeni 20 percent hai paani "
     "kitna litre", "= 48"),
    ("60 litre ka 20 percent kitna", "= 12"),
    ("ek number 4 se guna karke 6 joda to 50 number kitna",
     "= 11"),
    ("ek train 60 km per ghanta 3 ghante me kitni doori",
     "= 180"),
    ("240 km doori 4 ghante me speed kitni", "= 60"),
    ("5000 metre kitne km", "= 5"),
    ("3.5 km kitne metre", "3,500"),
    ("median nikalo 3 7 5 9 1 ka", "= 5"),
    ("mode nikalo 2 4 4 6 4 8 ka", "= 4"),
    ("range nikalo 5 15 25 35 ka", "= 30"),
    ("rectangle length 12 width 8 area kitna", "= 96"),
    ("rectangle length 12 width 8 perimeter kitna", "= 40"),
    ("pythagoras 3 4 hypotenuse kitna", "= 5"),
    ("gst included 1180 hai 18 percent base kitna", "1,000"),
    ("emi loan 120000 12 mahine bina interest mahina kitna",
     "10,000"),
    ("attendance 180 din me 162 present percent kitna",
     "= 90"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("chhati me dard hai", "112"),
    ("haath sun ho gaya hai", "doctor"),
    ("neend bahut aa rahi hai", "rest"),
    ("bhookh bilkul nahi hai", "rest"),
    ("pyaas bahut lagi hai", "rest"),
    ("mood bahut achha hai aaj", "rest"),
    ("bahut tension hai", "rest"),
    ("khushi ho rahi hai bahut", "rest"),
    ("good night jarvis so jao", "Good night"),
    ("samajh nahi aaya", "saral"),
    ("tez bolo", "tez bolunga"),
    ("hotel booking kar do", "Confirm karo"),
    ("cancel kar do sab", "Nothing pending"),
])
def test_unseen_lanes(client, text, expected):
    answer = cmd(client, text)
    assert expected in answer, (text, answer)
    assert not answer.startswith("On it"), (text, answer)

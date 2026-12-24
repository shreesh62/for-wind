"""Actual-work rounds 64-66 holdouts (sleeping VM, unseen):
missing-other average, movie clock ghante+minute, umar pehle/
relative, bare unit conversions, salary bonus percent, class
percent direct, speed-distance bare, item unit price both ways,
square ki side, reverse ghata, bijli bill-first, quoted ulta
with space; sir-me-bahut-dard/aankh-gir health, bhookh/thak/
garmi feeling, achha-kaam ack, shopping jodo sequence.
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
    ("do number ka average 30 hai ek 25 hai dusra kitna", "= 35"),
    ("do number ka average 40 hai ek number 30 hai dusra kitna",
     "= 50"),
    ("movie 6:45 baje shuru 2 ghante 30 minute chali kab khatam",
     "9:15"),
    ("movie 8:15 baje shuru 1 ghante 45 minute chali kab khatam",
     "10:00"),
    ("meri umar 20 hai 5 saal pehle kitni thi", "= 15"),
    ("bhai ki umar 25 hai main 3 saal chota hu meri umar kitni",
     "= 22"),
    ("didi ki umar 30 hai main 4 saal bada hu meri umar kitni",
     "= 34"),
    ("aadha kilo kitne gram", "= 500"),
    ("250 gram kitna kilo", "= 0.25"),
    ("3 metre kitne centimetre", "= 300"),
    ("150 centimetre kitne metre", "= 1.5"),
    ("72 inch kitne foot", "= 6"),
    ("5 litre kitne millilitre", "5,000"),
    ("salary 50000 hai 10 percent bonus mila total kitna",
     "55,000"),
    ("ek class me 40 bachche hai 60 percent ladkiyan kitni",
     "= 24"),
    ("ek class me 50 bachche hai 40 percent ladke kitne", "= 20"),
    ("train 80 km per ghanta 240 km kitne ghante lagege", "= 3"),
    ("doori 450 km speed 90 time kitna", "= 5"),
    ("ek kitab 350 ki 3 kitab kitni", "1,050"),
    ("12 pen 180 ke hai ek pen kitna", "= 15"),
    ("ek square ki side 9 hai area kitna", "= 81"),
    ("ek number me se 15 ghata to 35 bacha number kitna", "= 50"),
    ("bijli bill 900 hai 150 unit ek unit kitna", "= 6"),
    ("'hello world' ulta karo", "dlrow olleh"),
    ("'good morning' ulta karo", "gninrom doog"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("sir me bahut dard hai", "doctor"),
    ("pet me bahut dard hai", "doctor"),
    ("aankh me kuch gir gaya", "doctor"),
    ("bhookh lagi hai bahut", "rest"),
    ("thak gaya hu kaam karke", "rest"),
    ("garmi bahut lag rahi hai", "rest"),
    ("bahut achha kaam kiya", "Shukriya"),
])
def test_unseen_lanes(client, text, expected):
    answer = cmd(client, text)
    assert expected in answer, (text, answer)
    assert not answer.startswith("On it"), (text, answer)


def test_shopping_jodo_sequence(client):
    assert "doodh" in cmd(client, "shopping list me doodh jodo")
    assert "ande" in cmd(client, "shopping list me ande jodo")
    shown = cmd(client, "shopping list dikhao")
    assert "doodh" in shown and "ande" in shown, shown

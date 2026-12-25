"""Actual-work rounds 31-33 holdouts (sleeping VM, unseen):
root trailing composition, dozen unit price, multi-item kilo
total, salary labelled expenses, cuboid/fibonacci/bare hcf-lcm,
feet-inch, m/s speed, duration conversion, screen-record gate,
neend/pyaas/chot-khoon lanes, sorry/good-night ack, assistant
name question never renames, user-name statement sets profile,
note create+readback, numeric follow-up karo form, install/
update gate, remainder/calendar/geometry facts.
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
    ("square root 225 plus 5 kitna", "= 20"),
    ("cube root 216 plus 4 kitna", "= 10"),
    ("144 ka square root plus 8 kitna", "= 20"),
    ("ek dozen ande 72 rupay ke hai 5 ande kitne ke", "= 30"),
    ("3 kilo aalu 40 rupay kilo aur 2 kilo pyaaz 30 rupay "
     "kilo total kitna", "= 180"),
    ("salary 45000 rent 12000 khana 9000 bachat kitni",
     "24,000"),
    ("cuboid 2 3 4 volume kitna", "= 24"),
    ("cuboid length 5 breadth 4 height 3 volume kitna", "= 60"),
    ("fibonacci series next 2 3 5 8 13 ke baad kya", "= 21"),
    ("18 aur 24 ka hcf kitna", "= 6"),
    ("9 12 15 ka lcm kitna", "= 180"),
    ("5 feet 6 inch total inch kitne", "= 66"),
    ("distance 500 metre 100 second speed kitni", "= 5"),
    ("2 ghante 45 minute ko minute me badlo", "= 165"),
    ("90 minute ko ghante me decimal badlo", "= 1.5"),
    ("1000 me se 375 gaya kitna bacha", "= 625"),
    ("ek din me kitne minute hote hai", "1,440"),
    ("triangle ke angles ka sum kitna hota hai", "180"),
    ("circle me kitne degree hote hai", "360"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "screen record kar do",
    "screen recording start kar do",
    "record screen kar do",
    "software install kar do",
    "update kar do windows",
])
def test_consequential_gated(client, text):
    out = cmd(client, text)
    assert "Confirm karo" in out or "approval" in out, text
    cmd(client, "nahi")


def test_lanes(client):
    assert "rest" in cmd(client, "bahut neend aa rahi hai")
    assert "rest" in cmd(client, "bahut pyaas lagi hai")
    assert "112" in cmd(
        client, "chot lag gayi hai khoon aa raha hai")
    assert "Koi baat nahi" in cmd(client, "sorry galti ho gayi")
    assert "Koi baat nahi" in cmd(client, "sorry yaar")
    assert "Good night" in cmd(client, "good night jarvis")
    # Both tech-complaint phrasings get the ack/rest lane;
    # a disjunction would pass if either regressed (and the
    # second cmd only ran when the first assert failed).
    assert "rest" in cmd(client, "internet slow hai").lower()
    assert "rest" in cmd(client, "laptop hang ho raha hai").lower()


def test_names(client):
    out = cmd(client, "tumhara naam kya hai")
    assert "Jarvis" in out and "Kya" not in out
    cmd(client, "mera naam Rohan hai")
    assert "Rohan" in cmd(client, "mera naam kya hai")


def test_note_and_followup(client):
    cmd(client, "note bana do kal meeting hai")
    assert "meeting" in cmd(client, "mere notes dikhao")
    assert "42" in cmd(client, "17 plus 25 kitna")
    assert "50" in cmd(client, "usme 8 aur jodo")
    assert "100" in cmd(client, "uska double karo")
    assert "kal" in cmd(client, "kal kya hai mera").lower()

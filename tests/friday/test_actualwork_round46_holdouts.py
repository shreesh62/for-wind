"""Actual-work rounds 46-48 holdouts (sleeping VM, unseen):
pipe-together, reverse discount, compound quarterly word
order, loan total, bag probability, relative speed, first-N
natural, ratio colon-first, population growth, x-square /
linear equations, primes-between, factor count, bells LCM,
word arrangements, sentence word count, unlock/factory-
reset/renew/format/restore/settings-reset/public-share
gates, bukhaar/kamar/laal-aankh/ulti-jaisa/chakkar/dhadkan
health, crying/lonely/angry feeling, ruk-jao-jarvis pause,
repeat/age/shubh-ratri ack, note removal + shopping clear
confirm, suffix yaad-rakho single answer.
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
    ("ek tanki ek pipe se 2 ghante me bharti hai dusre se "
     "3 ghante me dono saath me kitne time me bharegi",
     "72 minute"),
    ("do train opposite direction me 60 aur 40 kmph se aa "
     "rahi hai relative speed kitni", "= 100"),
    ("first 10 natural numbers ka average kitna", "= 5.5"),
    ("1 se 20 tak natural numbers ka sum kitna", "= 210"),
    ("discount ke baad price 720 hai discount 20 percent "
     "tha marked price kitna", "= 900"),
    ("800 rupay 5:3 ratio me baanto bada hissa kitna",
     "= 500"),
    ("compound interest quarterly 10000 principal 8 percent "
     "rate 1 saal amount kitna", "10,824"),
    ("population 10000 hai har saal 10 percent badhti hai "
     "2 saal baad kitni", "12,100"),
    ("x square barabar 144 hai x kitna", "= 12"),
    ("3x plus 7 barabar 22 x kitna", "= 5"),
    ("10 aur 20 ke beech prime numbers kitne hai", "4 prime"),
    ("36 ke factors kitne hai", "9 factors"),
    ("do ghanti 12 aur 18 minute me bajti hai saath me "
     "phir kitne minute baad bajengi", "= 36"),
    ("loan 120000 interest 10 percent 1 saal total kitna "
     "wapas karna hoga", "132,000"),
    ("ek bag me 4 lal aur 6 neeli gende hai lal nikalne "
     "ki probability", "2/5"),
    ("MISS word ke arrangements kitne hai", "= 12"),
    ("sentence me kitne words hai 'jarvis mera dost hai "
     "aur bahut smart hai'", "= 8"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "screen unlock kar do phone ki",
    "factory reset kar do phone ko",
    "subscription renew kar do netflix ki",
    "file public share kar do sabko",
    "pendrive format kar do",
    "backup restore kar do purana wala",
    "saari settings reset kar do",
])
def test_gated(client, text):
    out = cmd(client, text)
    assert "Confirm karo" in out or "approval" in out, text
    cmd(client, "nahi")


@pytest.mark.parametrize("text", [
    "aankh laal ho gayi hai meri",
    "kamar me bahut dard hai",
    "mujhe bukhaar aa raha hai",
    "ulti jaisa lag raha hai",
    "chakkar aa rahe hai mujhe",
    "dil bahut tez dhadak raha hai",
    "main ro raha hu bahut",
    "akela feel ho raha hai mujhe",
    "bahut gussa aa raha hai",
])
def test_health_feeling_not_queued(client, text):
    out = cmd(client, text)
    assert "On it" not in out, text
    assert "Yaad rakh liya" not in out, text


def test_dialogue_lanes(client):
    assert "Paused" in cmd(client, "ruk jao jarvis")
    cmd(client, "resume")
    assert "repeat" in cmd(client, "phir se bolo jo bola tha")
    assert "sawal phir" in cmd(client, "samjha nahi phir se batao")
    assert "umar nahi" in cmd(client, "tumhari umar kitni hai")
    assert "Shubh ratri" in cmd(client, "shubh ratri jarvis")


def test_memory_sequences(client):
    cmd(client, "note bana do dentist appointment friday")
    out = cmd(client, "dentist wala note hatao")
    assert "Confirm karo" in out
    cmd(client, "haan")
    assert "dentist" not in cmd(client, "notes dikhao")
    cmd(client, "shopping list me doodh add karo")
    out = cmd(client, "shopping list saaf kar do")
    assert "Confirm karo" in out
    cmd(client, "haan")
    assert "doodh" not in cmd(client, "shopping list dikhao")
    out = cmd(client, "mera pet dog ka naam rocky hai yaad rakho")
    assert "Yaad rakh liya" in out
    assert "Samjha nahi" not in out
    assert "rocky" in cmd(client, "mere dog ka naam kya hai")

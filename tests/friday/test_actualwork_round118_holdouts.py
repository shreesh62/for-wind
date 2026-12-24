"""Actual-work rounds 118-120 holdouts (sleeping VM, unseen):
ek-unit rate general, umar other-ask, yog-antar sankhya,
shanku satah, tribhuj/vritt/varg reverse, keemat-kam,
salary-kharcha-bachat, scholarship rakam, speed samay,
missing average, halka dard health, ruko-na pause,
sahi-kaam/shabash ack, sequences.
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
    ('ek metre me 100 centimetre hote hai 8 metre me kitne centimetre honge',
     '= 800'),
    ('ek metre me 100 centimetre hote hai 3.5 metre me kitne centimetre honge',
     '= 350'),
    ('ek rupaye me 100 paise hote hai 15 rupaye me kitne paise honge',
     '= 1,500'),
    ('ek darjan me 12 ande hote hai 5 darjan me kitne ande honge',
     '= 60'),
    ('meri umar behen ki umar se 10 saal zyada hai dono ki umar ka yog 50 hai behen ki umar kitni hai',
     '= 20'),
    ('meri umar behen ki umar se 6 saal kam hai dono ki umar ka yog 40 hai behen ki umar kitni hai',
     '= 23'),
    ('meri umar bhai ki umar ki teesri hissa hai dono ki umar ka yog 48 hai bhai ki umar kitni hai',
     '= 36'),
    ('meri umar papa ki umar ki aadhi hai dono ki umar ka yog 90 hai papa ki umar kitni hai',
     '= 60'),
    ('do sankhyaon ka yog 25 hai antar 5 hai sankhyaein kaun si hai',
     'sankhyaein 10 aur 15 = 15'),
    ('do sankhyaon ka antar 6 hai yog 30 hai badi sankhya kitni hai',
     '= 18'),
    ('do sankhyaon ka yog 40 hai antar 8 hai choti sankhya kitni hai',
     '= 16'),
    ('shanku ki trijya 7 hai unchaai 12 hai satah kshetrafal kitna hoga',
     '= 459.4488'),
    ('shanku ki trijya 3 hai unchaai 4 hai satah kshetrafal kitna hoga',
     '= 75.3982'),
    ('tribhuj ka kshetrafal 60 hai aadhaar 12 hai unchaai kitni hogi',
     '= 10'),
    ('tribhuj ka kshetrafal 48 hai unchaai 8 hai aadhaar kitna hoga',
     '= 12'),
    ('vritt ki paridhi 62.832 hai trijya kitni hogi',
     '= 10'),
    ('vritt ka kshetrafal 78.54 hai trijya kitni hogi',
     '= 5'),
    ('varg ka parimap 40 hai kshetrafal kitna hoga',
     '= 100'),
    ('keemat 800 hai 25 percent kam ho gayi nayi keemat kitni hai',
     '= 600'),
    ('salary 60000 hai 30 percent kharcha hai bachat kitni hai',
     '= 42,000'),
    ('fees 100000 hai scholarship 40 percent mili scholarship ki rakam kitni hai',
     '= 40,000'),
    ('180 km jaana hai speed 45 km per ghanta hai kitna samay lagega',
     '= 4'),
    ('6 sankhyaon ka average 15 hai 5 sankhyaein 10 12 14 16 18 hai chhathi sankhya kitni hai',
     '= 20'),
])
def test_round118_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('sir me halka dard hai', 'doctor nahi hun'),
    ('pet me halka dard hai', 'doctor nahi hun'),
    ('thoda ruko na', 'Paused'),
    ('ek minute ruko na jarvis', 'Paused'),
    ('ruk jao thodi der', 'Paused'),
    ('tumne bahut sahi kaam kiya hai', 'Shukriya'),
    ('shabash jarvis bahut badhiya', 'Khushi hui'),
])
def test_round118_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round120_sequences(client):
    assert "doodh" in cmd(client, "shopping list me doodh jodo")
    assert "ande" in cmd(client, "shopping list me ande jodo")
    listed = cmd(client, "shopping list dikhao")
    assert "doodh" in listed and "ande" in listed
    cmd(client, "mera favourite rang neela hai yaad rakho")
    cmd(client, "mera favourite rang hara hai yaad rakho")
    recalled = cmd(client, "mera favourite rang kya hai")
    assert "hara" in recalled and "neela" not in recalled
    assert "gym" in cmd(client, "kal subah 7 baje gym remind "
                                 "karna")
    assert "gym" in cmd(client, "reminders dikhao")
    assert "= 100" in cmd(client, "50 ka dugna kitna hoga")
    assert "= 50" in cmd(client, "uska aadha kitna hoga")
    assert "= 60" in cmd(client, "usme 10 aur jodo")

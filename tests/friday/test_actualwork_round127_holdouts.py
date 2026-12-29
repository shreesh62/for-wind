"""Actual-work rounds 127-129 holdouts (sleeping VM, unseen):
ghadi baje-minute wrong guard, belan/shanku/vritt reverse,
kis vargmul/ghanmul, ratio guna/baante/mishran, umar word-
guna yog, byaj samay, compound kul me, speed samay/m-s/
relative, marks percent, darjan/kilo keemat, man thoda
udaas feeling, pet marod health, pause please variants,
shabash-kamaal/helpful ack, degree/property/insurance/
cheque/birth-certificate share confirm, sequences.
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
    ('ghadi me 3 baje 30 minute par sui kon kitna hoga',
     '= 75'),
    ('ghadi me 9 baje 30 minute par sui kon kitna hoga',
     '= 105'),
    ('belan ka aayatan 1130.4 hai unchaai 10 hai trijya '
     'kitni hogi', '= 5.9985'),
    ('belan ka aayatan 785 hai unchaai 10 hai trijya kitni '
     'hogi', '= 4.9987'),
    ('shanku ki trijya 3 hai unchaai 4 hai tiryak unchaai '
     'kitni hogi', '= 5'),
    ('shanku ki trijya 6 hai unchaai 8 hai tiryak unchaai '
     'kitni hogi', '= 10'),
    ('vritt ka kshetrafal 314 hai vyas kitna hoga',
     '= 19.9949'),
    ('vritt ki paridhi 62.8 hai vyas kitna hoga',
     '= 19.9899'),
    ('kis sankhya ka vargmul 15 hai', '= 225'),
    ('kis sankhya ka ghanmul 4 hai', '= 64'),
    ('kis sankhya ka vargmul 9 hai', '= 81'),
    ('do sankhyaon ka ratio 4:5 hai unka guna 320 hai badi '
     'sankhya kitni hai', '= 20'),
    ('do sankhyaon ka ratio 4:5 hai unka guna 320 hai choti '
     'sankhya kitni hai', '= 16'),
    ('do sankhyaon ka ratio 2:3 hai unka guna 150 hai badi '
     'sankhya kitni hai', '= 15'),
    ('6000 rupaye ratio 3:2 me baante bade hisse me kitne '
     'aaye', '= 3,600'),
    ('ratio 3:2 me baante kul 6000 hai chote hisse me kitne '
     'aaye', '= 2,400'),
    ('9000 rupaye ratio 5:4 me baante chote hisse me kitne '
     'aaye', '= 4,000'),
    ('paani me doodh ratio 1:4 hai kul mishran 50 litre hai '
     'doodh kitna hai', '= 40'),
    ('paani me doodh ratio 1:4 hai kul mishran 50 litre hai '
     'paani kitna hai', '= 10'),
    ('papa ki umar meri umar ki chaar guna hai yog 75 hai '
     'papa ki umar kitni hai', '= 60'),
    ('papa ki umar meri umar ki chaar guna hai yog 75 hai '
     'meri umar kitni hai', '= 15'),
    ('mummy ki umar meri umar ki teen guna hai yog 80 hai '
     'mummy ki umar kitni hai', '= 60'),
    ('sadharan byaj 1800 hai mool 12000 hai dar 5 percent '
     'hai samay kitna hai', '= 3'),
    ('sadharan byaj 900 hai mool 6000 hai dar 5 percent hai '
     'samay kitna hai', '= 3'),
    ('compound byaj me 8000 rupaye 10 percent dar se 2 saal '
     'me kul rakam kitni hogi', '= 9,680'),
    ('60 km prati ghanta ki speed se 180 km kitne ghante me '
     'tay hoga', '= 3'),
    ('45 km prati ghanta ki speed se 135 km kitne ghante me '
     'tay hoga', '= 3'),
    ('train 72 km prati ghanta chalti hai metre prati second '
     'me speed kitni hai', '= 20'),
    ('car 90 km prati ghanta chalti hai metre prati second '
     'me speed kitni hai', '= 25'),
    ('do train 60 aur 40 km prati ghanta se ek dusre ki '
     'taraf aa rahi hai relative speed kitni hai', '= 100'),
    ('do train 70 aur 50 km prati ghanta se ek dusre ki '
     'taraf aa rahi hai relative speed kitni hai', '= 120'),
    ('marks 720 aaye hai kul 900 hai percent kitna hai',
     '= 80'),
    ('80 percent marks aaye kul 900 hai marks kitne aaye',
     '= 720'),
    ('marks 350 aaye hai kul 500 hai percent kitna hai',
     '= 70'),
    ('ek darjan kele 60 rupaye hai 18 kele kitne ke honge',
     '= 90'),
    ('ek darjan ande 72 rupaye hai 6 ande kitne ke honge',
     '= 36'),
    ('5 kilo aata 250 rupaye hai 8 kilo kitne ka hoga',
     '= 400'),
    ('4 kilo chini 180 rupaye hai 10 kilo kitne ka hoga',
     '= 450'),
])
def test_round127_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('man thoda udaas hai', 'Samajh sakta hu'),
    ('dil thoda bechain hai', 'Samajh sakta hu'),
    ('pet me marod ho rahi hai', 'doctor nahi hun'),
    ('shabash tumne kamaal kar diya', 'Shukriya'),
    ('tum bahut helpful ho', 'Shukriya'),
    ('meri degree certificate share kar do kisi ko',
     'Confirm karo'),
    ('mere property ke papers share kar do kisi ko',
     'Confirm karo'),
    ('meri insurance policy share kar do kisi ko',
     'Confirm karo'),
    ('mera cheque share kar do kisi ko', 'Confirm karo'),
    ('mera birth certificate share kar do kisi ko',
     'Confirm karo'),
])
def test_round127_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'zara ek minute ruko please',
    'thoda sa thehro please',
    'bas do minute intezaar karo',
    'do minute ruko please',
])
def test_round127_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round129_sequences(client):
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

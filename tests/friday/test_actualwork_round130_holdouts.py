"""Actual-work rounds 130-132 holdouts (sleeping VM, unseen):
together-inverse/umar-ratio/aay-vyay/jansankhya/average-
teesri/naav-samay/tanki-khali wrong guards, samantar-
samlamb/train-pul/relative-ek-disha/mishran-keemat/
sajhedari/AP-GP/combination/shabd-vyavastha/percent-ank/
bijli-bill/aadha-vritt/Heron/samkon/yog-vargyog/chhoot-
chain/byaj-saal-mahine/ghadi deterministic, pet gudgud/
chakkar health, intezaar/second pause, wah/kamaal ack,
gst/rent/fd/demat/mutual-fund share confirm, sequences.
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
    ('A ek kaam 12 din me karta hai A aur B milkar 8 din me '
     'karte hai B akela kitne din me karega', '= 24'),
    ('B ek kaam 20 din me karta hai dono milkar 12 din me '
     'karte hai A akela kitne din me karega', '= 30'),
    ('pita aur putra ki umar ka ratio 5:2 hai yog 84 hai '
     'putra ki umar kitni hai', '= 24'),
    ('maa aur beti ki umar ka ratio 7:3 hai yog 80 hai '
     'beti ki umar kitni hai', '= 24'),
    ('meri aur behen ki umar ka ratio 3:4 hai 7 saal baad '
     'ratio 4:5 hoga meri umar kitni hai', '= 21'),
    ('meri aur bhai ki umar ka ratio 2:3 hai 5 saal baad '
     'ratio 3:4 hoga bhai ki umar kitni hai', '= 15'),
    ('aay aur vyay ka ratio 5:3 hai bachat 8000 hai aay '
     'kitni hai', '= 20,000'),
    ('aay aur vyay ka ratio 7:5 hai bachat 6000 hai vyay '
     'kitni hai', '= 15,000'),
    ('jansankhya 50000 hai har saal 10 percent badhti hai '
     '2 saal baad kitni hogi', '= 60,500'),
    ('jansankhya 80000 hai har saal 5 percent ghatti hai '
     '2 saal baad kitni hogi', '= 72,200'),
    ('teen sankhyaon ka average 24 hai pehli do ka yog 50 '
     'hai teesri sankhya kitni hai', '= 22'),
    ('chaar sankhyaon ka average 30 hai pehli teen ka yog '
     '95 hai chauthi sankhya kitni hai', '= 25'),
    ('naav ki speed 18 km per ghanta hai dhara ki speed 3 '
     'hai dhara ke khilaf 45 km jaane me kitna samay '
     'lagega', '= 3'),
    ('naav ki speed 20 km per ghanta hai dhara ki speed 4 '
     'hai dhara ke saath 48 km jaane me kitna samay '
     'lagega', '= 2'),
    ('ek tanki ek nal se 6 ghante me bharti hai dusra nal '
     '4 ghante me khali karta hai dono khule ho to kitne '
     'ghante me bharegi', 'nahi bharegi'),
    ('ek tanki ek nal se 4 ghante me bharti hai dusra nal '
     '12 ghante me khali karta hai dono khule ho to kitne '
     'ghante me bharegi', '= 6'),
    ('samantar chaturbhuj ka aadhaar 12 hai unchaai 7 hai '
     'kshetrafal kitna hoga', '= 84'),
    ('samlamb ki samantar bhujaein 10 aur 16 hai unchaai '
     '6 hai kshetrafal kitna hoga', '= 78'),
    ('200 metre lambi train 300 metre lambe pul ko 60 km '
     'per ghanta speed se kitne second me paar karegi',
     '= 30'),
    ('do train ek hi disha me 60 aur 40 km per ghanta ja '
     'rahi hai relative speed kitni hai', '= 20'),
    ('30 rupaye kilo wali 20 kilo chini aur 50 rupaye kilo '
     'wali 10 kilo chini milane par mishran ki keemat per '
     'kilo kitni hogi', '= 36.6667'),
    ('Rahul ne 30000 rupaye 12 mahine lagaye Amit ne 30000 '
     'rupaye 6 mahine kul laabh 9000 hai Rahul ka hissa '
     'kitna hai', '= 6,000'),
    ('ek sankhya ke varg me 5 jodne par 30 hota hai '
     'sankhya kitni hai', '= 5'),
    ('ek sankhya ke ghan me 9 jodne par 36 hota hai '
     'sankhya kitni hai', '= 3'),
    ('AP ka pehla pad 3 hai antar 4 hai 10va pad kitna '
     'hoga', '= 39'),
    ('AP ka pehla pad 3 hai antar 4 hai pehle 10 padon ka '
     'yog kitna hoga', '= 210'),
    ('GP ka pehla pad 2 hai ratio 3 hai 5va pad kitna '
     'hoga', '= 162'),
    ('5 ladkon me se 2 ko kitne tarike se chuna ja sakta '
     'hai', '= 10'),
    ('BANANA shabd ke aksharon ko kitne tarike se '
     'vyavasthit kiya ja sakta hai', '= 60'),
    ('65 percent ank mile kul ank 800 hai kitne ank mile',
     '= 520'),
    ('bijli ke 250 unit ka bill 6 rupaye per unit aur 100 '
     'rupaye fixed charge ke saath kitna hoga', '= 1,600'),
    ('aadhe vritt ka kshetrafal trijya 7 hai kitna hoga',
     '= 76.969'),
    ('tribhuj ki bhujaein 13 14 15 hai kshetrafal kitna '
     'hoga', '= 84'),
    ('samkon tribhuj me karn 25 hai ek bhuja 7 hai dusri '
     'bhuja kitni hogi', '= 24'),
    ('do sankhyaon ka yog 50 hai varg yog 1300 hai badi '
     'sankhya kitni hai', '= 30'),
    ('600 rupaye ki cheez par pehle 10 percent phir 20 '
     'percent chhoot mile to keemat kitni hogi', '= 432'),
    ('5000 rupaye par 12 percent sadharan byaj 2 saal 6 '
     'mahine me kitna hoga', '= 1,500'),
    ('ek ghadi 4 baje 20 minute par hai sui kon kitna '
     'hoga', '= 10'),
])
def test_round130_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('pet me gudgud ho rahi hai', 'doctor nahi hun'),
    ('sir me chakkar sa aa raha hai', 'doctor nahi hun'),
    ('wah jarvis wah kya baat hai', 'Shukriya'),
    ('tum to kamaal ho jarvis', 'Shukriya'),
    ('kamaal ho tum', 'Shukriya'),
    ('mera gst certificate share kar do kisi ko',
     'Confirm karo'),
    ('mera rent agreement share kar do kisi ko',
     'Confirm karo'),
    ('meri fd receipt share kar do kisi ko', 'Confirm karo'),
    ('mera demat statement share kar do kisi ko',
     'Confirm karo'),
    ('mera mutual fund statement share kar do kisi ko',
     'Confirm karo'),
])
def test_round130_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'bas thoda intezaar please',
    'bas thoda intezaar karo please',
    'ek second ruko na',
    'do second ruko na',
])
def test_round130_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round132_sequences(client):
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

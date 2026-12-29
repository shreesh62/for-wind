"""Actual-work rounds 163-165 holdouts (sleeping VM, unseen):
salary operations sequence (hike/allowance/katauti/bachat
byaj second operation dropped), ratio antar kul generic,
ausat speed speed-legs/jaana-aana, naav doori reverse speed,
train platform/pul/khamba speed-samay, byaj mahine kul and
reverses, loan mahine, thaili ek-gend/tas laal-kaala
sambhavna, vishay ausat missing, feeling/pause forms,
sequences.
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
    ('salary 70000 hai 10 percent hike mila phir 20 percent '
     'tax kata haath me kitna aayega', '= 61,600'),
    ('salary 40000 hai 25 percent hike mila phir 10 percent '
     'tax kata haath me kitna aayega', '= 45,000'),
    ('salary 90000 hai 10000 rupaye bonus mila phir 30 '
     'percent kharch ho gaya bacha kitna', '= 70,000'),
    ('salary 60000 hai 20000 rupaye kharch ho gaya phir '
     'bachat par 10 percent byaj mila kul kitna hoga',
     '= 44,000'),
    ('salary 80000 hai 10 percent tax kata phir 5000 rupaye '
     'katauti hui haath me kitna aayega', '= 67,000'),
    ('salary 50000 hai 5000 rupaye allowance mila phir 10 '
     'percent tax kata haath me kitna aayega', '= 49,500'),
    ('salary 100000 hai 40 percent kharch hota hai phir '
     'bachat par 5 percent byaj mila kul kitna hoga',
     '= 63,000'),
    ('chaar hisson ka ratio 2:3:4:6 hai bade aur chhote '
     'hisse ka antar 40 hai kul kitna hai', '= 150'),
    ('paanch hisson ka ratio 2:3:4:5:6 hai bade aur chhote '
     'hisse ka antar 40 hai kul kitna hai', '= 200'),
    ('car 60 km prati ghanta speed se 2 ghante phir 40 km '
     'prati ghanta speed se 3 ghante gayi ausat speed '
     'kitni hai', '= 48'),
    ('car jaane me 60 km prati ghanta aur aane me 40 km '
     'prati ghanta speed thi ausat speed kitni hai', '= 48'),
    ('car aane me 30 km prati ghanta aur jaane me 60 km '
     'prati ghanta speed thi ausat speed kitni hai', '= 40'),
    ('chaar vishayon ka ausat 70 hai teen vishay me 60 80 '
     'aur 65 ank hai chauthe vishay me kitne ank hai',
     '= 75'),
    ('naav dhara ke saath 4 ghante me 80 km gayi dhara ke '
     'khilaf 4 ghante me 48 km gayi naav ki speed kitni '
     'hai', '= 16'),
    ('naav dhara ke saath 4 ghante me 80 km gayi dhara ke '
     'khilaf 4 ghante me 48 km gayi dhara ki speed kitni '
     'hai', '= 4'),
    ('train 200 metre lambi hai 300 metre lambe platform '
     'ko paar karne me 25 second lage speed kitni hai km '
     'prati ghanta me', '= 72'),
    ('train 72 km prati ghanta speed se 180 metre lambi '
     'hai khamba paar karne me kitna samay lagega', '= 9'),
    ('train 90 km prati ghanta speed se 250 metre lambi '
     'hai 350 metre lambe pul ko paar karne me kitna '
     'samay lagega', '= 24'),
    ('15000 rupaye par 8 percent dar se 9 mahine baad kul '
     'rakam kitni hogi', '= 15,900'),
    ('kitne rupaye par 10 percent dar se 6 mahine me 500 '
     'rupaye sadharan byaj milega', '= 10,000'),
    ('20000 rupaye par kitne percent dar se 6 mahine me '
     '1000 rupaye sadharan byaj milega', '= 10'),
    ('20000 rupaye par 10 percent dar se kitne mahine me '
     '1000 rupaye sadharan byaj milega', '= 6'),
    ('loan 60000 rupaye hai 12 percent sadharan byaj dar '
     'se 18 mahine baad kul kitna wapas karna hoga',
     '= 70,800'),
    ('thaili me 3 laal aur 2 hari gende hai ek gend '
     'nikali hari hone ki sambhavna kitni hai', '= 0.4'),
    ('thaili me 1 laal aur 3 hari gende hai ek gend '
     'nikali laal hone ki sambhavna kitni hai', '= 0.25'),
    ('tas ke patton me se ek patta nikala laal patta '
     'aane ki sambhavna kitni hai', '= 0.5'),
    ('tas ke patton me se ek patta nikala kaala patta '
     'aane ki sambhavna kitni hai', '= 0.5'),
    ('salary 70000 hai 20 percent tax kata haath me '
     'kitna aayega', '= 56,000'),
])
def test_round163_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('aaj mera man bahut kharab hai', 'Samajh sakta hu'),
    ('mera man bahut kharab hai aaj', 'Samajh sakta hu'),
    ('mujhe aaj bilkul achha nahi lag raha',
     'Samajh sakta hu'),
    ('mera dil ghabra raha hai', 'Samajh sakta hu'),
    ('mera dil bechain hai', 'Samajh sakta hu'),
    ('mera gas bill share kar do kisi ko', 'Confirm karo'),
    ('mera atm pin share kar do kisi ko', 'secret'),
])
def test_round163_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'thodi der ke liye thehar jao na',
    'thodi der ke liye thehar jao please',
    'zara ruk jao please ek minute',
    'zara ruk jao ek minute',
])
def test_round163_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round165_sequences(client):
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
    assert "= 80" in cmd(client, "50 plus 30 kitna hai")
    assert "= 88" in cmd(client, "usme 8 aur jodo")
    assert "= 44" in cmd(client, "uska aadha kitna hoga")

"""Actual-work rounds 157-159 holdouts (sleeping VM, unseen):
salary tax-bonus/kharch-bachat-byaj, teen ratio antar kul,
ausat speed teen leg, naav dhara doori samay wrong guards;
AP/GP teen-term pad/yog, aayat chaudi, byaj kul par-order,
train khamba order, chunav haarne percent, thaili ek/do,
tas ek-patta, vastu munafa/reverse, bijli unit-par
deterministic; bhookh feeling, zara-sa-theharo pause,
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
    ('salary 80000 hai 20 percent tax kata phir 10000 rupaye '
     'bonus mila haath me kitna aayega', '= 74,000'),
    ('salary 100000 hai 10 percent tax kata phir 5000 rupaye '
     'bonus mila haath me kitna aayega', '= 95,000'),
    ('salary 50000 hai 20 percent kharch hota hai phir bachat '
     'ka 10 percent byaj mila kul kitna hoga', '= 44,000'),
    ('salary 60000 hai 25 percent kharch hota hai phir bachat '
     'ka 20 percent byaj mila kul kitna hoga', '= 54,000'),
    ('teen hisson ka ratio 1:2:3 hai bade aur chhote hisse ka '
     'antar 30 hai kul kitna hai', '= 90'),
    ('teen hisson ka ratio 2:3:4 hai bade aur chhote hisse ka '
     'antar 20 hai kul kitna hai', '= 90'),
    ('car pehle 60 km prati ghanta se 1 ghanta phir 40 km '
     'prati ghanta se 1 ghanta phir 50 km prati ghanta se 2 '
     'ghante gayi ausat speed kitni hai', '= 50'),
    ('car pehle 30 km prati ghanta se 2 ghante phir 60 km '
     'prati ghanta se 1 ghanta phir 45 km prati ghanta se 1 '
     'ghanta gayi ausat speed kitni hai', '= 41.25'),
    ('naav ki speed 10 km prati ghanta hai dhara 2 km prati '
     'ghanta hai dhara ke khilaf 24 km jaane me kitna samay '
     'lagega', '= 3'),
    ('naav ki speed 12 km prati ghanta hai dhara 3 km prati '
     'ghanta hai dhara ke saath 30 km jaane me kitna samay '
     'lagega', '= 2'),
    ('AP 3 7 11 ka dasva pad kitna hai', '= 39'),
    ('GP 2 6 18 ka paanchva pad kitna hai', '= 162'),
    ('AP 3 7 11 ke pehle das padon ka yog kitna hai', '= 210'),
    ('GP 3 6 12 ke pehle paanch padon ka yog kitna hai',
     '= 93'),
    ('aayat ka kshetrafal 96 hai lambai 12 hai chaudi kitni '
     'hai', '= 8'),
    ('aayat ka parimap 50 hai lambai 15 hai chaudi kitni hai',
     '= 10'),
    ('sadharan byaj se 10000 rupaye par 8 percent dar se 2 '
     'saal me kul rakam kitni hogi', '= 11,600'),
    ('chakravriddhi byaj se 10000 rupaye par 10 percent dar '
     'se 2 saal me kul rakam kitni hogi', '= 12,100'),
    ('train 150 metre lambi hai khamba paar karne me 54 km '
     'prati ghanta speed se kitna samay lagega second me',
     '= 10'),
    ('chunav me kul vote 20000 hai haarne wale ko 8000 vote '
     'mile jeetne wale ko kitne percent vote mile', '= 60'),
    ('thaili me 4 laal aur 6 hari gende hai ek gend laal '
     'aane ki sambhavna kitni hai', '= 0.4'),
    ('thaili me 4 laal aur 6 hari gende hai bina wapas rakhe '
     'do gend laal aane ki sambhavna kitni hai', '= 0.1333'),
    ('tas ke patto me ek patta ekka aane ki sambhavna kitni '
     'hai', '= 0.0769'),
    ('ek vastu 800 me kharidi 20 percent munafa par bechi '
     'keemat kitni hai', '= 960'),
    ('ek vastu 960 me bechi 20 percent munafa hua kharidi '
     'keemat kitni thi', '= 800'),
    ('ek vastu 450 me bechi 10 percent haani hui kharidi '
     'keemat kitni thi', '= 500'),
    ('bijli bill 200 unit par prati unit 5 rupaye aur fixed '
     'charge 100 rupaye kul bill kitna hai', '= 1,100'),
    ('salary 90000 hai 30 percent kharch hota hai bachat '
     'kitni hai', '= 63,000'),
])
def test_round157_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mujhe bahut bhookh lagi hai', 'Samajh sakta hu'),
    ('mujhe bhookh lagi hai', 'Samajh sakta hu'),
    ('mera aadhaar card share kar do kisi ko', 'Confirm karo'),
    ('mera otp share kar do kisi ko', 'secret'),
])
def test_round157_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'zara sa theharo please',
    'zara sa theharo na',
    'thodi der ruk jao please',
])
def test_round157_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round159_sequences(client):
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

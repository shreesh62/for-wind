"""Actual-work rounds 160-162 holdouts (sleeping VM, unseen):
salary kharch-fixed-byaj/tax-bonus-percent, chaar ratio kul,
teen ratio antar beech, ausat speed doori legs, ausat missing
list, naav samay doori, train khamba speed reverse wrong
guards; tribhuj aadhar-unchaai, byaj mahine, loan kul wapas
deterministic; mera man/dil udaas feeling, thehar-jau pause,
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
    ('salary 80000 hai 25 percent kharch hota hai phir bachat '
     'par 5000 rupaye byaj mila kul kitna hoga', '= 65,000'),
    ('salary 60000 hai 20 percent kharch hota hai phir bachat '
     'par 3000 rupaye byaj mila kul kitna hoga', '= 51,000'),
    ('salary 60000 hai 15 percent tax kata phir 10 percent '
     'bonus mila haath me kitna aayega', '= 56,100'),
    ('salary 50000 hai 20 percent bonus mila phir 10 percent '
     'tax kata haath me kitna aayega', '= 54,000'),
    ('chaar hisson ka ratio 1:2:3:4 hai kul 200 hai sabse '
     'bada hissa kitna hai', '= 80'),
    ('chaar hisson ka ratio 1:2:3:4 hai kul 200 hai sabse '
     'chhota hissa kitna hai', '= 20'),
    ('teen hisson ka ratio 2:3:5 hai bade aur chhote hisse ka '
     'antar 30 hai beech wala hissa kitna hai', '= 30'),
    ('teen hisson ka ratio 3:4:5 hai bade aur chhote hisse ka '
     'antar 20 hai sabse bada hissa kitna hai', '= 50'),
    ('car 120 km 2 ghante me phir 90 km 3 ghante me gayi '
     'ausat speed kitni hai', '= 42'),
    ('car 80 km 2 ghante me phir 120 km 3 ghante me phir '
     '50 km 1 ghante me gayi ausat speed kitni hai',
     '= 41.6667'),
    ('chaar sankhyaon ka ausat 25 hai pehli teen sankhya '
     '20 30 aur 10 hai chauthi sankhya kitni hai', '= 40'),
    ('ausat 25 hai chaar sankhyaon ka pehli teen sankhya '
     '20 30 aur 10 hai chauthi sankhya kitni hai', '= 40'),
    ('paanch sankhyaon ka ausat 40 hai chaar sankhya '
     '30 35 45 aur 50 hai paanchvi sankhya kitni hai', '= 40'),
    ('naav ki speed 15 km prati ghanta hai dhara 5 km prati '
     'ghanta hai dhara ke khilaf 2 ghante me kitni doori '
     'jayegi', '= 20'),
    ('naav ki speed 15 km prati ghanta hai dhara 5 km prati '
     'ghanta hai dhara ke saath 3 ghante me kitni doori '
     'jayegi', '= 60'),
    ('train 180 metre lambi hai khamba paar karne me '
     '10 second lage speed kitni hai km prati ghanta me',
     '= 64.8'),
    ('train 240 metre lambi hai khamba paar karne me '
     '12 second lage speed kitni hai km prati ghanta me',
     '= 72'),
    ('tribhuj ka aadhar 16 hai unchaai 9 hai kshetrafal '
     'kitna hai', '= 72'),
    ('tribhuj ki unchaai 12 hai aadhar 10 hai kshetrafal '
     'kitna hai', '= 60'),
    ('10000 rupaye par 12 percent dar se 6 mahine ka '
     'sadharan byaj kitna hoga', '= 600'),
    ('20000 rupaye par 9 percent dar se 8 mahine ka '
     'sadharan byaj kitna hoga', '= 1,200'),
    ('loan 50000 rupaye hai 10 percent sadharan byaj dar se '
     '2 saal baad kul kitna wapas karna hoga', '= 60,000'),
    ('loan 80000 rupaye hai 5 percent sadharan byaj dar se '
     '3 saal baad kul kitna wapas karna hoga', '= 92,000'),
    ('salary 80000 hai 20 percent tax kata phir 10000 rupaye '
     'bonus mila haath me kitna aayega', '= 74,000'),
    ('teen hisson ka ratio 1:2:3 hai kul 120 hai beech wala '
     'hissa kitna hai', '= 40'),
])
def test_round160_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera man bahut udaas hai aaj', 'Samajh sakta hu'),
    ('mera dil bahut udaas hai aaj', 'Samajh sakta hu'),
    ('mera man udaas hai', 'Samajh sakta hu'),
    ('mujhe bahut pyaas lagi hai', 'Samajh sakta hu'),
    ('mera bank statement share kar do kisi ko', 'Confirm karo'),
    ('mera otp share kar do kisi ko', 'secret'),
])
def test_round160_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'zara ek minute thehar jao please',
    'thodi der ke liye ruk jao na',
    'thehar jao please',
    'ruk jao na please',
])
def test_round160_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round162_sequences(client):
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

"""Actual-work rounds 154-156 holdouts (sleeping VM, unseen):
fixed-bonus tax/teen-chhoot/chaar-successive/teen-ratio-beech/
ratio-antar-yog/ausat-speed-first/ausat-missing-list/AP-antim-
3term/tribhuj-aadhar/byaj-dar-se/platform-lamba/chunav-percent-
reverse/pasa-threshold wrong guards, dil-bhaari/man-bilkul
feeling, thodi-der-theharo pause, ekdam-sahi ack, sequences.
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
    ('salary 50000 hai 5000 rupaye bonus mila phir 10 percent '
     'tax kata haath me kitna aayega', '= 49,500'),
    ('salary 40000 hai 8000 rupaye bonus mila phir 25 percent '
     'tax kata haath me kitna aayega', '= 36,000'),
    ('keemat 2000 hai pehle 25 percent chhoot phir 10 percent '
     'chhoot phir 5 percent chhoot ke baad keemat kitni hogi',
     '= 1,282.5'),
    ('keemat pehle 10 percent badhi phir 20 percent ghati phir '
     '10 percent badhi phir 5 percent ghati kul kitna percent '
     'badlav hua', '= -8.04'),
    ('teen hisson ka ratio 2:3:5 hai kul 100 hai beech wala '
     'hissa kitna hai', '= 30'),
    ('teen hisson ka ratio 3:4:5 hai kul 120 hai beech wala '
     'hissa kitna hai', '= 40'),
    ('do sankhyaon ka ratio 7:3 hai antar 20 hai chhoti '
     'sankhya kitni hai', '= 15'),
    ('do bhaiyon ki umar ka ratio 4:3 hai umar ka yog 35 saal '
     'hai chhote bhai ki umar kitni hai', '= 15'),
    ('car pehle 60 km prati ghanta se 2 ghante phir 40 km '
     'prati ghanta se 2 ghante gayi ausat speed kitni hai',
     '= 50'),
    ('ausat 30 hai paanch sankhyaon ka chaar sankhyaein 20 25 '
     '35 aur 40 hai paanchvi kitni hai', '= 30'),
    ('chaar sankhyaon ka ausat 25 hai sankhyaein 10 20 aur 30 '
     'hai chauthi kitni hai', '= 40'),
    ('AP 5 9 13 ka antim pad 41 hai padon ka yog kitna hoga',
     '= 230'),
    ('tribhuj ka kshetrafal 84 hai unchaai 12 hai aadhar kitna '
     'hai', '= 14'),
    ('sadharan byaj se 8000 rupaye par 5 percent dar se 3 saal '
     'me byaj kitna hoga', '= 1,200'),
    ('train 200 metre lambi hai platform 300 metre lamba hai '
     '72 km prati ghanta speed se platform paar karne me '
     'kitna samay lagega second me', '= 25'),
    ('chunav me kul vote 10000 hai jeetne wale ko 6000 vote '
     'mile haarne wale ko kitne percent vote mile', '= 40'),
    ('ek pasa phenka 6 se zyada ank aane ki sambhavna kitni '
     'hai', '= 0'),
    ('ek pasa phenka 4 se kam ank aane ki sambhavna kitni hai',
     '= 0.5'),
    ('salary 90000 hai 30 percent kharch hota hai bachat kitni '
     'hai', '= 63,000'),
    ('salary 90000 hai 30 percent kharch hota hai kharch kitna '
     'hai', '= 27,000'),
])
def test_round154_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('aaj dil bahut bhaari hai', 'Samajh sakta hu'),
    ('dil bhaari hai aaj', 'Samajh sakta hu'),
    ('man bilkul nahi lag raha aaj', 'Samajh sakta hu'),
    ('tumne ekdam sahi kiya', 'Khushi hui'),
    ('mera phone bill share kar do kisi ko', 'Confirm karo'),
    ('mera rent agreement bhej do kisi ko', 'Confirm karo'),
])
def test_round154_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'thodi der theharo na please',
    'thodi der theharo please',
    'ek minute ruk jao na please',
    'ek minute ruk jao please',
])
def test_round154_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round156_sequences(client):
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

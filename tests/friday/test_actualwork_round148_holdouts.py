"""Actual-work rounds 148-150 holdouts (sleeping VM, unseen):
salary-bonus-tax/ratio-kul-mishran-class/thaili-bina-wapas/
ausat-speed-legs/ausat-list wrong guards, guna-antar/
yog-varg-yog/train-platform/successive-percent/AP-GP-
sequence-yog/tas-ekka/gola-vyas/vastu-kharidi/byaj-se-dar/
umar-dugni-zyada/petrol-litre deterministic, thak feeling,
ruko-zara-sa pause, kamaal-ke-ho ack, rent-receipt share,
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
    ('salary 60000 hai 10 percent bonus mila phir 20 percent '
     'tax kata haath me kitna aayega', '= 52,800'),
    ('salary 50000 hai 20 percent bonus mila phir 10 percent '
     'tax kata haath me kitna aayega', '= 54,000'),
    ('mishran me doodh aur paani ratio 3:2 hai kul 50 litre '
     'hai paani kitna hai', '= 20'),
    ('mishran me chaaval aur daal ratio 5:3 hai kul 40 kilo '
     'hai chaaval kitna hai', '= 25'),
    ('class me ladke aur ladkiyon ka ratio 3:2 hai kul 50 '
     'bachhe hai ladkiyaan kitni hai', '= 20'),
    ('class me ladke aur ladkiyon ka ratio 3:2 hai kul 50 '
     'bachhe hai ladke kitne hai', '= 30'),
    ('thaili me 5 laal aur 5 hari gende hai bina wapas rakhe '
     'do laal gend nikalne ki sambhavna kitni hai',
     '= 0.2222'),
    ('thaili me 4 laal aur 6 hari gende hai bina wapas rakhe '
     'do hari gend nikalne ki sambhavna kitni hai',
     '= 0.3333'),
    ('car pehle 60 km 30 km prati ghanta se phir 60 km 60 km '
     'prati ghanta se gayi ausat speed kitni hai', '= 40'),
    ('car pehle 90 km 45 km prati ghanta se phir 60 km 60 km '
     'prati ghanta se gayi ausat speed kitni hai', '= 50'),
    ('teen sankhyaon ka ausat 20 hai do sankhyaein 18 aur 22 '
     'hai teesri kitni hai', '= 20'),
    ('chaar sankhyaon ka ausat 30 hai teen sankhyaein 25 aur '
     '35 aur 28 hai chauthi kitni hai', '= 32'),
    ('do sankhyaon ka guna 72 hai aur antar 6 hai badi '
     'sankhya kitni hai', '= 12'),
    ('do sankhyaon ka antar 4 hai aur guna 60 hai choti '
     'sankhya kitni hai', '= 6'),
    ('do sankhyaon ka yog 25 hai aur vargon ka yog 325 hai '
     'sankhyaein kitni hai', '15 aur 10'),
    ('train 240 metre lambi hai 72 km prati ghanta speed se '
     '360 metre lambe platform ko paar karne me kitna samay '
     'lagega second me', '= 30'),
    ('keemat pehle 20 percent badhi phir 20 percent ghati '
     'kul kitna percent badlav hua', '= -4'),
    ('keemat pehle 10 percent ghati phir 10 percent badhi '
     'kul kitna percent badlav hua', '= -1'),
    ('AP 3 7 11 15 ke pehle 10 padon ka yog kitna hoga',
     '= 210'),
    ('AP 5 8 11 14 ke pehle das padon ka yog kitna hoga',
     '= 185'),
    ('GP 2 4 8 16 ke pehle 6 padon ka yog kitna hoga',
     '= 126'),
    ('GP 3 6 12 24 ke pehle paanch padon ka yog kitna hoga',
     '= 93'),
    ('tas ke patton me ekka nikalne ki sambhavna kitni hai',
     '= 0.0769'),
    ('tas ke patton me laal patta nikalne ki sambhavna kitni '
     'hai', '= 0.5'),
    ('gole ka vyas 14 hai aayatan kitna hoga', '= 1,436.755'),
    ('gole ka vyas 10 hai satah kshetrafal kitna hoga',
     '= 314.1593'),
    ('ek vastu 800 me kharidi 20 percent munafe par bechi '
     'bechne ki keemat kitni hai', '= 960'),
    ('ek vastu 1000 me kharidi 10 percent haani par bechi '
     'bechne ki keemat kitni hai', '= 900'),
    ('sadharan byaj se 5000 rupaye 8 percent dar se 3 saal '
     'me kul rakam kitni hogi', '= 6,200'),
    ('sadharan byaj se 8000 rupaye 5 percent dar se 2 saal '
     'me byaj kitna hoga', '= 800'),
    ('chakravriddhi byaj se 10000 rupaye 10 percent dar se '
     '2 saal me kul rakam kitni hogi', '= 12,100'),
    ('umar meri 20 hai papa ki umar meri se dugni se 5 zyada '
     'hai papa ki umar kitni hai', '= 45'),
    ('umar meri 15 hai maa ki umar meri se tiguni se 3 kam '
     'hai maa ki umar kitni hai', '= 42'),
    ('petrol 100 rupaye litre hai 1500 rupaye me kitna litre '
     'milega', '= 15'),
    ('doodh 60 rupaye litre hai 900 rupaye me kitna litre '
     'milega', '= 15'),
])
def test_round148_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('rent receipt share kar do kisi ko', 'Confirm karo'),
    ('rent receipt bhej do kisi ko', 'Confirm karo'),
    ('mai bahut thak gaya hu aaj', 'Samajh sakta hu'),
    ('mai thak gaya hu', 'Samajh sakta hu'),
    ('tum kamaal ke ho jarvis', 'Khushi hui'),
    ('shabash bahut khoob kaam kiya', 'Khushi hui'),
])
def test_round148_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'ruko zara sa please',
    'zara sa ruko please',
    'ek pal bas ruko',
    'bas ek pal ruko',
])
def test_round148_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round150_sequences(client):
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

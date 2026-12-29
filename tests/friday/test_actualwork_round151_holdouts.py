"""Actual-work rounds 151-153 holdouts (sleeping VM, unseen):
salary-kharch-bachat/teen-ratio-kul/thaili-ek-ek/ausat-speed-
samay/yog-varg-antar/teen-successive/do-chhoot/mishran-ausat-
keemat/chunav-haarne/bonus-fixed-tax/ausat-first-list wrong
guards, train-khamba/tas-gulam/belan-vyas/byaj-dar/umar-ratio-
antar/vishay-ausat/tribhuj-unchaai/loan-kul/AP-antim/mazdoor
deterministic, man-bhaari/rona feeling, thodi-der pause,
ekdam-sahi ack, sequences.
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
    ('salary 80000 hai 25 percent kharch hota hai bachat '
     'kitni hai', '= 60,000'),
    ('salary 50000 hai 40 percent kharch hota hai bachat '
     'kitni hai', '= 30,000'),
    ('salary 80000 hai 25 percent kharch hota hai kharch '
     'kitna hai', '= 20,000'),
    ('teen hisson ka ratio 2:3:5 hai kul 100 hai sabse bada '
     'hissa kitna hai', '= 50'),
    ('teen hisson ka ratio 1:2:3 hai kul 60 hai sabse chhota '
     'hissa kitna hai', '= 10'),
    ('thaili me 5 laal aur 5 hari gende hai bina wapas rakhe '
     'ek laal aur ek hari gend nikalne ki sambhavna kitni '
     'hai', '= 0.5556'),
    ('thaili me 4 laal aur 6 hari gende hai bina wapas rakhe '
     'ek hari aur ek laal gend nikalne ki sambhavna kitni '
     'hai', '= 0.5333'),
    ('car pehle 2 ghante 40 km prati ghanta se phir 1 ghanta '
     '70 km prati ghanta se gayi ausat speed kitni hai',
     '= 50'),
    ('car pehle 3 ghante 50 km prati ghanta se phir 2 ghanta '
     '75 km prati ghanta se gayi ausat speed kitni hai',
     '= 60'),
    ('do sankhyaon ka yog 20 hai aur vargon ka antar 80 hai '
     'sankhyaein kitni hai', '12 aur 8'),
    ('do sankhyaon ke vargon ka antar 48 hai aur yog 12 hai '
     'sankhyaein kitni hai', '8 aur 4'),
    ('train 200 metre lambi hai 60 km prati ghanta speed se '
     'ek khambe ko paar karne me kitna samay lagega second '
     'me', '= 12'),
    ('keemat pehle 10 percent badhi phir 10 percent badhi '
     'phir 10 percent ghati kul kitna percent badlav hua',
     '= 8.9'),
    ('keemat pehle 20 percent ghati phir 10 percent badhi '
     'phir 10 percent badhi kul kitna percent badlav hua',
     '= -3.2'),
    ('tas ke patton me gulam nikalne ki sambhavna kitni hai',
     '= 0.0769'),
    ('tas ke patton me raani nikalne ki sambhavna kitni hai',
     '= 0.0769'),
    ('belan ka vyas 14 hai unchaai 10 hai aayatan kitna '
     'hoga', '= 1,539.3804'),
    ('sadharan byaj se 5000 rupaye par 3 saal me 1200 rupaye '
     'byaj mila dar kitni hai', '= 8'),
    ('do bhaiyon ki umar ka ratio 3:2 hai umar ka antar 10 '
     'saal hai bade bhai ki umar kitni hai', '= 30'),
    ('do behno ki umar ka ratio 5:3 hai umar ka antar 8 saal '
     'hai chhoti behen ki umar kitni hai', '= 12'),
    ('paanch vishayon me ausat 80 ank hai kul ank kitne hai',
     '= 400'),
    ('keemat 1000 hai pehle 10 percent chhoot phir 20 '
     'percent chhoot ke baad keemat kitni hogi', '= 720'),
    ('tribhuj ka kshetrafal 60 hai aadhar 12 hai unchaai '
     'kitni hai', '= 10'),
    ('loan 20000 rupaye liya 10 percent sadharan byaj se 2 '
     'saal baad kul kitna wapas karna hoga', '= 24,000'),
    ('mishran me 10 kilo chaaval 40 rupaye kilo aur 10 kilo '
     'chaaval 60 rupaye kilo milaya ausat keemat prati kilo '
     'kitni hai', '= 50'),
    ('chunav me jeetne wale ko 60 percent vote mile kul vote '
     '10000 hai haarne wale ko kitne vote mile', '= 4,000'),
    ('chunav me jeetne wale ko 60 percent vote mile kul vote '
     '10000 hai jeetne wale ko kitne vote mile', '= 6,000'),
    ('AP 2 5 8 11 ka antim pad 29 hai padon ka yog kitna '
     'hoga', '= 155'),
    ('salary 70000 hai 10 percent bonus mila phir 5000 '
     'rupaye tax kata haath me kitna aayega', '= 72,000'),
    ('ausat 25 hai chaar sankhyaon ka teen sankhyaein 20 30 '
     'aur 22 hai chauthi kitni hai', '= 28'),
    ('mazdoor 6 hai kaam 10 din me hota hai 4 mazdoor ho to '
     'kitne din lagega', '= 15'),
])
def test_round151_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('aaj man bahut bhaari hai', 'Samajh sakta hu'),
    ('man bhaari hai aaj', 'Samajh sakta hu'),
    ('mujhe rona aa raha hai', 'Samajh sakta hu'),
    ('ekdam sahi kaam kiya tumne', 'Khushi hui'),
    ('electricity bill share kar do kisi ko', 'Confirm karo'),
    ('gas bill bhej do kisi ko', 'Confirm karo'),
])
def test_round151_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'thodi der ruko na please',
    'thodi der ruko please',
    'zara theharo na',
    'theharo zara na',
])
def test_round151_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round153_sequences(client):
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

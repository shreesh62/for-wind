"""Actual-work rounds 178-180 holdouts (sleeping VM, unseen):
thaili dono-nahi/kam-se-kam/same-nahi, tas rang/suit
tasveer+rank, sikka exactly-k/kam-se-kam, pasa ya-usse,
vastu munafa percent ask, keemat successive chhoot aur /
asal reverse orders, bijli prati-unit ask, speed doori
minute reverses, class percent sides, AP/GP ordinal pad
ask-first, anupaat antar badi-chhoti, ausat kul yog,
byaj mool-first orders, feeling/share lanes, sequences.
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
    ('thaili me 4 laal 6 hari gende hai bina wapas rakhe '
     'do gende nikali dono laal nahi hone ki sambhavna '
     'kitni hai', '= 0.3333'),
    ('thaili me 4 laal 6 hari gende hai bina wapas rakhe '
     'do gende nikali kam se kam ek laal hone ki '
     'sambhavna kitni hai', '= 0.6667'),
    ('thaili me 5 laal 5 hari gende hai bina wapas rakhe '
     'do gende nikali dono same rang nahi hone ki '
     'sambhavna kitni hai', '= 0.5556'),
    ('tas ke 52 patto me se ek patta nikala laal tasveer '
     'wala patta hone ki sambhavna kitni hai', '= 0.1154'),
    ('tas ke 52 patto me se ek patta nikala hukum ka '
     'badshah hone ki sambhavna kitni hai', '= 0.0192'),
    ('ek sikka teen baar uchhala sirf ek baar chit aane '
     'ki sambhavna kitni hai', '= 0.375'),
    ('ek sikka chaar baar uchhala do baar chit aane ki '
     'sambhavna kitni hai', '= 0.375'),
    ('ek sikka teen baar uchhala kam se kam ek baar chit '
     'aane ki sambhavna kitni hai', '= 0.875'),
    ('ek pasa fenka 3 ya usse zyada aane ki sambhavna '
     'kitni hai', '= 0.6667'),
    ('ek pasa fenka 5 ya usse kam aane ki sambhavna '
     'kitni hai', '= 0.8333'),
    ('kharidi keemat 800 rupaye hai bechi keemat 1000 '
     'rupaye hai munafa percent kitna hai', '= 25'),
    ('vastu 900 rupaye me kharidi 720 rupaye me bechi '
     'haani percent kitna hai', '= 20'),
    ('keemat 1000 rupaye hai 20 percent chhoot ke baad '
     '10 percent aur chhoot lagi antim keemat kitni hai',
     '= 720'),
    ('chhoot ke baad keemat 720 rupaye hai chhoot 20 '
     'percent thi asal keemat kitni thi', '= 900'),
    ('badhi hui keemat 1200 rupaye hai badhotri 20 '
     'percent thi asal keemat kitni thi', '= 1,000'),
    ('bijli ka bill 2000 rupaye hai fixed charge 200 '
     'rupaye hai unit 300 hai prati unit kitna hai',
     '= 6'),
    ('ek train 36 km doori 30 minute me tay karti hai '
     'speed kitni hai', '= 72'),
    ('ek gaadi 90 km prati ghanta speed se 45 km doori '
     'kitne minute me tay karegi', '= 30'),
    ('doori 240 km hai speed 80 km prati ghanta hai '
     'samay kitna lagega', '= 3'),
    ('class me 50 bacche hai 20 percent absent hai '
     'present kitne hai', '= 40'),
    ('class me 40 bacche hai 30 ladke hai ladkiya '
     'percent kitna hai', '= 25'),
    ('ap ka dasva pad kitna hai pehla pad 5 hai antar '
     '3 hai', '= 32'),
    ('gp ka paanchva pad kitna hai pehla pad 2 hai guna '
     '3 hai', '= 162'),
    ('teen sankhyaon ka anupaat 2:3:5 hai antar sabse '
     'badi aur sabse chhoti me 60 hai beech wali sankhya '
     'kitni hai', '= 60'),
    ('5 sankhyaon ka ausat 30 hai kul yog kitna hai',
     '= 150'),
    ('mool 10000 rupaye hai varshik dar 12 percent hai '
     '6 mahine ka byaj kitna hai', '= 600'),
    ('mool 20000 rupaye hai dar 10 percent hai 2 saal '
     'ka chakravriddhi byaj kitna hai', '= 4,200'),
    ('mool 10000 rupaye hai dar 10 percent hai 2 saal '
     'baad kul rakam kitni hogi chakravriddhi se',
     '= 12,100'),
    ('aayat ki lambai 12 cm hai chaudi 8 cm hai parimap '
     'kitna hai', 'parimap = 40'),
    ('salary 70000 hai 20 percent tax kata haath me '
     'kitna aayega', '= 56,000'),
])
def test_round178_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('aaj mera mood bilkul kharab hai', 'Samajh sakta hu'),
    ('mera mood bahut kharab hai aaj', 'Samajh sakta hu'),
    ('mujhe aaj bilkul man nahi kar raha hai kuch karne '
     'ka', 'Samajh sakta hu'),
    ('mera joining letter share kar do kisi ko',
     'Confirm karo'),
    ('mera otp share kar do kisi ko', 'secret lagta hai'),
])
def test_round178_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round180_sequences(client):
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

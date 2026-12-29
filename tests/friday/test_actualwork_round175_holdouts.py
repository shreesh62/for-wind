"""Actual-work rounds 175-177 holdouts (sleeping VM, unseen):
thaili dono-alag 2-rang/complement, tas rang+rank/suit/
tasveer, vastu kharidi-bechi keemat forms, bijli bill
prati-unit unit ask, speed minute doori, class absent
percent ask-side, GP padon yog ask-first, sikka teen
baar, pasa dono/se-zyada, anupaat colon kul/antar,
ausat missing sankhyaon, feeling/share forms, sequences.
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
    ('thaili me 5 laal 5 hari gende hai bina wapas rakhe '
     'do gende nikali dono alag rang ki hone ki sambhavna '
     'kitni hai', '= 0.5556'),
    ('thaili me 3 laal 7 hari gende hai bina wapas rakhe '
     'do gende nikali dono alag rang ki hone ki sambhavna '
     'kitni hai', '= 0.4667'),
    ('thaili me 6 laal 4 hari gende hai ek gend nikali '
     'laal nahi hone ki sambhavna kitni hai', '= 0.4'),
    ('thaili me 8 laal 2 hari gende hai ek gend nikali '
     'hari nahi hone ki sambhavna kitni hai', '= 0.8'),
    ('tas ke 52 patto me se ek patta nikala laal badshah '
     'hone ki sambhavna kitni hai', '= 0.0385'),
    ('tas ke 52 patto me se ek patta nikala kaala ekka '
     'hone ki sambhavna kitni hai', '= 0.0385'),
    ('tas ke 52 patto me se ek patta nikala hukum ka '
     'patta hone ki sambhavna kitni hai', '= 0.25'),
    ('tas ke 52 patto me se ek patta nikala tasveer wala '
     'patta hone ki sambhavna kitni hai', '= 0.2308'),
    ('tas ke 52 patto me se ek patta nikala laal patta '
     'hone ki sambhavna kitni hai', '= 0.5'),
    ('kharidi keemat 800 rupaye hai 25 percent munafa par '
     'becha bechi keemat kitni hai', '= 1,000'),
    ('kharidi keemat 500 rupaye hai 20 percent haani par '
     'becha bechi keemat kitni hai', '= 400'),
    ('bechi keemat 720 rupaye hai 20 percent haani hui '
     'kharidi keemat kitni thi', '= 900'),
    ('bechi keemat 1250 rupaye hai 25 percent munafa hua '
     'kharidi keemat kitni thi', '= 1,000'),
    ('kharidi keemat 1000 rupaye hai bechi keemat 800 '
     'rupaye hai haani kitni hai', '= 200'),
    ('kharidi keemat 600 rupaye hai bechi keemat 750 '
     'rupaye hai munafa kitna hai', '= 150'),
    ('bijli ka bill 1250 rupaye hai prati unit 5 rupaye '
     'hai unit kitne hai', '= 250'),
    ('bijli ka bill 900 rupaye hai fixed charge 100 '
     'rupaye hai prati unit 4 rupaye hai unit kitne hai',
     '= 200'),
    ('ek train 72 km prati ghanta speed se 30 minute me '
     'kitni doori jayegi', '= 36'),
    ('ek gaadi 90 km prati ghanta speed se 20 minute me '
     'kitni doori jayegi', '= 30'),
    ('class me 45 bacche hai 36 present hai absent '
     'percent kitna hai', '= 20'),
    ('class me 40 bacche hai 30 present hai present '
     'percent kitna hai', '= 75'),
    ('gp ke pehle 5 padon ka yog kitna hai pehla pad 2 '
     'hai guna 3 hai', '= 242'),
    ('gp ke pehle 4 padon ka yog kitna hai pehla pad 5 '
     'hai guna 2 hai', '= 75'),
    ('ek sikka teen baar uchhala teeno baar chit aane ki '
     'sambhavna kitni hai', '= 0.125'),
    ('ek sikka chaar baar uchhala chaaro baar pat aane '
     'ki sambhavna kitni hai', '= 0.0625'),
    ('do pase fenke dono par 6 aane ki sambhavna kitni '
     'hai', '= 0.0278'),
    ('ek pasa fenka 4 se zyada aane ki sambhavna kitni '
     'hai', '= 0.3333'),
    ('ek pasa fenka 2 se kam aane ki sambhavna kitni hai',
     '= 0.1667'),
    ('teen sankhyaon ka anupaat 2:3:5 hai kul yog 100 '
     'hai beech wali sankhya kitni hai', '= 30'),
    ('do sankhyaon ka anupaat 3:7 hai antar 40 hai badi '
     'sankhya kitni hai', '= 70'),
    ('do sankhyaon ka anupaat 5:9 hai antar 28 hai '
     'chhoti sankhya kitni hai', '= 35'),
    ('5 sankhyaon ka ausat 20 hai chaar sankhya 10 15 25 '
     '30 hai paanchvi sankhya kitni hai', '= 20'),
    ('salary 70000 hai 20 percent tax kata haath me '
     'kitna aayega', '= 56,000'),
])
def test_round175_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('aaj mera dil bilkul nahi lag raha hai',
     'Samajh sakta hu'),
    ('mera dil bilkul nahi lag raha hai aaj',
     'Samajh sakta hu'),
    ('mujhe aaj bahut bechaini lag rahi hai',
     'Samajh sakta hu'),
    ('mera man aaj bahut kharab hai', 'Samajh sakta hu'),
    ('mera dil aaj bahut kharab hai', 'Samajh sakta hu'),
    ('mera experience letter share kar do kisi ko',
     'Confirm karo'),
    ('mera bank account number share kar do kisi ko',
     'Password chat'),
])
def test_round175_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round177_sequences(client):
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

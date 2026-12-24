"""Actual-work rounds 172-174 holdouts (sleeping VM, unseen):
salary sequence fixed op without rupaye dropped, tankhwah
sequence garbage, thaili 3-rang, tas rank, aayat parimap
antar side, keemat chhoot reverse/badhi rakam, vastu munafa
percent from prices, gst amount/sahit reverse, bijli
reverse, jaana-aana kul samay, speed-se samay, class
ladki/ladka percent + present reverse, byaj varshik mahine
reverses, AP yog ask-first, GP guna ordinal, combination
logo, sikka do baar, feeling/share/ack forms, sequences.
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
    ('meri salary 50000 hai pehle 10 percent hike mila phir '
     '20 percent tax kata phir 5000 bonus mila haath me '
     'kitna aayega', '= 49,000'),
    ('meri tankhwah 40000 hai 5000 allowance mila phir '
     '10 percent tax kata phir 20 percent kharch hua '
     'bachat kitni hai', '= 32,400'),
    ('meri tankhwah 50000 hai 20 percent kharch hua phir '
     '5000 bonus mila bachat kitni hai', '= 45,000'),
    ('meri vetan 60000 hai 10000 allowance mila phir '
     '10 percent tax kata haath me kitna aayega', '= 63,000'),
    ('thaili me 4 laal 3 hari aur 2 neeli gende hai ek gend '
     'nikali hari hone ki sambhavna kitni hai', '= 0.3333'),
    ('thaili me 4 laal 3 hari aur 2 neeli gende hai bina '
     'wapas rakhe do gende nikali dono hari hone ki '
     'sambhavna kitni hai', '= 0.0833'),
    ('thaili me 2 laal 3 hari aur 5 neeli gende hai bina '
     'wapas rakhe do gende nikali dono alag rang ki hone ki '
     'sambhavna kitni hai', '= 0.6889'),
    ('tas ke 52 patto me se ek patta nikala badshah hone ki '
     'sambhavna kitni hai', '= 0.0769'),
    ('aayat ka parimap 50 cm hai lambai chaudi se 5 cm '
     'zyada hai lambai kitni hai', '= 15'),
    ('aayat ka parimap 50 cm hai lambai chaudi se 5 cm '
     'zyada hai kshetrafal kitna hai', '= 150'),
    ('chhoot ke baad keemat 1600 rupaye hai 20 percent '
     'chhoot mili thi asal keemat kitni thi', '= 2,000'),
    ('badhi ke baad keemat 1250 rupaye hai 25 percent '
     'badhi thi asal keemat kitni thi', '= 1,000'),
    ('keemat 800 rupaye hai 25 percent badhi badhi hui '
     'rakam kitni hai', '= 200'),
    ('600 rupaye ki vastu 900 rupaye me bechi munafa '
     'percent kitna hai', '= 50'),
    ('900 rupaye ki vastu 720 rupaye me bechi haani '
     'percent kitna hai', '= 20'),
    ('1000 rupaye ki keemat par 18 percent gst lagega gst '
     'kitna lagega', '= 180'),
    ('gst sahit keemat 1180 rupaye hai 18 percent gst hai '
     'bina gst keemat kitni hai', '= 1,000'),
    ('gst sahit keemat 1180 rupaye hai 18 percent gst hai '
     'gst kitna hai', '= 180'),
    ('bijli ka bill 1700 rupaye hai fixed charge 200 '
     'rupaye hai prati unit 5 rupaye hai unit kitne hai',
     '= 300'),
    ('bijli ke 300 unit ka bill 1500 rupaye hai prati unit '
     'keemat kitni hai', '= 5'),
    ('120 km jaana 40 km prati ghanta aur aana 60 km prati '
     'ghanta kul samay kitna lagega', '= 5'),
    ('ek gaadi 60 km prati ghanta speed se 180 km kitne '
     'ghante me jayegi', '= 3'),
    ('class me 60 bacche hai 40 percent ladkiya hai ladke '
     'kitne hai', '= 36'),
    ('class me 60 bacche hai 40 percent ladkiya hai '
     'ladkiya kitni hai', '= 24'),
    ('class me 30 bacche present hai ye kul baccho ka '
     '75 percent hai kul bacche kitne hai', '= 40'),
    ('class me 40 bacche hai 10 bacche absent hai present '
     'percent kitna hai', '= 75'),
    ('6 mahine ka byaj 600 rupaye hai 12 percent varshik '
     'byaj dar hai mool kitna hai', '= 10,000'),
    ('mool 10000 rupaye hai 6 mahine ka byaj 600 rupaye '
     'hai varshik byaj dar kitni hai', '= 12'),
    ('mool 10000 rupaye hai 12 percent varshik byaj dar '
     'hai byaj 600 rupaye hone me kitne mahine lagege',
     '= 6'),
    ('ap ke pehle 10 padon ka yog kitna hai pehla pad 5 '
     'hai antar 3 hai', '= 185'),
    ('gp ka pehla pad 3 hai guna 2 hai chhatha pad kitna '
     'hai', '= 96'),
    ('5 logo me se 2 logo ko kitne tariko se chuna ja '
     'sakta hai', '= 10'),
    ('ek sikka do baar uchhala dono baar chit aane ki '
     'sambhavna kitni hai', '= 0.25'),
    ('salary 70000 hai 20 percent tax kata haath me kitna '
     'aayega', '= 56,000'),
])
def test_round172_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('aaj mera man bilkul nahi lag raha hai',
     'Samajh sakta hu'),
    ('mujhe aaj bahut udaas lag raha hai',
     'Samajh sakta hu'),
    ('mera man aaj bahut bechain hai', 'Samajh sakta hu'),
    ('mera man bilkul nahi lag raha hai aaj',
     'Samajh sakta hu'),
    ('mera joining letter share kar do kisi ko',
     'Confirm karo'),
    ('mera relieving letter share kar do kisi ko',
     'Confirm karo'),
    ('mera bank account number share kar do kisi ko',
     'Password chat'),
    ('tumne sach me bahut achha kaam kiya hai', 'Shukriya'),
    ('tumne sach mein bahut badhiya kaam kiya hai',
     'Shukriya'),
])
def test_round172_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round174_sequences(client):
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

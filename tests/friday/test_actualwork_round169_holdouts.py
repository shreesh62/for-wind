"""Actual-work rounds 169-171 holdouts (sleeping VM, unseen):
tankhwah kharch-percent bachat-ask memory-asked, ratio
named-antar specific hissa wrong, bijli fixed charge dropped,
ausat speed jaana-aana doori averaged, thaili mixed, aayat
parimap side/kshetrafal, keemat chhoot amount/deni, vastu
munafa amount, gst forward, class percent present count,
byaj varshik mahine model lane, feeling/pause/share/ack
forms, sequences.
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
    ('meri tankhwah 80000 hai 25 percent kharch hota hai '
     'bachat kitni hai', '= 60,000'),
    ('meri tankhwah 60000 hai 25 percent bachat hoti hai '
     'kharch kitna hai', '= 45,000'),
    ('salary 50000 hai 40 percent kharch hota hai bachat '
     'kitni hai', '= 30,000'),
    ('teen hisson ka ratio 2:3:5 hai bade aur beech wale '
     'hisse ka antar 20 hai bada hissa kitna hai', '= 50'),
    ('teen hisson ka ratio 2:3:5 hai bade aur beech wale '
     'hisse ka antar 20 hai beech wala hissa kitna hai',
     '= 30'),
    ('teen hisson ka ratio 1:3:6 hai beech aur chhote '
     'hisse ka antar 20 hai chhota hissa kitna hai', '= 10'),
    ('teen hisson ka ratio 1:3:6 hai beech aur chhote '
     'hisse ka antar 20 hai bada hissa kitna hai', '= 60'),
    ('thaili me 3 laal aur 2 hari gende hai bina wapas '
     'rakhe do gende nikali ek laal ek hari hone ki '
     'sambhavna kitni hai', '= 0.6'),
    ('thaili me 4 neeli aur 4 hari gende hai bina wapas '
     'rakhe do gende nikali dono alag rang ki hone ki '
     'sambhavna kitni hai', '= 0.5714'),
    ('aayat ka parimap 36 cm hai chaudi 8 cm hai lambai '
     'kitni hai', '= 10'),
    ('aayat ki lambai 20 cm hai parimap 60 cm hai '
     'kshetrafal kitna hai', '= 200'),
    ('keemat 2000 rupaye hai 15 percent chhoot mili '
     'chhoot kitni hai', '= 300'),
    ('keemat 2000 rupaye hai 15 percent chhoot mili deni '
     'keemat kitni hai', '= 1,700'),
    ('keemat 1000 rupaye hai 10 percent badhi phir 10 '
     'percent ghati phir 10 percent badhi antim keemat '
     'kitni hai', '= 1,089'),
    ('800 rupaye ki vastu 25 percent munafe par bechi '
     'munafa kitna hua', '= 200'),
    ('1500 rupaye ki vastu 20 percent haani par bechi '
     'haani kitni hui', '= 300'),
    ('1000 rupaye me bechi vastu par 200 rupaye munafa '
     'hua kharidi keemat kitni thi', '= 800'),
    ('bijli ke 250 unit hai prati unit 6 rupaye hai '
     'fixed charge 100 rupaye hai bill kitna aayega',
     '= 1,600'),
    ('18 percent gst lagakar 1000 rupaye ki keemat gst '
     'sahit kitni hogi', '= 1,180'),
    ('1000 rupaye ki keemat par 18 percent gst lagega '
     'kul kitna dena hoga', '= 1,180'),
    ('120 km jaana 40 km prati ghanta aur aana 60 km '
     'prati ghanta ausat speed kitni hai', '= 48'),
    ('90 km aana 30 km prati ghanta aur jaana 45 km '
     'prati ghanta ausat speed kitni hai', '= 36'),
    ('class me 40 bacche hai 75 percent present hai '
     'kitne bacche present hai', '= 30'),
    ('class me 50 bacche hai 80 percent present hai '
     'kitne bacche absent hai', '= 10'),
    ('mool 10000 rupaye hai 12 percent varshik byaj dar '
     'hai 6 mahine ka byaj kitna hai', '= 600'),
    ('mool 20000 rupaye hai 10 percent varshik byaj dar '
     'hai 9 mahine baad kul rakam kitni hogi', '= 21,500'),
    ('salary 70000 hai 20 percent tax kata haath me '
     'kitna aayega', '= 56,000'),
])
def test_round169_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('aaj mujhe kuch bhi achha nahi lag raha',
     'Samajh sakta hu'),
    ('mujhe kuch achha nahi lag raha aaj',
     'Samajh sakta hu'),
    ('mujhe bahut akela lag raha hai aaj',
     'Samajh sakta hu'),
    ('akela lag raha hai mujhe', 'Samajh sakta hu'),
    ('mera man aaj kisi kaam me nahi lag raha',
     'Samajh sakta hu'),
    ('mera college admission letter share kar do kisi ko',
     'Confirm karo'),
    ('mera scholarship letter share kar do kisi ko',
     'Confirm karo'),
    ('mera debit card pin share kar do kisi ko',
     'Password chat'),
    ('tumne bahut badhiya kaam kiya hai', 'Khushi hui'),
])
def test_round169_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'zara teen minute thehar jao na',
    'zara chaar minute thehar jao na',
    'thodi der thehar jao please',
    'thodi der thehar jao na',
])
def test_round169_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round171_sequences(client):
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

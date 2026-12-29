"""Actual-work rounds 166-168 holdouts (sleeping VM, unseen):
tankhwah bachat amount memory-asked, ratio named-pair antar
kul wrong, thaili bina-wapas dono same rang, aayat lambai
kshetrafal chaudi, keemat badhi-ghati antim, vastu
munafa/haani bechi/kharidi, bijli unit-hai prati-unit bill,
gst percent-first sahit keemat model lane, feeling/pause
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
    ('meri tankhwah 45000 hai 20 percent bachat hoti hai '
     'bachat kitni hai', '= 9,000'),
    ('salary 60000 hai 15 percent bachat hoti hai bachat '
     'kitni hai', '= 9,000'),
    ('vetan 50000 hai 30 percent kharch hota hai kharch '
     'kitna hai', '= 15,000'),
    ('teen hisson ka ratio 2:3:5 hai bade aur beech wale '
     'hisse ka antar 20 hai kul kitna hai', '= 100'),
    ('teen hisson ka ratio 1:3:6 hai beech aur chhote '
     'hisse ka antar 20 hai kul kitna hai', '= 100'),
    ('paanch hisson ka ratio 2:4:6:8:10 hai bade aur beech '
     'wale hisse ka antar 20 hai kul kitna hai', '= 150'),
    ('thaili me 3 laal aur 2 hari gende hai bina wapas '
     'rakhe do gende nikali dono laal hone ki sambhavna '
     'kitni hai', '= 0.3'),
    ('thaili me 3 laal aur 2 hari gende hai bina wapas '
     'rakhe do gende nikali dono hari hone ki sambhavna '
     'kitni hai', '= 0.1'),
    ('thaili me 5 neeli aur 5 hari gende hai bina wapas '
     'rakhe do gende nikali dono neeli hone ki sambhavna '
     'kitni hai', '= 0.2222'),
    ('aayat ki lambai 18 cm hai kshetrafal 162 varg cm '
     'hai chaudi kitni hai', '= 9'),
    ('aayat ki chaudi 12 cm hai kshetrafal 180 varg cm '
     'hai lambai kitni hai', '= 15'),
    ('keemat 1000 rupaye hai 10 percent badhi phir 10 '
     'percent ghati antim keemat kitni hai', '= 990'),
    ('keemat 500 rupaye hai 20 percent ghati phir 20 '
     'percent badhi antim keemat kitni hai', '= 480'),
    ('keemat 1000 rupaye hai 20 percent chhoot phir 10 '
     'percent badhi antim keemat kitni hai', '= 880'),
    ('800 rupaye ki vastu 25 percent munafe par bechi '
     'bechi keemat kitni hai', '= 1,000'),
    ('1500 rupaye ki vastu 20 percent haani par bechi '
     'bechi keemat kitni hai', '= 1,200'),
    ('1200 rupaye me bechi vastu par 20 percent haani hui '
     'kharidi keemat kitni thi', '= 1,500'),
    ('1500 rupaye me bechi vastu par 25 percent munafa '
     'hua kharidi keemat kitni thi', '= 1,200'),
    ('bijli ke 250 unit hai prati unit 6 rupaye hai bill '
     'kitna aayega', '= 1,500'),
    ('bijli ke 180 unit hai prati unit 5 rupaye hai bill '
     'kitna aayega', '= 900'),
    ('18 percent gst sahit keemat 1180 rupaye hai bina '
     'gst keemat kitni hai', '= 1,000'),
    ('12 percent gst sahit keemat 1120 rupaye hai bina '
     'gst keemat kitni hai', '= 1,000'),
    ('salary 70000 hai 20 percent tax kata haath me '
     'kitna aayega', '= 56,000'),
])
def test_round166_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mujhe aaj bilkul theek nahi lag raha',
     'Samajh sakta hu'),
    ('mujhe bilkul theek nahi lag raha aaj',
     'Samajh sakta hu'),
    ('mujhe aaj theek nahi lag raha hai', 'Samajh sakta hu'),
    ('mera water bill share kar do kisi ko', 'Confirm karo'),
    ('mera otp share kar do kisi ko', 'secret'),
])
def test_round166_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'zara ek minute thehar jao na',
    'zara do minute thehar jao na',
    'ek minute thehar jao please',
    'zara thehar jao na please',
])
def test_round166_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round168_sequences(client):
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

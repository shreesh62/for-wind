"""Actual-work rounds 199-201 holdouts (sleeping VM, unseen):
tas kaali rang+category, do pase sam/visham, pasa se
bada/kam, sadharan kul rakam mool-first, class kul
ladkiya/ladke percent, speed se samay, lanes, sequences.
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
    ('tas ke 52 patto me se do patte bina wapas nikale dono '
     'kaali tasveer hone ki sambhavna kitni hai', '= 0.0113'),
    ('tas ke 52 patto me se teen patte bina wapas nikale '
     'teeno kaali tasveer hone ki sambhavna kitni hai',
     '= 0.0009'),
    ('tas ke 52 patto me se do patte bina wapas nikale dono '
     'kaali raani hone ki sambhavna kitni hai', '= 0.0008'),
    ('do pase fenke dono sam ank aane ki sambhavna kitni '
     'hai', '= 0.25'),
    ('do pase fenke dono visham ank aane ki sambhavna kitni '
     'hai', '= 0.25'),
    ('do pase fenke ek sam aur ek visham ank aane ki '
     'sambhavna kitni hai', '= 0.5'),
    ('do pase fenke ek visham aur ek sam ank aane ki '
     'sambhavna kitni hai', '= 0.5'),
    ('ek pasa fenka 3 se bada ank aane ki sambhavna kitni '
     'hai', '= 0.5'),
    ('ek pasa fenka 4 ya usse bada ank aane ki sambhavna '
     'kitni hai', '= 0.5'),
    ('ek pasa fenka 2 se kam ank aane ki sambhavna kitni '
     'hai', '= 0.1667'),
    ('mool 20000 rupaye hai dar 5 percent hai 2 saal me '
     'sadharan byaj ke saath kul rakam kitni hogi',
     '= 22,000'),
    ('mool 9000 rupaye hai dar 10 percent hai 6 mahine me '
     'sadharan byaj ke saath kul rakam kitni hogi', '= 9,450'),
    ('class me kul 60 bacche hai 24 ladkiya hai ladke kitne '
     'percent hai', '= 60'),
    ('class me kul 50 bacche hai 20 ladke hai ladkiya kitne '
     'percent hai', '= 60'),
    ('class me kul 40 bacche hai 10 ladkiya hai ladkiya '
     'kitne percent hai', '= 25'),
    ('ek gaadi 60 km prati ghanta ki speed se 180 km kitne '
     'samay me jayegi', '= 3'),
    ('ek bus 40 km prati ghanta ki speed se 120 km kitne '
     'samay me jayegi', '= 3'),
    ('ek train 80 km prati ghanta speed se 240 km kitne '
     'samay me jayegi', '= 3'),
    # already-correct neighbours from the same probe round
    ('tas ke 52 patto me se chaar patte bina wapas nikale '
     'chaaro laal hone ki sambhavna kitni hai', '= 0.0552'),
    ('thaili me 5 laal aur 5 hari gende hai teen gende bina '
     'wapas nikali teeno laal hone ki sambhavna kitni hai',
     '= 0.0833'),
    ('mool 5000 rupaye hai dar 10 percent hai 2 saal me '
     'chakravriddhi kul rakam kitni hogi', '= 6,050'),
    ('ek keemat 8000 rupaye hai pehle 10 percent badhi phir '
     '10 percent ghati nayi keemat kitni hai', '= 7,920'),
])
def test_round199_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera dil aaj bilkul bechain hai kuch karne ka man '
     'nahi hai', 'Samajh sakta hu'),
    ('zara thodi der aur thehar jao please', 'Paused'),
    ('bas zara thodi der aur thehar jao', 'Paused'),
    ('zara thoda sa aur ruko please', 'Paused'),
    ('tumne sach me bahut badhiya kaam kiya hai', 'Shukriya'),
    ('mera relieving letter kisi ko bhej do', 'Confirm karo'),
    ('mera otp kisi ko bhej do',
     'Password chat mein mat bhejo'),
    ('mere pet me bahut tez dard hai', 'doctor'),
    ('volume 50 percent kar do', 'Queued'),
])
def test_round199_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round201_sequences(client):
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

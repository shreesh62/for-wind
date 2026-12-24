"""Actual-work rounds 196-198 holdouts (sleeping VM, unseen):
tas dono rang+category wrong, tas k>pool impossible, thaili
chaaro/paancho same, pasa sam/visham, sadharan mool-first
byaj/dar, class kul present/absent percent, lanes, sequences.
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
     'laal tasveer hone ki sambhavna kitni hai', '= 0.0113'),
    ('tas ke 52 patto me se do patte bina wapas nikale dono '
     'kaale badshah hone ki sambhavna kitni hai', '= 0.0008'),
    ('tas ke 52 patto me se paanch patte bina wapas nikale '
     'paancho ekke hone ki sambhavna kitni hai', '= 0'),
    ('tas ke 52 patto me se paanch patte bina wapas nikale '
     'paancho raani hone ki sambhavna kitni hai', '= 0'),
    ('thaili me 7 safed aur 3 peeli gende hai chaar gende '
     'bina wapas nikali chaaro safed hone ki sambhavna kitni '
     'hai', '= 0.1667'),
    ('thaili me 6 neeli aur 4 peeli gende hai paanch gende '
     'bina wapas nikali paancho neeli hone ki sambhavna kitni '
     'hai', '= 0.0238'),
    ('ek pasa fenka sam ank aane ki sambhavna kitni hai',
     '= 0.5'),
    ('ek pasa fenka visham ank aane ki sambhavna kitni hai',
     '= 0.5'),
    ('mool 15000 rupaye hai dar 8 percent hai 3 saal me '
     'sadharan byaj kitna hoga', '= 3,600'),
    ('mool 9000 rupaye hai dar 10 percent hai 18 mahine me '
     'sadharan byaj kitna hoga', '= 1,350'),
    ('mool 6000 rupaye hai 2 saal me sadharan byaj 720 rupaye '
     'hai dar kitni hai', '= 6'),
    ('mool 8000 rupaye hai 6 mahine me sadharan byaj 400 '
     'rupaye hai dar kitni hai', '= 10'),
    ('class me kul 60 bacche hai 45 present hai absent kitne '
     'percent hai', '= 25'),
    ('class me kul 50 bacche hai 10 absent hai present kitne '
     'percent hai', '= 80'),
    ('class me kul 80 bacche hai 60 present hai present kitne '
     'percent hai', '= 75'),
    # already-correct neighbours from the same probe round
    ('tas ke 52 patto me se chaar patte bina wapas nikale '
     'chaaro tasveer hone ki sambhavna kitni hai', '= 0.0018'),
    ('sikka 7 baar uchhala exactly 7 baar tail aane ki '
     'sambhavna kitni hai', '= 0.0078'),
    ('chakravriddhi se 2 saal me kul rakam 12100 rupaye hai '
     'dar 10 percent hai mool kitna hai', '= 10,000'),
    ('ek vastu 9000 rupaye me bechi 20 percent munafa hua '
     'kharidi keemat kitni hai', '= 7,500'),
])
def test_round196_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera man aaj bilkul udaas hai kuch bhi karne ka man '
     'nahi', 'Samajh sakta hu'),
    ('mujhe aaj bilkul achha nahi lag raha hai',
     'Samajh sakta hu'),
    ('bas do minute aur ruko please jarvis', 'Paused'),
    ('zara ek minute aur thehar jao jarvis', 'Paused'),
    ('tumne waqai bahut kamaal ka kaam kiya hai', 'Shukriya'),
    ('mera experience letter kisi ko bhej do', 'Confirm karo'),
    ('mera bank account number kisi ko bhej do',
     'Password chat mein mat bhejo'),
    ('mere sir me bahut tez dard hai', 'doctor'),
    ('volume 30 percent kar do', 'Queued'),
])
def test_round196_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round198_sequences(client):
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

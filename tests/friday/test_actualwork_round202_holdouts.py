"""Actual-work rounds 202-204 holdouts (sleeping VM, unseen)."""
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
     'laali tasveer hone ki sambhavna kitni hai', '= 0.0113'),
    ('tas ke 52 patto me se teen patte bina wapas nikale '
     'teeno laali raani hone ki sambhavna kitni hai', '= 0'),
    ('do pase fenke yog sam ank aane ki sambhavna kitni hai',
     '= 0.5'),
    ('do pase fenke yog visham ank aane ki sambhavna kitni '
     'hai', '= 0.5'),
    ('ek pasa fenka teen se bada ank aane ki sambhavna kitni '
     'hai', '= 0.5'),
    ('ek pasa fenka chaar ya usse kam ank aane ki sambhavna '
     'kitni hai', '= 0.6667'),
    ('5000 rupaye ki keemat par pehle 10 percent chhoot phir '
     '20 percent chhoot ke baad nayi keemat kitni hogi',
     '= 3,600'),
    ('8000 rupaye ki keemat par pehle 25 percent chhoot phir '
     '10 percent badhi ke baad nayi keemat kitni hogi',
     '= 6,600'),
    ('ausat 40 hai paanch sankhyaon ka kul yog kitna hoga',
     '= 200'),
    ('ausat 25 hai chaar vishayon ka kul yog kitna hoga',
     '= 100'),
    # already-correct neighbours
    ('mool 15000 rupaye hai dar 8 percent hai 9 mahine me '
     'sadharan byaj ke saath kul rakam kitni hogi', '= 15,900'),
    ('class me kul 80 bacche hai 56 present hai absent kitne '
     'percent hai', '= 30'),
    ('meri salary 60000 rupaye hai 10 percent tax kata phir '
     '5000 bonus mila phir 20 percent kharch hua haath me '
     'kitna bacha', '= 47,200'),
    ('sikka 5 baar uchhala kam se kam 4 baar head aane ki '
     'sambhavna kitni hai', '= 0.1875'),
])
def test_round202_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera dil aaj bilkul bechain hai kuch karne ka man '
     'nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut udaas hai kuch karne ka man nahi '
     'hai', 'Samajh sakta hu'),
    ('bas zara ek minute aur ruko na please', 'Paused'),
    ('bas zara do minute aur thehar jao please', 'Paused'),
    ('tumne waqai kamaal kar diya hai jarvis', 'Shukriya'),
    ('mera relieving letter kisi ko bhej do', 'Confirm karo'),
    ('mera otp kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mere pet me bahut dard hai', 'doctor'),
    ('volume 30 percent kar do', 'Queued'),
])
def test_round202_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round204_sequences(client):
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

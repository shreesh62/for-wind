"""Actual-work rounds 205-207 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog 7 se bada aane ki sambhavna kitni hai',
     '= 0.4167'),
    ('do pase fenke yog saat se bada aane ki sambhavna kitni '
     'hai', '= 0.4167'),
    ('do pase fenke yog 9 se kam aane ki sambhavna kitni hai',
     '= 0.7222'),
    ('do pase fenke yog 10 ya usse zyada aane ki sambhavna '
     'kitni hai', '= 0.1667'),
    ('do pase fenke yog 5 ya usse kam aane ki sambhavna kitni '
     'hai', '= 0.2778'),
    ('do pase fenke dono ank sam hone ki sambhavna kitni hai',
     '= 0.25'),
    ('do pase fenke dono ank visham hone ki sambhavna kitni '
     'hai', '= 0.25'),
    ('do pase fenke ek ank sam ek ank visham hone ki '
     'sambhavna kitni hai', '= 0.5'),
    ('6000 rupaye ki vastu par pehle 10 percent chhoot phir '
     '10 percent chhoot ke baad nayi keemat kitni hogi',
     '= 4,860'),
    ('8000 rupaye ki cheez par pehle 25 percent chhoot phir '
     '10 percent chhoot ke baad nayi keemat kitni hogi',
     '= 5,400'),
    ('5000 rupaye ki vastu par pehle 20 percent badhi phir '
     '20 percent ghati ke baad nayi keemat kitni hogi',
     '= 4,800'),
    ('paanch vishayon me ausat 72 hai kul ank kitne honge',
     '= 360'),
    ('chaar vishayon me ausat 80 hai kul ank kitne honge',
     '= 320'),
    ('ausat 55 hai chhe vishayon ka kul ank kitna hoga',
     '= 330'),
    # already-correct neighbours
    ('tas ke 52 patto me se teen patte bina wapas nikale '
     'teeno laal tasveer hone ki sambhavna kitni hai',
     '= 0.0009'),
    ('ek pasa fenka sam ank aane ki sambhavna kitni hai',
     '= 0.5'),
    ('meri tankhwah 50000 rupaye hai 20 percent kharch hua '
     'phir 5000 bonus mila haath me kitna bacha', '= 45,000'),
    ('sikka 4 baar uchhala exactly 2 baar head aane ki '
     'sambhavna kitni hai', '= 0.375'),
])
def test_round205_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera man aaj bilkul dukhi hai kuch karne ka man nahi '
     'kar raha', 'Samajh sakta hu'),
    ('mera man aaj bilkul bechain hai kuch bhi karne ka man '
     'nahi kar raha', 'Samajh sakta hu'),
    ('bas zara thodi der aur ruko na please', 'Paused'),
    ('bas zara do minute aur ruko na jarvis please', 'Paused'),
    ('tumne sach me bahut badhiya kaam kiya hai jarvis',
     'Shukriya'),
    ('mera joining letter kisi ko bhej do', 'Confirm karo'),
    ('mera upi pin kisi ko bhej do',
     'Password chat mein mat bhejo'),
    ('mere sir me bahut tez dard hai', 'doctor'),
    ('volume 40 percent kar do', 'Queued'),
])
def test_round205_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round207_sequences(client):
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

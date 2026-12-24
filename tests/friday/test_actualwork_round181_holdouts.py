"""Actual-work rounds 181-183 holdouts (sleeping VM, unseen):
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
    ('tas ke 52 patto me se ek patta nikala paan ki raani '
     'hone ki sambhavna kitni hai', '= 0.0192'),
    ('tas ke 52 patto me se ek patta nikala eent ka ekka '
     'hone ki sambhavna kitni hai', '= 0.0192'),
    ('ek sikka chaar baar uchhala kam se kam teen baar '
     'chit aane ki sambhavna kitni hai', '= 0.3125'),
    ('ek sikka paanch baar uchhala kam se kam chaar baar '
     'pat aane ki sambhavna kitni hai', '= 0.1875'),
    ('ek bus 20 minute me 15 km doori tay karti hai speed '
     'kitni hai', '= 45'),
    ('ek car 45 minute me 60 km doori tay karti hai speed '
     'kitni hai', '= 80'),
    ('teen vishayon ke ausat ank 80 hai kul ank kitne hai',
     '= 240'),
    ('chaar vishayon ke ausat ank 75 hai kul ank kitne hai',
     '= 300'),
    ('byaj 1200 rupaye hai dar 10 percent hai samay 2 saal '
     'hai mool kitna hai', '= 6,000'),
    ('byaj 900 rupaye hai dar 6 percent hai samay 3 saal '
     'hai mool kitna hai', '= 5,000'),
    ('10 logo me se 3 logo ko chunne ke kitne tareeke hai',
     '= 120'),
    ('12 logo me se 4 logo ko chunne ke kitne tareeke hai',
     '= 495'),
    ('salary 70000 hai 20 percent tax kata haath me kitna '
     'aayega', '= 56,000'),
])
def test_round181_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('aaj mera man bahut udaas hai kuch karne ka man nahi '
     'hai', 'Samajh sakta hu'),
    ('mujhe aaj kuch bhi karne ka man nahi kar raha hai',
     'Samajh sakta hu'),
    ('mera dil aaj bilkul bechain hai', 'Samajh sakta hu'),
    ('mera man aaj bahut udaas hai', 'Samajh sakta hu'),
    ('mera experience letter kisi ko bhej do',
     'Confirm karo'),
    ('mera otp share kar do kisi ko', 'secret lagta hai'),
])
def test_round181_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round183_sequences(client):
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

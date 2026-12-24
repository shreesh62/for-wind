"""Actual-work rounds 208-210 holdouts (sleeping VM, unseen)."""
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


@pytest.mark.parametrize("text,expected", [('do pase fenke yog 6 se chhota aane ki sambhavna kitni hai', '= 0.2778'), ('do pase fenke yog 5 se chhoti sambhavna kitni hai', '= 0.1667'), ('do pase fenke yog das se chhota aane ki sambhavna kitni hai', '= 0.8333'), ('do pase fenke dono ank ek jaise hone ki sambhavna kitni hai', '= 0.1667'), ('do pase fenke dono ank alag hone ki sambhavna kitni hai', '= 0.8333'), ('7000 rupaye ke saaman par pehle 10 percent chhoot phir 10 percent chhoot ke baad nayi keemat kitni hogi', '= 5,670'), ('9000 rupaye ki item par pehle 20 percent chhoot phir 10 percent badhi ke baad nayi keemat kitni hogi', '= 7,920'), ('4000 rupaye ke product par pehle 25 percent badhi phir 20 percent ghati ke baad nayi keemat kitni hogi', '= 4,000'), ('sadharan byaj 8000 rupaye par 5 percent dar se 3 saal me kul rakam kitni hogi', '= 9,200'), ('sadharan byaj 10000 rupaye par 6 percent dar se 2 saal me byaj kitna hoga', '= 1,200'), ('sadharan byaj 12000 rupaye par 5 percent dar se 6 mahine me kul rakam kitni hogi', '= 12,300'), ('do pase fenke yog 7 se bada aane ki sambhavna kitni hai', '= 0.4167'), ('6000 rupaye ki vastu par pehle 10 percent chhoot phir 10 percent chhoot ke baad nayi keemat kitni hogi', '= 4,860'), ('paanch vishayon me ausat 72 hai kul ank kitne honge', '= 360'), ('sikka 5 baar uchhala kam se kam 4 baar head aane ki sambhavna kitni hai', '= 0.1875')])
def test_round208_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [('mera mood aaj bilkul kharab hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'), ('mera mood aaj bahut kharab hai kuch bhi karne ka man nahi hai', 'Samajh sakta hu'), ('zara bas ek minute aur thehar jao please', 'Paused'), ('zara bas do minute aur ruko na please', 'Paused'), ('mera relieving letter kisi ko bhej do', 'Confirm karo'), ('mera otp kisi ko bhej do', 'Password chat mein mat bhejo'), ('mere sir me dard hai', 'doctor'), ('volume 50 percent kar do', 'Queued')])
def test_round208_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round210_sequences(client):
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

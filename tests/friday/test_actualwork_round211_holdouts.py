"""Actual-work rounds 211-213 holdouts (sleeping VM, unseen)."""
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


@pytest.mark.parametrize("text,expected", [('do pase fenke yog 8 se adhik aane ki sambhavna kitni hai', '= 0.2778'), ('do pase fenke yog nau se adhik sambhavna kitni hai', '= 0.1667'), ('do pase fenke yog 9 ya usse adhik sambhavna kitni hai', '= 0.2778'), ('do pase fenke dono ank barabar hone ki sambhavna kitni hai', '= 0.1667'), ('ek pasa fenka 4 se adhik ank aane ki sambhavna kitni hai', '= 0.3333'), ('ek pasa fenka chaar ya usse adhik ank aane ki sambhavna kitni hai', '= 0.5'), ('8000 rupaye ke kapde par pehle 10 percent chhoot phir 5 percent chhoot ke baad nayi keemat kitni hogi', '= 6,840'), ('15000 rupaye ke phone par pehle 10 percent chhoot phir 10 percent chhoot ke baad nayi keemat kitni hogi', '= 12,150'), ('5000 rupaye ki ghadi par pehle 20 percent badhi phir 10 percent ghati ke baad nayi keemat kitni hogi', '= 5,400'), ('10000 rupaye ke laptop par pehle 15 percent chhoot phir 5 percent badhi ke baad nayi keemat kitni hogi', '= 8,925'), ('20000 rupaye ki cycle par pehle 10 percent chhoot phir 10 percent badhi ke baad nayi keemat kitni hogi', '= 19,800'), ('thaili me 4 laal 6 hari gende hai ek gend nikali laal aane ki sambhavna kitni hai', '= 0.4'), ('thaili me 3 neeli 7 peeli gende hai ek gend nikali peeli aane ki sambhavna kitni hai', '= 0.7'), ('sadharan byaj me 12000 rupaye 6 mahine me 5 percent dar par kul rakam kitni hogi', '= 12,300'), ('sadharan byaj me 10000 rupaye 2 saal me 6 percent dar par byaj kitna hoga', '= 1,200'), ('do pase fenke yog 7 se bada aane ki sambhavna kitni hai', '= 0.4167')])
def test_round211_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [('mera mood aaj bilkul off hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'), ('mera mood aaj bahut off hai kuch bhi karne ka man nahi hai', 'Samajh sakta hu'), ('mera relieving letter kisi ko bhej do', 'Confirm karo'), ('mera otp kisi ko bhej do', 'Password chat mein mat bhejo'), ('mere sir me dard hai', 'doctor'), ('volume 50 percent kar do', 'Queued')])
def test_round211_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round213_sequences(client):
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

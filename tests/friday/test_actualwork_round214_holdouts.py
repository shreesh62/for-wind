"""Actual-work rounds 214-216 holdouts (sleeping VM, unseen)."""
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


@pytest.mark.parametrize("text,expected", [('do pase fenke yog 8 se nyun aane ki sambhavna kitni hai', '= 0.5833'), ('do pase fenke yog aath se nyun sambhavna kitni hai', '= 0.5833'), ('do pase fenke yog 8 ya usse nyun sambhavna kitni hai', '= 0.7222'), ('do pase fenke yog nau se nyun sambhavna kitni hai', '= 0.7222'), ('do pase fenke yog 9 ya usse nyun sambhavna kitni hai', '= 0.8333'), ('do pase fenke dono ank barabar nahi hone ki sambhavna kitni hai', '= 0.8333'), ('do pase fenke dono ank ek jaise nahi hone ki sambhavna kitni hai', '= 0.8333'), ('ek pasa fenka 4 se nyun ank aane ki sambhavna kitni hai', '= 0.5'), ('ek pasa fenka chaar ya usse nyun ank aane ki sambhavna kitni hai', '= 0.6667'), ('sadharan byaj me 15000 rupaye par 4 percent dar se 18 mahine me kul rakam kitni hogi', '= 15,900'), ('sadharan byaj me 8000 rupaye 3 saal ke liye 5 percent dar par byaj kitna hoga', '= 1,200'), ('sadharan byaj me 20000 rupaye par 5 percent dar se 2 saal me byaj kitna hoga', '= 2,000'), ('sadharan byaj me 9000 rupaye 18 mahine ke liye 4 percent dar par kul rakam kitni hogi', '= 9,540'), ('do pase fenke yog 8 se adhik aane ki sambhavna kitni hai', '= 0.2778')])
def test_round214_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [('mera mood aaj bilkul down hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'), ('mera mood aaj bahut low hai kuch bhi karne ka man nahi hai', 'Samajh sakta hu'), ('mera man aaj bilkul low hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'), ('mera appointment letter kisi ko bhej do', 'Confirm karo'), ('mera bank account number kisi ko bhej do', 'Password chat mein mat bhejo'), ('mere pet me dard hai', 'doctor'), ('volume 40 percent kar do', 'Queued')])
def test_round214_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round216_sequences(client):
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

"""Actual-work rounds 220-222 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog 8 se oopar aane ki sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog aath se oopar sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog 8 ya usse oopar sambhavna kitni hai', '= 0.4167'),
    ('do pase fenke yog nau se oopar sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke yog 8 se nichhe aane ki sambhavna kitni hai', '= 0.5833'),
    ('do pase fenke yog nau se nichhe sambhavna kitni hai', '= 0.7222'),
    ('do pase fenke yog 8 ya usse nichhe sambhavna kitni hai', '= 0.7222'),
    ('do pase fenke yog das se nichhe sambhavna kitni hai', '= 0.8333'),
    ('ek pasa fenka 4 se oopar ank aane ki sambhavna kitni hai', '= 0.3333'),
    ('ek pasa fenka chaar ya usse oopar ank aane ki sambhavna kitni hai', '= 0.5'),
    ('ek pasa fenka 4 se nichhe ank aane ki sambhavna kitni hai', '= 0.5'),
    ('ek pasa fenka paanch se oopar ank aane ki sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank barabar nahin hone ki sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank ek jaise nahin hone ki sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank same nahi hone ki sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag nahin hone ki sambhavna kitni hai', '= 0.1667'),
    ('sadharan byaj me 12000 rupaye 5 percent ki dar par 2 varsh ke liye kul rakam kitni hogi', '= 13,200'),
    ('sadharan byaj me 2 varsh ke liye 12000 rupaye par 5 percent ki dar se byaj kitna hoga', '= 1,200'),
    ('sadharan byaj me 9000 rupaye 4 percent ki dar par 18 mahina me kul rakam kitni hogi', '= 9,540'),
    ('sadharan byaj me 18 mahina ke liye 9000 rupaye par 4 percent dar se byaj kitna hoga', '= 540'),
    ('sadharan byaj me 12000 rupay 5 percent dar par 2 saal ke liye kul rakam kitni hogi', '= 13,200'),
])
def test_round220_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera mood aaj bilkul upset hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut depressed hai kuch bhi karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul anxious hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut stressed hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul unhappy hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera promotion letter kisi ko bhej do', 'Confirm karo'),
    ('mera cvv kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mere pet me dard hai', 'doctor'),
    ('volume 40 percent kar do', 'Queued'),
    ('zara bas thodi der aur thehar jao please', 'Paused'),
])
def test_round220_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round222_sequences(client):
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

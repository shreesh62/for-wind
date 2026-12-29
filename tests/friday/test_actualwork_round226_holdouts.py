"""Actual-work rounds 226-228 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog 8 se paar aane ki sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog aath se paar sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog nau ke paar sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke yog 8 se ooncha aane ki sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog 8 se neecha aane ki sambhavna kitni hai', '= 0.5833'),
    ('do pase fenke yog das se neecha sambhavna kitni hai', '= 0.8333'),
    ('ek pasa fenka 4 se paar ank aane ki sambhavna kitni hai', '= 0.3333'),
    ('ek pasa fenka paanch se paar ank aane ki sambhavna kitni hai', '= 0.1667'),
    ('ek pasa fenka 4 se ooncha ank aane ki sambhavna kitni hai', '= 0.3333'),
    ('ek pasa fenka 4 se neecha ank aane ki sambhavna kitni hai', '= 0.5'),
    ('do pase fenke dono ank barabar na aaye iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank ek jaise na aaye iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank same na aaye iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na aaye iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank alag-alag na aaye iski sambhavna kitni hai', '= 0.1667'),
    ('sadharan byaj me 15000 rupaye par salana 6 pratishat dar se 2 saalon me kul rakam kitni hogi', '= 16,800'),
    ('sadharan byaj me 2 saalon ke liye 15000 rupaye 6 pratishat salana dar par byaj kitna hoga', '= 1,800'),
    ('sadharan byaj me 8000 rupaye 5 percent dar par 12 mahinon me kul rakam kitni hogi', '= 8,400'),
    ('sadharan byaj me 12 mahinon ke liye 8000 rupaye par 5 pratishat dar se byaj kitna hoga', '= 400'),
])
def test_round226_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera mood aaj bilkul bored hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut blank hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul numb hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut restless hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul irritated hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut frustrated hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera relieving letter kisi ko bhej do', 'Confirm karo'),
    ('mera otp kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mere pet me dard hai', 'doctor'),
    ('volume 40 percent kar do', 'Queued'),
    ('thoda ek pal ruko', 'Paused'),
    ('ek pal ruk jao please', 'Paused'),
])
def test_round226_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round228_sequences(client):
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

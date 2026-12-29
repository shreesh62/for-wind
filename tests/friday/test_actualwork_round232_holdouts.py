"""Actual-work rounds 232-234 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog 8 ke baad aane ki sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog aath ke baad sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog nau ke baad sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke yog 8 ke pehle aane ki sambhavna kitni hai', '= 0.5833'),
    ('do pase fenke yog das ke pehle sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke yog nau ke pehle sambhavna kitni hai', '= 0.7222'),
    ('ek pasa fenka 4 ke baad ank aane ki sambhavna kitni hai', '= 0.3333'),
    ('ek pasa fenka paanch ke baad ank aane ki sambhavna kitni hai', '= 0.1667'),
    ('ek pasa fenka 4 ke pehle ank aane ki sambhavna kitni hai', '= 0.5'),
    ('do pase fenke dono ank barabar na mile iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank ek jaise na mile iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank same na mile iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na mile iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank alag-alag na mile iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank barabar na nikle iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank same na nikle iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na nikle iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank alag-alag na nikle iski sambhavna kitni hai', '= 0.1667'),
    ('sadharan byaj me 15000 rupaye par prati varsh 6 pratishat dar se 2 saal me kul rakam kitni hogi', '= 16,800'),
    ('sadharan byaj me 2 saal ke liye 15000 rupaye 6 pratishat prati varsh dar par byaj kitna hoga', '= 1,800'),
    ('sadharan byaj me 8000 rupaye 5 percent prati saal dar par 12 mahine me kul rakam kitni hogi', '= 8,400'),
    ('sadharan byaj me 12 mahine ke liye 8000 rupaye par prati saal 5 percent dar se byaj kitna hoga', '= 400'),
])
def test_round232_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera mood aaj bilkul angry hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut annoyed hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul scared hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut afraid hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul worried hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut tense hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul uneasy hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera termination letter kisi ko bhej do', 'Confirm karo'),
    ('mera bank pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera card pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mere kaan me dard hai', 'doctor'),
    ('volume 50 percent kar do', 'Queued'),
    ('ek kshan ruko', 'Paused'),
    ('bas ek kshan thehar jao', 'Paused'),
    ('zara ek kshan ruk jao please', 'Paused'),
    ('thoda sa ek kshan ruko', 'Paused'),
    ('zara sa ek kshan thehar jao', 'Paused'),
    ('bas thoda ek kshan ruk jao please', 'Paused'),
])
def test_round232_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round234_sequences(client):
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

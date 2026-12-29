"""Actual-work rounds 223-225 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog 8 ke upar aane ki sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog aath ke upar sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog nau ke upar sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke yog 8 se aage aane ki sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog 8 se pehle aane ki sambhavna kitni hai', '= 0.5833'),
    ('do pase fenke yog das se pehle sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke yog 8 ke neeche aane ki sambhavna kitni hai', '= 0.5833'),
    ('ek pasa fenka 4 ke upar ank aane ki sambhavna kitni hai', '= 0.3333'),
    ('ek pasa fenka paanch ke upar ank aane ki sambhavna kitni hai', '= 0.1667'),
    ('ek pasa fenka 4 se aage ank aane ki sambhavna kitni hai', '= 0.3333'),
    ('ek pasa fenka 4 ke neeche ank aane ki sambhavna kitni hai', '= 0.5'),
    ('do pase fenke dono ank barabar na ho iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank ek jaise na ho iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank same na ho iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na ho iski sambhavna kitni hai', '= 0.1667'),
    ('sadharan byaj me 12000 rupaye 5 pratishat dar par 2 saal ke liye kul rakam kitni hogi', '= 13,200'),
    ('sadharan byaj me 2 baras ke liye 12000 rupaye par 5 pratishat ki dar se byaj kitna hoga', '= 1,200'),
    ('sadharan byaj me 12000 rupaye 5 percent salana dar par 2 baras ke liye kul rakam kitni hogi', '= 13,200'),
    ('sadharan byaj me 9000 rupyon par 4 percent dar se 18 mahino me byaj kitna hoga', '= 540'),
    ('sadharan byaj me 18 mahino ke liye 9000 rupyon par 4 pratishat dar se kul rakam kitni hogi', '= 9,540'),
])
def test_round223_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera mood aaj bilkul dull hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut empty hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul heavy hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut lonely hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul nervous hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera experience letter kisi ko bhej do', 'Confirm karo'),
    ('mera bank account number kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mere sir me dard hai', 'doctor'),
    ('volume 30 percent kar do', 'Queued'),
    ('bas ek pal ruko please', 'Paused'),
    ('zara ek pal thehar jao', 'Paused'),
])
def test_round223_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round225_sequences(client):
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

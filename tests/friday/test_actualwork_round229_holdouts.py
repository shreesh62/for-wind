"""Actual-work rounds 229-231 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog 8 ke aage aane ki sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog aath ke aage sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog nau ke aage sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke yog 8 ke peeche aane ki sambhavna kitni hai', '= 0.5833'),
    ('do pase fenke yog das ke peeche sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke yog nau ke peeche sambhavna kitni hai', '= 0.7222'),
    ('ek pasa fenka 4 ke aage ank aane ki sambhavna kitni hai', '= 0.3333'),
    ('ek pasa fenka paanch ke aage ank aane ki sambhavna kitni hai', '= 0.1667'),
    ('ek pasa fenka 4 ke peeche ank aane ki sambhavna kitni hai', '= 0.5'),
    ('do pase fenke dono ank barabar na pade iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank ek jaise na pade iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank same na pade iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na pade iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank alag-alag na pade iski sambhavna kitni hai', '= 0.1667'),
    ('sadharan byaj me 15000 rupaye par varshik 6 pratishat dar se 2 saal me kul rakam kitni hogi', '= 16,800'),
    ('sadharan byaj me 2 saal ke liye 15000 rupaye 6 pratishat varshik dar par byaj kitna hoga', '= 1,800'),
    ('sadharan byaj me 8000 rupaye 5 percent varshik dar par 12 mahine me kul rakam kitni hogi', '= 8,400'),
    ('sadharan byaj me 12 mahine ke liye 8000 rupaye par varshik 5 percent dar se byaj kitna hoga', '= 400'),
])
def test_round229_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera mood aaj bilkul tired hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut sleepy hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul exhausted hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut drained hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul weak hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut overwhelmed hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera warning letter kisi ko bhej do', 'Confirm karo'),
    ('mera upi pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mere sir me dard hai', 'doctor'),
    ('volume 50 percent kar do', 'Queued'),
    ('thoda sa ek pal ruko', 'Paused'),
    ('zara sa ek pal thehar jao', 'Paused'),
    ('bas thoda ek pal ruk jao please', 'Paused'),
])
def test_round229_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round231_sequences(client):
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

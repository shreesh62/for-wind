"""Actual-work rounds 235-237 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog 8 ke paar aane ki sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog 8 ke neeche rahe iski sambhavna kitni hai', '= 0.5833'),
    ('ek pasa fenka 4 ke paar ank aane ki sambhavna kitni hai', '= 0.3333'),
    ('do pase fenke dono ank barabar na rahe iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank ek jaise na rahe iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank same na rahe iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na rahe iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank alag-alag na rahe iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank barabar na bane iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank same na bane iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na bane iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank alag-alag na bane iski sambhavna kitni hai', '= 0.1667'),
    ('sadharan byaj me 10000 rupaye par varshik dar 7 pratishat se 3 saal me kul rakam kitni hogi', '= 12,100'),
    ('sadharan byaj me 3 saal ke liye 10000 rupaye par varshik dar 7 pratishat se byaj kitna hoga', '= 2,100'),
    ('sadharan byaj me 8000 rupaye par salana dar 5 percent se 12 mahine me kul rakam kitni hogi', '= 8,400'),
    ('sadharan byaj me 12 mahine ke liye 8000 rupaye par har saal dar 5 percent se byaj kitna hoga', '= 400'),
    ('sadharan byaj me 15000 rupaye par har saal 6 pratishat dar se 2 saal me kul rakam kitni hogi', '= 16,800'),
])
def test_round235_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera mood aaj bilkul guilty hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut ashamed hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul jealous hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut envious hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul hopeless hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut helpless hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera appraisal letter kisi ko bhej do', 'Confirm karo'),
    ('mera mobile banking pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera net banking pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mere ghutne me dard hai', 'doctor'),
    ('volume 40 percent kar do', 'Queued'),
    ('ek second theharo', 'Paused'),
    ('zara ek second ruko', 'Paused'),
    ('ek minute theharo', 'Paused'),
    ('bas ek second theharo', 'Paused'),
    ('thoda sa ek minute theharo', 'Paused'),
    ('zara sa ek second thehro', 'Paused'),
])
def test_round235_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round237_sequences(client):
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

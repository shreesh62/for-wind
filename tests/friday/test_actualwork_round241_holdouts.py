"""Actual-work rounds 241-243 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog 8 ke neechey aaye iski sambhavna kitni hai', '= 0.5833'),
    ('do pase fenke yog das ke neechey aaye iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke yog nau ke neechey aaye iski sambhavna kitni hai', '= 0.7222'),
    ('do pase fenke yog das ke uper aaye iski sambhavna kitni hai', '= 0.0833'),
    ('ek pasa fenka paanch ke neechey ank aaye iski sambhavna kitni hai', '= 0.6667'),
    ('ek pasa fenka chaar ke neechey ank aaye iski sambhavna kitni hai', '= 0.5'),
    ('do pase fenke dono ank barabar na huye iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na huye iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank same na niklein iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag-alag na milein iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank same na milein iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na niklein iski sambhavna kitni hai', '= 0.1667'),
    ('sadharan byaj me 10000 rupaye par varshik dar se 7 pratishat par 3 saal me kul rakam kitni hogi', '= 12,100'),
    ('sadharan byaj me 10000 rupya par 7 pratishat salana dar se 3 saal me kul rakam kitni hogi', '= 12,100'),
    ('sadharan byaj me 10000 rupaye par saal bhar ki dar 7 pratishat se 3 saal me kul rakam kitni hogi', '= 12,100'),
    ('sadharan byaj me 10000 rupaye par saal bhar ki dar 7 pratishat se 3 saal me byaj kitna hoga', '= 2,100'),
    ('sadharan byaj me 8000 rupaye par 5 pratishat salana dar se baarah mahinon me kul rakam kitni hogi', '= 8,400'),
    ('sadharan byaj me 8000 rupaye par 5 pratishat salana dar se baarah mahinon me byaj kitna hoga', '= 400'),
])
def test_round241_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera mood aaj bilkul heartbroken hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut devastated hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul downhearted hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut disheartened hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul dejected hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut despondent hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul crestfallen hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut forlorn hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera domicile certificate kisi ko bhej do', 'Confirm karo'),
    ('mera caste certificate kisi ko bhej do', 'Confirm karo'),
    ('mera school leaving certificate kisi ko bhej do', 'Confirm karo'),
    ('mera sim pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera phone pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera laptop pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera computer pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mere daant me dard hai', 'doctor'),
    ('mere kandhe me dard hai', 'doctor'),
    ('volume 40 percent kar do', 'Queued'),
    ('chaar second ruko', 'Paused'),
    ('paanch second ruko', 'Paused'),
    ('ek lamha ruko', 'Paused'),
    ('do lamhe thehar jao', 'Paused'),
    ('zara ek lamha ruko', 'Paused'),
    ('bas chaar second theharo', 'Paused'),
    ('teen lamhe ruko', 'Paused'),
])
def test_round241_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round243_sequences(client):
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

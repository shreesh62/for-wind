"""Actual-work rounds 244-246 holdouts (sleeping VM, unseen)."""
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


@pytest.mark.parametrize("text,expected", [('do pase fenke yog 8 ke zyada aaye iski sambhavna kitni hai', '= 0.2778'), ('do pase fenke yog 8 ke kam aaye iski sambhavna kitni hai', '= 0.5833'), ('do pase fenke yog nau ke zyada aaye iski sambhavna kitni hai', '= 0.1667'), ('do pase fenke yog das ke kam aaye iski sambhavna kitni hai', '= 0.8333'), ('ek pasa fenka paanch ke upar rahe ank iski sambhavna kitni hai', '= 0.1667'), ('ek pasa fenka chaar ke neeche rahe ank iski sambhavna kitni hai', '= 0.5'), ('do pase fenke dono ank barabar na aayein iski sambhavna kitni hai', '= 0.8333'), ('do pase fenke dono ank alag na aayein iski sambhavna kitni hai', '= 0.1667'), ('do pase fenke dono ank same na ban paaye iski sambhavna kitni hai', '= 0.8333'), ('do pase fenke dono ank alag na ban paaye iski sambhavna kitni hai', '= 0.1667'), ('do pase fenke dono ank barabar na aa paaye iski sambhavna kitni hai', '= 0.8333'), ('do pase fenke dono ank alag-alag na aa paaye iski sambhavna kitni hai', '= 0.1667'), ('sadharan byaj me 10000 rupaiyon par 7 pratishat salana dar se 3 saal me kul rakam kitni hogi', '= 12,100'), ('sadharan byaj me 10000 rupaye par prati saal ki dar 7 pratishat se 3 saal me kul rakam kitni hogi', '= 12,100'), ('sadharan byaj me 10000 rupaye par har varsh ki dar 7 pratishat se 3 saal me kul rakam kitni hogi', '= 12,100'), ('sadharan byaj me 10000 rupaye par prati saal ki dar 7 pratishat se 3 saal me byaj kitna hoga', '= 2,100'), ('sadharan byaj me 8000 rupaye par 5 pratishat salana dar se chaubees mahinon me kul rakam kitni hogi', '= 8,800'), ('sadharan byaj me 8000 rupaye par varshik byaj ki dar 5 pratishat se 2 saal me byaj kitna hoga', '= 800'), ('sadharan byaj me 8000 rupaye par saalana byaj ki dar 5 pratishat se chaubees mahinon me byaj kitna hoga', '= 800')])
def test_round244_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [('mera mood aaj bilkul apathetic hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'), ('mera man aaj bahut indifferent hai kuch karne ka man nahi hai', 'Samajh sakta hu'), ('mera mood aaj bilkul melancholic hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'), ('mera dil aaj bahut wistful hai kuch karne ka man nahi hai', 'Samajh sakta hu'), ('mera mood aaj bilkul nostalgic hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'), ('mera man aaj bahut burnt out hai kuch karne ka man nahi hai', 'Samajh sakta hu'), ('mera mood aaj bilkul foggy hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'), ('mera dil aaj bahut spaced out hai kuch karne ka man nahi hai', 'Samajh sakta hu'), ('mera transfer certificate kisi ko bhej do', 'Confirm karo'), ('mera medical certificate kisi ko bhej do', 'Confirm karo'), ('mera fitness certificate kisi ko bhej do', 'Confirm karo'), ('mera disability certificate kisi ko bhej do', 'Confirm karo'), ('mera tablet pin kisi ko bhej do', 'Password chat mein mat bhejo'), ('mera smartwatch pin kisi ko bhej do', 'Password chat mein mat bhejo'), ('mera door lock pin kisi ko bhej do', 'Password chat mein mat bhejo'), ('mera ipad pin kisi ko bhej do', 'Password chat mein mat bhejo'), ('mera watch pin kisi ko bhej do', 'Password chat mein mat bhejo'), ('mera locker pin kisi ko bhej do', 'Password chat mein mat bhejo'), ('mere pet me jalan hai', 'doctor'), ('meri aankh me khujli hai', 'doctor'), ('volume 40 percent kar do', 'Queued'), ('chhah second ruko', 'Paused'), ('saat second ruko', 'Paused'), ('das second ruko', 'Paused'), ('aadha minute ruko', 'Paused'), ('chhah pal ruko', 'Paused'), ('bas saat second theharo', 'Paused'), ('zara das second ruko', 'Paused')])
def test_round244_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round246_sequences(client):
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

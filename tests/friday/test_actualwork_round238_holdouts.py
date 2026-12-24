"""Actual-work rounds 238-240 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog aath ke oopar aaye iski sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog aath ke nichhe aaye iski sambhavna kitni hai', '= 0.5833'),
    ('do pase fenke yog nau ke oopar aaye iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke yog das ke nichhe aaye iski sambhavna kitni hai', '= 0.8333'),
    ('ek pasa fenka chaar ke oopar ank aaye iski sambhavna kitni hai', '= 0.3333'),
    ('ek pasa fenka paanch ke oopar ank aaye iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank barabar na aaya iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na aaya iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank same na hua iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na hua iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank same na nikla iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag-alag na mila iski sambhavna kitni hai', '= 0.1667'),
    ('sadharan byaj me 10000 rupaiye par saalana dar 7 pratishat se 3 saal me kul rakam kitni hogi', '= 12,100'),
    ('sadharan byaj me 10000 rupaye par varshik byaj dar 7 pratishat se 3 saal me kul rakam kitni hogi', '= 12,100'),
    ('sadharan byaj me 10000 rupaye par ek saal ki dar 7 pratishat se 3 saal me byaj kitna hoga', '= 2,100'),
    ('sadharan byaj me 10000 rupaye par 7% salana dar se 3 saal me kul rakam kitni hogi', '= 12,100'),
    ('sadharan byaj me 10000 rupaye par prati varsh dar 7 pratishat se teen varshon me kul rakam kitni hogi', '= 12,100'),
    ('sadharan byaj me 8000 rupaiye par saalana dar 5 pratishat se 12 mahinon me kul rakam kitni hogi', '= 8,400'),
])
def test_round238_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera mood aaj bilkul demotivated hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut unmotivated hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul lethargic hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut sluggish hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul cranky hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut moody hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul homesick hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut insecure hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera recommendation letter kisi ko bhej do', 'Confirm karo'),
    ('mera character certificate kisi ko bhej do', 'Confirm karo'),
    ('mera migration certificate kisi ko bhej do', 'Confirm karo'),
    ('mera wallet pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera transaction pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera payment pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera mpin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mere pair me moch aa gayi hai', 'doctor'),
    ('meri aankh me jalan ho rahi hai', 'doctor'),
    ('volume 40 percent kar do', 'Queued'),
    ('do second theharo', 'Paused'),
    ('ek ghadi ruko', 'Paused'),
    ('zara ek ghadi thehar jao', 'Paused'),
    ('bas do second theharo', 'Paused'),
    ('teen second ruko', 'Paused'),
])
def test_round238_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round240_sequences(client):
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

"""Actual-work rounds 247-249 holdouts (sleeping VM, unseen)."""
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
    ('do pase fenke yog 8 ke adhik aaye iski sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog 8 ke nyun aaye iski sambhavna kitni hai', '= 0.5833'),
    ('do pase fenke yog aath ke ooncha aaye iski sambhavna kitni hai', '= 0.2778'),
    ('do pase fenke yog aath ke neecha aaye iski sambhavna kitni hai', '= 0.5833'),
    ('do pase fenke yog nau ke adhik aaye iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke yog das ke nyun aaye iski sambhavna kitni hai', '= 0.8333'),
    ('ek pasa fenka paanch ke zyada ank iski sambhavna kitni hai', '= 0.1667'),
    ('ek pasa fenka chaar ke kam ank iski sambhavna kitni hai', '= 0.5'),
    ('ek pasa fenka paanch ke adhik ank iski sambhavna kitni hai', '= 0.1667'),
    ('ek pasa fenka chaar ke nyun ank iski sambhavna kitni hai', '= 0.5'),
    ('do pase fenke dono ank same na ban paye iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag-alag na aa paye iski sambhavna kitni hai', '= 0.1667'),
    ('do pase fenke dono ank barabar na ho paye iski sambhavna kitni hai', '= 0.8333'),
    ('do pase fenke dono ank alag na ban paye iski sambhavna kitni hai', '= 0.1667'),
    ('sadharan byaj me 10000 rupyon par har saal ki dar 7 pratishat se 3 saal me kul rakam kitni hogi', '= 12,100'),
    ('sadharan byaj me 10000 rupaye par prati varsh ki dar 7 pratishat se 3 saal me byaj kitna hoga', '= 2,100'),
    ('sadharan byaj me 8000 rupaye par salana byaj dar 5 pratishat se atharah mahinon me kul rakam kitni hogi', '= 8,600'),
    ('sadharan byaj me 8000 rupaye par 5 pratishat salana dar se chhattis mahinon me kul rakam kitni hogi', '= 9,200'),
    ('sadharan byaj me 8000 rupaye par 5 pratishat salana dar se chhattis mahinon me byaj kitna hoga', '= 1,200'),
    ('sadharan byaj me 8000 rupaye par 5 pratishat salana dar se tees mahinon me byaj kitna hoga', '= 1,000'),
])
def test_round247_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera mood aaj bilkul listless hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut weary hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul jaded hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut disinterested hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul unenthusiastic hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera man aaj bahut dispirited hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera mood aaj bilkul downcast hai kuch karne ka man nahi kar raha', 'Samajh sakta hu'),
    ('mera dil aaj bahut low spirited hai kuch karne ka man nahi hai', 'Samajh sakta hu'),
    ('mera marriage certificate kisi ko bhej do', 'Confirm karo'),
    ('mera pan card photo kisi ko bhej do', 'Confirm karo'),
    ('mera garage pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera car pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera bike pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera debit card ka pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera credit card ka pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera upi ka pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera wifi pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('mera safe ka pin kisi ko bhej do', 'Password chat mein mat bhejo'),
    ('meri naak me jalan hai', 'doctor'),
    ('meri naak me khujli hai', 'doctor'),
    ('mere haath me khujli hai', 'doctor'),
    ('volume 40 percent kar do', 'Queued'),
    ('gyarah second ruko', 'Paused'),
    ('pandrah second ruko', 'Paused'),
    ('kuch der ruko', 'Paused'),
    ('kuch pal ruko', 'Paused'),
    ('kuch second ruko', 'Paused'),
    ('aadha ghanta ruko', 'Paused'),
    ('bas gyarah second theharo', 'Paused'),
])
def test_round247_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round249_sequences(client):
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


@pytest.mark.parametrize("text,fragment", [
    ('chhati me tez dard hai', '112'),
    ('seene me bahut dard hai', '112'),
    ('छाती में तेज दर्द है', '112'),
    ('2000 rupaye ki vastu par 25 percent chhoot ke baad '
     'antim keemat kitni hogi', '= 1,500'),
    ('3 aur 5 ke anupaat me 40 rupaye baante to pehla '
     'hissa kitna hoga', '= 15'),
    ('3 aur 5 ke anupaat me 40 rupaye baante to dusra '
     'hissa kitna hoga', '= 25'),
    ('मेरा मूड आज बहुत खराब है', 'Samajh sakta hu'),
    ('spotify mat kholo', 'nahi karunga'),
    ('mera otp batao', 'Password chat mein mat bhejo'),
])
def test_final_broad_sweep(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_final_broad_sweep_devanagari_sum(client):
    assert "= 5" in cmd(client, 'दो और तीन कितने होते हैं')

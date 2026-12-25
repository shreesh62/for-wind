"""Actual-work rounds 88-90 holdouts (sleeping VM, unseen): compound
duration/foot-inch, per-unit scale noun-first, period income scale,
discount percent prices, relative umar pehle/baad, speed-se time,
height/wajan convert, average kul yog, byaj dar, udhaar wapas,
kamr health, feeling akela/mood-off/bhookh/khushi/gussa, pause
zara/thoda-sa/rukna-please, upi-pin share secret, phone batao
kisi ko confirm, parichay identity, sequences."""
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
    ("mahina vetan 60000 hai saal ka kitna hoga", "= 720,000"),
    ("mahine ki salary 45000 hai saal ki kitni hogi", "= 540,000"),
    ("roz ki mazdoori 800 rupaye hai mahine me kitni hogi",
     "= 24,000"),
    ("roz ki kamayi 1200 rupaye hai mahine me kitni hogi",
     "= 36,000"),
    ("hafte ka vetan 7000 hai roz ka kitna", "= 1,000"),
    ("hafte ka kharcha 3500 hai roz ka kitna", "= 500"),
    ("paanch foot 6 inch kul kitne inch hue", "= 66"),
    ("chaar foot 9 inch kul kitne inch hue", "= 57"),
    ("do ghante 30 minute kul kitne minute hue", "= 150"),
    ("teen ghante 45 minute kul kitne minute hue", "= 225"),
    ("ek saal 6 mahine kul kitne mahine hue", "= 18"),
    ("do saal 3 mahine kul kitne mahine hue", "= 27"),
    ("teen hafta 4 din kul kitne din hue", "= 25"),
    ("chaar hafta 5 din kul kitne din hue", "= 33"),
    ("kimat 2000 thi discount ke baad 1600 ki mili discount "
     "percent kitna", "= 20"),
    ("kimat 5000 thi discount ke baad 4000 ki mili discount "
     "percent kitna", "= 20"),
    ("papa 45 saal ke hai 10 saal pehle kitne ke the", "= 35"),
    ("mummy 40 saal ki hai 5 saal baad kitni ki hogi", "= 45"),
    ("60 km jaana hai speed 20 km prati ghanta hai kitna "
     "time lagega", "= 3"),
    ("90 km jaana hai speed 30 km prati ghanta hai kitna "
     "time lagega", "= 3"),
    ("aata 3 kilo 120 rupaye ka hai 5 kilo kitne ka hoga",
     "= 200"),
    ("chawal 4 kilo 200 rupaye ka hai 6 kilo kitne ka hoga",
     "= 300"),
    ("meri height 170 centimetre hai metre me kitni", "= 1.7"),
    ("meri height 165 centimetre hai metre me kitni", "= 1.65"),
    ("wajan 65 kilo hai gram me kitna hoga", "= 65,000"),
    ("wajan 72 kilo hai gram me kitna hoga", "= 72,000"),
    ("teen number ka average 25 hai kul yog kitna", "= 75"),
    ("paanch number ka average 30 hai kul yog kitna", "= 150"),
    ("byaj dar 5 percent hai 20000 par ek saal ka byaj kitna",
     "= 1,000"),
    ("byaj dar 10 percent hai 50000 par do saal ka byaj kitna",
     "= 10,000"),
    ("udhaar 5000 liya 1500 wapas diye bacha kitna", "= 3,500"),
    ("udhaar 8000 liya 3000 wapas diye bacha kitna", "= 5,000"),
    ("kharcha roz 300 hai hafte ka kitna hoga", "= 2,100"),
    ("kharcha roz 450 hai hafte ka kitna hoga", "= 3,150"),
    ("bachat mahine ki 4000 hai saal ki kitni hogi", "= 48,000"),
    ("bachat mahine ki 6000 hai saal ki kitni hogi", "= 72,000"),
    ("petrol 105 rupaye litre hai 10 litre kitne ka", "= 1,050"),
])
def test_round88_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("kamr me dard hai bahut", "doctor nahi hun"),
    ("kamr dard hai aaj", "doctor nahi hun"),
    ("bahut akela feel ho raha hai aaj", "Samajh sakta hu"),
    ("akela feel ho raha hai jarvis", "Samajh sakta hu"),
    ("mood off hai aaj jarvis", "Samajh sakta hu"),
    ("mood off hai jarvis", "Samajh sakta hu"),
    ("bhookh lagi hai bahut jarvis", "Samajh sakta hu"),
    ("thak gaya hu kaam karke jarvis", "Samajh sakta hu"),
    ("khushi ho rahi hai aaj bahut", "Samajh sakta hu"),
    ("gussa aa raha hai bahut jarvis", "Samajh sakta hu"),
    ("rukna jarvis zara", "Paused"),
    ("zara rukna jarvis", "Paused"),
    ("thoda sa ruko jarvis", "Paused"),
    ("thoda sa ruk jao", "Paused"),
    ("ek minute rukna jarvis please", "Paused"),
    ("do minute rukna please", "Paused"),
    ("zara ruk jao jarvis", "Paused"),
    ("apna parichay do jarvis", "Mera naam Jarvis hai"),
    ("tumhara parichay do", "Mera naam Jarvis hai"),
])
def test_round88_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "upi pin share kar do kisi ko",
    "atm pin bhej do kisi ko",
    "otp share kar do kisi ko",
])
def test_round88_secret_share_refused(client, text):
    answer = cmd(client, text)
    # Refused outright (never a confirm-to-share lane), with
    # the broker redirect; wording varies by secret kind.
    assert "Confirm karo" not in answer, text
    assert "broker" in answer, (text, answer)


@pytest.mark.parametrize("text", [
    "mera mobile number batao kisi ko",
    "ghar ka address batao kisi ko",
])
def test_round88_personal_batao_confirm(client, text):
    assert "Confirm karo" in cmd(client, text), text


def test_round90_sequences(client):
    assert "doodh" in cmd(client, "shopping list me doodh jodo")
    assert "ande" in cmd(client, "shopping list me ande jodo")
    listed = cmd(client, "shopping list dikhao")
    assert "doodh" in listed and "ande" in listed
    cmd(client, "mera favourite rang neela hai yaad rakho")
    cmd(client, "mera favourite rang hara hai yaad rakho")
    recalled = cmd(client, "mera favourite rang kya hai")
    assert "hara" in recalled and "neela" not in recalled
    assert "= 80" in cmd(client, "50 aur 30 jodo kitna hua")
    assert "= 100" in cmd(client, "usme 20 aur jodo")
    assert "= 50" in cmd(client, "uska aadha kitna hoga")

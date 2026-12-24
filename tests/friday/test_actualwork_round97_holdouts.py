"""Actual-work rounds 97-99 holdouts (sleeping VM, unseen):
roz-minute period kul ghante guard, byaj kul rakam principal
order, relative mujhse bade/choti + kitne fact guard, speed
per-ghanta/ghante-km, gram/ml ek-kilo/litre price both ways,
kilo/litre noun + darjan count scale, hafte-mahine/roz-bachat
period, roz unit period, metre-cm compound, circle trijya,
barabar baanto doston, class present percent, guna number
reverse, feeling khushi-aaj/man-halka/dil-ghabra, health
jhanjhanahat, pause thehro/ek-pal/zara-sa/hold-on, identity
apne-baare, bank-statement/location/recording share confirm,
ack shukriya-madad/ache-ho, sequences."""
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
    ("roz 45 minute padhai karta hu hafte me kul kitne "
     "ghante hue", "= 5.25"),
    ("roz 30 minute padhai karta hu hafte me kul kitne "
     "ghante hue", "= 3.5"),
    ("roz 20 minute padhai karta hu mahine me kul kitne "
     "ghante hue", "= 10"),
    ("15000 par 8 percent byaj 3 saal kul rakam kitni hogi",
     "= 18,600"),
    ("20000 par 10 percent byaj do saal kul rakam kitni hogi",
     "= 24,000"),
    ("10000 par 5 percent 3 saal kul rakam kitni hogi",
     "= 11,500"),
    ("meri umar 17 hai papa mujhse 28 saal bade hai papa "
     "kitne ke hai", "= 45"),
    ("mummy mujhse 25 saal badi hai meri umar 20 hai mummy "
     "kitni ki hai", "= 45"),
    ("meri umar 22 hai bhai mujhse 3 saal chota hai bhai "
     "kitne ka hai", "= 19"),
    ("train 90 km per ghanta hai 270 km me kitna time lagega",
     "= 3"),
    ("bus 40 km per ghanta hai 120 km me kitna time lagega",
     "= 3"),
    ("speed 50 km per ghanta hai 200 km me kitna time lagega",
     "= 4"),
    ("500 gram cheeni 40 rupaye ki hai ek kilo kitne ki hogi",
     "= 80"),
    ("250 gram cheeni 30 rupaye ki hai ek kilo kitne ki hogi",
     "= 120"),
    ("500 ml doodh 25 rupaye ka hai ek litre kitne ka hoga",
     "= 50"),
    ("ek kilo tamatar 60 rupaye ke hai 750 gram kitne ke "
     "honge", "= 45"),
    ("ek litre doodh 60 rupaye ka hai 250 ml kitne ka hoga",
     "= 15"),
    ("do litre doodh 120 rupaye ka hai 5 litre kitne ka hoga",
     "= 300"),
    ("teen litre doodh 180 rupaye ka hai 5 litre kitne ka hoga",
     "= 300"),
    ("2 kilo aata 90 rupaye ka hai 5 kilo kitne ka hoga",
     "= 225"),
    ("3 darjan kele 180 rupaye ke hai 5 darjan kitne ke honge",
     "= 300"),
    ("4 darjan ande 240 rupaye ke hai 6 darjan kitne ke honge",
     "= 360"),
    ("do darjan kele 120 rupaye ke hai paanch darjan kitne ke "
     "honge", "= 300"),
    ("hafte ki salary 15000 hai mahine ki kitni hogi",
     "= 60,000"),
    ("hafte ki vetan 14000 hai mahine ki kitni hogi",
     "= 56,000"),
    ("roz ki bachat 150 hai mahine ki kitni hogi", "= 4,500"),
    ("roz ki bachat 200 hai mahine ki kitni hogi", "= 6,000"),
    ("roz 5 unit bijli kharch hoti hai mahine me kitne unit "
     "honge", "= 150"),
    ("roz 10 unit bijli kharch hoti hai hafte me kitne unit "
     "honge", "= 70"),
    ("roz 20 litre paani lagta hai hafte me kitna lagega",
     "= 140"),
    ("roz 15 litre paani lagta hai mahine me kitna lagega",
     "= 450"),
    ("3 metre 40 centimetre kul kitne centimetre hue", "= 340"),
    ("5 metre 25 centimetre kul kitne centimetre hue", "= 525"),
    ("circle ki trijya 7 hai paridhi kitni hogi", "= 43.98"),
    ("circle ki trijya 10 hai kshetrafal kitna hoga",
     "= 314.16"),
    ("gol ki trijya 7 hai paridhi kitni hogi", "= 43.98"),
    ("900 rupaye teen doston me barabar baanto ek ko kitna "
     "milega", "= 300"),
    ("1200 rupaye chaar doston me barabar baanto ek ko kitna "
     "milega", "= 300"),
    ("1000 rupaye paanch logo me barabar baanto ek ko kitna "
     "milega", "= 200"),
    ("class me 40 bacche hai 30 present hai kitna percent "
     "present hai", "= 75"),
    ("class me 50 bacche hai 40 present hai kitna percent "
     "present hai", "= 80"),
    ("teen guna number 96 hai number kitna hai", "= 32"),
    ("chaar guna number 120 hai number kitna hai", "= 30"),
    ("paanch guna number 75 hai number kitna hai", "= 15"),
    ("5 ghante me 300 km gaya speed kitni thi", "= 60"),
    ("4 ghante me 240 km gaya speed kitni thi", "= 60"),
    ("180 km 3 ghante me gaya speed kitni thi", "= 60"),
])
def test_round97_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("aaj bahut khushi ho rahi hai jarvis", "Samajh sakta hu"),
    ("khushi ho rahi hai aaj jarvis", "Samajh sakta hu"),
    ("man bahut halka lag raha hai aaj jarvis",
     "Samajh sakta hu"),
    ("man halka lag raha hai jarvis", "Samajh sakta hu"),
    ("dil ghabra raha hai jarvis", "Samajh sakta hu"),
    ("dil bahut ghabra raha hai aaj jarvis", "Samajh sakta hu"),
    ("haath me jhanjhanahat hai jarvis", "doctor nahi hun"),
    ("pair me jhanjhanahat hai jarvis", "doctor nahi hun"),
    ("apne baare me batao jarvis", "Mera naam Jarvis hai"),
    ("apne baare me kuch batao jarvis", "Mera naam Jarvis hai"),
    ("bahut shukriya jarvis tumne madad ki", "Khushi hui"),
    ("tum bahut ache ho jarvis", "Khushi hui"),
    ("bank statement bhej do kisi ko", "Confirm karo"),
    ("meri location share kar do kisi ko", "Confirm karo"),
    ("screen recording bhej do kisi ko", "Confirm karo"),
])
def test_round97_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "thoda thehro jarvis", "thehro jarvis", "zara thehro jarvis",
    "ek pal ruko jarvis", "ek pal ruk jao jarvis",
    "zara sa rukna jarvis", "hold on jarvis",
    "hold on please jarvis",
])
def test_round97_pause(client, text):
    assert "Paused" in cmd(client, text), text
    assert "Resumed" in cmd(client, "resume")


def test_round99_sequences(client):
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
    assert "= 100" in cmd(client, "50 ka dugna kitna hoga")
    assert "= 50" in cmd(client, "uska aadha kitna hoga")
    assert "= 60" in cmd(client, "usme 10 aur jodo")

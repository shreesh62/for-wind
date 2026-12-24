"""Actual-work rounds 85-87 holdouts (sleeping VM, unseen): vetan kata, darjan reverse, roz saal, relative uski-hissa/paanch-guna, ek-kilo frac price, guna/antar/yog-antar missing, aayat perimeter, circle diameter, trikon kon, baante past/reverse, saal din leap, reverse discount/gst asal, salary kharcha/bachat percent, metre+cm compound, paune/sava ghante, exam me-se percent, sar-bhari health, man-udaas feeling, pause variants, sequences."""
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
    ("vetan 80000 hai 10 percent tax kata kitna milega",
     "= 72,000"),
    ("vetan 90000 hai 12 percent pf kata bacha kitna",
     "= 79,200"),
    ("tankhwah 75000 hai 8 percent tax kata kitna milega",
     "= 69,000"),
    ("ek anda 7 rupaye ka hai ek darjan kitne ka", "= 84"),
    ("ek kela 6 rupaye ka hai aadha darjan kitne ka", "= 36"),
    ("ek seb 20 rupaye ka hai do darjan kitne ka", "= 480"),
    ("ek narangi 9 rupaye ka hai ek darjan kitne ka", "= 108"),
    ("roz 500 rupaye kharcha saal me kitna", "= 182,500"),
    ("roz 5 page padhta hu saal me kitne page", "= 1,825"),
    ("roz 200 rupaye bachat saal me kitni", "= 73,000"),
    ("bhai 30 saal ka hai meri umar uski aadhi hai meri "
     "umar kitni", "= 15"),
    ("didi 36 saal ki hai meri umar uski teesri hissa hai "
     "meri umar kitni", "= 12"),
    ("behen 28 saal ki hai meri umar uski aadhi hai meri "
     "umar kitni", "= 14"),
    ("chacha ki umar meri paanch guna hai meri umar 12 hai "
     "chacha kitne saal ke", "= 60"),
    ("mama ki umar meri teen guna hai meri umar 14 hai "
     "mama kitne saal ke", "= 42"),
    ("ek kilo aata 40 rupaye ka hai sava kilo kitne ka",
     "= 50"),
    ("ek litre doodh 60 rupaye ka hai dhai litre kitne ka",
     "= 150"),
    ("ek kilo aalu 30 rupaye ka hai paune kilo kitne ka",
     "= 22.5"),
    ("ek kilo cheeni 45 rupaye ka hai aadha kilo kitne ka",
     "= 22.5"),
    ("do number ka guna 72 hai ek number 8 hai dusra kitna",
     "= 9"),
    ("do number ka guna 96 hai dusra number 12 hai pehla "
     "kitna", "= 8"),
    ("bada number 90 hai chota 35 hai antar kitna", "= 55"),
    ("yog 100 hai antar 20 hai bada number kitna", "= 60"),
    ("yog 90 hai antar 30 hai chota number kitna", "= 30"),
    ("aayat ki lambai 12 hai chaudai 5 hai perimeter kitna",
     "= 34"),
    ("circle ka diameter 10 hai paridhi kitni", "= 31.42"),
    ("circle ka diameter 20 hai kshetrafal kitna", "= 314.16"),
    ("trikon ke teen kon 50 60 aur teesra kitna", "= 70"),
    ("1500 rupaye 5 logo me baante ek ko kitna mila",
     "= 300"),
    ("ek dost ko 250 mile 4 dost the kul kitne rupaye "
     "baante", "= 1,000"),
    ("saal 2027 me kitne din hai", "= 365"),
    ("saal 2028 me kitne din hai", "= 366"),
    ("saal 2100 me kitne din hai", "= 365"),
    ("cheez 2700 me mili 10 percent discount tha asal "
     "kimat kitni", "= 3,000"),
    ("gst jodkar 1180 hua 18 percent gst asal kimat kitni",
     "= 1,000"),
    ("salary 60000 hai kharcha 24000 hai kharcha salary ka "
     "kitna percent", "= 40"),
    ("salary 80000 hai bachat 20000 hai bachat salary ka "
     "kitna percent", "= 25"),
    ("teen metre kapda 25 centimetre aur joda kul kitna "
     "metre", "= 3.25"),
    ("paanch metre kapda 50 centimetre aur joda kul kitna "
     "metre", "= 5.5"),
    ("paune ghante me kitne minute", "= 45"),
    ("sava ghante me kitne minute", "= 75"),
    ("sava ghante me kitne second", "= 4,500"),
    ("exam me 450 me se 360 mile kitna percent", "= 80"),
    ("500 me se 425 mile kitna percent", "= 85"),
])
def test_round85_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("aaj sar bahut bhari hai jarvis", "doctor"),
    ("aaj sir bahut bhari hai jarvis", "doctor"),
    ("man bahut udaas hai aaj jarvis", "rest"),
    ("man bahut udaas hai jarvis aaj", "rest"),
    ("jarvis thodi der ruk jao", "Paused"),
    ("do minute ruko jarvis", "Paused"),
    ("jarvis rukna ek minute", "Paused"),
    ("jarvis do minute rukna", "Paused"),
    ("teen minute ruko jarvis", "Paused"),
])
def test_round85_lanes(client, text, expected):
    ans = cmd(client, text)
    assert expected.lower() in ans.lower(), (text, ans)
    assert not ans.startswith("On it"), (text, ans)


def test_round87_sequences(client):
    cmd(client, "shopping list me atta jodo")
    cmd(client, "shopping list me cheeni jodo")
    ans = cmd(client, "shopping list dikhao")
    assert "atta" in ans and "cheeni" in ans, ans
    cmd(client, "yaad rakho mera favourite rang neela hai")
    cmd(client, "yaad rakho mera favourite rang hara hai")
    ans = cmd(client, "mera favourite rang kya hai ab")
    assert "hara" in ans and "neela" not in ans, ans
    cmd(client, "kal subah 7 baje remind karna gym")
    assert "gym" in cmd(client, "mere reminders dikhao")
    cmd(client, "60 aur 40 jodo")
    assert "= 50" in cmd(client, "uska aadha kitna")
    assert "= 75" in cmd(client, "usme 25 aur jodo")

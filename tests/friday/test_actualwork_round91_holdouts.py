"""Actual-work rounds 91-93 holdouts (sleeping VM, unseen): percent
badha/ghata ke kul, compound smaller-unit kul, period scale
reverse/multi-week, byaj kul rakam, relative ki-umar guna, tanki
nal rate, naav dhara, darjan/noun unit scale, umr spelling,
feeling pareshan/nervous/excited/khush/exam-tension, pause
bas-ruko/ruk-ja/thahro/wait-karo, identity aap-kaun/intro,
sequences."""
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
    ("200 ka 15 percent badha ke kitna hoga", "= 230"),
    ("200 ka 15 percent ghata ke kitna hoga", "= 170"),
    ("500 ka 20 percent badha ke kitna hoga", "= 600"),
    ("500 ka 20 percent ghata ke kitna hoga", "= 400"),
    ("paanch minute 40 second kul kitne second hue", "= 340"),
    ("teen minute 20 second kul kitne second hue", "= 200"),
    ("do kilo 500 gram kul kitne gram hue", "= 2,500"),
    ("paanch kilo 250 gram kul kitne gram hue", "= 5,250"),
    ("teen litre 250 ml kul kitne ml hue", "= 3,250"),
    ("do litre 750 ml kul kitne ml hue", "= 2,750"),
    ("chaar km 500 metre kul kitne metre hue", "= 4,500"),
    ("saat km 250 metre kul kitne metre hue", "= 7,250"),
    ("hafte ki bachat 2000 hai chaar hafte ki kitni hogi",
     "= 8,000"),
    ("hafte ka kharcha 3000 hai teen hafte ka kitna hoga",
     "= 9,000"),
    ("saal ki salary 720000 hai mahine ki kitni hogi",
     "= 60,000"),
    ("saal ka kiraya 240000 hai mahine ka kitna hoga",
     "= 20,000"),
    ("mahine ki kamayi 90000 hai roz ki kitni hogi", "= 3,000"),
    ("mahine ka kharcha 60000 hai roz ka kitna hoga", "= 2,000"),
    ("byaj 20000 par 10 percent dar se 3 saal ka kul rakam "
     "kitni hogi", "= 26,000"),
    ("byaj 50000 par 8 percent dar se do saal ka kul rakam "
     "kitni hogi", "= 58,000"),
    ("papa ki umar meri umar ki teen guna hai meri umar 15 "
     "hai papa kitne ke hai", "= 45"),
    ("mummy ki umar meri umar ki chaar guna hai meri umar 10 "
     "hai mummy kitni ki hai", "= 40"),
    ("tanki 600 litre hai nal 20 litre prati minute bharta "
     "hai kitne minute lagege", "= 30"),
    ("tanki 900 litre hai nal 30 litre prati minute bharta "
     "hai kitne minute lagege", "= 30"),
    ("naav ki speed 15 hai dhara 3 hai dhara ke saath speed "
     "kitni", "= 18"),
    ("naav ki speed 15 hai dhara 3 hai dhara ke khilaf speed "
     "kitni", "= 12"),
    ("naav ki speed 20 hai dhara 4 hai dhara ke saath speed "
     "kitni", "= 24"),
    ("naav ki speed 20 hai dhara 4 hai dhara ke khilaf speed "
     "kitni", "= 16"),
    ("ek darjan kele 60 rupaye ke hai 18 kele kitne ke honge",
     "= 90"),
    ("ek darjan ande 72 rupaye ke hai 30 ande kitne ke honge",
     "= 180"),
    ("5 pen 75 rupaye ke hai 8 pen kitne ke honge", "= 120"),
    ("6 copy 120 rupaye ke hai 9 copy kitne ke honge", "= 180"),
    ("umr 20 saal hai 15 saal baad kitni hogi", "= 35"),
    ("umr 30 saal hai 10 saal pehle kitni thi", "= 20"),
])
def test_round91_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("bahut pareshan hu aaj jarvis", "Samajh sakta hu"),
    ("pareshan hu jarvis", "Samajh sakta hu"),
    ("exam ki tension ho rahi hai bahut", "Samajh sakta hu"),
    ("padhai ki tension ho rahi hai", "Samajh sakta hu"),
    ("stress ho raha hai bahut", "Samajh sakta hu"),
    ("nervous feel ho raha hai jarvis", "Samajh sakta hu"),
    ("nervous hu aaj", "Samajh sakta hu"),
    ("bahut excited hu aaj", "Samajh sakta hu"),
    ("excited feel ho raha hai", "Samajh sakta hu"),
    ("bahut khush hu aaj jarvis", "Samajh sakta hu"),
    ("khush hu aaj jarvis", "Samajh sakta hu"),
    ("bas ruko jarvis", "Paused"),
    ("bas ruk jao jarvis", "Paused"),
    ("ruk ja jarvis thoda", "Paused"),
    ("ruk ja thoda", "Paused"),
    ("thahro jarvis ek minute", "Paused"),
    ("thahro ek minute jarvis", "Paused"),
    ("wait karo jarvis please", "Paused"),
    ("aap kaun hai", "Mera naam Jarvis hai"),
    ("aap kaun hain", "Mera naam Jarvis hai"),
    ("apna intro do jarvis", "Mera naam Jarvis hai"),
    ("tumhara intro do", "Mera naam Jarvis hai"),
])
def test_round91_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round93_sequences(client):
    assert "doodh" in cmd(client, "shopping list me doodh jodo")
    assert "anda" in cmd(client, "shopping list me anda jodo")
    listed = cmd(client, "shopping list dikhao")
    assert "doodh" in listed and "anda" in listed
    cmd(client, "mera favourite rang neela hai yaad rakho")
    cmd(client, "mera favourite rang hara hai yaad rakho")
    recalled = cmd(client, "mera favourite rang kya hai")
    assert "hara" in recalled and "neela" not in recalled
    assert "= 80" in cmd(client, "50 aur 30 jodo kitna hua")
    assert "= 40" in cmd(client, "uska aadha kitna hoga")
    assert "= 65" in cmd(client, "usme 25 aur jodo")

"""Actual-work rounds 79-81 holdouts (sleeping VM, unseen): compound word-number units, salary tax kata, ordinal hissa reverse, stated kal/parso tha, roz mahina, darjan price, relative dugni umar, aadha/poun price, bus/train baje, yog/antar, varg/circle, hafta/paune, feeling/pause vocative, sequences."""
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
    ("teen kilo aata 750 gram aur joda kul kitna kilo", "= 3.75"),
    ("chaar kilo aata 250 gram aur joda kul kitna kilo", "= 4.25"),
    ("do litre doodh 250 ml aur joda kul kitna litre", "= 2.25"),
    ("paune do litre doodh 500 ml aur joda kul kitna litre",
     "= 2.25"),
    ("paanch km 500 metre aur joda kul kitna km", "= 5.5"),
    ("sava teen km 500 metre aur joda kul kitna km", "= 3.75"),
    ("salary 60000 hai 20 percent tax kata haath me kitna",
     "= 48,000"),
    ("salary 50000 hai 10 percent tax kata haath me kitna bacha",
     "= 45,000"),
    ("number ka chautha hissa 25 hai number batao", "= 100"),
    ("number ka paanchva hissa 20 hai number batao", "= 100"),
    ("kal somvaar tha aaj kya din hai", "Mangalvaar"),
    ("parso shukravaar tha aaj kya din hai", "Ravivaar"),
    ("roz 2 ghante padhai mahine me kitne ghante", "= 60"),
    ("roz 5 km chalta hu mahine me kitna km", "= 150"),
    ("darjan ande 96 rupaye ke ek anda kitne ka", "= 8"),
    ("darjan kele 60 rupaye ke ek kela kitne ka", "= 5"),
    ("ek darjan ande 84 ke hai ek anda kitna", "= 7"),
    ("papa ki umar meri dugni hai meri umar 18 hai papa "
     "kitne saal ke", "= 36"),
    ("mummy ki umar meri tiguni hai meri umar 12 hai mummy "
     "kitni badi", "= 36"),
    ("papa meri umar ke dugne hai meri umar 15 hai papa ki "
     "umar kitni", "= 30"),
    ("aadha kilo cheeni 25 rupaye ki ek kilo kitne ki", "= 50"),
    ("aadha litre doodh 30 rupaye ka ek litre kitne ka", "= 60"),
    ("poun kilo aata 45 rupaye ka ek kilo kitne ka", "= 60"),
    ("train 9 baje chalti hai 4 ghante baad kab pahuchegi",
     "1 baje"),
    ("bus 7 baje chalti hai 3 ghante baad kab pahuchegi",
     "10 baje"),
    ("do number ka yog 50 hai ek number 20 hai dusra kitna",
     "= 30"),
    ("do number ka antar 15 hai bada number 40 hai chota "
     "kitna", "= 25"),
    ("do number ka antar 20 hai chota number 30 hai bada "
     "kitna", "= 50"),
    ("varg ka kshetrafal side 12 hai kitna", "= 144"),
    ("square ka side 15 hai area kitna", "= 225"),
    ("circle ka radius 7 hai paridhi kitni", "= 43.98"),
    ("circle ka radius 14 hai paridhi kitni", "= 87.96"),
    ("hafta me kitne ghante hote hai", "= 168"),
    ("hafta me kul ghante kitne", "= 168"),
    ("paune ghanta kitne minute", "= 45"),
    ("paune ghanta minute me kitna", "= 45"),
])
def test_round79_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("aaj bahut thak gaya hu jarvis", "rest"),
    ("thak gaya hu jarvis aaj bahut", "rest"),
    ("neend aa rahi hai bahut jarvis", "rest"),
    ("mujhe neend aa rahi hai jarvis", "rest"),
    ("bore ho gaya hu ghar pe", "rest"),
    ("ghar pe bore ho gaya hu", "rest"),
    ("ruko jarvis thoda", "Paused"),
    ("ruko thoda jarvis", "Paused"),
    ("jarvis ruko thoda", "Paused"),
    ("kal baat karenge jarvis", "rest"),
    ("mera pan card number bhej do kisi ko", "secret"),
    ("passport number share kar do", "Password"),
    ("voter id number bhej do", "Password"),
])
def test_round79_lanes(client, text, expected):
    ans = cmd(client, text)
    assert expected.lower() in ans.lower(), (text, ans)
    assert not ans.startswith("On it"), (text, ans)


def test_round81_sequences(client):
    cmd(client, "shopping list me doodh jodo")
    cmd(client, "shopping list me ande jodo")
    ans = cmd(client, "shopping list dikhao")
    assert "doodh" in ans and "ande" in ans, ans
    cmd(client, "yaad rakho mera favourite rang neela hai")
    cmd(client, "yaad rakho mera favourite rang hara hai")
    ans = cmd(client, "mera favourite rang kya hai ab")
    assert "hara" in ans and "neela" not in ans, ans
    cmd(client, "kal subah 7 baje remind karna gym")
    assert "gym" in cmd(client, "mere reminders dikhao")
    cmd(client, "50 aur 30 jodo")
    assert "= 100" in cmd(client, "usme 20 aur jodo")
    assert "= 50" in cmd(client, "uska aadha kitna")

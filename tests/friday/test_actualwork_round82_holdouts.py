"""Actual-work rounds 82-84 holdouts (sleeping VM, unseen): darjan multiplier, tankhwah kata, stated parso/kal hai-hoga, roz hafta, relative chauguni/reverse hissa, sava/dhai/numeric kilo price, yog/antar order, trikon/circle kshetrafal, baanto, february year-after, discount-hai, salary kiraya percent, feeling/health/pause vocative, compound 3dp display, sequences."""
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
    ("aadha darjan ande 36 rupaye ke ek anda kitne ka", "= 6"),
    ("do darjan kele 120 rupaye ke ek kela kitne ka", "= 5"),
    ("teen darjan ande 180 rupaye ke ek anda kitne ka", "= 5"),
    ("chaar darjan kele 240 rupaye ke ek kela kitne ka", "= 5"),
    ("tankhwah 70000 hai 10 percent tax kata kitna milega",
     "= 63,000"),
    ("tankhwah 60000 hai 12 percent pf kata bacha kitna",
     "= 52,800"),
    ("salary 55000 hai 10 percent tax kata kitna milega",
     "= 49,500"),
    ("parso somvaar hai aaj kya din hai", "Shanivaar"),
    ("parso budhvaar hoga aaj kya din hai", "Somvaar"),
    ("kal guruvaar hoga aaj kya din hai", "Budhvaar"),
    ("parso ravivaar hai aaj kya din hai", "Shukravaar"),
    ("kal somvaar hoga aaj kya din hai", "Ravivaar"),
    ("roz 30 minute padhai hafte me kitne minute", "= 210"),
    ("roz 20 page padhta hu hafte me kitne page", "= 140"),
    ("roz 3 km chalta hu hafte me kitna km", "= 21"),
    ("dada ki umar meri chauguni hai meri umar 20 hai dada "
     "kitne saal ke", "= 80"),
    ("nani ki umar meri tiguni hai meri umar 25 hai nani "
     "kitni badi", "= 75"),
    ("papa 44 saal ke hai meri umar unki aadhi hai meri "
     "umar kitni", "= 22"),
    ("mummy 39 saal ki hai meri umar unki teesri hissa hai "
     "meri umar kitni", "= 13"),
    ("dada 72 saal ke hai meri umar unki chauthi hissa hai "
     "meri umar kitni", "= 18"),
    ("sava kilo aata 100 rupaye ka ek kilo kitne ka", "= 80"),
    ("dhai kilo aalu 75 rupaye ke ek kilo kitne ka", "= 30"),
    ("dhai litre doodh 125 rupaye ka ek litre kitne ka",
     "= 50"),
    ("paune kilo aata 60 rupaye ke ek kilo kitne ka", "= 80"),
    ("5 kilo aalu 150 rupaye ke ek kilo kitna", "= 30"),
    ("4 litre doodh 240 rupaye ka ek litre kitne ka", "= 60"),
    ("10 kilo aata 500 rupaye ka ek kilo kitne ka", "= 50"),
    ("do number ka yog 75 hai dusra number 35 hai pehla "
     "kitna", "= 40"),
    ("do number ka yog 90 hai pehla number 40 hai dusra "
     "kitna", "= 50"),
    ("bada number 65 hai antar 25 hai chota number kitna",
     "= 40"),
    ("chota number 18 hai antar 22 hai bada number kitna",
     "= 40"),
    ("trikon ka aadhar 10 hai unchai 6 hai kshetrafal kitna",
     "= 30"),
    ("trikon ka aadhar 14 hai unchai 5 hai kshetrafal kitna",
     "= 35"),
    ("circle ka radius 7 hai kshetrafal kitna", "= 153.94"),
    ("circle ka radius 10 hai kshetrafal kitna", "= 314.16"),
    ("square ka perimeter side 11 hai kitna", "= 44"),
    ("varg ka perimeter side 13 hai kitna", "= 52"),
    ("900 rupaye 4 doston me barabar baanto ek ko kitna "
     "milega", "= 225"),
    ("1200 rupaye 6 logo me barabar baanto ek ko kitna "
     "milega", "= 200"),
    ("february 1900 me kitne din the", "= 28"),
    ("february 2000 me kitne din the", "= 29"),
    ("february 1800 me kitne din the", "= 28"),
    ("february 2400 me kitne din honge", "= 29"),
    ("2000 ki cheez par 15 percent discount hai discount "
     "kitna mila", "= 300"),
    ("5000 ki cheez par 20 percent discount hai discount "
     "kitna mila", "= 1,000"),
    ("salary 90000 hai kiraya 18000 hai kiraya salary ka "
     "kitna percent", "= 20"),
    ("salary 75000 hai kiraya 15000 hai kiraya salary ka "
     "kitna percent", "= 20"),
    ("chhe kilo aata 125 gram aur joda kul kitna kilo",
     "= 6.125"),
    ("paanch kilo aata 375 gram aur joda kul kitna kilo",
     "= 5.375"),
])
def test_round82_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("aaj man bahut kharab hai jarvis", "rest"),
    ("man kharab hai aaj", "rest"),
    ("thand lag rahi hai bahut aaj", "rest"),
    ("garmi lag rahi hai aaj", "rest"),
    ("thand lag rahi hai jarvis", "rest"),
    ("garmi se bahut pareshan hu aaj", "rest"),
    ("sar me bahut dard hai jarvis", "doctor"),
    ("sar me dard hai aaj", "doctor"),
    ("jarvis thoda ruk jao", "Paused"),
    ("ek minute ruko jarvis", "Paused"),
    ("thoda ruk jao jarvis", "Paused"),
    ("jarvis ek minute ruko", "Paused"),
    ("ek minute ruk jao", "Paused"),
])
def test_round82_lanes(client, text, expected):
    ans = cmd(client, text)
    assert expected.lower() in ans.lower(), (text, ans)
    assert not ans.startswith("On it"), (text, ans)


def test_round84_sequences(client):
    cmd(client, "shopping list me chawal jodo")
    cmd(client, "shopping list me dal jodo")
    ans = cmd(client, "shopping list dikhao")
    assert "chawal" in ans and "dal" in ans, ans
    cmd(client, "yaad rakho mera favourite khana biryani hai")
    cmd(client, "yaad rakho mera favourite khana pizza hai")
    ans = cmd(client, "mera favourite khana kya hai ab")
    assert "pizza" in ans and "biryani" not in ans, ans
    cmd(client, "kal shaam 6 baje remind karna padhai")
    assert "padhai" in cmd(client, "mere reminders dikhao")
    cmd(client, "80 aur 20 jodo")
    assert "= 50" in cmd(client, "uska aadha kitna")
    assert "= 60" in cmd(client, "usme 10 aur jodo")

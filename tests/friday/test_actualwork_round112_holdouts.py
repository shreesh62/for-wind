"""Actual-work rounds 112-114 holdouts (sleeping VM, unseen):
average-yog count and ek-minute rate wrong guards, scholarship
rakam, do-step sankhya reverse, satah kshetrafal/belan/gola,
kshetrafal se parimap, umar yog ratio, do sankhya yog-guna,
marks percent/kul, byaj samay reverse, class percent kul/
absent, inch-foot, book page roz din (was confirm-gated via
page noun), doori-speed samay, mazdoor din, ratio kul hissa,
tanki roz-first, salary bachat percent/kharcha, darjan kul,
frac unit conversion, dil-dukhi feeling, sunn/khichav health,
intezaar pause, kamaal kaam ack, passbook share confirm,
sequences.
"""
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
    ("average 30 hai yog 240 hai kitni sankhyaein hongi",
     "= 8"),
    ("average 25 hai yog 200 hai kitni sankhyaein hongi",
     "= 8"),
    ("yog 360 hai average 40 hai kitni sankhyaein hongi",
     "= 9"),
    ("fees 90000 hai scholarship 25 percent mili "
     "scholarship kitni mili", "= 22,500"),
    ("fees 60000 hai scholarship 30 percent mili "
     "scholarship kitni mili", "= 18,000"),
    ("ek minute me 60 second hai 2.5 minute me kitne "
     "second honge", "= 150"),
    ("ek minute me 60 second hai 4 minute me kitne "
     "second honge", "= 240"),
    ("kis sankhya ko 5 se guna karke 10 ghatane par 60 "
     "aata hai", "= 14"),
    ("kis sankhya ko 4 se bhaag karke 5 jodne par 15 "
     "aata hai", "= 40"),
    ("kis sankhya ko 3 se bhaag karke 7 ghatane par 13 "
     "aata hai", "= 60"),
    ("kis sankhya ko 7 se guna karke 5 ghatane par 65 "
     "aata hai", "= 10"),
    ("ghan ki bhuja 4 hai satah kshetrafal kitna hoga",
     "= 96"),
    ("ghan ki bhuja 5 hai satah kshetrafal kitna hoga",
     "= 150"),
    ("ghanabh ki lambai 5 chaudaai 4 unchaai 3 hai satah "
     "kshetrafal kitna hoga", "= 94"),
    ("ghanabh ki lambai 6 chaudaai 3 unchaai 2 hai satah "
     "kshetrafal kitna hoga", "= 72"),
    ("belan ki trijya 7 hai unchaai 10 hai aayatan "
     "kitna hoga", "= 1,539.3804"),
    ("belan ki trijya 7 hai unchaai 5 hai aayatan "
     "kitna hoga", "= 769.6902"),
    ("gole ki trijya 3 hai aayatan kitna hoga",
     "= 113.0973"),
    ("gole ki trijya 7 hai aayatan kitna hoga",
     "= 1,436.755"),
    ("varg ka kshetrafal 144 hai parimap kitna hoga",
     "= 48"),
    ("varg ka kshetrafal 81 hai parimap kitna hoga",
     "= 36"),
    ("aayat ka kshetrafal 60 hai lambai 12 hai parimap "
     "kitna hoga", "= 34"),
    ("aayat ka kshetrafal 48 hai lambai 8 hai parimap "
     "kitna hoga", "= 28"),
    ("meri umar papa ki umar ki aadhi hai dono ki umar "
     "ka yog 60 hai meri umar kitni hai", "= 20"),
    ("meri umar papa ki umar ki dugni hai dono ki umar "
     "ka yog 90 hai meri umar kitni hai", "= 60"),
    ("do sankhyaon ka yog 14 hai guna 48 hai sankhyaein "
     "kaun si hai", "sankhyaein 6 aur 8 = 8"),
    ("do sankhyaon ka yog 20 hai guna 96 hai sankhyaein "
     "kaun si hai", "sankhyaein 8 aur 12 = 12"),
    ("marks 80 percent aaye kul marks 400 hai kitne "
     "marks aaye", "= 320"),
    ("marks 75 percent aaye kul marks 600 hai kitne "
     "marks aaye", "= 450"),
    ("320 marks aaye 80 percent hai kul marks kitne hai",
     "= 400"),
    ("450 marks aaye 75 percent hai kul marks kitne hai",
     "= 600"),
    ("10 percent sadharan byaj par paisa kitne saal me "
     "dugna hoga", "= 10"),
    ("12.5 percent sadharan byaj par paisa kitne saal me "
     "dugna hoga", "= 8"),
    ("8 percent sadharan byaj par 5000 kitne saal me "
     "7000 ho jayega", "= 5"),
    ("10 percent sadharan byaj par 8000 kitne saal me "
     "12000 ho jayega", "= 5"),
    ("class me 80 percent bacche present hai 32 bacche "
     "present hai kul bacche kitne hai", "= 40"),
    ("class me 90 percent bacche present hai 36 bacche "
     "present hai kul bacche kitne hai", "= 40"),
    ("class me 75 percent bacche present hai kul 40 "
     "bacche hai kitne absent hai", "= 10"),
    ("class me 80 percent bacche present hai kul 50 "
     "bacche hai kitne absent hai", "= 10"),
    ("meri height 66 inch hai foot me kitni hogi",
     "= 5.5"),
    ("meri height 60 inch hai foot me kitni hogi", "= 5"),
    ("book me 300 page hai roz 20 page padhta hu kitne "
     "din lagege", "= 15"),
    ("book me 240 page hai roz 16 page padhta hu kitne "
     "din lagege", "= 15"),
    ("roz 15 page padhkar 240 page ki book kitne din "
     "me khatm hogi", "= 16"),
    ("roz 25 page padhkar 500 page ki book kitne din "
     "me khatm hogi", "= 20"),
    ("car ko 240 km jana hai speed 60 km per ghanta hai "
     "kitne ghante lagege", "= 4"),
    ("bus ko 300 km jana hai speed 50 km per ghanta hai "
     "kitne ghante lagege", "= 6"),
    ("6 mazdoor 10 din me kaam karte hai 5 mazdoor "
     "kitne din lege", "= 12"),
    ("9 mazdoor 8 din me kaam karte hai 6 mazdoor "
     "kitne din lege", "= 12"),
    ("doodh aur paani ka ratio 3:1 hai kul 20 litre hai "
     "doodh kitna hai", "= 15"),
    ("cheeni aur namak ka ratio 2:3 hai kul 25 kilo hai "
     "namak kitna hai", "= 15"),
    ("roz 40 litre paani use hota hai 800 litre tanki "
     "kitne din chalegi", "= 20"),
    ("roz 30 litre paani use hota hai 900 litre tanki "
     "kitne din chalegi", "= 30"),
    ("salary 60000 hai bachat 15000 hai bachat kitne "
     "percent hai", "= 25"),
    ("salary 80000 hai bachat 20000 hai bachat kitne "
     "percent hai", "= 25"),
    ("salary 50000 hai 20 percent bachat hai kharcha "
     "kitna hai", "= 40,000"),
    ("salary 70000 hai 30 percent bachat hai kharcha "
     "kitna hai", "= 49,000"),
    ("5 darjan ande hai kul ande kitne hai", "= 60"),
    ("4 darjan kele hai kul kele kitne hai", "= 48"),
    ("sava kilo kitne gram hota hai", "= 1,250"),
    ("dedh kilo kitne gram hota hai", "= 1,500"),
    ("paune do litre kitne ml hota hai", "= 1,750"),
    ("sava do litre kitne ml hota hai", "= 2,250"),
    ("paune teen kilo kitne gram hota hai", "= 2,750"),
])
def test_round112_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("dil bahut dukhi hai aaj", "Samajh sakta hu"),
    ("man bahut dukhi hai aaj", "Samajh sakta hu"),
    ("haath pair sunn pad gaye hai", "emergency nahi"),
    ("kamar me khichav hai subah se", "emergency nahi"),
    ("tumne kamaal ka kaam kiya hai", "Shukriya"),
    ("mera bank passbook share kar do kisi ko",
     "Confirm karo"),
    ("thoda intezaar karo jarvis", "Paused"),
])
def test_round112_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round114_sequences(client):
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

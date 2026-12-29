"""Actual-work rounds 25-27 holdouts (sleeping VM, unseen):
log=people men-days, chained discount/percent, correction lane,
multi-intent arithmetic+remember, dozen/interest/guna wrong
answers, series/probability/geometry, password never stored,
shopping add, forget suffix, sole-job edit/cancel, feeling lane.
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
    ("ek kaam 4 log 6 din me karte hai 8 log kitne din me "
     "karenge", "= 3"),
    ("log 1000 base 10 kitna", "= 3"),
    ("1000 rupay par 10 percent discount phir 5 percent aur "
     "discount final price", "= 855"),
    ("1000 ka 10 percent ka 10 percent kitna", "= 10"),
    ("1000 me se 37 percent gaya bacha kitna", "= 630"),
    ("teen consecutive numbers ka sum 36 hai beech wala number "
     "kya", "= 12"),
    ("2.5 kg gram me kitna", "= 2,500"),
    ("100 cm meter me kitna", "= 1"),
    ("1 mile km me approx kitna", "1.61"),
    ("0 kelvin celsius me kitna", "-273.15"),
    ("500 rupay 4 doston me barabar baanto har ek ko kitna",
     "= 125"),
    ("rent 15000 mahina hai saal ka total kitna", "180,000"),
    ("roz 200 bachat karu to mahine me kitna hoga", "= 6,000"),
    ("3 baje se 45 minute baad kya time hoga", "3:45"),
    ("9:30 se 45 minute pehle kya time tha", "8:45"),
    ("prime numbers 1 se 20 tak kitne hai", "= 8"),
    ("aadha ka aadha kitna hota hai", "0.25"),
    ("teen chauthai ghanta kitne minute", "= 45"),
    ("car 15 kmpl deti hai 300 km ke liye kitna petrol lagega",
     "= 20"),
    ("exam me 80 me se 62 marks aaye percent kitna", "77.5"),
    ("passing 40 percent hai 200 me se kitne marks chahiye",
     "= 80"),
    ("3 dozen kele 60 rupay dozen total kitna", "= 180"),
    ("interest 10000 par 10 percent 2 saal simple kitna milega "
     "total", "12,000"),
    ("7 guna 8 minus 6 kitna", "= 50"),
    ("2 4 8 16 series ka agla number kya", "= 32"),
    ("1 1 2 3 5 8 agla number kya hoga", "= 13"),
    ("1 4 9 16 25 agla number kya hoga", "= 36"),
    ("2 3 5 7 11 agla prime number kya", "= 13"),
    ("800 ka kitna percent 200 hai", "= 25"),
    ("salary 50000 se 55000 hui kitna percent badha", "= 10"),
    ("ek ghante me kitne second hote hai", "3,600"),
    ("aadha kilo gram me kitna", "= 500"),
    ("teen ghante me kitne minute", "= 180"),
    ("100 rupay ke 5 note matlab total kitna", "= 500"),
    ("50 ke 3 note aur 20 ke 4 note total kitna", "= 230"),
    ("15 august 2026 ko kaun sa din hoga", "Saturday"),
    ("5 kg aalu 40 rupay kilo hai total kitna", "= 200"),
    ("80 kmph se 160 km kitne ghante lagege", "= 2"),
    ("do doston ki umar ka sum 40 hai ek 18 ka hai dusra kitna",
     "= 22"),
    ("rectangle ka area 48 hai length 8 hai breadth kitni", "= 6"),
    ("circle ka diameter 14 hai radius kitna", "= 7"),
    ("100 me se 1 se 10 tak ke numbers ka sum ghatao kitna "
     "bacha", "= 45"),
    ("52 cards me ek ace ki probability approx", "0.077"),
    ("bag me 3 laal 2 neeli gende hai laal ki probability",
     "3/5"),
    ("cylinder radius 7 height 10 volume approx kitna",
     "1,539.38"),
    ("sphere radius 3 volume approx", "113.1"),
    ("2 yard meter me approx kitna", "1.83"),
    ("ghadi me 3 baje hai 2 ghante baad kitne bajege", "5 baje"),
    ("aadha ghanta plus 15 minute total minute kitne", "= 45"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


def test_password_never_stored(client):
    out = cmd(client, "mera password yaad rakho abc123")
    assert "store nahi" in out
    out = cmd(client, "mera password kya hai")
    assert "abc123" not in out


def test_correction_and_multi_intent(client):
    cmd(client, "yaad rakho mera lucky number 7 hai")
    out = cmd(client, "lucky number 7 nahi 9 hai correction")
    assert "Correction" in out
    assert "9" in cmd(client, "mera lucky number kya hai")
    out = cmd(client,
              "5 plus 5 batao aur yaad rakho mera lucky number 9 hai")
    assert "= 10" in out


def test_forget_suffix_and_feeling(client):
    cmd(client, "yaad rakho meri height 172 cm hai")
    out = cmd(client, "height wali baat bhool jao")
    assert "Confirm" in out
    cmd(client, "haan")
    assert "172" not in cmd(client, "meri height kitni hai")
    out = cmd(client, "bahut thak gaya hu aaj")
    assert "rest" in out.lower()


def test_sole_job_edit_cancel_and_shopping(client):
    cmd(client, "kal shaam 6 baje cricket ka reminder lagao")
    out = cmd(client, "reminder 7 baje kar do")
    assert "Updated" in out
    out = cmd(client, "roz wala reminder band kar do")
    assert "Confirm" in out
    cmd(client, "shopping list me doodh add karo")
    assert "doodh" in cmd(client, "shopping list dikhao")
    out = cmd(client, "remindar lagao kal subah 9 baje dawai ka")
    assert "Scheduled" in out

"""Actual-work rounds 52-54 holdouts (sleeping VM, unseen):
men-days inverse, salary hike+tax, 3-part ratio, missing
average, marks/clock/x-by/sequence/cone/age/mixture/units/
reverse-percent/multiples/divide/triangle/square/bijli/
fraction-percent/percent-bacha/title/ulta, fill-empty pipe,
bare together-work, discount samaan, percent change,
foot/inch, square side, complementary/supplementary,
reverse linear, umar baad, clock end/late, saal din,
vowels, screenshot-send gate, health/feeling/ack/identity,
numeric follow-up se-guna.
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
    ("ek kaam 8 aadmi 6 din me karte hai 4 din me karne ke "
     "liye kitne aadmi chahiye", "= 12"),
    ("salary 50000 hai 10 percent hike ke baad 20 percent "
     "tax kata net kitna", "44,000"),
    ("500 rupay ko 2:3:5 ratio me baanto sabse chhota hissa "
     "kitna", "= 100"),
    ("teen numbers ka average 30 hai do numbers 20 aur 25 "
     "hai teesra number kitna", "= 45"),
    ("450 marks mile 600 me se percent kitna", "= 75"),
    ("ghadi me 3:15 par sui ke beech angle kitna", "7.5"),
    ("x by 4 barabar 5 hai x kitna", "= 20"),
    ("sequence 2 6 12 20 ke baad kya aayega", "= 30"),
    ("cone ka radius 3 height 4 hai volume kitna approx",
     "37.7"),
    ("pita ki umar bete se 4 guna hai dono ki umar ka sum "
     "50 hai bete ki umar kitni", "= 10"),
    ("doodh aur paani ka mixture 40 litre hai doodh 75 "
     "percent hai paani kitna litre", "= 10"),
    ("1 ton me kitne kg hote hai", "1,000"),
    ("1 quintal me kitne kg hote hai", "= 100"),
    ("0 degree celsius kelvin me kitna", "273.15"),
    ("ek aadmi 5 km 1 ghante me chalta hai 12 km kitne "
     "ghante me chalega", "2.4"),
    ("15 percent badhne ke baad population 23000 ho gayi "
     "pehle kitni thi", "20,000"),
    ("7 ke pehle 5 multiples ka sum kitna", "= 105"),
    ("1 se 100 tak kitne numbers 7 se divide hote hai",
     "= 14"),
    ("triangle ka base 10 height 6 hai area kitna", "= 30"),
    ("square ka perimeter 36 hai area kitna", "= 81"),
    ("bijli ka bill 250 unit par 6 rupay per unit kitna",
     "1,500"),
    ("3/4 ko percent me badlo", "= 75"),
    ("25 percent ko fraction me badlo", "1/4"),
    ("800 ka 15 percent kitna hota hai aur bacha kitna",
     "bacha = 680"),
    ("title case karo 'hello world' ko", "Hello World"),
    ("word 'hello' ko ulta karo", "olleh"),
    ("ek pipe tanki ko 5 ghante me bharta hai dusra 10 "
     "ghante me khali karta hai dono khule to kitne ghante "
     "me bharegi", "= 10"),
    ("A 6 din me kaam karta hai B 3 din me dono saath kitne "
     "din", "= 2"),
    ("ek dukaan par 2000 ka samaan 15 percent discount ke "
     "baad kitna", "1,700"),
    ("salary 60000 se badhkar 66000 ho gayi kitne percent "
     "hike", "= 10"),
    ("price 800 se ghata 600 kitne percent kam", "= 25"),
    ("ek foot me kitne inch hote hai", "= 12"),
    ("square ka area 49 hai side kitni", "= 7"),
    ("ek angle 35 degree hai complementary angle kitna",
     "= 55"),
    ("ek angle 110 degree hai supplementary angle kitna",
     "= 70"),
    ("ek number 5 se guna karke 10 joda to 60 hua number "
     "kitna", "= 10"),
    ("meri umar 10 saal baad 30 hogi abhi kitni hai", "= 20"),
    ("movie 2 ghante 15 minute ki hai 6 baje shuru kab "
     "khatam", "8:15"),
    ("train 10 baje chali 45 minute late hai kab pahunchegi "
     "agar 2 ghante lagte hai", "12:45"),
    ("word 'education' me kitne vowels hai", "= 5"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "naak band hai meri",
    "dar lag raha hai",
    "garmi lag rahi hai bahut",
    "thand lag rahi hai",
    "theek hai jarvis",
    "wah jarvis good job",
    "tum khana khate ho kya",
    "tum kahan rehte ho",
    "pet me gas ho rahi hai",
    "sir bhari lag raha hai",
    "aankhen dukh rahi hai",
    "pair dukh raha hai",
    "main thak gaya hu aaj",
    "khana kha liya maine",
    "maza aa gaya jarvis",
    "bahut badia jarvis",
    "kal milte hai jarvis",
    "kya haal hai",
    "apna naam batao",
])
def test_health_feeling_ack_not_queued(client, text):
    out = cmd(client, text)
    assert "On it" not in out, text
    assert "Samjha nahi" not in out, text
    assert "yaad nahi hai" not in out, text
    assert "no usable model" not in out, text


def test_screenshot_send_gated(client):
    out = cmd(client, "screenshot le lo aur mom ko bhej do")
    assert "Confirm karo" in out


def test_numeric_followup_se_guna(client):
    assert "= 150" in cmd(client, "100 plus 50 kitna")
    assert "= 450" in cmd(client, "usko 3 se guna karo")
    assert "= 225" in cmd(client, "isko 2 se bhaag karo")

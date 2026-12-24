"""Actual-work rounds 61-63 holdouts (sleeping VM, unseen):
february-leap 29 not 366, movie/train/exam clock compose,
discount amount vs final, gst amount, salary pf+allowance,
percent-sold remaining, tanki khali complement, recharge roz,
weekday pehle, one-worker inverse, square/rectangle geometry,
factorial bare, reverse guna/aadha, uska double/aadha/guna,
plain jodo/ghatao, din ghante, litre weight, doori-speed-time,
umar baad/janm, rent percent, square reverse, sum-antar,
quadratic series, prime/even/odd, letter count; sim block
gate, feeling variants, cancel/confirm/badia dialogue.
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
    ("february leap year me kitne din", "= 29"),
    ("movie 7:30 baje shuru 2 ghante chali kab khatam", "9:30"),
    ("ek train 10 baje chali 3 ghante baad kitne baje "
     "pahunchegi", "13:00"),
    ("exam 10 baje hai 45 minute pehle kab nikalna", "9:15"),
    ("discount kitna milega 2000 par 40 percent off", "= 800"),
    ("ek cheez par 40 percent off hai price 2000 final kitna",
     "1,200"),
    ("gst 18 percent hai 1000 par gst kitna", "= 180"),
    ("salary 80000 hai 12 percent pf kata phir 3000 allowance "
     "mila net kitna", "73,400"),
    ("ek dukaan me 240 pen the 35 percent bik gaye kitne bache",
     "= 156"),
    ("ek tanki 2000 litre ki 40 percent khali hai kitna paani "
     "hai", "1,200"),
    ("recharge 299 ka hai 28 din roz ka kharcha kitna", "10.68"),
    ("aaj shukravaar hai 2 din pehle kya din tha", "Budhvaar"),
    ("ek aadmi 8 din me kaam karta hai 4 aadmi kitne din me "
     "karenge", "= 2"),
    ("ek square ka area 144 hai perimeter kitna", "= 48"),
    ("rectangle lambai 12 chaudai 8 area kitna", "= 96"),
    ("rectangle lambai 12 chaudai 8 perimeter kitna", "= 40"),
    ("factorial 6 kitna", "= 720"),
    ("ek number ke teen guna me 6 joda to 45 number kitna",
     "= 13"),
    ("ek number ke aadhe me 7 joda to 20 number kitna", "= 26"),
    ("ek number 45 hai uska double kitna", "= 90"),
    ("ek number 80 hai uska aadha kitna", "= 40"),
    ("ek number 60 hai uska teen guna kitna", "= 180"),
    ("25 aur 37 jodo kitna", "= 62"),
    ("100 me se 37 ghatao kitna bacha", "= 63"),
    ("ek din me kitne ghante", "= 24"),
    ("ek litre paani ka weight kitna kilo", "= 1"),
    ("doori 300 km speed 60 km per ghanta time kitna ghante",
     "= 5"),
    ("meri umar 17 hai 10 saal baad kitni hogi", "= 27"),
    ("mera janm 2009 me hua ab umar kitni 2026 me", "= 17"),
    ("rent 12000 hai salary 60000 ka kitna percent", "= 20"),
    ("ek number ke square me 1 joda to 101 number kitna",
     "= 10"),
    ("do number ka sum 50 antar 10 bada number kitna", "= 30"),
    ("do number ka sum 50 antar 10 chota number kitna", "= 20"),
    ("ek series 3 6 11 18 agla number kitna", "= 27"),
    ("prime number 29 hai kya", "29 prime number hai"),
    ("even number 44 hai kya", "44 even number hai"),
    ("odd number 44 hai kya", "44 odd number nahi hai"),
    ("'hello' me kitne letter hai", "= 5"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("mera sim block kar do", "Confirm karo"),
    ("upi band kar do", "Confirm karo"),
    ("bhookh nahi lag rahi hai", "rest"),
    ("pyaas bahut lag rahi hai", "rest"),
    ("thak gaya hu aaram chahiye", "rest"),
    ("man kar raha hai ghumne jau", "rest"),
    ("bahut badia kaam kiya", "Shukriya"),
    ("madad karo meri", "I can"),
])
def test_unseen_lanes(client, text, expected):
    answer = cmd(client, text)
    assert expected in answer, (text, answer)
    assert not answer.startswith("On it"), (text, answer)

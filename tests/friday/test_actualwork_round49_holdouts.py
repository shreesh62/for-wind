"""Actual-work rounds 49-51 holdouts (sleeping VM, unseen):
together-work general, compound principal capture, saal
din/second, train platform, naav still/current, reverse
discount mili, salary bachat percent, class complement,
minute percent, metre rate, triangle/square possessive,
line arrangements, fibonacci next, first-N odd sum,
distance/speed/time, start-clock duration, degree celsius,
quoted word ops, janam age, sar/kamar/gala health,
feeling trailing variants, sorry/bye clauses, font size.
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
    ("ek kaam A 10 din me karta hai B 15 din me dono saath "
     "me kitne din me karenge", "= 6"),
    ("5000 par 2 saal compound interest 10 percent half "
     "yearly amount kitna", "6,077"),
    ("2 saal me kitne din hote hai leap year nahi hai",
     "= 730"),
    ("ek saal me kitne second hote hai approx", "31,536,000"),
    ("ek train 72 kmph se 250 metre lambi hai platform 350 "
     "metre ka hai paar karne me kitne second", "= 30"),
    ("naav ki speed still water me 10 kmph hai current 2 "
     "kmph downstream speed kitni", "= 12"),
    ("upstream speed 8 hai downstream 12 hai still water "
     "speed kitni", "= 10"),
    ("ek cheez 20 percent discount ke baad 640 ki mili "
     "marked price kitna tha", "= 800"),
    ("salary 80000 hai 30 percent bachat hoti hai bachat "
     "kitni", "24,000"),
    ("ek class me 40 students hai 60 percent ladkiya hai "
     "ladke kitne", "= 16"),
    ("ek ghante me 45 minute kaam kiya kitne percent", "= 75"),
    ("5 metre kapda 750 rupay ka hai 8 metre kitne ka",
     "1,200"),
    ("triangle ke sides 3 4 5 hai perimeter kitna", "= 12"),
    ("square ka side 9 hai diagonal kitna approx", "12.73"),
    ("5 logo ko line me kitne tarike se bitha sakte hai",
     "= 120"),
    ("fibonacci me 8 ke baad kya aata hai", "= 13"),
    ("first 20 odd numbers ka sum kitna", "= 400"),
    ("doori 240 km hai speed 80 kmph time kitna", "= 3"),
    ("time 2 ghante doori 150 km speed kitni", "= 75"),
    ("train subah 9 baje chali 2 ghante 30 minute lagi kab "
     "pahuchi", "11:30"),
    ("37 degree celsius fahrenheit me kitna", "98.6"),
    ("spelling batao 'accommodation' ki", "A-C-C-O-M"),
    ("reverse karo 'jarvis' ko", "sivraj"),
    ("uppercase karo 'hello' ko", "HELLO"),
    ("word 'banana' me kitne letters hai", "= 6"),
    ("word 'level' palindrome hai kya", "palindrome hai"),
    ("sentence 'mera naam aw hai' me kitne words hai", "= 4"),
    ("mera janam 2010 me hua meri umar kitni hai approx",
     "Umar approx"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("mera sar dard kar raha hai", "doctor nahi hun"),
    ("kamar dard kar rahi hai", "doctor nahi hun"),
    ("gala kharab hai mera", "doctor nahi hun"),
    ("bahut thak gaya hu main", "Samajh sakta hu"),
    ("bhook lagi hai bahut", "Samajh sakta hu"),
    ("mood kharab hai aaj", "Samajh sakta hu"),
    ("bahut khushi ho rahi hai", "Samajh sakta hu"),
    ("gussa aa raha hai bahut", "Samajh sakta hu"),
    ("ro raha hu main", "Samajh sakta hu"),
    ("bore ho raha hu", "Samajh sakta hu"),
    ("internet slow chal raha hai", "Samajh sakta hu"),
    ("sorry yaar galti ho gayi", "Koi baat nahi"),
    ("bye jarvis kal milte hai", "Bye!"),
])
def test_health_feeling_ack_not_queued(client, text, fragment):
    out = cmd(client, text)
    # Positive ack lane per phrasing, not only negatives:
    # any unrelated reply used to pass this test.
    assert fragment in out, text
    assert "On it" not in out, text
    assert "Samjha nahi" not in out, text
    assert "yaad nahi hai" not in out, text


def test_font_size_benign_operator(client):
    out = cmd(client, "font size badha do")
    # Benign operator task queues honestly off-surface.
    assert "Queued" in out
    assert "Samjha nahi" not in out

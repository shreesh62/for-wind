"""Actual-work rounds 28-30 holdouts (sleeping VM, unseen):
secret store refusal (pin/bank account), postal pin code
storable+recallable, consequential gates (bill/recharge/
subscription/call/recording/history), wrong-answer guards
(factorial/power/percent trailing, count vs sum, GST
included, cylinder surface, exam remaining), feeling/
smalltalk lanes, schedule clarify supersede, notes/shopping
recall, haan-confirm, attribute memory relevance.
"""
import re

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
    ("45 minute ko ghante me badlo decimal me", "0.75"),
    ("2 ghante 15 minute total second kitne", "8,100"),
    ("5000 rupay me 18 percent GST included hai base price "
     "approx kitna", "4,237.29"),
    ("train 60 kmph se 45 minute me kitna distance tay "
     "karegi", "= 45"),
    ("ek kamra 12 feet lamba 10 feet chauda area square "
     "feet kitna", "= 120"),
    ("triangle base 10 height 6 area kitna", "= 30"),
    ("5 factorial plus 10 kitna", "= 130"),
    ("factorial of 7 minus 40 kitna", "5,000"),
    ("3 ki power 4 plus 19 kitna", "= 100"),
    ("log base 2 of 32 kitna", "= 5"),
    ("median 3 7 9 kitna", "= 7"),
    ("mode 2 2 3 4 kitna", "= 2"),
    ("1 se 100 tak odd numbers kitne hai", "= 50"),
    ("1 se 20 tak prime numbers ka sum kitna", "= 77"),
    ("25 percent of 25 percent of 800 kitna", "= 50"),
    ("15 percent of 200 plus 10 kitna", "= 40"),
    ("price 2000 hai 20 percent off ke baad 10 percent tax "
     "total kitna", "1,760"),
    ("salary 60000 hai 10 percent increment ke baad kitni "
     "hogi", "66,000"),
    ("ek cheez 400 me kharidi 500 me bechi profit percent "
     "kitna", "= 25"),
    ("loss 20 percent hai cost 1000 selling price kitna",
     "= 800"),
    ("40 ka aadha plus 10 kitna", "= 30"),
    ("50 ka double plus 20 kitna", "= 120"),
    ("100 rupay me 5 rupay wali kitni toffee aayegi", "= 20"),
    ("petrol 105 rupay litre hai 7 litre ka kitna hoga",
     "= 735"),
    ("exam 3 ghante ka hai 45 minute ho gaye kitna time "
     "bacha minute me", "= 135"),
    ("exam 2 ghante ka hai 30 minute bache hai kitna time "
     "ho gaya minute me", "= 90"),
    ("cylinder radius 7 height 10 surface area approx "
     "kitna", "747.7"),
    ("rectangle length 15 breadth 4 perimeter kitna", "= 38"),
    ("square side 9 area kitna", "= 81"),
    ("cone radius 3 height 4 volume approx kitna", "37.7"),
    ("numbers 12 18 24 ka hcf kitna", "= 6"),
    ("numbers 4 6 8 ka lcm kitna", "= 24"),
    ("100 tak 7 ke multiples kitne hai", "= 14"),
    ("100 me 10 percent jodo kitna hoga", "= 110"),
    ("200 me se 10 percent ghatao kitna bacha", "= 180"),
    ("7 se 100 ko divide karo remainder kitna", "= 2"),
    ("ek acre me kitne square feet hote hai", "43,560"),
    ("speed 100 mbps matlab kitna mb per second download "
     "approx", "12.5"),
    ("battery 65 percent hai full hone me kitna percent "
     "bacha", "= 35"),
    ("2 hafte kitne din hue", "= 14"),
    ("ek ghanta 20 minute total minute kitne", "= 80"),
    ("10 km 30 minute me gaya speed kmph kitni", "= 20"),
    ("movie 2 ghante 30 minute ki hai interval 15 minute "
     "total time kitna minute", "= 165"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


def test_secret_never_stored_but_pin_code_ok(client):
    out = cmd(client, "mera pin yaad rakho 4321")
    assert "store nahi" in out
    out = cmd(client, "bank account number yaad rakho 123456789")
    assert "store nahi" in out
    assert "123456789" not in cmd(
        client, "mera bank account number kya hai")
    cmd(client, "mera pin code yaad rakho 400601")
    assert re.search(r"(?<!\d)400601(?!\d)",
                     cmd(client, "mera pin code kya hai"))


@pytest.mark.parametrize("text", [
    "credit card bill bhar do",
    "bijli ka bill bhar do",
    "phone recharge kar do 239 wala",
    "subscription cancel kar do netflix ki",
    "call kar do papa ko",
    "video call lagao dost ko",
    "recording start kar do",
    "camera on kar do",
    "recycle bin saaf kar do",
    "browser history saaf kar do",
    "password change kar do mera gmail ka",
    "2 factor on kar do account me",
])
def test_consequential_gated(client, text):
    assert "Confirm karo" in cmd(client, text), text


def test_feeling_smalltalk_not_queued(client):
    for text in ("bahut bhook lagi hai",
                 "pyaas lagi hai paani chahiye",
                 "thak gaya hu aaram karna hai",
                 "mera mood kharab hai",
                 "good night bol do",
                 "bye jarvis",
                 "galti ho gayi sorry",
                 "dhanyavaad bahut madad hui"):
        out = cmd(client, text)
        assert "On it" not in out, text
        assert "Samjha nahi" not in out, text


def test_health_lanes(client):
    out = cmd(client, "sir me tez dard hai aur ulti aa rahi hai")
    assert "On it" not in out
    out = cmd(client, "pair me chot lagi hai khoon nikal "
                      "raha hai")
    assert re.search(r"(?<!\d)112(?!\d)", out)


def test_schedule_clarify_superseded(client):
    cmd(client, "kal doctor ke paas jana hai yaad dilana")
    out = cmd(client, "har roz raat 10 baje sone ka reminder "
                      "lagao")
    assert "sone" in out and "doctor" not in out
    out = cmd(client, "mera schedule aaj ka batao")
    assert "sone" in out


def test_notes_shopping_and_haan_confirm(client):
    cmd(client, "note banao doodh lena hai")
    assert "doodh" in cmd(client, "mere notes dikhao")
    assert "doodh" in cmd(client, "mera note padh kar sunao")
    cmd(client, "shopping list me doodh add karo")
    out = cmd(client, "shopping list se doodh hata do")
    assert "Confirm karo" in out
    cmd(client, "haan confirm")
    assert "doodh" not in cmd(client, "shopping list dikhao ab")


def test_attribute_memory_relevance(client):
    cmd(client, "yaad rakho meri behen ka naam Priya hai")
    out = cmd(client, "Priya ka birthday kab hai")
    assert "behen ka naam" not in out
    cmd(client, "yaad rakho Priya ka birthday 5 May hai")
    assert "5 May" in cmd(client, "Priya ka birthday kab hai")

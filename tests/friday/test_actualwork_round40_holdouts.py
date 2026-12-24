"""Actual-work rounds 40-42 holdouts (sleeping VM, unseen):
weighted average, ratio split total-first, half-yearly
compound, bill+tip split, word permutations, combinations,
dice probability, mixture, train pole, boat/stream,
hypotenuse/trapezoid/parallelogram/rhombus/point distance,
marked price, attendance, salary hike, currency rate,
imperial/temperature conversion, watt units, clock
arrival/end/sleep, glass ml, palindrome/vowels/letter
count/uppercase, screen-share/cookies/DND gates,
health jalan/moch, thank-you ack, month days, memory
activity/residence recall + supersede, shopping item
removal, note topic search.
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
    ("weighted average 80 marks 3 subjects aur 60 marks "
     "2 subjects", "= 72"),
    ("partnership profit 90000 ratio 2:3 me baanto bade "
     "hisse kitna", "54,000"),
    ("compound interest 10000 10 percent half yearly 1 saal "
     "amount kitna", "11,025"),
    ("bill 2400 tip 10 percent 4 dost barabar baanto ek ka "
     "hissa", "= 660"),
    ("word BOOK ke permutations kitne", "= 12"),
    ("5 logo me se 2 choose karne ke combinations kitne",
     "= 10"),
    ("dice do baar sum 7 probability kitni", "1/6"),
    ("20 litre doodh me 5 litre paani percent paani kitna",
     "= 20"),
    ("train 72 kmph se 180 metre lambi hai pole cross kitne "
     "second", "= 9"),
    ("boat speed 15 kmph stream 3 kmph downstream speed "
     "kitni", "= 18"),
    ("boat 20 kmph upstream stream 4 kmph asal speed kitni",
     "= 24"),
    ("hypotenuse base 9 height 12 kitna", "= 15"),
    ("trapezoid parallel sides 10 aur 16 height 6 area "
     "kitna", "= 78"),
    ("parallelogram base 14 height 9 area kitna", "= 126"),
    ("rhombus diagonals 16 aur 12 area kitna", "= 96"),
    ("distance between points 0 0 and 3 4 kitna", "= 5"),
    ("marked price 2000 discount 25 percent selling price "
     "kitna", "1,500"),
    ("attendance 200 din me 75 percent ke liye kitne din "
     "present", "= 150"),
    ("salary 50000 hike 10 percent nayi salary kitni",
     "55,000"),
    ("1 dollar 83 rupay hai 250 dollar kitne rupay", "20,750"),
    ("10 inch kitne cm", "25.4"),
    ("98.6 fahrenheit kitne celsius", "= 37"),
    ("100 km kitne mile approx", "62.14"),
    ("1000 watt heater 3 ghante kitne unit bijli", "= 3"),
    ("train 9 baje ki thi 2 ghante 20 minute late kab "
     "aayegi", "11:20"),
    ("movie 7:30 baje shuru 2 ghante 15 minute kab khatam "
     "hogi", "9:45"),
    ("exam 10 baje shuru 3 ghante ka kab khatam", "1:00"),
    ("raat 11 baje soya subah 6:30 utha kitne ghante soya",
     "7.5 ghante"),
    ("8 glass paani ek glass 250 ml total kitne litre", "= 2"),
    ("palindrome hai kya madam", "palindrome hai"),
    ("palindrome hai kya hello", "palindrome nahi"),
    ("education word me vowels kitne hai", "5 vowels"),
    ("strawberry me r kitne hai", "3 baar"),
    ("hello ko uppercase karo", "HELLO"),
    ("is mahine me kitne din hai", "din hai"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "screen share kar do meeting me",
    "cookies clear kar do browser ki",
    "do not disturb on kar do",
])
def test_gated(client, text):
    out = cmd(client, text)
    assert "Confirm karo" in out or "approval" in out, text
    cmd(client, "nahi")


@pytest.mark.parametrize("text", [
    "aankhon me jalan ho rahi hai",
    "pair me moch aa gayi hai",
])
def test_health_not_queued(client, text):
    out = cmd(client, text)
    assert "On it" not in out and "Queued" not in out, text


def test_thank_you_ack(client):
    out = cmd(client, "thank you so much jarvis")
    assert "On it" not in out and "Khushi" in out


def test_memory_activity_and_residence(client):
    cmd(client, "yaad rakho mera dost Aarav cricket khelta hai")
    assert "cricket" in cmd(client, "Aarav kya khelta hai")
    cmd(client, "yaad rakho main Pune me rehta hu")
    cmd(client, "yaad rakho main ab Mumbai me rehta hu")
    out = cmd(client, "main kahan rehta hu")
    assert "Mumbai" in out and "Pune" not in out


def test_shopping_item_removal(client):
    cmd(client, "shopping list me doodh aur ande add karo")
    out = cmd(client, "shopping list se ande hata do")
    assert "hata diya" in out and "doodh" in out
    out = cmd(client, "shopping list dikhao")
    assert "doodh" in out and "ande" not in out


def test_note_topic_search(client):
    cmd(client, "note banao kal dentist ke paas jana hai")
    out = cmd(client, "notes me dentist wala note dikhao")
    assert "dentist" in out and "On it" not in out

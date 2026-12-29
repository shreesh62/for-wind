"""Actual-work round16 holdouts (sleeping VM, unseen):
reversed square/cube root wrong-answer fix, trailing-operation
composition, gcd/lcm/prime/sum-range/remainder, percent
more/less/change, simple interest, speed-distance-time, ratio,
dozen, calendar units, spell/reverse/letters, relative-day
date, my-name from profile."""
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
    return r.json()


@pytest.mark.parametrize("text,expected", [
    ("225 ka square root kitna", "= 15"),
    ("cube root of 125", "= 5"),
    ("64 ka cube root", "= 4"),
    ("what is 9 squared minus 1", "= 80"),
    ("10 percent of 500 plus 25", "= 75"),
    ("gcd of 24 and 36", "= 12"),
    ("lcm of 6 and 8", "= 24"),
    ("is 29 a prime number", "29 prime number hai"),
    ("is 33 prime", "33 prime number nahi hai"),
    ("sum of numbers from 1 to 20", "= 210"),
    ("1 se 10 tak ka sum kitna", "= 55"),
    ("remainder when 50 divided by 6", "= 2"),
    ("what is 10 percent more than 300", "= 330"),
    ("400 se 25 percent kam kitna", "= 300"),
    ("price increased from 100 to 120 percent increase kitna",
     "= 20"),
    ("simple interest on 5000 at 10 percent for 3 years",
     "= 1,500"),
    ("20000 par 4 percent byaaj 1 saal me kitna hoga", "= 800"),
    ("car 40 km per hour se 5 ghante chali kitni doori", "= 200"),
    ("speed 60 km per hour distance 180 km time kitna lagega",
     "= 3"),
    ("ratio of 15 to 20 simplified", "3:4"),
    ("3 dozen me kitne hote hai", "= 36"),
    ("how many days in 2 weeks", "= 14"),
    ("4 hafte me kitne din", "= 28"),
    ("how many months in 3 years", "= 36"),
    ("how many minutes in 3 hours", "= 180"),
    ("spell the word giraffe", "G-I-R-A-F-F-E"),
    ("reverse the word python", "nohtyp"),
    ("how many letters in the word computer", "8 letters"),
])
def test_unseen_deterministic(client, text, expected):
    out = cmd(client, text)
    assert expected in out["answer"], out
    assert not out.get("task")


def test_relative_day_and_my_name(client):
    out = cmd(client, "kal kaun sa din hoga")
    assert out.get("answer_intent") == "date" and not out.get("task")
    assert "Kal" in out["answer"]
    out = cmd(client, "what day is tomorrow")
    assert out.get("answer_intent") == "date"
    out = cmd(client, "mera naam kya hai")
    assert "AW" in out["answer"] and not out.get("task")
    out = cmd(client, "what is my name")
    assert "AW" in out["answer"]

"""Actual-work rounds 34-36 holdouts (sleeping VM, unseen):
proportion frame, compound/unit conversion badlo, calendar and
angle facts, bundle unit price, equal split, had-minus-spent,
fraction words, single-kilo total, salary tax net, percent
increase/decrease EN, rectangle perimeter, GST-first total,
labelled distance/marks/BMI/mileage/bijli, lakh numbers,
AP/GP series, profit/loss labelled, chained discount
amount-last, birth-year age, sum-of-squares Hinglish range,
odd/even word-first range, video-record and recycle-khali
gates, sir/pet dard health lane, resume kar do, cancel-first.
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
    ("ek ghante me 3600 second hai to 3 ghante me kitne second",
     "10,800"),
    ("5 kilo 250 gram total gram kitna", "5,250"),
    ("2.5 litre ko ml me badlo", "2,500"),
    ("750 ml ko litre me badlo", "= 0.75"),
    ("3 metre ko cm me badlo", "= 300"),
    ("150 cm ko metre me badlo", "= 1.5"),
    ("ek hafte me kitne ghante hote hai", "= 168"),
    ("saal me kitne hafte hote hai approx", "= 52"),
    ("ek saal me kitne din hote hai leap year me", "= 366"),
    ("ek mahine me approx kitne hafte", "4.33"),
    ("100 rupay ke 4 pen hai 7 pen kitne ke", "= 175"),
    ("salary 60000 hai 25 percent tax kat gaya net kitna",
     "45,000"),
    ("3 doston me 1500 barabar baanto har ek ko kitna", "= 500"),
    ("mere paas 5000 the 1750 kharch hue kitna bacha", "3,250"),
    ("odd numbers 1 se 20 tak kitne hai", "= 10"),
    ("even numbers 1 se 30 tak sum kitna", "= 240"),
    ("90 ka teen chauthai kitna", "67.5"),
    ("2 kilo chawal 55 rupay kilo total kitna", "= 110"),
    ("800 se 1000 kitna percent increase", "= 25"),
    ("1000 se 750 kitna percent decrease", "= 25"),
    ("90 degree ka aadha kitna", "= 45"),
    ("right angle kitne degree ka hota hai", "= 90"),
    ("straight angle kitne degree", "= 180"),
    ("rectangle perimeter length 15 breadth 10 kitna", "= 50"),
    ("distance 150 km speed 50 kmph time kitna", "= 3"),
    ("speed distance 90 km time 1.5 ghante speed kitni", "= 60"),
    ("GST 18 percent jodkar 1000 ka total kitna", "1,180"),
    ("marks 450 out of 600 percentage kitni", "= 75"),
    ("bmi weight 70 height 1.75 kitna", "22.86"),
    ("mileage 450 km 30 litre petrol kitni", "= 15"),
    ("bijli 200 unit 7 rupay unit bill kitna", "1,400"),
    ("2.5 lakh kitna hota hai numbers me", "250,000"),
    ("series 3 6 12 24 ke baad kya", "= 48"),
    ("series 100 90 80 ke baad kya", "= 70"),
    ("profit cost 400 sell 500 percent kitna", "= 25"),
    ("loss cost 600 sell 450 percent kitna", "= 25"),
    ("discount 20 percent phir 10 percent aur 1000 par final "
     "kitna", "= 720"),
    ("sum of squares 1 se 5 tak kitna", "= 55"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "video record kar do",
    "audio record kar do",
    "recycle bin khali kar do",
])
def test_consequential_gated(client, text):
    out = cmd(client, text)
    assert "Confirm karo" in out or "approval" in out, text
    cmd(client, "nahi")


def test_health_lane_not_queued(client):
    for text in ("sir me dard hai",
                 "pet me dard ho raha hai ulti bhi aa rahi hai"):
        out = cmd(client, text)
        assert "doctor" in out and "On it" not in out, text


def test_resume_and_cancel_word_orders(client):
    assert "Paused" in cmd(client, "pause kar do sab")
    assert "Resumed" in cmd(client, "resume kar do")
    out = cmd(client, "cancel kar do pichla wala")
    assert "On it" not in out

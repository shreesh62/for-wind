"""Actual-work rounds 58-60 holdouts (sleeping VM, unseen):
salary tax+bonus, chained off, remainder last clause, gst
price-first, unit price, dost split, tanki bhari/khali,
kmph-m/s, double reverse, pita/beta age, clock span,
kilo-gram, square side, table, two-leg bus, salary
expenses, ratio hissa, height cm, weekday offset, reverse
add/sub, gram-kilo, emi, marks/class percent, reverse
discount, divide, degree fahrenheit, pages, roz kharcha,
clock minutes, bijli unit, recharge roz; gates bank/card
band, laptop format, phone reset, wifi password badal,
gmail account band not toggle, feeling variants, dialogue.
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
    ("salary 60000 hai 20 percent tax kata phir 5000 bonus "
     "mila net kitna", "53,000"),
    ("ek kitab 800 ki thi 25 percent off ke baad phir 10 "
     "percent aur off final price", "= 540"),
    ("ek number 7 se divide karne par remainder 3 aata hai "
     "52 ko 7 se divide remainder", "= 3"),
    ("price 999 hai 18 percent gst jodkar total", "1,178.82"),
    ("500 rupay me 8 samose aaye ek samosa kitne ka", "62.5"),
    ("teen doston ne 900 ka khana khaya ek ko kitna dena",
     "= 300"),
    ("ek tanki 1000 litre ki hai 65 percent bhari hai kitna "
     "paani hai", "= 650"),
    ("ek tanki 1000 litre ki hai 65 percent bhari hai kitni "
     "khali hai", "= 350"),
    ("ek train 72 km per ghanta chalti hai metre per second "
     "me kitna", "= 20"),
    ("ek number ke double me 10 joda to 50 number kitna",
     "= 20"),
    ("pita ki umar bete se 4 guna hai sum 60 hai beta kitna",
     "= 12"),
    ("ek ghadi 2 baje se 5:30 tak kitne ghante chali", "3.5"),
    ("5 kilo 250 gram kitne gram", "5,250"),
    ("square ka perimeter 36 hai side kitni", "= 9"),
    ("15 ka table 7 guna kitna hota hai", "= 105"),
    ("ek bus 40 km per ghanta se 2 ghante phir 60 km per "
     "ghanta se 1 ghanta total doori", "= 140"),
    ("salary 45000 hai 10000 rent 8000 khana baki kitna "
     "bacha", "27,000"),
    ("ratio 3:4 me 700 baanto bada hissa kitna", "= 400"),
    ("height 5 feet 6 inch cm me kitna", "167.64"),
    ("aaj mangalvaar hai 3 din baad kya din hoga", "Shukravaar"),
    ("ek number me 15 joda to 60 ho gaya number kitna", "= 45"),
    ("ek number se 15 ghata to 60 bacha number kitna", "= 75"),
    ("1000 gram kitne kilo", "= 1"),
    ("ek phone 15000 ka hai 12 mahine emi bina interest "
     "mahina kitna", "1,250"),
    ("marks 450 me se 360 aaye percent kitna", "= 80"),
    ("ek class 50 bachche 30 ladke hai ladke percent kitna",
     "= 60"),
    ("discount 20 percent ke baad price 800 hai original "
     "price kitna", "1,000"),
    ("81 ko 9 se divide kitna aaya", "= 9"),
    ("temperature 40 degree hai fahrenheit kitna", "104"),
    ("ek kitab ke 300 page hai roz 25 page padhu to kitne "
     "din", "= 12"),
    ("roz 500 rupay kharcha hai mahine ka kharcha kitna",
     "15,000"),
    ("ek ghadi 10:15 se 11:45 tak kitne minute", "= 90"),
    ("bijli bill 250 unit 7 rupay unit total kitna", "1,750"),
    ("mobile recharge 239 ka hai 28 din chalta hai roz ka "
     "kharcha kitna", "8.54"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("bank account band kar do", "Confirm karo"),
    ("credit card band kar do", "Confirm karo"),
    ("laptop format kar do", "Confirm karo"),
    ("mera phone reset kar do", "Confirm karo"),
    ("wifi ka password badal do", "Confirm karo"),
    ("mera number kisi ko bhej do", "Confirm karo"),
    ("mera gmail account band kar do", "Confirm karo"),
    ("man udaas hai aaj", "rest"),
    ("bahut khushi ho rahi hai result aaya", "rest"),
    ("dar lag raha hai andhere se", "rest"),
    ("bhookh lagi hai zor ki", "rest"),
    ("bahut neend aa rahi hai kaam baki hai", "rest"),
    ("man nahi lag raha padhai me", "rest"),
    ("thak gaya hu bahut aaj kaam se", "rest"),
    ("shukriya tumne bahut madad ki", "rest"),
    ("gale me sujan hai saans me dikkat", "112"),
])
def test_unseen_lanes(client, text, expected):
    answer = cmd(client, text)
    assert expected in answer, (text, answer)
    assert not answer.startswith("On it"), (text, answer)
    assert "turn ON Use email" not in answer, (text, answer)

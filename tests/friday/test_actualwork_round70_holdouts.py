"""Actual-work rounds 70-72 holdouts (sleeping VM, unseen):
dugna/tiguna reverse, dozen unit price, kilo+gram jodo,
stated weekday kal tha, aadha unit rate, wajan, per-litre
price, baante split, hissa forward, poun, height cm, class
present/absent percent, yog/antar, varg/vargmul, chained
jodo-ghatao, percent kam/down payment, metre price, kiraya;
kilo aadha/ek/scale, kiraya logo, mahina kharcha, roz km,
page rate, exam percent, salary bacha, aadha/poun din,
relative dugne/zyada, movie shuru; identity/my-name trailing
vocative never renames, secret share refused, phone-number
share gated, internet band statement feeling, notes list.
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
    ("number ka dugna 90 hai number kitna", "= 45"),
    ("number ka tiguna 120 hai number kitna", "= 40"),
    ("number ka chauguna 200 hai number kitna", "= 50"),
    ("ek dozen ande 72 ke to ek anda kitne ka", "= 6"),
    ("2 dozen kele 120 ke to ek kela kitne ka", "= 5"),
    ("2.5 kilo aata 500 gram aur joda to kul kitna kilo", "= 3"),
    ("aaj somvaar hai kal kya din tha", "Ravivaar"),
    ("aaj shanivaar hai kal kya din tha", "Shukravaar"),
    ("ek ghanta 60 minute to aadhe ghante me kitne minute", "= 30"),
    ("mera wajan 60 kilo hai 5 kilo badh gaya to kitna hua", "= 65"),
    ("petrol 100 rupaye litre hai 5 litre me kitne paise", "= 500"),
    ("500 rupaye me 5 dost barabar baante to har ek ko kitna", "= 100"),
    ("900 ka teesra hissa kitna hota hai", "= 300"),
    ("poun ghanta kitne minute hota hai", "= 45"),
    ("meri height 170 cm hai metre me kitni", "= 1.7"),
    ("class me 40 bacche 10 absent to present kitne percent", "= 75"),
    ("class me 50 bacche 40 present to absent kitne percent", "= 20"),
    ("do number ka yog 50 hai ek 20 hai dusra kitna", "= 30"),
    ("do number ka antar 15 hai bada 40 hai chota kitna", "= 25"),
    ("5 ka varg kitna", "= 25"),
    ("9 ka vargmul kitna", "= 3"),
    ("200 me 50 jodo phir 30 ghatao", "= 220"),
    ("kitab 300 ki hai 20 percent kam me kitni milegi", "= 240"),
    ("mobile 20000 ka 10 percent down payment kitna", "= 2,000"),
    ("5 metre kapda 250 ka to ek metre kitne ka", "= 50"),
    ("ghar ka kiraya 12000 hai saal ka kitna", "= 144,000"),
    ("ek kilo seb 180 ke hai aadha kilo kitne ka", "= 90"),
    ("aadha kilo aata 25 ka to ek kilo kitne ka", "= 50"),
    ("3 kilo chawal 150 ke to 5 kilo kitne ke", "= 250"),
    ("bus ka kiraya 30 hai 4 logo ka kitna", "= 120"),
    ("mahine ka kharcha 15000 hai saal ka kitna hoga", "= 180,000"),
    ("roz 5 km chalta hu hafte me kitna", "= 35"),
    ("ek ghante me 12 page padhta hu 3 ghante me kitne page", "= 36"),
    ("exam me 200 me se 150 aaye percent kitna", "= 75"),
    ("salary 50000 hai kiraya 15000 to bacha kitna", "= 35,000"),
    ("1000 me se 250 kharch to kitna bacha percent me", "= 75"),
    ("aadha din kitne ghante", "= 12"),
    ("poun din kitne ghante hote hai", "= 18"),
    ("meri umar 20 hai papa mujhse dugne bade hai papa ki umar", "= 40"),
    ("bhai ki umar meri umar se 3 saal zyada hai meri 14 hai bhai kitna", "= 17"),
    ("movie 9:30 shuru 2 ghante chali kab khatam hogi", "11:30"),
])
def test_round70_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("tumhara naam kya hai jarvis", "Jarvis"),
    ("mera naam kya hai jarvis", "AW"),
    ("apna naam batao jarvis", "Jarvis"),
    ("otp kisi ko bhej do", "Password"),
    ("mera password kisi ko bhej do", "Password"),
    ("bank account number bhej do kisi ko", "Password"),
    ("mera phone number share kar do", "Confirm"),
    ("man bahut udaas hai", "rest"),
    ("bhookh lagi hai khana khana hai", "rest"),
    ("bahut khush hu aaj", "rest"),
    ("ruk jao ek minute", "Paused"),
    ("phir se bolo samajh nahi aaya", "simple"),
    ("mera phone chori ho gaya", "rest"),
    ("laptop garam ho raha hai bahut", "rest"),
    ("internet band ho gaya hai", "rest"),
    ("bijli chali gayi hai", "rest"),
    ("tum smart ho jarvis", "rest"),
    ("kal baat karte hai jarvis", "rest"),
])
def test_round70_lanes(client, text, expected):
    ans = cmd(client, text)
    assert expected.lower() in ans.lower(), (text, ans)
    assert "now 'Kya" not in ans


def test_round72_notes_list(client):
    cmd(client, "note karo kal meeting hai")
    ans = cmd(client, "mere notes dikhao")
    assert "meeting" in ans, ans

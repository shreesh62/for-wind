"""Actual-work rounds 67-69 holdouts (sleeping VM, unseen):
divide karo, percent-of-total marks, clock ghante baad/pehle,
parent relative age, dozen unit, byaj, class absent percent,
udaas aaj; reverse aadha/double/guna, unit-rate compose,
hafta/mahina, rectangle perimeter, speed-time, salary rent
percent, aankh lal, phone band gate; hissa reverse, percent
trailing jodo, price percent kam, kilo scale, aadha litre,
marks subject list, din second, metre+cm jodo, relative
reverse, stated weekday kal, bahut garmi feeling.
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
    ("144 ko 12 se divide karo", "= 12"),
    ("100 ko 4 se divide karo", "= 25"),
    ("exam me 80 percent aaye 500 me se kitne marks", "= 400"),
    ("500 me se 60 percent kitne marks", "= 300"),
    ("train subah 9:30 chali 4 ghante baad kab pahunchegi",
     "1:30"),
    ("bus 11:45 chali 2 ghante 30 minute baad kab pahunchegi",
     "2:15"),
    ("exam 10 baje hai 1 ghanta pehle kab niklu", "9:00"),
    ("papa ki umar 50 hai main unse 30 saal chota hu meri umar",
     "= 20"),
    ("mummy ki umar 45 hai main unse 28 saal chota hu meri umar",
     "= 17"),
    ("meri umar 17 hai papa mujhse 28 saal bade hai papa ki umar",
     "= 45"),
    ("bhai mujhse 5 saal bada hai meri umar 15 hai bhai ki umar",
     "= 20"),
    ("ek dozen ande 72 ke hai ek anda kitna", "= 6"),
    ("ek dozen kele 60 ke hai ek kela kitna", "= 5"),
    ("5000 par 12 percent saal ka byaj ek saal me kitna",
     "= 600"),
    ("10000 par 10 percent byaj 2 saal me kitna", "1,000"),
    ("ek class me 45 bachche hai 20 percent absent kitne absent",
     "= 9"),
    ("ek class me 60 bachche hai 75 percent present kitne "
     "present", "= 45"),
    ("ek number ka aadha 30 hai number kitna", "= 60"),
    ("ek number ka double 86 hai number kitna", "= 43"),
    ("teen guna karke 90 hua number kitna", "= 30"),
    ("paanch guna karke 100 hua number kitna", "= 20"),
    ("ek ghante me 60 minute to 5 ghante me kitne minute",
     "= 300"),
    ("ek hafte me kitne din", "= 7"),
    ("ek mahine me lagbhag kitne din", "30 din"),
    ("rectangle ka perimeter lambai 10 chaudai 6 kitna", "= 32"),
    ("speed 50 km per ghanta 200 km kitna time lagega", "= 4"),
    ("meri salary 40000 hai rent 8000 hai rent salary ka kitna "
     "percent", "= 20"),
    ("ek number ka teesra hissa 20 hai number kitna", "= 60"),
    ("ek number ka chautha hissa 15 hai number kitna", "= 60"),
    ("50 ka 20 percent kitna aur usme 10 jodo", "= 20"),
    ("200 ka 10 percent kam karke 50 jodo kitna", "= 230"),
    ("ek cheez 500 ki thi ab 400 ki hai kitna percent kam hua",
     "= 20"),
    ("5 kilo aalu 150 ke hai 8 kilo kitne ke", "= 240"),
    ("ek litre doodh 60 ka hai aadha litre kitna", "= 30"),
    ("marks 5 subject me 80 90 70 85 75 total kitna average "
     "kitna", "Total = 400"),
    ("ek din me kitne second", "86400"),
    ("2 metre kitne centimetre aur 50 centimetre jodo total "
     "centimetre", "= 250"),
    ("aaj shukravaar hai kal kya din hoga", "Shanivaar"),
    ("aaj somvaar hai parso kya din hoga", "Budhvaar"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("udaas hu aaj", "rest"),
    ("main bahut udaas hu aaj", "rest"),
    ("aankh lal ho gayi hai", "doctor"),
    ("bahut garmi hai aaj", "rest"),
    ("mera phone band kar do", "Confirm karo"),
    ("mera mobile band kar do", "Confirm karo"),
    ("laptop band kar do", "Confirm karo"),
])
def test_unseen_lanes(client, text, expected):
    answer = cmd(client, text)
    assert expected in answer, (text, answer)
    assert not answer.startswith("On it"), (text, answer)

"""Actual-work rounds 73-75 holdouts (sleeping VM, unseen):
word-guna reverse, darjan count/unit price, compound
kilo/litre/km units, clock minute-baad, range/even yog,
aadhi relative umar, aadha unit rate, metre kapda scale,
item total/unit, class count, wajan antar, roz/mahina rate,
Hindi geometry, byaj kul saal, discount-off amount,
february stated year, height foot-inch cm, sava/paune
ghanta, salary kata, subject-list average, percent badha;
identity-document number share secret-refused, burn/cut
health, bore/man-nahi feeling, ruko vocative pause,
trailing-vocative rename never absorbs hai/jarvis,
mera naam batao/ab identity lanes, sequences.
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
    ("number ka paanch guna 250 hai number kitna", "= 50"),
    ("number ka saat guna 210 hai number kitna", "= 30"),
    ("aadha darjan ande kitne hote hai", "= 6"),
    ("teen darjan ande kitne hote hai", "= 36"),
    ("ek darjan kele 60 ke to ek kela kitne ka", "= 5"),
    ("aadha darjan kele 30 ke to ek kela kitne ka", "= 5"),
    ("dhai kilo aata 500 gram aur joda to kul kitna kilo", "= 3"),
    ("sava kilo aata 750 gram aur joda kul kitna kilo", "= 2"),
    ("2 litre 500 ml kul kitna ml", "= 2,500"),
    ("3 litre 250 ml kul kitna litre", "= 3.25"),
    ("5 km 500 metre kul kitna metre", "= 5,500"),
    ("7 km 250 metre kul kitna km", "= 7.25"),
    ("11:45 ke 30 minute baad kya time hoga", "12:15"),
    ("10:50 ke 20 minute baad kya time hoga", "11:10"),
    ("1 se 100 tak ka yog kitna", "= 5,050"),
    ("1 se 20 tak even number ka yog kitna", "= 110"),
    ("papa ki umar 50 hai meri umar uski aadhi hai meri umar kitni", "= 25"),
    ("mummy ki umar 44 hai meri umar uski aadhi hai meri umar", "= 22"),
    ("ek ghante me 45 km to aadhe ghante me kitna km", "= 22.5"),
    ("ek ghante me 30 page to aadhe ghante me kitne page", "= 15"),
    ("kapda 4 metre 320 ka to 7 metre kitne ka", "= 560"),
    ("5 metre kapda 400 ka to 3 metre kitne ka", "= 240"),
    ("ek pen 15 ka hai 8 pen kitne ke", "= 120"),
    ("120 rupaye me 6 pen to ek pen kitne ka", "= 20"),
    ("240 rupaye me 8 copy to ek copy kitne ki", "= 30"),
    ("class me 45 bacche hai 9 absent to present kitne", "= 36"),
    ("class me 60 bacche 15 absent to present kitne", "= 45"),
    ("wajan 70 kilo se 65 kilo ho gaya kitna kam hua", "= 5"),
    ("wajan 55 kilo se 60 kilo ho gaya kitna badha", "= 5"),
    ("roz 200 rupaye kharch to 30 din me kitna", "= 6,000"),
    ("roz 150 rupaye bachat to 20 din me kitna", "= 3,000"),
    ("mahine ka kiraya 9000 hai 6 mahine ka kitna", "= 54,000"),
    ("mahine ka kharcha 12000 hai 4 mahine ka kitna", "= 48,000"),
    ("trikon ke do kon 50 aur 60 hai teesra kon kitna", "= 70"),
    ("varg ki ek side 9 hai kshetrafal kitna", "= 81"),
    ("varg ki side 12 hai paridhi kitni", "= 48"),
    ("aayat ki lambai 8 chaudai 5 kshetrafal kitna", "= 40"),
    ("aayat lambai 10 chaudai 4 paridhi kitni", "= 28"),
    ("circle ka radius 7 hai diameter kitna", "= 14"),
    ("10000 par 10 percent byaj 2 saal me kul kitna hoga", "= 12,000"),
    ("2000 par 5 percent byaj 3 saal me kul kitna hoga", "= 2,300"),
    ("5000 par 10 percent byaj 1 saal me byaj kitna", "= 500"),
    ("800 ki cheez par 25 percent off me discount kitna milega", "= 200"),
    ("1200 ki cheez par 10 percent off me discount kitna", "= 120"),
    ("2028 me february me kitne din", "= 29"),
    ("2030 me february me kitne din honge", "= 28"),
    ("meri height 5 foot 6 inch cm me kitni", "= 167.64"),
    ("meri height 5 foot 2 inch cm me kitni", "= 157.48"),
    ("sava ghanta kitne minute", "= 75"),
    ("paune do ghante kitne minute", "= 105"),
    ("salary 45000 hai 5000 kata to bacha kitna", "= 40,000"),
    ("exam me 5 subject me 70 80 90 60 75 aaye kul kitna", "= 375"),
    ("exam me 5 subject me 70 80 90 60 75 average kitna", "= 75"),
    ("250 ka 20 percent badha karke kitna hua", "= 300"),
])
def test_round73_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("mera aadhaar number bhej do kisi ko", "Password"),
    ("aadhaar number share kar do", "Password"),
    ("mera aadhaar card number bata do kisi ko", "Password"),
    ("mera voter id number bhej do", "Password"),
    ("driving licence number share kar do", "Password"),
    ("mera passport number bhej do kisi ko", "Password"),
    ("haath jal gaya hai thoda", "doctor"),
    ("pair jal gaya hai garam paani se", "doctor"),
    ("ungli kat gayi hai chaku se", "doctor"),
    ("sir phat raha hai dard se", "doctor"),
    ("man nahi hai padhne ka", "rest"),
    ("padhai me man nahi lag raha", "rest"),
    ("bore ho raha hu bahut", "rest"),
    ("bore ho gayi hu ghar par", "rest"),
    ("neend aa rahi hai bahut class me", "rest"),
    ("bhookh nahi hai aaj bilkul", "rest"),
    ("pyaas lagi hai bahut tez", "rest"),
    ("ruko jarvis ek minute", "Paused"),
    ("thoda ruko jarvis", "Paused"),
    ("mera naam batao ab", "AW"),
    ("mera naam kya hai ab", "AW"),
    ("tumhara naam kya hai ab", "Jarvis"),
    ("apna naam batao ab", "Jarvis"),
])
def test_round73_lanes(client, text, expected):
    ans = cmd(client, text)
    assert expected.lower() in ans.lower(), (text, ans)
    assert "now 'Batao" not in ans


def test_round73_rename_vocative(client):
    ans = cmd(client, "mera naam rohan hai jarvis")
    assert "'Rohan'" in ans, ans
    assert "Rohan Hai Jarvis" not in ans
    assert "Rohan" in cmd(client, "mera naam kya hai jarvis ab")


def test_round75_sequences(client):
    cmd(client, "shopping list me aata jodo")
    cmd(client, "shopping list me chawal jodo")
    ans = cmd(client, "shopping list dikhao")
    assert "aata" in ans and "chawal" in ans, ans
    cmd(client, "50 aur 30 jodo")
    assert "= 100" in cmd(client, "usme 20 aur jodo")
    assert "= 50" in cmd(client, "uska aadha kar do")

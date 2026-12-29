"""Actual-work rounds 76-78 holdouts (sleeping VM, unseen):
exam kul+average both-ask, percent kam/ghata karke, wajan
percent, february century year, guna batao, sava/paune word
ghante, duration conversions, clock minute-pehle, class
percent hai-form, salary percent kata, relative fraction/
dugne/chota umar, unit-rate ghante scale, roz ghante hafta,
stated kal weekday, percent bache/badha-me, speed-se,
litre aadha price; pan/voter/licence number secret-refused,
rename never absorbs hai/batao/jarvis, identity batao forms,
feeling gender/word-order, phir/dobara bolo vocative,
band karo pause, good night so-raha, sequences.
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
    ("exam me 4 subject me 80 90 70 60 kul aur average kitna",
     "Total = 300, average = 75"),
    ("exam me 3 subject me 60 75 90 average aur kul kitna",
     "Total = 225, average = 75"),
    ("400 ka 25 percent kam karke kitna", "= 300"),
    ("500 ka 10 percent ghata karke kitna bacha", "= 450"),
    ("wajan 80 kilo se 72 kilo ho gaya kitna kam hua percent me",
     "= 10"),
    ("wajan 50 kilo se 55 kilo ho gaya kitna badha percent me",
     "= 10"),
    ("2100 me february me kitne din honge", "= 28"),
    ("2400 me february me kitne din honge", "= 29"),
    ("number ka das guna 450 hai number batao", "= 45"),
    ("number ka gyarah guna 330 hai number kitna", "= 30"),
    ("paune teen ghante kitne minute", "= 165"),
    ("sava do ghante kitne minute hote hai", "= 135"),
    ("sava chaar ghante kitne minute", "= 255"),
    ("aadha ghanta kitne second", "= 1800"),
    ("ek hafta kitne ghante", "= 168"),
    ("ek hafta kitne din", "= 7"),
    ("do din kitne ghante", "= 48"),
    ("3:15 ke 45 minute pehle kya time tha", "2:30"),
    ("7:20 ke 50 minute pehle kya time tha", "6:30"),
    ("class me 50 bacche hai 10 absent to present percent kitna",
     "= 80"),
    ("class me 60 bacche hai 45 present to absent percent kitna",
     "= 25"),
    ("salary 60000 hai 20 percent kata to bacha kitna",
     "= 48,000"),
    ("salary 80000 hai 25 percent kata to haath me kitna aaya",
     "= 60,000"),
    ("papa ki umar 60 hai meri umar uski teesri hai meri umar kitni",
     "= 20"),
    ("mummy ki umar 48 hai meri umar uski chauthi hai meri umar kitni",
     "= 12"),
    ("meri umar 20 hai papa mujhse dugne hai papa ki umar kitni",
     "= 40"),
    ("didi ki umar 30 hai main usse 6 saal chota hu meri umar kitni",
     "= 24"),
    ("ek ghante me 60 km to teen ghante me kitna km", "= 180"),
    ("aadhe ghante me 20 page to ek ghante me kitne page",
     "= 40"),
    ("do ghante me 100 km to paanch ghante me kitna km", "= 250"),
    ("roz 3 ghante padhai to hafte me kitne ghante", "= 21"),
    ("kal somvaar hai aaj kya din hai", "Ravivaar"),
    ("100 me se 35 gaye to kitne percent bache", "= 65"),
    ("200 me 30 percent badha to kitna hua", "= 260"),
    ("bus 40 km ki speed se 2 ghante me kitna km jayegi",
     "= 80"),
    ("ek litre doodh 60 ka to aadha litre kitne ka", "= 30"),
    ("aadha kilo aata 25 ka to ek kilo kitne ka", "= 50"),
])
def test_round76_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,expected", [
    ("mera pan number share kar do", "Password"),
    ("mera pan number bata do kisi ko", "Password"),
    ("mera voter card number bata do", "Password"),
    ("voter number share kar do mera", "Password"),
    ("mera licence number bhej do kisi ko", "Password"),
    ("mera driving licence number bata do", "Password"),
    ("passport number share kar do mera", "Password"),
    ("mera naam kya hai batao jarvis", "AW"),
    ("mera naam batao jarvis ab", "AW"),
    ("apna naam kya hai jarvis batao", "Jarvis"),
    ("apna naam batao jarvis ab", "Jarvis"),
    ("thak gayi hu bahut aaj", "rest"),
    ("thak gayi hu aaj bahut", "rest"),
    ("man bahut pareshan hai aaj", "rest"),
    ("man pareshan hai bahut aaj", "rest"),
    ("padhai ka tension hai bahut", "rest"),
    ("exam ka tension hai bahut", "rest"),
    ("neend aa rahi hai so jau kya", "rest"),
    ("bahut akela lag raha hai aaj", "rest"),
    ("phir se bolo jarvis samajh nahi aaya", "phir se"),
    ("dobara bolo jarvis samajh nahi aaya", "phir se"),
    ("band karo jarvis ye kaam", "Paused"),
    ("rok do jarvis ye kaam", "Paused"),
    ("good night jarvis so raha hu", "Good night"),
    ("good night so rahi hu jarvis", "Good night"),
])
def test_round76_lanes(client, text, expected):
    ans = cmd(client, text)
    assert expected.lower() in ans.lower(), (text, ans)


def test_round76_rename_never_absorbs(client):
    ans = cmd(client, "mera naam arjun hai batao")
    assert "'Arjun'" in ans, ans
    assert "Arjun Hai" not in ans
    assert "Arjun" in cmd(client, "mera naam kya hai batao jarvis")
    ans = cmd(client, "mera naam kabir hai jarvis batao")
    assert "'Kabir'" in ans, ans


def test_round78_sequences(client):
    cmd(client, "shopping list me doodh jodo")
    cmd(client, "shopping list me ande jodo")
    ans = cmd(client, "shopping list dikhao")
    assert "doodh" in ans and "ande" in ans, ans
    cmd(client, "80 aur 20 jodo")
    assert "= 50" in cmd(client, "uska aadha kar do")
    assert "= 60" in cmd(client, "usme 10 aur jodo")

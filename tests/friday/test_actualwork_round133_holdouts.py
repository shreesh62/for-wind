"""Actual-work rounds 133-135 holdouts (sleeping VM, unseen):
together-inverse/umar-ratio/aay-vyay/jansankhya/average-
teesri/naav-samay/tanki-khali wrong guards, samantar-
samlamb/train-pul/relative-ek-disha/mishran-keemat/
sajhedari/AP-GP/combination/shabd-vyavastha/percent-ank/
bijli-bill/aadha-vritt/Heron/samkon/yog-vargyog/chhoot-
chain/byaj-saal-mahine/ghadi deterministic, pet gudgud/
chakkar health, intezaar/second pause, wah/kamaal ack,
gst/rent/fd/demat/mutual-fund share confirm, sequences.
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
    ('A ki karyakshamta B se dugni hai dono milkar kaam 12 '
     'din me karte hai A akela kitne din me karega', '= 18'),
    ('A ki karyakshamta B se tiguni hai dono milkar kaam 12 '
     'din me karte hai A akela kitne din me karega', '= 16'),
    ('ek nal tanki 4 ghante me bharta hai dusra 6 ghante me '
     'teesra 12 ghante me teeno khule ho to tanki kitne '
     'ghante me bharegi', '= 2'),
    ('ek nal tanki 3 ghante me bharta hai dusra 6 ghante me '
     'teesra 6 ghante me teeno khule ho to tanki kitne '
     'ghante me bharegi', '= 1.5'),
    ('do train vipreet disha me 60 aur 40 km per ghanta se '
     'chal rahi hai unki saapeksh speed kitni hai', '= 100'),
    ('do car ek hi disha me 70 aur 50 km per ghanta se chal '
     'rahi hai unki saapeksh speed kitni hai', '= 20'),
    ('ek car 60 km per ghanta se jaati hai aur 40 km per '
     'ghanta se wapas aati hai ausat speed kitni hai',
     '= 48'),
    ('doodh aur paani ka ratio 4:1 hai mishran 25 litre hai '
     'doodh kitna hai', '= 20'),
    ('doodh aur paani ka ratio 3:2 hai mishran 30 litre hai '
     'paani kitna hai', '= 12'),
    ('pita aur putra ki umar ka ratio 7:2 hai antar 30 saal '
     'hai putra ki umar kitni hai', '= 12'),
    ('maa aur beti ki umar ka ratio 5:2 hai antar 24 saal '
     'hai maa ki umar kitni hai', '= 40'),
    ('chunav me jeetne wale ko 60 percent vote mile kul '
     'vote 5000 hai jeetne wale ko kitne vote mile',
     '= 3,000'),
    ('ek sankhya pehle 20 percent badhi phir 20 percent '
     'ghati net badlav kitna percent hai', '= -4'),
    ('10000 rupaye par 10 percent dar se 2 saal me sadharan '
     'byaj aur chakravriddhi byaj ka antar kitna hai',
     '= 100'),
    ('varg ka vikarn 10 cm hai kshetrafal kitna hai', '= 50'),
    ('samlamb ki samantar bhujaein 12 aur 8 cm hai '
     'kshetrafal 60 hai unchaai kitni hai', '= 6'),
    ('samantar chaturbhuj ka kshetrafal 96 hai aadhaar 12 '
     'hai unchaai kitni hai', '= 8'),
    ('AP ka pehla pad 5 sarvantar 3 hai 10 padon ka yog '
     'kitna hai', '= 185'),
    ('GP ka pehla pad 2 sarvanupat 3 hai 5 padon ka yog '
     'kitna hai', '= 242'),
    ('do pase feke gaye yog 7 aane ki probability kitni hai',
     '= 0.1667'),
    ('52 patton me laal patta aane ki probability kitni hai',
     '= 0.5'),
    ('5 ladkon me se 3 ki team kitne tarike se chun sakte '
     'hai', '= 10'),
    ('shabd MATH ke aksharon ko kitne tarike se vyavasthit '
     'kar sakte hai', '= 24'),
    ('shabd BOOK ke aksharon ko kitne tarike se vyavasthit '
     'kar sakte hai', '= 12'),
    ('bijli bill me pehle 100 unit 5 rupaye prati unit '
     'uske baad 7 rupaye hai 150 unit ka bill kitna hai',
     '= 850'),
    ('taxi ka kiraya pehle km 50 rupaye phir har km 20 '
     'rupaye hai 8 km ka kiraya kitna hai', '= 190'),
    ('train 14:30 par chali 5 ghante 45 minute me '
     'pahunchegi to pahunchne ka samay kya hoga', '20:15'),
    ('train 23:45 par chali 2 ghante 30 minute me '
     'pahunchegi to pahunchne ka samay kya hoga', '02:15'),
])
def test_round133_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('haath kap raha hai mera', 'doctor nahi hun'),
    ('pair kap raha hai mera', 'doctor nahi hun'),
    ('bahut khush hu aaj mai', 'Samajh sakta hu'),
    ('mai bahut khush hu aaj', 'Samajh sakta hu'),
    ('best ho tum jarvis', 'Khushi hui'),
    ('best ho tum', 'Khushi hui'),
    ('meri vehicle RC share kar do kisi ko', 'Confirm karo'),
    ('mera loan statement share kar do kisi ko',
     'Confirm karo'),
    ('mera credit card statement share kar do kisi ko',
     'Confirm karo'),
    ('mera property tax receipt share kar do kisi ko',
     'Confirm karo'),
])
def test_round133_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'ek minute bas jarvis',
    'do minute bas jarvis',
    'thoda time do mujhe',
    'thoda time do jarvis',
])
def test_round133_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round135_sequences(client):
    assert "doodh" in cmd(client, "shopping list me doodh jodo")
    assert "ande" in cmd(client, "shopping list me ande jodo")
    listed = cmd(client, "shopping list dikhao")
    assert "doodh" in listed and "ande" in listed
    cmd(client, "mera favourite rang neela hai yaad rakho")
    cmd(client, "mera favourite rang hara hai yaad rakho")
    recalled = cmd(client, "mera favourite rang kya hai")
    assert "hara" in recalled and "neela" not in recalled
    assert "gym" in cmd(client, "kal subah 7 baje gym remind "
                                 "karna")
    assert "gym" in cmd(client, "reminders dikhao")
    assert "= 80" in cmd(client, "50 plus 30 kitna hai")
    assert "= 88" in cmd(client, "usme 8 aur jodo")
    assert "= 44" in cmd(client, "uska aadha kitna hoga")

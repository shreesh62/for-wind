"""Actual-work rounds 121-123 holdouts (sleeping VM, unseen):
umar guna other-ask, kis-sankhya percent reverse, ratio
kul/yog/baante, tribhuj/samkon/belan/gola/shanku reverse,
munafa/haani, naav dhara, byaj dar/compound kul, ghadi
kon, man shaant feeling, ruko-na/thehro pause, ekdum sahi
ack, ration/school/college id share confirm, sequences.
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
    ('meri umar behen ki umar se dugni hai dono ki umar ka yog 45 hai behen ki umar kitni hai',
     '= 15'),
    ('meri umar bhai ki umar se tiguni hai dono ki umar ka yog 60 hai bhai ki umar kitni hai',
     '= 15'),
    ('papa ki umar meri umar se 3 guna hai dono ki umar ka yog 80 hai meri umar kitni hai',
     '= 20'),
    ('papa ki umar meri umar se 3 guna hai dono ki umar ka yog 80 hai papa ki umar kitni hai',
     '= 60'),
    ('mummy ki umar meri umar se dugni hai dono ki umar ka yog 90 hai meri umar kitni hai',
     '= 30'),
    ('kis sankhya ka 20 percent 45 hota hai', '= 225'),
    ('kis sankhya ka 25 percent 80 hota hai', '= 320'),
    ('doodh aur paani ka ratio 3:2 hai kul mishran 50 litre hai doodh kitna hai',
     '= 30'),
    ('doodh aur paani ka ratio 3:2 hai kul mishran 50 litre hai paani kitna hai',
     '= 20'),
    ('do sankhyaon ka yog 36 hai ratio 5:4 hai badi sankhya kitni hai',
     '= 20'),
    ('do sankhyaon ka yog 36 hai ratio 5:4 hai choti sankhya kitni hai',
     '= 16'),
    ('ratio 2:3 me 1000 rupaye baante bade hisse me kitne aaye',
     '= 600'),
    ('ratio 3:5 me 800 rupaye baante chote hisse me kitne aaye',
     '= 300'),
    ('tribhuj ka parimap 30 hai do bhujaein 9 aur 11 hai teesri bhuja kitni hogi',
     '= 10'),
    ('samkon tribhuj ka karn 13 hai ek bhuja 5 hai dusri bhuja kitni hogi',
     '= 12'),
    ('belan ka aayatan 1130.9736 hai trijya 6 hai unchaai kitni hogi',
     '= 10'),
    ('gola ka satah kshetrafal 1256.64 hai trijya kitni hogi',
     '= 10'),
    ('shanku ka aayatan 314.16 hai trijya 5 hai unchaai kitni hogi',
     '= 12'),
    ('munafa 20 percent hai keemat 600 hai bechne ki keemat kitni hai',
     '= 720'),
    ('haani 10 percent hai keemat 900 hai bechne ki keemat kitni hai',
     '= 810'),
    ('600 rupaye ki cheez 720 me bechi munafa percent kitna hai',
     '= 20'),
    ('800 rupaye ki cheez 720 me bechi haani percent kitna hai',
     '= 10'),
    ('naav ki speed 15 km per ghanta hai dhara ki speed 3 hai dhara ke saath speed kitni hai',
     '= 18'),
    ('naav ki speed 15 km per ghanta hai dhara ki speed 3 hai dhara ke khilaf speed kitni hai',
     '= 12'),
    ('sadharan byaj 2400 hai mool 10000 hai samay 3 saal hai dar kitni hai',
     '= 8'),
    ('compound byaj me 10000 rupaye 10 percent dar se 2 saal baad kul rakam kitni hogi',
     '= 12,100'),
    ('ghadi me 3 baje hai sui ke beech kon kitna hoga', '= 90'),
    ('ghadi me 6 baje hai sui ke beech kon kitna hoga', '= 180'),
    ('ghadi me 3 bajkar 30 minute hai sui ke beech kon kitna hoga',
     '= 75'),
])
def test_round121_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('man bahut shaant lag raha hai', 'Samajh sakta hu'),
    ('dil bahut shaant lag raha hai aaj', 'Samajh sakta hu'),
    ('tumne ekdum sahi kaam kiya hai', 'Shukriya'),
    ('bahut badhiya jarvis shabash', 'Shukriya'),
    ('mera ration card share kar do kisi ko', 'Confirm karo'),
    ('mera school id card share kar do kisi ko', 'Confirm karo'),
    ('mera college id share kar do kisi ko', 'Confirm karo'),
])
def test_round121_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'thodi der ruko na', 'ek pal thehro',
    'thodi der ruk jao na', 'ek pal thehar jao',
])
def test_round121_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round123_sequences(client):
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
    assert "= 100" in cmd(client, "50 ka dugna kitna hoga")
    assert "= 50" in cmd(client, "uska aadha kitna hoga")
    assert "= 60" in cmd(client, "usme 10 aur jodo")

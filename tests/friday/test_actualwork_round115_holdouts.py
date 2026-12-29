"""Actual-work rounds 115-117 holdouts (sleeping VM, unseen):
ek-din hote-hai rate wrong guard, umar hissa/antar yog,
antar-guna sankhya, belan/gola satah, shanku aayatan,
tribhuj/aayat/vritt geometry, word-count average yog,
voter-id share confirm, zara-intezaar pause, zabardast
ack, sequences.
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
    ('ek din me 24 ghante hote hai 5 din me kitne ghante honge',
     '= 120'),
    ('ek hafte me 7 din hote hai 9 hafte me kitne din honge',
     '= 63'),
    ('ek saal me 12 mahine hote hai 7 saal me kitne mahine honge',
     '= 84'),
    ('meri umar bhai ki umar ki teesri hissa hai dono ki umar ka yog 48 hai meri umar kitni hai',
     '= 12'),
    ('meri umar bhai ki umar ki chauthi hissa hai dono ki umar ka yog 50 hai meri umar kitni hai',
     '= 10'),
    ('meri umar behen ki umar se 5 saal zyada hai dono ki umar ka yog 35 hai meri umar kitni hai',
     '= 20'),
    ('meri umar behen ki umar se 4 saal kam hai dono ki umar ka yog 36 hai meri umar kitni hai',
     '= 16'),
    ('do sankhyaon ka antar 5 hai guna 84 hai sankhyaein kaun si hai',
     'sankhyaein 7 aur 12 = 12'),
    ('do sankhyaon ka antar 4 hai guna 60 hai sankhyaein kaun si hai',
     'sankhyaein 6 aur 10 = 10'),
    ('belan ki trijya 7 hai unchaai 10 hai satah kshetrafal kitna hoga',
     '= 747.6991'),
    ('belan ki trijya 7 hai unchaai 5 hai satah kshetrafal kitna hoga',
     '= 527.7876'),
    ('gole ki trijya 7 hai satah kshetrafal kitna hoga',
     '= 615.7522'),
    ('gole ki trijya 3 hai satah kshetrafal kitna hoga',
     '= 113.0973'),
    ('shanku ki trijya 3 hai unchaai 4 hai aayatan kitna hoga',
     '= 37.6991'),
    ('shanku ki trijya 6 hai unchaai 10 hai aayatan kitna hoga',
     '= 376.9911'),
    ('tribhuj ka aadhaar 10 hai unchaai 6 hai kshetrafal kitna hoga',
     '= 30'),
    ('tribhuj ka aadhaar 14 hai unchaai 5 hai kshetrafal kitna hoga',
     '= 35'),
    ('aayat ki lambai 15 hai chaudaai 8 hai kshetrafal kitna hoga',
     '= 120'),
    ('aayat ki lambai 20 hai chaudaai 6 hai kshetrafal kitna hoga',
     '= 120'),
    ('vritt ki trijya 14 hai paridhi kitni hogi',
     '= 87.9646'),
    ('vritt ki trijya 7 hai paridhi kitni hogi',
     '= 43.9823'),
    ('vritt ki trijya 7 hai kshetrafal kitna hoga',
     '= 153.938'),
    ('vritt ki trijya 14 hai kshetrafal kitna hoga',
     '= 615.7522'),
    ('teen sankhyaon ka average 20 hai yog kitna hoga',
     '= 60'),
    ('paanch sankhyaon ka average 18 hai yog kitna hoga',
     '= 90'),
    ('chaar sankhyaon ka average 25 hai yog kitna hoga',
     '= 100'),
])
def test_round115_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera voter id share kar do kisi ko', 'Confirm karo'),
    ('mera voter id card share kar do kisi ko', 'Confirm karo'),
    ('zara intezaar karo', 'Paused'),
    ('ek pal ruko jarvis', 'Paused'),
    ('tumne zabardast kaam kiya hai', 'Shukriya'),
    ('bahut badhiya kaam kiya tumne', 'Shukriya'),
])
def test_round115_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round117_sequences(client):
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

"""Actual-work rounds 124-126 holdouts (sleeping VM, unseen):
percent-reverse amount-first, umar guna antar, ratio antar/
umar-ratio/baante pehle-dusre, samkon karn, gola aayatan,
munafa asal, dhara reverse, byaj mool, varg/ghan sankhya,
vikarn, ghan/ghanabh reverse, marks kul, ghatkar asal,
belan/shanku reverse, compound sirf byaj, man bechain/
achha lag raha feeling, thehro-na/intezaar pause, dil
khush ack, admit/hall/boarding/ticket/pass/library share
confirm, identity kuch batao, sequences.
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
    ('45 kis sankhya ka 20 percent hai', '= 225'),
    ('80 kis sankhya ka 25 percent hai', '= 320'),
    ('papa ki umar meri umar se 3 guna hai dono ki umar ka antar 40 hai meri umar kitni hai',
     '= 20'),
    ('papa ki umar meri umar se 3 guna hai dono ki umar ka antar 40 hai papa ki umar kitni hai',
     '= 60'),
    ('meri umar behen ki umar se dugni hai dono ki umar ka antar 15 hai behen ki umar kitni hai',
     '= 15'),
    ('mummy ki umar meri umar se dugni hai dono ki umar ka antar 30 hai mummy ki umar kitni hai',
     '= 60'),
    ('do sankhyaon ka ratio 5:3 hai unka antar 20 hai badi sankhya kitni hai',
     '= 50'),
    ('do sankhyaon ka ratio 5:3 hai unka antar 20 hai choti sankhya kitni hai',
     '= 30'),
    ('meri aur bhai ki umar ka ratio 2:3 hai dono ki umar ka yog 50 hai meri umar kitni hai',
     '= 20'),
    ('meri aur bhai ki umar ka ratio 2:3 hai dono ki umar ka yog 50 hai bhai ki umar kitni hai',
     '= 30'),
    ('umar ka ratio 3:5 hai yog 64 hai choti umar kitni hai',
     '= 24'),
    ('umar ka ratio 3:5 hai yog 64 hai badi umar kitni hai',
     '= 40'),
    ('ratio 2:3 me 1000 rupaye baante pehle hisse me kitne aaye',
     '= 400'),
    ('ratio 2:3 me 1000 rupaye baante dusre hisse me kitne aaye',
     '= 600'),
    ('samkon tribhuj ki bhujaein 6 aur 8 hai karn kitna hoga',
     '= 10'),
    ('gola ka aayatan 4188.8 hai trijya kitni hogi', '= 10'),
    ('bechne ki keemat 720 hai munafa 20 percent hai asal keemat kitni thi',
     '= 600'),
    ('bechne ki keemat 810 hai haani 10 percent hai asal keemat kitni thi',
     '= 900'),
    ('dhara ke saath naav ki speed 18 hai dhara ke khilaf 12 hai naav ki speed kitni hai',
     '= 15'),
    ('dhara ke saath naav ki speed 18 hai dhara ke khilaf 12 hai dhara ki speed kitni hai',
     '= 3'),
    ('sadharan byaj 2400 hai dar 8 percent hai samay 3 saal hai mool kitna hai',
     '= 10,000'),
    ('kis sankhya ka varg 144 hai', '= 12'),
    ('kis sankhya ka ghan 27 hai', '= 3'),
    ('varg ka vikarn 14.1421 hai bhuja kitni hogi', '= 10'),
    ('aayat ki lambai 12 hai chaudaai 5 hai vikarn kitna hoga',
     '= 13'),
    ('ghan ka satah kshetrafal 600 hai bhuja kitni hogi',
     '= 10'),
    ('ghanabh ka aayatan 240 hai lambai 10 hai chaudaai 4 hai unchaai kitni hogi',
     '= 6'),
    ('marks 450 aaye hai 90 percent hai kul marks kitne the',
     '= 500'),
    ('keemat 10 percent ghatkar 810 ho gayi asal keemat kitni thi',
     '= 900'),
    ('keemat 25 percent badhkar 1000 ho gayi asal keemat kitni thi',
     '= 800'),
    ('belan ka satah kshetrafal 942.48 hai trijya 6 hai unchaai kitni hogi',
     '= 19'),
    ('shanku ka aayatan 314.16 hai unchaai 12 hai trijya kitni hogi',
     '= 5'),
    ('compound byaj me 10000 rupaye 10 percent dar se 2 saal me sirf byaj kitna hoga',
     '= 2,100'),
])
def test_round124_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('man bahut bechain hai aaj', 'Samajh sakta hu'),
    ('aaj bahut achha lag raha hai', 'Samajh sakta hu'),
    ('man udaas sa lag raha hai', 'Samajh sakta hu'),
    ('dil bechain sa lag raha hai', 'Samajh sakta hu'),
    ('tumne dil khush kar diya', 'Shukriya'),
    ('kya baat hai jarvis shabash', 'Shukriya'),
    ('tum bahut kaam ke ho', 'Shukriya'),
    ('mera admit card share kar do kisi ko', 'Confirm karo'),
    ('mera hall ticket share kar do kisi ko', 'Confirm karo'),
    ('mera boarding pass share kar do kisi ko', 'Confirm karo'),
    ('mera train ticket share kar do kisi ko', 'Confirm karo'),
    ('mera bus pass share kar do kisi ko', 'Confirm karo'),
    ('mera library card share kar do kisi ko', 'Confirm karo'),
    ('tum apne baare me kuch batao', 'Jarvis'),
])
def test_round124_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'zara thehro na', 'thoda intezaar karo na',
    'ek minute intezaar karo', 'rukna zara please',
    'zara ruko na please',
])
def test_round124_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round126_sequences(client):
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

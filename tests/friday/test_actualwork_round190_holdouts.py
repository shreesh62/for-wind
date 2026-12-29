"""Actual-work rounds 190-192 holdouts (sleeping VM, unseen):
tas teen teeno, sikka digit tail, do-pase ya-usse/same-alag,
thaili adhik-ek/do-ek split, ausat missing word-count,
chakravriddhi reverse mool/dar, sadharan mahine,
combination/permutation, train samay legi, keemat teen
successive, vastu rakam/percent-forward, class anupaat/
absent-count, salary teen operations, feeling/pause/share,
sequences.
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
    ('tas ke 52 patto me se teen patte bina wapas nikale '
     'teeno laal hone ki sambhavna kitni hai', '= 0.1176'),
    ('tas ke 52 patto me se teen patte bina wapas nikale '
     'teeno kaale hone ki sambhavna kitni hai', '= 0.1176'),
    ('tas ke 52 patto me se teen patte bina wapas nikale '
     'teeno badshah hone ki sambhavna kitni hai', '= 0.0002'),
    ('sikka 5 baar uchhala kam se kam 4 baar head aane ki '
     'sambhavna kitni hai', '= 0.1875'),
    ('sikka 5 baar uchhala adhik se adhik 1 baar head aane '
     'ki sambhavna kitni hai', '= 0.1875'),
    ('sikka 6 baar uchhala kam se kam 5 baar head aane ki '
     'sambhavna kitni hai', '= 0.1094'),
    ('do pase fenke yog 9 ya usse zyada aane ki sambhavna '
     'kitni hai', '= 0.2778'),
    ('do pase fenke yog 6 ya usse kam aane ki sambhavna '
     'kitni hai', '= 0.4167'),
    ('do pase fenke dono par same ank aane ki sambhavna '
     'kitni hai', '= 0.1667'),
    ('do pase fenke dono par alag ank aane ki sambhavna '
     'kitni hai', '= 0.8333'),
    ('ek thaili me 5 laal aur 3 hari gende hai do gende '
     'bina wapas nikale adhik se adhik ek hari hone ki '
     'sambhavna kitni hai', '= 0.8929'),
    ('ek thaili me 4 laal aur 4 hari gende hai teen gende '
     'bina wapas nikale do laal ek hari hone ki sambhavna '
     'kitni hai', '= 0.4286'),
    ('ek thaili me 5 neeli aur 5 peeli gende hai teen gende '
     'bina wapas nikale ek neeli do peeli hone ki sambhavna '
     'kitni hai', '= 0.4167'),
    ('paanch sankhyaon ka ausat 20 hai chaar sankhyaon ka '
     'yog 70 hai paanchvi sankhya kitni hai', '= 30'),
    ('chhah sankhyaon ka ausat 30 hai paanch sankhyaon ka '
     'yog 140 hai chhathi sankhya kitni hai', '= 40'),
    ('chakravriddhi se 2 saal me kul rakam 12100 rupaye hai '
     'dar 10 percent hai mool kitna tha', '= 10,000'),
    ('mool 10000 rupaye hai 2 saal me chakravriddhi kul '
     'rakam 12100 rupaye hai dar kitna hai', '= 10'),
    ('sadharan byaj se mool 12000 rupaye hai dar 8 percent '
     'hai 9 mahine me byaj kitna hoga', '= 720'),
    ('mool 5000 rupaye hai dar 12 percent hai 6 mahine me '
     'kul rakam kitni hogi sadharan byaj se', '= 5,300'),
    ('7 logo me se 3 logo ki committee kitne tareekon se '
     'chuni ja sakti hai', '= 35'),
    ('8 alag kitabon me se 2 kitabein kitne tareekon se '
     'chuni ja sakti hai', '= 28'),
    ('9 alag kitabon me se 3 kitabein kitne tareekon se '
     'chuni ja sakti hai', '= 84'),
    ('4 aksharon ko kitne tareekon se sajaya ja sakta hai',
     '= 24'),
    ('ek train 72 km prati ghanta ki speed se 180 km jaane '
     'me kitna samay legi', '= 2.5'),
    ('ek bus 50 km prati ghanta ki speed se 200 km jaane me '
     'kitna samay legi', '= 4'),
    ('ek cheez ki keemat 2000 rupaye hai 10 percent chhoot '
     'ke baad 10 percent aur chhoot phir 10 percent aur '
     'chhoot mili deni keemat kitni hai', '= 1,458'),
    ('ek cheez ki keemat 1000 rupaye hai 20 percent chhoot '
     'ke baad 10 percent aur chhoot phir 5 percent aur '
     'chhoot mili deni keemat kitni hai', '= 684'),
    ('ek vastu 4000 rupaye me kharidi 5000 rupaye me bechi '
     'munafa kitne rupaye hua', '= 1,000'),
    ('ek vastu 6000 rupaye me kharidi 5400 rupaye me bechi '
     'haani kitne rupaye hui', '= 600'),
    ('vastu par 25 percent munafa hua kharidi keemat 8000 '
     'rupaye hai bechi keemat kitni hai', '= 10,000'),
    ('vastu par 20 percent haani hui kharidi keemat 5000 '
     'rupaye hai bechi keemat kitni hai', '= 4,000'),
    ('class me ladke aur ladkiya 3:2 ke anupaat me hai kul '
     '50 bachche hai ladkiya kitni hai', '= 20'),
    ('class me ladke aur ladkiya 4:5 ke anupaat me hai kul '
     '45 bachche hai ladke kitne hai', '= 20'),
    ('class me kul 80 bachche hai 75 percent present hai '
     'absent kitne hai', '= 20'),
    ('class me kul 60 bachche hai 20 percent absent hai '
     'present kitne hai', '= 48'),
    ('meri salary 60000 rupaye hai 10 percent tax kata phir '
     '5000 rupaye bonus mila phir 20 percent kharch hua '
     'kitne bache', '= 47,200'),
    ('meri vetan 40000 rupaye hai 10 percent hike mila phir '
     '5000 rupaye kharch hua phir 10 percent bachat hui '
     'kitne bache', '= 35,100'),
    ('meri tankhwah 50000 rupaye hai 20 percent bachat hui '
     'kharch kitna hua', '= 40,000'),
])
def test_round190_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera warning letter share kar do kisi ko',
     'Confirm karo'),
    ('mera appreciation letter bhej do kisi ko',
     'Confirm karo'),
    ('mera bank account number share kar do kisi ko',
     'Password chat mein mat bhejo'),
    ('volume 30 percent kar do', 'Queued'),
    ('mera dil aaj bahut udaas hai', 'Samajh sakta hu'),
    ('mujhe aaj bilkul achha nahi lag raha hai',
     'Samajh sakta hu'),
    ('tumne waqai bahut kamaal ka kaam kiya hai', 'Shukriya'),
    ('mere pair me moch aa gayi hai', 'doctor'),
    ('bas thoda sa aur ruko na', 'Paused'),
    ('zara do minute aur thehar jao please', 'Paused'),
    ('bas zara sa aur ruko na', 'Paused'),
])
def test_round190_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round192_sequences(client):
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

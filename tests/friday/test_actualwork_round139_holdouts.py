"""Actual-work rounds 139-141 holdouts (sleeping VM, unseen):
half-yearly compound/together-inverse-named/mishran-kul/
ausat-speed-legs wrong guards, depreciation/GST-sahit/
train-khamba/naav-dhara/sikke-pase-sambhavna/ghadi-kon/
sadharan-byaj-kitna/lambai-chaudi deterministic, pet-phula
health, zara-sa-ruko pause, great-work ack, certificate
share confirm, sequences.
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
    ('10000 rupaye par 10 percent chakravriddhi byaj chhah '
     'mahine ke hisab se 1 saal me kul rakam kitni hogi',
     '= 11,025'),
    ('20000 rupaye par 10 percent chakravriddhi byaj teen '
     'mahine ke hisab se 1 saal me kul rakam kitni hogi',
     '= 22,076.2578'),
    ('10000 rupaye par 10 percent chakravriddhi byaj chhah '
     'mahine ke hisab se 1 saal me byaj kitna hoga',
     '= 1,025'),
    ('A aur B milkar kaam 6 din me karte hai A akela 10 din '
     'me karta hai B akela kitne din me karega', '= 15'),
    ('Ramesh aur Suresh milkar kaam 4 din me karte hai '
     'Ramesh akela 12 din me karta hai Suresh akela kitne '
     'din me karega', '= 6'),
    ('doodh aur paani ka mishran 40 litre hai ratio 3:1 hai '
     'doodh kitna hai', '= 30'),
    ('chaaval aur daal ka mishran 50 kg hai ratio 3:2 hai '
     'daal kitna hai', '= 20'),
    ('ek car 60 km per ghanta se 3 ghante aur 40 km per '
     'ghanta se 2 ghante chali ausat speed kitni hai',
     '= 52'),
    ('ek bus 40 km per ghanta se 2 ghante aur 60 km per '
     'ghanta se 3 ghante chali ausat speed kitni hai',
     '= 52'),
    ('ek machine ki keemat 50000 hai har saal 10 percent '
     'kam hoti hai 2 saal baad keemat kitni hogi',
     '= 40,500'),
    ('ek car ki keemat 800000 hai har saal 20 percent kam '
     'hoti hai 2 saal baad keemat kitni hogi', '= 512,000'),
    ('ek shahar ki jansankhya 50000 hai har saal 10 '
     'percent badhti hai 2 saal baad jansankhya kitni hogi',
     '= 60,500'),
    ('ek vastu 1180 rupaye me GST sahit bechi GST 18 '
     'percent hai bina GST keemat kitni hai', '= 1,000'),
    ('ek vastu 590 rupaye me GST sahit bechi GST 18 '
     'percent hai bina GST keemat kitni hai', '= 500'),
    ('bina GST keemat 1000 hai GST 18 percent hai GST '
     'sahit keemat kitni hogi', '= 1,180'),
    ('ek train 200 metre lambi hai 72 km per ghanta se '
     'chal rahi hai ek khambe ko paar karne me kitne '
     'second lagege', '= 10'),
    ('ek train 150 metre lambi hai 54 km per ghanta se '
     'chal rahi hai ek khambe ko paar karne me kitne '
     'second lagege', '= 10'),
    ('naav dhara ke saath 15 km per ghanta aur khilaf 9 '
     'km per ghanta chalti hai dhara ki speed kitni hai',
     '= 3'),
    ('naav dhara ke saath 20 km per ghanta aur khilaf 12 '
     'km per ghanta chalti hai naav ki speed kitni hai',
     '= 16'),
    ('teen sikke uchhale jaye teeno par head aane ki '
     'sambhavna kitni hai', '= 0.125'),
    ('do sikke uchhale jaye dono par head aane ki '
     'sambhavna kitni hai', '= 0.25'),
    ('do pase fenke jaye yog 7 aane ki sambhavna kitni '
     'hai', '= 0.1667'),
    ('do pase fenke jaye yog 8 aane ki sambhavna kitni '
     'hai', '= 0.1389'),
    ('4 baje 20 minute par ghadi ki suiyon ke beech kon '
     'kitna hoga', '= 10'),
    ('6 baje 30 minute par ghadi ki suiyon ke beech kon '
     'kitna hoga', '= 15'),
    ('5000 rupaye par 6 percent sadharan byaj 2 saal me '
     'kitna hoga', '= 600'),
    ('8000 rupaye par 5 percent sadharan byaj 3 saal me '
     'kitna hoga', '= 1,200'),
    ('10000 rupaye par 10 percent chakravriddhi byaj 2 '
     'saal me kitna hoga', '= 2,100'),
    ('ek kamre ki lambai 12 metre chaudi 9 metre hai '
     'farsh ka kshetrafal kitna hoga', '= 108'),
    ('ek kamre ki lambai 10 metre chaudi 6 metre hai '
     'parimap kitna hoga', '= 32'),
])
def test_round139_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera salary certificate kisi ko share kar do',
     'Confirm karo'),
    ('mera school leaving certificate share kar do kisi ko',
     'Confirm karo'),
    ('mera marriage certificate share kar do',
     'Confirm karo'),
    ('mera bonafide certificate kisi ko share kar do',
     'Confirm karo'),
    ('mera caste certificate kisi ko share kar do',
     'Confirm karo'),
    ('mera income certificate share kar do kisi ko',
     'Confirm karo'),
    ('pet phula hua lag raha hai', 'doctor nahi hun'),
    ('pet phool gaya hai', 'doctor nahi hun'),
    ('great work jarvis', 'Khushi hui'),
    ('good job jarvis', 'Shukriya'),
    ('well done', 'Khushi hui'),
])
def test_round139_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'zara sa ruko',
    'zara sa thehro please',
    'do second bas',
    'ek second bas jarvis',
])
def test_round139_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round141_sequences(client):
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

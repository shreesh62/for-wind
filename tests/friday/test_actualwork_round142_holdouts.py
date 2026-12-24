"""Actual-work rounds 142-144 holdouts (sleeping VM, unseen):
ausat-pehli-yog/ek-disha-train/salary-bachat-kharch/
mishran-bina-aur wrong guards, sankhya-guna-reverse/
byaj-samay/class-bachhe/trijya-vritt/roz-kamata/AP-GP-pad/
gende-sambhavna/bijli-bill/varg-reverse deterministic,
passbook-photo share confirm, thoda-sa-intezaar pause,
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
    ('teen sankhyaon ka ausat 30 hai pehli do ka yog 55 '
     'hai teesri sankhya kitni hai', '= 35'),
    ('chaar sankhyaon ka ausat 25 hai pehli teen ka yog '
     '70 hai chauthi sankhya kitni hai', '= 30'),
    ('do train ek hi disha me 80 aur 60 km per ghanta se '
     'chal rahi hai 100 km doori kitne ghante me kam hogi',
     '= 5'),
    ('do car ek hi disha me 90 aur 70 km per ghanta se '
     'chal rahi hai 60 km doori kitne ghante me kam hogi',
     '= 3'),
    ('salary 60000 hai 20 percent bachat hoti hai kharch '
     'kitna hota hai', '= 48,000'),
    ('salary 50000 hai 30 percent bachat hoti hai kharch '
     'kitna hota hai', '= 35,000'),
    ('doodh paani mishran 60 litre ratio 2:1 hai paani '
     'kitna hai', '= 20'),
    ('chaaval daal mishran 45 kg ratio 4:1 hai chaaval '
     'kitna hai', '= 36'),
    ('ek sankhya ke 3 guna me 5 jodne par 35 milta hai '
     'sankhya kitni hai', '= 10'),
    ('ek sankhya ke 4 guna me 6 ghatane par 34 milta hai '
     'sankhya kitni hai', '= 10'),
    ('ek sankhya me se 7 ghatakar 4 guna karne par 36 '
     'milta hai sankhya kitni hai', '= 16'),
    ('ek sankhya me se 5 jodkar 3 guna karne par 45 '
     'milta hai sankhya kitni hai', '= 10'),
    ('5000 rupaye par 8 percent sadharan byaj kitne saal '
     'me 1600 hoga', '= 4'),
    ('8000 rupaye par 5 percent sadharan byaj kitne saal '
     'me 2000 hoga', '= 5'),
    ('ek class me 40 bachhe hai 60 percent ladkiyaan hai '
     'ladke kitne hai', '= 16'),
    ('ek class me 50 bachhe hai 40 percent ladke hai '
     'ladkiyaan kitni hai', '= 30'),
    ('trijya 7 cm wale vritt ki paridhi kitni hogi',
     '= 44'),
    ('trijya 10 cm wale vritt ka kshetrafal kitna hoga',
     '= 314.2857'),
    ('roz 350 rupaye kamata hai 30 din me kul kamai '
     'kitni hogi', '= 10,500'),
    ('roz 400 rupaye kamati hai 25 din me kul kamai '
     'kitni hogi', '= 10,000'),
    ('AP ka pehla pad 5 antar 3 hai dasva pad kitna hoga',
     '= 32'),
    ('AP ka pehla pad 2 antar 5 hai aathva pad kitna hoga',
     '= 37'),
    ('GP ka pehla pad 3 anupaat 2 hai chhatha pad kitna '
     'hoga', '= 96'),
    ('GP ka pehla pad 5 anupaat 3 hai paanchva pad kitna '
     'hoga', '= 405'),
    ('ek thaili me 4 laal 6 neeli gende hai laal gend '
     'nikalne ki sambhavna kitni hai', '= 0.4'),
    ('ek thaili me 3 hari 7 peeli gende hai peeli gend '
     'nikalne ki sambhavna kitni hai', '= 0.7'),
    ('bijli ke 200 unit ka bill kitna hoga ek unit 6 '
     'rupaye aur fixed charge 100 rupaye hai', '= 1,300'),
    ('bijli ke 150 unit ka bill kitna hoga ek unit 8 '
     'rupaye aur fixed charge 200 rupaye hai', '= 1,400'),
    ('ek sankhya ka varg 225 hai sankhya kitni hai',
     '= 15'),
    ('ek sankhya ka ghan 512 hai sankhya kitni hai',
     '= 8'),
])
def test_round142_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera bank passbook photo kisi ko bhej do',
     'Confirm karo'),
    ('mera bank statement photo kisi ko bhej do',
     'Confirm karo'),
    ('mera certificate photo bhej do kisi ko',
     'Confirm karo'),
    ('aankhon me jalan ho rahi hai', 'doctor nahi hun'),
    ('man bahut udaas hai aaj', 'Samajh sakta hu'),
    ('bahut badhiya kaam kiya tumne', 'Shukriya'),
])
def test_round142_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'thoda sa intezaar karo please',
    'zara sa intezaar karo please',
    'thoda sa intezaar karo jarvis',
    'bas ek pal ruko jarvis',
])
def test_round142_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round144_sequences(client):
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

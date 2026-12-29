"""Actual-work rounds 145-147 holdouts (sleeping VM, unseen):
salary-tax-haath/umar-ratio-kul/ausat-first-order wrong
guards, do-sankhya-guna-yog/darjan-count/gende-sikka-
sambhavna/AP-GP-sequence-pad/gst-sahit-first/sankhya-
aadhe-tiguna-reverse deterministic, neend feeling,
thoda-ruko-please pause, share confirm, sequences.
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
    ('salary 40000 hai 15 percent tax kat ta hai haath me '
     'kitna aayega', '= 34,000'),
    ('salary 50000 hai 20 percent tax kat ta hai haath me '
     'kitna milega', '= 40,000'),
    ('salary 80000 hai 25 percent tax kata net kitna '
     'bachega', '= 60,000'),
    ('umar ka ratio 2:3 hai kul umar 50 hai chhoti umar '
     'kitni hai', '= 20'),
    ('umar ka ratio 3:4 hai kul umar 63 hai badi umar '
     'kitni hai', '= 36'),
    ('ratio 5:3 hai kul umar 64 hai chhoti umar kitni hai',
     '= 24'),
    ('ausat 40 hai teen sankhyaon ka pehli do ka yog 70 '
     'hai teesri kitni hai', '= 50'),
    ('ausat 25 hai chaar sankhyaon ka pehli teen ka yog '
     '70 hai chauthi sankhya kitni hai', '= 30'),
    ('do sankhyaon ka guna 96 hai aur yog 20 hai '
     'sankhyaein kitni hai', '12 aur 8'),
    ('do sankhyaon ka guna 48 hai aur yog 14 hai badi '
     'sankhya kitni hai', '8 aur 6'),
    ('5 darjan ande kitne hote hai', '= 60'),
    ('7 darjan kele kitne hote hai', '= 84'),
    ('thaili me 4 laal aur 6 hari gende hai laal gend '
     'nikalne ki sambhavna kitni hai', '= 0.4'),
    ('thaili me 3 peeli aur 7 neeli gende hai neeli gend '
     'nikalne ki sambhavna kitni hai', '= 0.7'),
    ('ek sikka uchhalne par head aane ki sambhavna kitni '
     'hai', '= 0.5'),
    ('ek sikka uchhalne par tail aane ki sambhavna kitni '
     'hai', '= 0.5'),
    ('AP 2 5 8 11 ka dasva pad kitna hoga', '= 29'),
    ('AP 5 9 13 17 ka aathva pad kitna hoga', '= 33'),
    ('GP 3 6 12 24 ka chhatha pad kitna hoga', '= 96'),
    ('GP 2 6 18 54 ka paanchva pad kitna hoga', '= 162'),
    ('gst sahit keemat 1180 hai gst 18 percent hai bina '
     'gst keemat kitni hai', '= 1,000'),
    ('gst sahit keemat 2360 hai gst 18 percent hai bina '
     'gst keemat kitni hai', '= 2,000'),
    ('ek sankhya ke aadhe me 10 jodne par 35 milta hai '
     'sankhya kitni hai', '= 50'),
    ('ek sankhya ke tigune me 6 jodne par 36 milta hai '
     'sankhya kitni hai', '= 10'),
    ('ek sankhya ke dugne me 8 ghatane par 22 milta hai '
     'sankhya kitni hai', '= 15'),
    ('ek sankhya ka tiguna 90 hai sankhya kitni hai',
     '= 30'),
    ('ek sankhya ka chauguna 64 hai sankhya kitni hai',
     '= 16'),
    ('ek sankhya ka aadha 17 hai sankhya kitni hai',
     '= 34'),
])
def test_round145_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera driving license share kar do kisi ko',
     'Confirm karo'),
    ('meri bank statement bhej do', 'Confirm karo'),
    ('mera passport photo share kar do', 'Confirm karo'),
    ('mera aadhaar card bhej do kisi ko', 'Confirm karo'),
    ('meri salary slip share kar do', 'Confirm karo'),
    ('mera voter id card bhej do', 'Confirm karo'),
    ('mere pet me bahut dard ho raha hai',
     'doctor nahi hun'),
    ('aaj man bahut khush hai', 'Samajh sakta hu'),
    ('mujhe bahut neend aa rahi hai', 'Samajh sakta hu'),
    ('mujhe neend aa rahi hai', 'Samajh sakta hu'),
    ('bahut badhiya kaam kiya tumne', 'Shukriya'),
])
def test_round145_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'thoda ruko please ek minute',
    'ruko please',
    'ruko please ek minute',
    'please thoda ruko',
])
def test_round145_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round147_sequences(client):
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

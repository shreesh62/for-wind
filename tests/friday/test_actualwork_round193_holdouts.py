"""Actual-work rounds 193-195 holdouts (sleeping VM, unseen):
tas chaar/paanch chaaro/paancho, sikka exactly/sirf/theek
digit, chakravriddhi mool-first kul/byaj ask, sadharan
samay reverse, keemat badhi-phir-ghati compose, vastu
percent par-bechi, class counts percent ask, feeling aaj
medial + man-nahi, pause aur jarvis/please order, share/
secret/operator lanes, sequences.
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
    ('tas ke 52 patto me se chaar patte bina wapas nikale '
     'chaaro laal hone ki sambhavna kitni hai', '= 0.0552'),
    ('tas ke 52 patto me se paanch patte bina wapas nikale '
     'paancho kaale hone ki sambhavna kitni hai', '= 0.0253'),
    ('tas ke 52 patto me se teen patte bina wapas nikale '
     'teeno tasveer hone ki sambhavna kitni hai', '= 0.01'),
    ('sikka 4 baar uchhala exactly 2 baar head aane ki '
     'sambhavna kitni hai', '= 0.375'),
    ('sikka 6 baar uchhala sirf 3 baar head aane ki '
     'sambhavna kitni hai', '= 0.3125'),
    ('sikka 8 baar uchhala exactly 4 baar head aane ki '
     'sambhavna kitni hai', '= 0.2734'),
    ('sikka 5 baar uchhala theek 5 baar head aane ki '
     'sambhavna kitni hai', '= 0.0312'),
    ('chakravriddhi se mool 8000 rupaye hai dar 5 percent '
     'hai 2 saal me kul rakam kitni hogi', '= 8,820'),
    ('chakravriddhi se mool 10000 rupaye hai dar 10 percent '
     'hai 2 saal me byaj kitna hoga', '= 2,100'),
    ('chakravriddhi se mool 5000 rupaye hai dar 20 percent '
     'hai 2 saal me kul rakam kitni hogi', '= 7,200'),
    ('mool 20000 rupaye hai dar 9 percent hai sadharan byaj '
     'se kitne saal me byaj 5400 rupaye hoga', '= 3'),
    ('mool 12000 rupaye hai dar 10 percent hai kitne mahine '
     'me byaj 600 rupaye hoga sadharan byaj se', '= 6'),
    ('mool 30000 rupaye hai dar 5 percent hai kitne saal me '
     'byaj 4500 rupaye hoga sadharan byaj se', '= 3'),
    ('ek cheez ki keemat 5000 rupaye hai 20 percent badhi '
     'phir 20 percent ghati nayi keemat kitni hai', '= 4,800'),
    ('ek cheez ki keemat 2000 rupaye hai 10 percent ghati '
     'phir 10 percent badhi nayi keemat kitni hai', '= 1,980'),
    ('ek cheez ki keemat 10000 rupaye hai 30 percent chhoot '
     'phir 10 percent badhi nayi keemat kitni hai', '= 7,700'),
    ('ek vastu 12000 rupaye me kharidi 15 percent haani par '
     'bechi bechi keemat kitni hai', '= 10,200'),
    ('ek vastu 8000 rupaye me kharidi 25 percent munafa par '
     'bechi bechi keemat kitni hai', '= 10,000'),
    ('ek vastu 15000 rupaye me kharidi 10 percent munafa par '
     'bechi bechi keemat kitni hai', '= 16,500'),
    ('class me 36 ladke aur 24 ladkiya hai ladkiya kitne '
     'percent hai', '= 40'),
    ('class me 30 ladkiya aur 20 ladke hai ladke kitne '
     'percent hai', '= 40'),
    ('class me 45 ladke aur 15 ladkiya hai ladke kitne '
     'percent hai', '= 75'),
    # already-correct neighbours from the same probe round
    ('tas ke 52 patto me se do patte bina wapas nikale ek '
     'laal ek kaala hone ki sambhavna kitni hai', '= 0.5098'),
    ('do pase fenke yog 10 se zyada aane ki sambhavna kitni '
     'hai', '= 0.0833'),
    ('saat sankhyaon ka ausat 25 hai chhah sankhyaon ka yog '
     '130 hai saatvi sankhya kitni hai', '= 45'),
    ('meri salary 50000 rupaye hai 10 percent hike mili phir '
     '10 percent tax kata haath me kitna aaya', '= 49,500'),
])
def test_round193_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera dil aaj bahut udaas hai kuch karne ka man nahi',
     'Samajh sakta hu'),
    ('mera man aaj bilkul bechain hai kuch bhi karne ka man '
     'nahi hai', 'Samajh sakta hu'),
    ('mera dil aaj bilkul dukhi hai kuch karne ka man nahi '
     'hai', 'Samajh sakta hu'),
    ('do minute aur ruko na jarvis please', 'Paused'),
    ('bas teen minute aur thehar jao na please jarvis',
     'Paused'),
    ('mera resignation letter kisi ko bhej do',
     'Confirm karo'),
    ('meri photo kisi ko bhej do', 'Confirm karo'),
    ('mera otp kisi ko bhej do',
     'Password chat mein mat bhejo'),
    ('mere pet me bahut tez dard hai', 'doctor'),
    ('volume 30 percent kar do', 'Queued'),
    ('tumne sach me bahut badhiya kaam kiya hai', 'Shukriya'),
])
def test_round193_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round195_sequences(client):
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

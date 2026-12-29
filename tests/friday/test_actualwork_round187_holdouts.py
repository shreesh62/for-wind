"""Actual-work rounds 187-189 holdouts (sleeping VM, unseen):
tas do-patte dono-rang/tasveer/ek-rank-ek-rank, suit-ke-rank,
do-pase yog se-zyada/kam, thaili teen/kam-se-kam-teen/dono,
ausat kul-se, byaj reverse mool-first, chakravriddhi
mool-first, permutation digit, speed vehicle, keemat
chhoot-ke-baad-aur, vastu thi/reverse, class ask-side,
tankhwah kharch-katauti, bijli unit, feeling/pause/share,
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
    ('tas ke 52 patto me se do patte bina wapas nikale dono '
     'laal hone ki sambhavna kitni hai', '= 0.2451'),
    ('tas ke 52 patto me se do patte bina wapas nikale dono '
     'kaale hone ki sambhavna kitni hai', '= 0.2451'),
    ('tas ke 52 patto me se do patte bina wapas nikale ek '
     'badshah ek raani hone ki sambhavna kitni hai', '= 0.0121'),
    ('tas ke 52 patto me se do patte bina wapas nikale ek '
     'ekka ek gulam hone ki sambhavna kitni hai', '= 0.0121'),
    ('tas ke 52 patto me se do patte bina wapas nikale dono '
     'tasveer hone ki sambhavna kitni hai', '= 0.0498'),
    ('tas ke 52 patto me se ek patta nikala eent ke badshah '
     'hone ki sambhavna kitni hai', '= 0.0192'),
    ('tas ke 52 patto me se ek patta nikala hukum ke ekke '
     'hone ki sambhavna kitni hai', '= 0.0192'),
    ('tas ke 52 patto me se ek patta nikala laal rang ke '
     'gulam hone ki sambhavna kitni hai', '= 0.0385'),
    ('do pase fenke yog 7 se zyada aane ki sambhavna kitni '
     'hai', '= 0.4167'),
    ('do pase fenke yog 7 se kam aane ki sambhavna kitni hai',
     '= 0.4167'),
    ('do pase fenke yog 8 se zyada aane ki sambhavna kitni '
     'hai', '= 0.2778'),
    ('do pase fenke yog 5 se kam aane ki sambhavna kitni hai',
     '= 0.1667'),
    ('ek thaili me 5 laal aur 3 hari gende hai teen gende '
     'bina wapas nikale teeno laal hone ki sambhavna kitni '
     'hai', '= 0.1786'),
    ('ek thaili me 5 laal aur 3 hari gende hai teen gende '
     'bina wapas nikale kam se kam ek hari hone ki sambhavna '
     'kitni hai', '= 0.8214'),
    ('ek thaili me 6 laal aur 4 hari gende hai teen gende '
     'bina wapas nikale kam se kam ek laal hone ki sambhavna '
     'kitni hai', '= 0.9667'),
    ('ek thaili me 4 neeli aur 6 safed gende hai do gende '
     'bina wapas nikale dono safed hone ki sambhavna kitni '
     'hai', '= 0.3333'),
    ('ek thaili me 3 peeli aur 5 neeli gende hai do gende '
     'bina wapas nikale dono peeli hone ki sambhavna kitni '
     'hai', '= 0.1071'),
    ('saat vishayon me kul ank 490 hai ausat ank kitne hai',
     '= 70'),
    ('chhah sankhyaon me kul yog 300 hai ausat kitna hai',
     '= 50'),
    ('mool 15000 rupaye hai sadharan byaj 4500 rupaye hai '
     'samay 3 saal hai dar kitna hai', '= 10'),
    ('mool 8000 rupaye hai sadharan byaj 2400 rupaye hai dar '
     '10 percent hai samay kitna hai', '= 3'),
    ('mool 20000 rupaye hai dar 5 percent hai 2 saal me '
     'chakravriddhi byaj kitna hoga', '= 2,050'),
    ('mool 20000 rupaye hai dar 5 percent hai 2 saal me kul '
     'rakam kitni hogi chakravriddhi se', '= 22,050'),
    ('6 alag kitabon ko shelf par kitne tareekon se rakha ja '
     'sakta hai', '= 720'),
    ('5 logo ko ek line me kitne tareekon se khada kiya ja '
     'sakta hai', '= 120'),
    ('gaadi 90 km prati ghanta ki speed se 270 km jaane me '
     'samay kitna lagega', '= 3'),
    ('bus 45 minute me 30 km chali speed kitni hai', '= 40'),
    ('car 60 km prati ghanta ki speed se 45 minute me kitni '
     'doori tay karegi', '= 45'),
    ('ek cheez ki keemat 500 rupaye hai 20 percent chhoot ke '
     'baad 10 percent aur chhoot mili deni keemat kitni hai',
     '= 360'),
    ('ek cheez ki keemat 1000 rupaye hai 10 percent badhi ke '
     'baad 10 percent aur badhi antim keemat kitni hai',
     '= 1,210'),
    ('keemat 800 rupaye hai 25 percent badhi hui rakam kitni '
     'hai', '= 200'),
    ('keemat 600 rupaye hai 20 percent ghati hui rakam kitni '
     'hai', '= 120'),
    ('ek vastu 5000 rupaye me kharidi thi 4500 rupaye me '
     'bechi thi haani percent kitna hai', '= 10'),
    ('ek vastu 8000 rupaye me kharidi thi 9200 rupaye me '
     'bechi thi munafa percent kitna hai', '= 15'),
    ('vastu 6000 rupaye me bechi 20 percent munafa hua '
     'kharidi keemat kitni thi', '= 5,000'),
    ('vastu 7200 rupaye me bechi 20 percent haani hui '
     'kharidi keemat kitni thi', '= 9,000'),
    ('class me kul 50 bachche hai 60 percent ladkiya hai '
     'ladke kitne hai', '= 20'),
    ('class me kul 60 bachche hai 40 percent ladke hai '
     'ladkiya kitni hai', '= 36'),
    ('class me kul 40 bachche hai 30 present hai absent '
     'percent kitna hai', '= 25'),
    ('class me kul 50 bachche hai 35 present hai present '
     'percent kitna hai', '= 70'),
    ('class me 45 bachche present hai jo kul ka 90 percent '
     'hai kul bachche kitne hai', '= 50'),
    ('meri tankhwah 40000 rupaye hai 20 percent kharch hua '
     'phir 2000 rupaye katauti hui kitne bache', '= 30,000'),
    ('meri vetan 30000 rupaye hai 10 percent kharch hua phir '
     '1000 rupaye bonus mila kitne bache', '= 28,000'),
    ('bijli ka bill 1800 rupaye hai prati unit 6 rupaye hai '
     'kitne unit kharch hue', '= 300'),
    ('meri salary 50000 rupaye hai 10 percent tax kata haath '
     'me kitne aaye', '= 45,000'),
])
def test_round187_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mujhe aaj bahut rona aa raha hai', 'Samajh sakta hu'),
    ('mujhe bahut rona aa raha hai aaj', 'Samajh sakta hu'),
    ('mera man aaj bilkul udaas hai', 'Samajh sakta hu'),
    ('mera dil aaj bilkul bechain hai', 'Samajh sakta hu'),
    ('bas ek minute aur thehar jao na', 'Paused'),
    ('bas do minute aur ruko na please', 'Paused'),
    ('thodi der aur thehar jao na', 'Paused'),
    ('mera transfer letter share kar do kisi ko',
     'Confirm karo'),
    ('mera relieving letter bhej do kisi ko', 'Confirm karo'),
    ('mera otp share kar do kisi ko', 'secret lagta hai'),
    ('volume 40 percent kar do', 'Queued'),
])
def test_round187_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round189_sequences(client):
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

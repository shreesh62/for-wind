"""Actual-work rounds 184-186 holdouts (sleeping VM, unseen):
tas rang-ka-rank/do-patte, sikka adhik-se-adhik, do pase
yog kam/adhik, chhah vishay ausat, byaj reverse dar/samay,
permutation, speed-first samay, keemat pehle-phir-aur,
vastu bechi-thi percent, AP sarvantar/GP sarvanupaat,
aayat parimap, class percent sides, feeling/pause/ack/
share lanes, sequences.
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
    ('tas ke 52 patto me se ek patta nikala kaale rang ka '
     'badshah hone ki sambhavna kitni hai', '= 0.0385'),
    ('tas ke 52 patto me se ek patta nikala laal rang ki '
     'raani hone ki sambhavna kitni hai', '= 0.0385'),
    ('tas ke 52 patto me se do patte bina wapas nikale dono '
     'ekke hone ki sambhavna kitni hai', '= 0.0045'),
    ('tas ke 52 patto me se do patte bina wapas nikale ek '
     'laal ek kaala hone ki sambhavna kitni hai', '= 0.5098'),
    ('ek sikka chaar baar uchhala adhik se adhik ek baar '
     'chit aane ki sambhavna kitni hai', '= 0.3125'),
    ('ek sikka paanch baar uchhala adhik se adhik do baar '
     'pat aane ki sambhavna kitni hai', '= 0.5'),
    ('do pase fenke yog kam se kam 10 aane ki sambhavna '
     'kitni hai', '= 0.1667'),
    ('do pase fenke yog adhik se adhik 4 aane ki sambhavna '
     'kitni hai', '= 0.1667'),
    ('chhah vishayon ke ausat ank 70 hai kul ank kitne hai',
     '= 420'),
    ('byaj 1800 rupaye hai mool 9000 rupaye hai samay 2 saal '
     'hai dar kitna hai', '= 10'),
    ('byaj 2400 rupaye hai mool 8000 rupaye hai dar 10 '
     'percent hai samay kitna hai', '= 3'),
    ('5 logo ko ek line me khada karne ke kitne tareeke hai',
     '= 120'),
    ('6 kitabon ko shelf par rakhne ke kitne tareeke hai',
     '= 720'),
    ('speed 60 km prati ghanta hai doori 90 km hai samay '
     'kitna lagega', '= 1.5'),
    ('ek cheez ki keemat 2000 rupaye hai pehle 10 percent '
     'chhoot mili phir 5 percent aur chhoot mili antim '
     'keemat kitni hai', '= 1,710'),
    ('ek vastu 1000 rupaye me bechi thi kharidi keemat 800 '
     'rupaye thi munafa percent kitna hai', '= 25'),
    ('ek AP ka pehla pad 5 hai sarvantar 3 hai dasva pad '
     'kitna hai', '= 32'),
    ('ek GP ka pehla pad 2 hai sarvanupaat 3 hai paanchva '
     'pad kitna hai', '= 162'),
    ('ek aayat ka kshetrafal 96 varg cm hai chaudi 8 cm hai '
     'parimap kitna hai', '= 40'),
    ('class me kul 50 bacche hai 60 percent ladkiya hai '
     'ladke kitne hai', '= 20'),
    ('class me kul 40 bacche hai 30 present hai absent '
     'percent kitna hai', '= 25'),
    ('salary 70000 hai 20 percent tax kata haath me kitna '
     'aayega', '= 56,000'),
])
def test_round184_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera man bilkul shaant nahi hai aaj', 'Samajh sakta hu'),
    ('mera man bilkul shaant nahi hai', 'Samajh sakta hu'),
    ('mujhe aaj rona sa aa raha hai', 'Samajh sakta hu'),
    ('bas thodi der aur thehar jao', 'Paused'),
    ('ek minute aur ruko na please', 'Paused'),
    ('tumne sach me kamaal kar diya hai', 'Shukriya'),
    ('mera promotion letter kisi ko bhej do', 'Confirm karo'),
    ('mera otp share kar do kisi ko', 'secret lagta hai'),
])
def test_round184_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round186_sequences(client):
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

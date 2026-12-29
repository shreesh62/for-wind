"""Actual-work rounds 136-138 holdouts (sleeping VM, unseen):
chakravriddhi-kul/train-doori/ratio-yog/ausat-teesri wrong
guards, vastu-munafa-haani/litre-petrol/sadharan-kul/do-nal/
sankhya-reverse/chhoot/class-percent/range-yog/roz-kamai/
umar-guna-yog deterministic, bas-minute pause, offer-letter/
form16/itr share confirm, sequences.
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
    ('bank me 20000 par 10 percent chakravriddhi byaj 2 saal '
     'me kul rakam kitni hogi', '= 24,200'),
    ('10000 rupaye par 5 percent chakravriddhi byaj se 2 saal '
     'me kul rakam kitni hogi', '= 11,025'),
    ('5000 rupaye par 8 percent sadharan byaj se 3 saal me '
     'kul rakam kitni hogi', '= 6,200'),
    ('8000 rupaye par 10 percent sadharan byaj se 2 saal me '
     'kul rakam kitni hogi', '= 9,600'),
    ('do train ek dusre ki taraf 50 aur 30 km per ghanta se '
     'aa rahi hai 160 km doori kitne ghante me khatm hogi',
     '= 2'),
    ('do train vipreet disha me 40 aur 60 km per ghanta se '
     'chal rahi hai 300 km doori kitne ghante me khatm hogi',
     '= 3'),
    ('do sankhyaon ka ratio 3:5 hai yog 64 hai badi sankhya '
     'kitni hai', '= 40'),
    ('do sankhyaon ka ratio 2:3 hai yog 50 hai choti sankhya '
     'kitni hai', '= 20'),
    ('do sankhyaon ka ratio 5:3 hai antar 20 hai badi sankhya '
     'kitni hai', '= 50'),
    ('teen sankhyaon ka ausat 25 hai do sankhyaein 18 aur 20 '
     'hai teesri sankhya kitni hai', '= 37'),
    ('chaar sankhyaon ka ausat 25 hai teen sankhyaein 20, 24 '
     'aur 26 hai chauthi sankhya kitni hai', '= 30'),
    ('ek vastu 800 rupaye me kharidi 20 percent munafa par '
     'bechi bechne ki keemat kitni hai', '= 960'),
    ('ek vastu 1000 rupaye me kharidi 10 percent haani par '
     'bechi bechne ki keemat kitni hai', '= 900'),
    ('ek vastu 800 rupaye me bechi 20 percent haani hui asal '
     'keemat kitni thi', '= 1,000'),
    ('ek vastu 960 rupaye me bechi 20 percent munafa hua asal '
     'keemat kitni thi', '= 800'),
    ('ek car 5 litre petrol me 75 km chalti hai 12 litre me '
     'kitna chalegi', '= 180'),
    ('ek car 8 litre petrol me 120 km chalti hai 5 litre me '
     'kitna chalegi', '= 75'),
    ('do nal tanki 6 aur 3 ghante me bharte hai dono khule ho '
     'to kitne ghante me bharegi', '= 2'),
    ('do nal tanki 4 aur 4 ghante me bharte hai dono khule ho '
     'to kitne ghante me bharegi', '= 2'),
    ('kisi sankhya me 25 jodne par 100 milta hai sankhya '
     'kitni hai', '= 75'),
    ('kisi sankhya me 40 ghatane par 60 milta hai sankhya '
     'kitni hai', '= 100'),
    ('ek vastu ki keemat 1200 hai 15 percent chhoot ke baad '
     'keemat kitni hai', '= 1,020'),
    ('ek vastu ki keemat 2000 hai 25 percent chhoot ke baad '
     'keemat kitni hai', '= 1,500'),
    ('ek class me 40 bacche hai 60 percent ladke hai '
     'ladkiyaan kitni hai', '= 16'),
    ('ek class me 50 bacche hai 40 percent ladkiyaan hai '
     'ladke kitne hai', '= 30'),
    ('1 se 100 tak ki sankhyaon ka yog kitna hai', '= 5,050'),
    ('1 se 50 tak ki sankhyaon ka yog kitna hai', '= 1,275'),
    ('ek aadmi roz 500 kamata hai 30 din me kitna kamayega',
     '= 15,000'),
    ('ek aadmi roz 300 kharch karta hai 20 din me kitna '
     'kharch karega', '= 6,000'),
    ('pita ki umar putra se tiguni hai dono ki umar ka yog '
     '60 hai putra ki umar kitni hai', '= 15'),
    ('maa ki umar beti se chauguni hai dono ki umar ka yog '
     '50 hai maa ki umar kitni hai', '= 40'),
])
def test_round136_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ('mera offer letter share kar do kisi ko', 'Confirm karo'),
    ('mera appointment letter share kar do kisi ko',
     'Confirm karo'),
    ('mera form 16 share kar do kisi ko', 'Confirm karo'),
    ('mera itr share kar do kisi ko', 'Confirm karo'),
    ('meri income tax return share kar do kisi ko',
     'Confirm karo'),
])
def test_round136_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    'bas ek minute ruko',
    'bas do minute ruko jarvis',
    'bas thoda ruko please',
])
def test_round136_pause(client, text):
    assert 'Paused' in cmd(client, text), text
    cmd(client, 'resume')


def test_round138_sequences(client):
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

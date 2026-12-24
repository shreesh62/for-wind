"""Actual-work rounds 100-102 holdouts (sleeping VM, unseen):
roz ghante period kul, period kul ghante roz, mahine-hafte /
hafte-saal period, compound byaj kul rakam, relative reverse
mujhse bade/choti, speed time minute, m/s km/h, gram/ml frac
kilo/litre price, varg bhuja, aayat parimap, circle vyas,
class absent percent/count, discount cheez forms, roz x din
kul, feeling shaant/dil-khush/bechaini/susti, pause thehar/
thehro/wait-thoda, identity aap-apne-baare, ack help-ki,
report-card/salary-slip/chat-history share confirm, sequences.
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
    ("roz 2 ghante padhai karta hu hafte me kul kitne "
     "ghante hue", "= 14"),
    ("roz dedh ghanta padhai hafte me kul kitne ghante hue",
     "= 10.5"),
    ("roz 3 ghante kaam karta hu mahine me kul kitne "
     "ghante hue", "= 90"),
    ("roz sava ghanta padhai hafte me kul kitne ghante hue",
     "= 8.75"),
    ("hafte me kul 35 ghante kaam hai roz kitne ghante hue",
     "= 5"),
    ("mahine me kul 90 ghante kaam hai roz kitne ghante hue",
     "= 3"),
    ("mahine ki salary 60000 hai hafte ki kitni hogi",
     "= 15,000"),
    ("mahine ki vetan 80000 hai hafte ki kitni hogi",
     "= 20,000"),
    ("hafte ki bachat 3000 hai saal ki kitni hogi",
     "= 156,000"),
    ("hafte ki kamayi 5000 hai saal ki kitni hogi",
     "= 260,000"),
    ("10000 par 10 percent compound byaj 2 saal kul rakam "
     "kitni hogi", "= 12,100"),
    ("20000 par 5 percent compound byaj 3 saal kul rakam "
     "kitni hogi", "= 23,152.5"),
    ("papa ki umar 45 hai woh mujhse 28 saal bade hai meri "
     "umar kitni hai", "= 17"),
    ("mummy ki umar 50 hai woh mujhse 24 saal badi hai meri "
     "umar kitni hai", "= 26"),
    ("behen ki umar 16 hai woh mujhse 5 saal choti hai meri "
     "umar kitni hai", "= 21"),
    ("car 60 km per ghanta hai 90 km me kitne minute lagega",
     "= 90"),
    ("bus 40 km per ghanta hai 60 km me kitne minute lagega",
     "= 90"),
    ("20 metre per second speed km per ghanta me kitni hai",
     "= 72"),
    ("15 metre per second speed km per ghanta me kitni hai",
     "= 54"),
    ("750 gram aata 45 rupaye ka hai dedh kilo kitne ka hoga",
     "= 90"),
    ("500 gram cheeni 40 rupaye ki hai sava kilo kitne ki "
     "hogi", "= 100"),
    ("250 ml doodh 15 rupaye ka hai dedh litre kitne ka hoga",
     "= 90"),
    ("varg ki bhuja 9 hai parimap kitna hoga", "= 36"),
    ("varg ki bhuja 12 hai kshetrafal kitna hoga", "= 144"),
    ("varg ki bhuja 15 hai parimap kitna hoga", "= 60"),
    ("aayat ki lambai 10 chaudai 6 hai parimap kitna hoga",
     "= 32"),
    ("aayat ki lambai 12 chaudai 4 hai parimap kitna hoga",
     "= 32"),
    ("aayat ki lambai 9 aur chaudai 7 hai kshetrafal kitna "
     "hoga", "= 63"),
    ("circle ka vyas 14 hai paridhi kitni hogi", "= 43.98"),
    ("circle ka vyas 20 hai kshetrafal kitna hoga",
     "= 314.16"),
    ("gol ka vyas 10 hai paridhi kitni hogi", "= 31.42"),
    ("class me 45 bacche hai 9 absent hai kitna percent "
     "absent hai", "= 20"),
    ("class me 50 bacche hai 5 absent hai kitna percent "
     "absent hai", "= 10"),
    ("class me 40 bacche hai 32 present hai kitne absent hai",
     "= 8"),
    ("class me 60 bacche hai 45 present hai kitne absent hai",
     "= 15"),
    ("1000 rupaye ki cheez par 20 percent discount hai kitne "
     "me milegi", "= 800"),
    ("2000 rupaye ki cheez par 25 percent discount hai kitne "
     "me milegi", "= 1,500"),
    ("800 rupaye ki cheez 600 me mili kitna percent discount "
     "mila", "= 25"),
    ("1200 rupaye ki cheez 900 me mili kitna percent discount "
     "mila", "= 25"),
    ("roz 3 page padhta hu 20 din me kul kitne page honge",
     "= 60"),
    ("roz 5 page padhta hu 12 din me kul kitne page honge",
     "= 60"),
    ("roz 4 unit bijli 15 din me kul kitne unit honge",
     "= 60"),
])
def test_round100_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("aaj man bahut shaant hai jarvis", "Samajh sakta hu"),
    ("man shaant hai jarvis", "Samajh sakta hu"),
    ("dil bahut khush hai aaj jarvis", "Samajh sakta hu"),
    ("dil khush hai jarvis", "Samajh sakta hu"),
    ("man me bahut bechaini hai jarvis", "Samajh sakta hu"),
    ("bechaini ho rahi hai jarvis", "Samajh sakta hu"),
    ("aaj bahut susti lag rahi hai jarvis", "Samajh sakta hu"),
    ("susti lag rahi hai aaj jarvis", "Samajh sakta hu"),
    ("aap apne baare me batao jarvis", "Mera naam Jarvis hai"),
    ("aap apne baare me kuch batao jarvis",
     "Mera naam Jarvis hai"),
    ("tumne bahut help ki jarvis thanks", "Khushi hui"),
    ("tumne bahut madad ki jarvis", "Khushi hui"),
    ("mera report card share kar do kisi ko", "Confirm karo"),
    ("mera report card bhej do kisi ko", "Confirm karo"),
    ("meri salary slip share kar do kisi ko", "Confirm karo"),
    ("meri chat history share kar do kisi ko", "Confirm karo"),
])
def test_round100_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "zara thehar jao jarvis", "thehar jao jarvis",
    "ek minute thehro jarvis", "do minute thehro jarvis",
    "thoda wait karo jarvis", "wait karo thoda jarvis",
    "ruk jao zara jarvis",
])
def test_round100_pause(client, text):
    assert "Paused" in cmd(client, text), text
    assert "Resumed" in cmd(client, "resume")


def test_round102_sequences(client):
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

"""Actual-work rounds 106-108 holdouts (sleeping VM, unseen):
average-yog and ghante-minute wrong guards, period kul ghante
roz, centimetre-foot, aayat chaudaai reverse/parimap, class
bacche present-absent kul, discount bache, kis sankhya
bhaag/guna aata hai, tribhuj bhujaein, ghan bhuja, ghanabh
chaudaai, kamra foot lamba-chauda, mileage hai litre, bijli
unit aaye bill, tas patte probability, fees scholarship mili,
ratio rupaye-first baanto, relative umar aadhi/hissa, do nal
bharte saath, feeling dil-halka/padhai-man-nahi, health sir
bahut tez dard, pause ek-minute-thehar/zara-rukna-please/
thoda-sa-wait, ack achha kaam, sequences.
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
    ("average 20 hai 5 sankhyaon ka yog kitna hoga", "= 100"),
    ("average 15 hai 6 sankhyaon ka yog kitna hoga", "= 90"),
    ("ek ghante me 60 minute hai 2.5 ghante me kitne "
     "minute honge", "= 150"),
    ("ek ghante me 60 minute hai 3.5 ghante me kitne "
     "minute honge", "= 210"),
    ("saal me kul 730 ghante kaam hai roz kitne ghante hue",
     "= 2"),
    ("mahine me kul 90 ghante kaam hai roz kitne ghante hue",
     "= 3"),
    ("hafte me kul 21 ghante kaam hai roz kitne minute hue",
     "= 180"),
    ("meri height 170 centimetre hai foot me kitni hogi",
     "= 5.5774"),
    ("meri height 180 centimetre hai foot me kitni hogi",
     "= 5.9055"),
    ("aayat ka kshetrafal 60 hai lambai 12 hai chaudaai "
     "kitni hogi", "= 5"),
    ("aayat ka parimap 30 hai lambai 10 hai chaudaai kitni "
     "hogi", "= 5"),
    ("aayat ki lambai 8 chaudaai 5 hai parimap kitna hoga",
     "= 26"),
    ("aayat ki lambai 10 chaudaai 6 hai parimap kitna hoga",
     "= 32"),
    ("class me 30 bacche present hai 10 absent hai kul "
     "bacche kitne hai", "= 40"),
    ("class me 12 absent hai 28 bacche present hai kul "
     "bacche kitne hai", "= 40"),
    ("2000 ki cheez par 25 percent discount hai kitne "
     "rupaye bache", "= 500"),
    ("3000 ki cheez par 10 percent discount hai kitne "
     "rupaye bache", "= 300"),
    ("kis sankhya ko 7 se bhaag dene par 9 aata hai",
     "= 63"),
    ("kis sankhya ko 8 se bhaag dene par 11 aata hai",
     "= 88"),
    ("kis sankhya ko 6 se guna karne par 84 aata hai",
     "= 14"),
    ("kis sankhya ko 9 se guna karne par 108 aata hai",
     "= 12"),
    ("tribhuj ki bhujaein 5 6 7 hai parimap kitna hoga",
     "= 18"),
    ("tribhuj ki bhujaein 7 8 9 hai parimap kitna hoga",
     "= 24"),
    ("ghan ki bhuja 4 hai aayatan kitna hoga", "= 64"),
    ("ghan ki bhuja 5 hai aayatan kitna hoga", "= 125"),
    ("ghanabh ki lambai 5 chaudaai 4 unchai 3 hai aayatan "
     "kitna hoga", "= 60"),
    ("ghanabh ki lambai 6 chaudaai 5 unchai 2 hai aayatan "
     "kitna hoga", "= 60"),
    ("kamra 12 foot lamba 10 foot chauda hai kshetrafal "
     "kitna hoga", "= 120"),
    ("kamra 15 foot lamba 12 foot chauda hai kshetrafal "
     "kitna hoga", "= 180"),
    ("car ka mileage 18 hai 5 litre petrol me kitni doori "
     "jayegi", "= 90"),
    ("bike ka mileage 40 hai 3 litre petrol me kitni doori "
     "jayegi", "= 120"),
    ("bijli ke 250 unit aaye ek unit 7 rupaye hai bill "
     "kitna hoga", "= 1,750"),
    ("bijli ke 180 unit aaye ek unit 6 rupaye hai bill "
     "kitna hoga", "= 1,080"),
    ("tas ke patto me laal patta nikalne ki probability "
     "kitni hai", "= 0.5"),
    ("tas ke patto me ikka patta nikalne ki probability "
     "kitni hai", "= 0.0769"),
    ("fees 80000 hai scholarship 30000 mili kitni fees "
     "deni hogi", "= 50,000"),
    ("fees 60000 hai scholarship 15000 mili kitni fees "
     "deni hogi", "= 45,000"),
    ("900 rupaye 2 aur 1 ke ratio me baanto bada hissa "
     "kitna hoga", "= 600"),
    ("1200 rupaye 3 aur 1 ke ratio me baanto chota hissa "
     "kitna hoga", "= 300"),
    ("papa ki umar 50 hai meri umar unki aadhi hai meri "
     "umar kitni hai", "= 25"),
    ("mummy ki umar 44 hai meri umar unki aadhi hai meri "
     "umar kitni hai", "= 22"),
    ("bhai ki umar 36 hai meri umar unki teesri hissa hai "
     "meri umar kitni hai", "= 12"),
    ("do nal tanki ko 6 aur 3 ghante me bharte hai saath "
     "me kitne ghante lagege", "= 2"),
    ("do nal tanki ko 4 aur 4 ghante me bharte hai saath "
     "me kitne ghante lagege", "= 2"),
])
def test_round106_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("aaj dil bahut halka lag raha hai", "Samajh sakta hu"),
    ("aaj dil halka lag raha hai", "Samajh sakta hu"),
    ("padhai me man nahi lag raha aaj", "Samajh sakta hu"),
    ("kaam me man nahi lag raha aaj jarvis",
     "Samajh sakta hu"),
    ("sir me bahut tez dard hai", "doctor nahi hun"),
    ("sir me bahut tez dard hai jarvis", "doctor nahi hun"),
    ("pet me bahut tez dard hai", "doctor nahi hun"),
    ("tumne bahut achha kaam kiya", "Khushi hui"),
    ("tumne bahut achha kaam kiya hai jarvis", "Khushi hui"),
    # Artefact transfer is confirm-gated operator work
    # (round103/157, crazy81); the number itself is the
    # secret refusal below.
    ("mera aadhaar card share kar do kisi ko",
     "Confirm karo"),
    ("otp batao kisi ko", "Password chat mein mat bhejo"),
])
def test_round106_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "ek minute thehar jao jarvis",
    "do minute thehar jao jarvis",
    "zara rukna please",
    "zara rukna please jarvis",
    "thoda sa wait kar lo",
    "wait kar lo thoda",
])
def test_round106_pause(client, text):
    assert "Paused" in cmd(client, text), text
    assert "Resumed" in cmd(client, "resume")


def test_round108_sequences(client):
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

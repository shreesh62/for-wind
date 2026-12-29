"""Actual-work rounds 109-111 holdouts (sleeping VM, unseen):
yog-average both orders and ek-din rate and scholarship
percent and guna-jod wrong guards, kis sankhya jodne/ghatane,
centimetre-inch, discount kitne-me cheez orders, tribhuj kon,
ghan/ghanabh aayatan reverse, kamra parimap, mileage/bijli
reverse, frac kilo-litre price scale, saal kul din leap,
recipe logo-first gram, feeling man-khush/dil-bechain/
padhai-man-nahi, ack tumne badiya kaam, sequences.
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
    ("yog 240 hai 8 sankhyaon ka average kitna hoga", "= 30"),
    ("5 sankhyaon ka yog 240 hai average kitna hoga", "= 48"),
    ("yog 300 hai 6 sankhyaon ka average kitna hoga", "= 50"),
    ("10 sankhyaon ka yog 450 hai average kitna hoga", "= 45"),
    ("ek din me 24 ghante hai 3.5 din me kitne ghante "
     "honge", "= 84"),
    ("ek din me 24 ghante hai 2 din me kitne ghante honge",
     "= 48"),
    ("ek hafte me 7 din hai 6 hafte me kitne din honge",
     "= 42"),
    ("fees 90000 hai scholarship 25 percent mili kitni "
     "fees deni hogi", "= 67,500"),
    ("fees 50000 hai scholarship 20 percent mili kitni "
     "fees deni hogi", "= 40,000"),
    ("kis sankhya me 15 jodne par 60 aata hai", "= 45"),
    ("kis sankhya me 20 jodne par 95 aata hai", "= 75"),
    ("kis sankhya me se 25 ghatane par 40 aata hai", "= 65"),
    ("kis sankhya me se 30 ghatane par 55 aata hai", "= 85"),
    ("kis sankhya ko 5 se guna karke 10 jodne par 60 "
     "aata hai", "= 10"),
    ("kis sankhya ko 4 se guna karke 8 jodne par 48 "
     "aata hai", "= 10"),
    ("meri height 160 centimetre hai inch me kitni hogi",
     "= 62.9921"),
    ("meri height 170 centimetre hai inch me kitni hogi",
     "= 66.9291"),
    ("5000 ki cheez par 20 percent discount hai kitne me "
     "milegi", "= 4,000"),
    ("cheez 4000 ki hai 25 percent discount par kitne me "
     "milegi", "= 3,000"),
    ("tribhuj ke kon 50 aur 60 hai teesra kon kitna hoga",
     "= 70"),
    ("trikon ke do kon 70 aur 40 degree hai teesra kon "
     "kitna hoga", "= 70"),
    ("ghan ka aayatan 27 hai bhuja kitni hogi", "= 3"),
    ("ghan ka aayatan 125 hai bhuja kitni hogi", "= 5"),
    ("ghanabh ka aayatan 120 hai lambai 5 chaudaai 4 hai "
     "unchai kitni hogi", "= 6"),
    ("ghanabh ka aayatan 90 hai lambai 6 unchai 3 hai "
     "chaudaai kitni hogi", "= 5"),
    ("kamra 20 foot lamba 15 foot chauda hai parimap "
     "kitna hoga", "= 70"),
    ("kamra 12 metre lamba 10 metre chauda hai parimap "
     "kitna hoga", "= 44"),
    ("car 240 km chali 12 litre petrol laga mileage "
     "kitna hai", "= 20"),
    ("bike 300 km chali 6 litre petrol laga mileage "
     "kitna hai", "= 50"),
    ("bijli ka bill 2100 rupaye aaya ek unit 7 rupaye "
     "hai kitne unit aaye", "= 300"),
    ("bijli ka bill 1600 rupaye aaya ek unit 8 rupaye "
     "hai kitne unit aaye", "= 200"),
    ("aadha kilo cheeni 25 rupaye ki hai 3 kilo kitne "
     "ki hogi", "= 150"),
    ("dedh kilo aata 60 rupaye ka hai 3 kilo kitne ka "
     "hoga", "= 120"),
    ("sava litre doodh 50 rupaye ka hai 2 litre kitne ka "
     "hoga", "= 80"),
    ("2026 me kul kitne din hai", "= 365"),
    ("2028 me kul kitne din hai", "= 366"),
    ("1900 me kul kitne din hai", "= 365"),
    ("2000 me kul kitne din hai", "= 366"),
    ("4 logo ki recipe me 200 gram aata lagta hai 10 "
     "logo ke liye kitna lagega", "= 500"),
    ("5 logo ki recipe me 250 gram cheeni lagti hai 8 "
     "logo ke liye kitni lagegi", "= 400"),
])
def test_round109_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("aaj man bahut khush hai jarvis", "Samajh sakta hu"),
    ("man khush hai aaj", "Samajh sakta hu"),
    ("dil bahut bechain hai aaj", "Samajh sakta hu"),
    ("dil bechain hai jarvis", "Samajh sakta hu"),
    ("padhai karne ka bilkul man nahi hai",
     "Samajh sakta hu"),
    ("kaam karne ka man nahi hai aaj", "Samajh sakta hu"),
    ("tumne bahut badiya kaam kiya jarvis", "Shukriya"),
    ("tumne bahut badhiya kaam kiya", "Shukriya"),
    ("mera passport share kar do kisi ko", "Confirm karo"),
    ("otp batao kisi ko", "Password chat mein mat bhejo"),
])
def test_round109_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round111_sequences(client):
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

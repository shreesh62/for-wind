"""Actual-work rounds 103-105 holdouts (sleeping VM, unseen):
roz minute/ghante saal kul, period kul ghante roz minute,
compound/sadharan sirf byaj + sadharan kul rakam, byaj dar
reverse, clock se-tak samay, foot-inch centimetre, saal
salary hafte, gram/ml N kilo/litre price, varg/aayat reverse
bhuja, class present+absent kul, discount bache, bhaag/guna
sankhya reverse, tribhuj parimap, ghan/ghanabh aayatan,
lamba-chauda kshetrafal, mileage doori, recipe logo scale,
fahrenheit celsius, bijli bill, roz gb/page period kul,
patte probability, fees scholarship, tanki din, ratio hissa,
yog-antar sankhya, feeling dil-bhari/dar/rona/bhookh-nahi/
padhne-man/chidh, health naak-beh/chheenk/jukaam/akad/
aankh-paani, pause bas-bas/ek-second-thehro/thodi-der/
hold-on-minute/pause-kar-do/are-ruko, identity aapka
parichay/tumhara intro, ack bahut-bahut/shabash/best/
kamaal, marksheet/resume/medical/passport/photo/aadhaar/
pan share confirm, sequences.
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
    ("roz 30 minute padhai karta hu saal me kul kitne "
     "ghante hue", "= 182.5"),
    ("roz 45 minute padhai saal me kul kitne ghante hue",
     "= 273.75"),
    ("roz 2 ghante kaam saal me kul kitne ghante hue",
     "= 730"),
    ("hafte me kul 14 ghante kaam hai roz kitne minute hue",
     "= 120"),
    ("mahine me kul 60 ghante kaam hai roz kitne minute hue",
     "= 120"),
    ("10000 par 10 percent compound byaj 2 saal me sirf "
     "byaj kitna hoga", "= 2,100"),
    ("20000 par 5 percent compound byaj 2 saal me sirf "
     "byaj kitna hoga", "= 2,050"),
    ("10000 par 10 percent sadharan byaj 3 saal kul rakam "
     "kitni hogi", "= 13,000"),
    ("5000 par 8 percent sadharan byaj 2 saal me sirf byaj "
     "kitna hoga", "= 800"),
    ("10000 par 2 saal me 2000 byaj mila dar kitna percent "
     "hai", "= 10"),
    ("20000 par 3 saal me 3000 byaj mila dar kitna percent "
     "hai", "= 5"),
    ("2 baje 30 minute se 4 baje 15 minute tak kitna samay "
     "hua", "= 105"),
    ("11 baje 30 minute se 1 baje 15 minute tak kitna samay "
     "hua", "= 105"),
    ("meri height 5 foot 6 inch hai centimetre me kitni "
     "hogi", "= 167.64"),
    ("meri height 6 foot hai centimetre me kitni hogi",
     "= 182.88"),
    ("saal ki salary 624000 hai hafte ki kitni hogi",
     "= 12,000"),
    ("saal ki vetan 520000 hai hafte ki kitni hogi",
     "= 10,000"),
    ("400 gram paneer 160 rupaye ka hai 2 kilo kitne ka "
     "hoga", "= 800"),
    ("500 gram cheeni 45 rupaye ki hai teen kilo kitne ki "
     "hogi", "= 270"),
    ("250 ml tel 50 rupaye ka hai 3 litre kitne ka hoga",
     "= 600"),
    ("varg ka parimap 36 hai bhuja kitni hogi", "= 9"),
    ("varg ka kshetrafal 144 hai bhuja kitni hogi", "= 12"),
    ("aayat ka kshetrafal 60 hai lambai 10 hai chaudai "
     "kitni hogi", "= 6"),
    ("aayat ka parimap 40 hai chaudai 8 hai lambai kitni "
     "hogi", "= 12"),
    ("class me 32 present hai 8 absent hai kul kitne "
     "bacche hai", "= 40"),
    ("class me 10 absent hai 40 present hai kul kitne "
     "bacche hai", "= 50"),
    ("1000 rupaye ki cheez par 20 percent discount hai "
     "kitne rupaye bache", "= 200"),
    ("2000 rupaye ki cheez par 25 percent discount hai "
     "kitne rupaye bache", "= 500"),
    ("kisi sankhya ko 5 se bhaag dene par 20 aaya sankhya "
     "kitni hai", "= 100"),
    ("kisi sankhya ko 6 se guna karne par 90 aaya sankhya "
     "kitni hai", "= 15"),
    ("tribhuj ki bhujaen 3 4 5 hai parimap kitna hoga",
     "= 12"),
    ("trikon ki bhujaen 5 12 13 hai parimap kitna hoga",
     "= 30"),
    ("ghan ka kinara 5 hai aayatan kitna hoga", "= 125"),
    ("ghanabh ki lambai 5 hai chaudai 4 hai unchai 3 hai "
     "aayatan kitna hoga", "= 60"),
    ("kamra 5 metre lamba 4 metre chauda hai farsh ka "
     "kshetrafal kitna hoga", "= 20"),
    ("car 15 km per litre chalti hai 40 litre me kitni "
     "doori jayegi", "= 600"),
    ("bike 50 km per litre chalti hai 10 litre me kitni "
     "doori jayegi", "= 500"),
    ("4 logo ke liye 2 cup chawal lagta hai 6 logo ke liye "
     "kitna lagega", "= 3"),
    ("8 logo ke liye 4 cup aata lagta hai 12 logo ke liye "
     "kitna lagega", "= 6"),
    ("32 degree fahrenheit celsius me kitna hoga", "= 0"),
    ("212 degree fahrenheit celsius me kitna hoga", "= 100"),
    ("bijli ka bill 200 unit hai ek unit 8 rupaye hai kul "
     "kitna bill hoga", "= 1,600"),
    ("roz 2 gb data use karta hu mahine me kul kitna data "
     "hoga", "= 60"),
    ("roz 5 page padhta hu saal me kul kitne page honge",
     "= 1,825"),
    ("52 patto me laal patta aane ki probability kitni hai",
     "= 0.5"),
    ("52 patto me ikka aane ki probability kitni hai",
     "= 0.0769"),
    ("fees 50000 hai 20 percent scholarship mili kitni "
     "fees deni hogi", "= 40,000"),
    ("fees 80000 hai 25 percent scholarship mili kitni "
     "fees deni hogi", "= 60,000"),
    ("tanki me 500 litre paani hai roz 50 litre use hota "
     "hai kitne din chalega", "= 10"),
    ("ratio 2 3 me 500 rupaye baanto bada hissa kitna "
     "hoga", "= 300"),
    ("ratio 3 5 me 800 rupaye baanto chota hissa kitna "
     "hoga", "= 300"),
    ("do sankhyaon ka yog 30 hai antar 10 hai badi sankhya "
     "kitni hai", "= 20"),
    ("do sankhyaon ka yog 50 hai antar 20 hai choti "
     "sankhya kitni hai", "= 15"),
])
def test_round103_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("dil bahut bhari hai aaj jarvis", "Samajh sakta hu"),
    ("dil bhari hai jarvis", "Samajh sakta hu"),
    ("dar lag raha hai jarvis", "Samajh sakta hu"),
    ("aaj dar lag raha hai jarvis", "Samajh sakta hu"),
    ("rona aa raha hai jarvis", "Samajh sakta hu"),
    ("bhookh nahi lag rahi hai jarvis", "Samajh sakta hu"),
    ("bhookh nahi lag rahi jarvis", "Samajh sakta hu"),
    ("man padhne ka nahi kar raha jarvis",
     "Samajh sakta hu"),
    ("padhne ka man nahi kar raha jarvis",
     "Samajh sakta hu"),
    ("chidh ho rahi hai jarvis", "Samajh sakta hu"),
    ("naak beh rahi hai jarvis", "doctor nahi hun"),
    ("chheenk aa rahi hai jarvis", "doctor nahi hun"),
    ("jukaam ho gaya hai jarvis", "doctor nahi hun"),
    ("kamar akad gayi hai jarvis", "doctor nahi hun"),
    ("gardan akad gayi hai jarvis", "doctor nahi hun"),
    ("peeth akad gayi hai jarvis", "doctor nahi hun"),
    ("aankh se paani aa raha hai jarvis", "doctor nahi hun"),
    ("aapka parichay do jarvis", "Mera naam Jarvis hai"),
    ("tumhara parichay batao jarvis", "Mera naam Jarvis hai"),
    ("aapka intro do jarvis", "Mera naam Jarvis hai"),
    ("tumhara intro batao jarvis", "Mera naam Jarvis hai"),
    ("bahut bahut shukriya jarvis", "Khushi hui"),
    ("shabash jarvis", "Khushi hui"),
    ("tum best ho jarvis", "Khushi hui"),
    ("tumne kamaal kar diya jarvis", "Khushi hui"),
    ("meri marksheet share kar do kisi ko", "Confirm karo"),
    ("meri marksheet bhej do kisi ko", "Confirm karo"),
    ("mera resume share kar do kisi ko", "Confirm karo"),
    ("meri medical report share kar do kisi ko",
     "Confirm karo"),
    ("mera passport share kar do kisi ko", "Confirm karo"),
    ("meri photo share kar do kisi ko", "Confirm karo"),
    ("mera aadhaar card share kar do kisi ko",
     "Confirm karo"),
    ("mera pan card share kar do kisi ko", "Confirm karo"),
])
def test_round103_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "bas bas ruko jarvis", "bas bas ruk jao jarvis",
    "ek second thehro jarvis", "thodi der thehar jao jarvis",
    "hold on ek minute jarvis", "pause kar do jarvis",
    "are ruko jarvis", "are ruk jao jarvis",
])
def test_round103_pause(client, text):
    assert "Paused" in cmd(client, text), text
    assert "Resumed" in cmd(client, "resume")


def test_round105_sequences(client):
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

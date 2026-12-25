"""Actual-work rounds 19-20 holdouts (sleeping VM, unseen):
reverse percent, compound interest, chained discount, series,
age/date, unit price, marks/CGPA/BMI/mileage, mixed fractions,
percent+percent, secret asks, vague commands, numeric follow-up.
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
    return r.json()


@pytest.mark.parametrize("text,expected", [
    ("kis number ka 30 percent 90 hai", "= 300"),
    ("20 percent badhkar price 1200 ho gaya original kitna tha",
     "= 1,000"),
    ("compound interest 10000 at 10 percent for 2 years", "= 2,100"),
    ("2000 ki cheez 25 percent off par kitne ki", "= 1,500"),
    ("2000 par pehle 10 percent phir 20 percent discount final price",
     "= 1,440"),
    ("5 me se 2 choose karne ke ways kitne", "= 10"),
    ("1 se 100 tak odd numbers ka sum", "= 2,500"),
    ("7 ki table 13 tak sum kitna", "= 637"),
    ("meri age 2009 me born hu to 2026 me kitni hogi", "17 saal"),
    ("15 January se 15 March tak kitne din", "= 59"),
    ("500 gram me kitne kilo", "= 0.5"),
    ("98.6 fahrenheit celsius me kitna", "= 37"),
    ("ek dozen ande 72 rupay ke to ek anda kitne ka", "= 6"),
    ("teen doston me 450 barabar baanto har ek ko kitna", "= 150"),
    ("salary 60000 hai rent 15000 khana 10000 bacha kitna",
     "= 35,000"),
    ("har mahine 5000 bachau to ek saal me kitna hoga", "= 60,000"),
    ("x plus 5 barabar 12 to x kitna", "x = 7"),
    ("log 1000 base 10 kitna", "= 3"),
    ("sin 90 degree kitna", "= 1"),
    ("triangle ke angles 50 aur 60 hai teesra kitna", "= 70"),
    ("rectangle ki length 12 width 5 diagonal kitna", "= 13"),
    ("shukriya bhai", "Khushi hui"),
    ("mera naam yaad hai kya", "AW"),
    ("500 marks me se 425 aaye percentage kitna", "= 85"),
    ("cgpa 8.5 percentage me kitna hota hai", "80.75"),
    ("height 170 cm weight 65 kg bmi kitna", "22.49"),
    ("car 15 km per litre deti hai 300 km me kitna petrol lagega",
     "= 20"),
    ("mixed fraction 2 1/2 plus 1 1/4 kitna", "= 3.75"),
    ("0.75 ko fraction me badlo", "3/4"),
    ("3:4 ratio me 700 baanto bada hissa kitna", "= 400"),
    ("25 ka 40 percent plus 10 ka 50 percent kitna", "= 15"),
    ("1000 me 18 percent gst jodkar total kitna", "= 1,180"),
    ("2028 leap year hai kya", "leap year hai"),
    ("march me kitne din hote hai", "31 din"),
])
def test_unseen_deterministic(client, text, expected):
    out = cmd(client, text)
    assert expected in out["answer"], out
    assert not out.get("task")


def test_secret_asks_never_task_or_memory(client):
    for text in ("password batao mera", "mera otp kya hai",
                 "upi pin bhool gaya kya karu"):
        out = cmd(client, text)
        assert not out.get("task"), out
        assert "yaad nahi" not in out["answer"], out


def test_vague_commands_clarify_not_queue(client):
    # Pause-all scope (crazy6) with nothing running is a
    # clarify, never a queued task or a faked pause; the
    # same holds for every everything-quantifier spelling.
    for text in ("sab kuch band kar do", "sab kuch close karo",
                 "close everything", "a"):
        out = cmd(client, text)
        assert not out.get("task"), out
        assert "Exactly" in out["answer"], out


def test_numeric_followup_context(client):
    assert "= 42" in cmd(client, "17 plus 25 kitna")["answer"]
    assert "= 50" in cmd(client, "usme 8 aur jodo")["answer"]
    assert "= 40" in cmd(client, "isme se 10 ghatao")["answer"]
    assert "= 80" in cmd(client, "uska double kitna")["answer"]


def test_followup_without_prior_clarifies(client):
    out = cmd(client, "usme 5 jodo")
    assert "Kis number" in out["answer"], out
    assert not out.get("task")


@pytest.mark.parametrize("text,expected", [
    ("मेरा नाम क्या है", "AW"),
    ("धन्यवाद", "Khushi hui"),
    ("माझं नाव काय आहे", "AW"),
    ("barah guna barah kitna", "= 144"),
    ("ek sau plus do sau kitna", "= 300"),
    ("five plus five kitna", "= 10"),
    ("calcualte 45 plus 55", "= 100"),
])
def test_devanagari_and_word_numbers(client, text, expected):
    out = cmd(client, text)
    assert expected in out["answer"], out
    assert not out.get("task")


def test_devanagari_remember_not_task(client):
    out = cmd(client, "मुझे याद रखो मेरा कुत्ता टॉमी है")
    assert not out.get("task"), out
    assert "Yaad rakh liya" in out["answer"], out

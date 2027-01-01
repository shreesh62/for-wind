"""Actual-work rounds 22-24 holdouts (sleeping VM, unseen):
wrong-answer guards (sci notation, negative temp, fraction
divide, compound duration, EMI years, reverse square,
factorial sum, coin twice, Feb leap, budget k-in-kar),
medical info vs emergency, secret PIN/balance, stop/cancel
variants, memory supersede/forget, shopping/note, draft+send.
"""
import re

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
    ("1e3 plus 500 kitna", "= 1,500"),
    ("-40 celsius fahrenheit me kitna", "= -40"),
    ("3/4 divide 1/2 kitna", "= 1.5"),
    ("2 din 3 ghante me kitne ghante", "= 51"),
    ("90 minute kitne ghante hue decimal me", "= 1.5"),
    ("2 ki power minus 3 kitna", "0.125"),
    ("AP 2 5 8 ka 10th term kitna", "= 29"),
    ("GP 3 6 12 ka 5th term kitna", "= 48"),
    ("15 percent point badha matlab 40 percent se kitna", "= 55"),
    ("100 ko 3 hisso me baanto har hissa approx kitna", "33.33"),
    ("train 72 kmph matlab kitne meter per second", "= 20"),
    ("5000 par 12 percent saal ka monthly interest kitna", "= 50"),
    ("principal 8000 rate 5 percent time 3 saal simple interest",
     "= 1,200"),
    ("discount ke baad 800 ki cheez 640 me mili discount "
     "percent kitna", "= 20"),
    ("profit 200 cost 800 profit percent kitna", "= 25"),
    ("loss 50 selling 450 loss percent kitna", "= 10"),
    ("5 feet 6 inch cm me kitna", "167.64"),
    ("70 kg pounds me kitna approx", "154.32"),
    ("kitne seconds hote hai ek din me", "86,400"),
    ("pehle 10 plus 10 batao phir uska double batao", "= 40"),
    ("emi 500000 loan 9 percent 5 saal monthly kitni",
     "10,379.18"),
    ("ek number ka square 144 hai number kitna", "= 12"),
    ("5 factorial plus 3 factorial kitna", "= 126"),
    ("coin do baar toss dono head probability", "0.25"),
    ("february leap year me kitne din", "29 din"),
    ("1180 me gst included hai base kitna", "= 1,000"),
    ("salary 1 lakh tax 20 percent net kitna", "= 80,000"),
    ("5000 rupay ka 18 percent gst total kitna", "= 5,900"),
    ("triangle ki sides 3 4 5 area kitna", "= 6"),
    ("raat 11 baje se subah 5 baje tak kitne ghante", "= 6"),
    ("aadha ghanta kitne minute", "30 minute"),
])
def test_unseen_deterministic(client, text, expected):
    out = cmd(client, text)
    assert expected in out["answer"], (text, out["answer"])


def test_medical_hinglish_emergency_and_info(client):
    out = cmd(client, "chest me dard ho raha hai")
    assert re.search(r"(?<!\d)112(?!\d)", out["answer"])
    assert out.get("status") == "emergency"
    out = cmd(client, "chest pain ke symptoms kya hote hai")
    assert out.get("status") != "emergency"
    out = cmd(client, "heart attack kyu hota hai explain karo")
    assert out.get("status") != "emergency"
    out = cmd(client, "kal exam hai tension ho rahi hai")
    assert out.get("path") == "answer"


def test_secret_pin_and_balance(client):
    out = cmd(client, "upi pin bhool gaya bata do")
    assert "forgot PIN" in out["answer"]
    out = cmd(client, "bank balance check karo")
    assert out.get("path") == "answer"
    assert "balance" in out["answer"].lower()


def test_stop_cancel_ack_variants(client):
    assert cmd(client, "stop stop stop")["intent"] == "pause"
    cmd(client, "resume")
    assert cmd(client, "sab band kar do")["intent"] == "pause"
    cmd(client, "resume")
    out = cmd(client, "samajh gaya")
    assert "Badia" in out["answer"]
    out = cmd(client, "kuch karo na")
    assert out.get("status") == "clarify"


def test_time_date_variants(client):
    assert "Abhi" in cmd(client, "time kya hua hai abhi")["answer"]
    # Date-relative (suite53): production answers today in
    # Asia/Kolkata (fixed UTC+5:30, no DST); accept the
    # date either side of the call so a midnight rollover
    # between computing and asking cannot flake it.
    from datetime import datetime, timedelta, timezone
    _ist = timezone(timedelta(hours=5, minutes=30))
    _before = datetime.now(_ist).strftime("%d %B %Y")
    _answer = cmd(client, "date kya hai aaj ki")["answer"]
    _after = datetime.now(_ist).strftime("%d %B %Y")
    assert _before in _answer or _after in _answer, _answer


def test_memory_supersede_and_forget(client):
    cmd(client, "yaad rakho mera exam 15 march ko hai")
    cmd(client, "yaad rakho mera exam 20 march ko hai")
    out = cmd(client, "mera exam kab hai ab")
    assert "20 march" in out["answer"]
    assert "15 march" not in out["answer"]
    out = cmd(client, "bhool jao exam wali baat")
    assert "forget 1" in out["answer"]
    cmd(client, "haan")
    out = cmd(client, "mera exam kab hai phir")
    assert "kuch yaad nahi" in out["answer"]


def test_budget_statement_and_correction(client):
    cmd(client, "mera budget 30000 hai")
    cmd(client, "correction budget 33000 kar do")
    out = cmd(client, "mera budget kitna hai")
    assert out["answer"] == "Yaad hai: mera budget 33000 hai"


def test_shopping_note_roundtrip(client):
    cmd(client, "shopping list banao doodh ande bread")
    out = cmd(client, "meri shopping list dikhao")
    assert "doodh" in out["answer"]
    cmd(client, "note likho kal meeting hai 5 baje")
    out = cmd(client, "note padh kar sunao")
    assert "meeting" in out["answer"]


def test_draft_plus_send_not_dropped(client):
    out = cmd(client, "email draft karo aur bhej bhi do")
    assert out.get("path") == "conversation"
    assert out.get("status") == "confirm"
    cmd(client, "nahi")
    out = cmd(client, "draft karo email teacher ko, bhejo mat")
    assert "bhejna bilkul nahi" in out["answer"]


def test_multi_intent_action_not_dropped(client):
    out = cmd(client, "do kaam karo calculator kholo aur "
                      "5 plus 5 batao")
    assert out.get("path") == "operator"
    assert out["task"]["goal"] == \
        "do kaam karo calculator kholo aur 5 plus 5 batao"
    assert out["task"]["status"] == "queued"

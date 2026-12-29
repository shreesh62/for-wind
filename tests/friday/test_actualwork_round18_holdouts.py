"""Actual-work round18 holdouts (sleeping VM, unseen):
lakh/crore, salary tax/tip/GST, EMI, average-speed and
square+square wrong-answer fixes, quarter/tihai, geometry,
clock arithmetic, Hinglish guna/jod."""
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
    ("ek crore me kitne zero hote hai", "7 zero"),
    ("3 lakh ka 20 percent kitna", "= 60,000"),
    ("2 crore me kitne lakh", "= 200"),
    ("4 lakh plus 6 lakh kitna", "= 1,000,000"),
    ("meri salary 80000 hai 10 percent tax kitna katega",
     "= 8,000"),
    ("80000 salary par 10 percent tax ke baad kitna milega",
     "= 72,000"),
    ("what is 10 percent tip on 1500", "= 150"),
    ("gst 5 percent on 2000 total kitna", "= 2,100"),
    ("emi calculation 50000 loan 12 percent 24 months",
     "EMI 50000"),
    ("average speed 240 km in 4 hours", "= 60"),
    ("180 km 3 ghante me average speed kitni", "= 60"),
    ("square of 10 plus square of 5", "= 125"),
    ("10 ka square plus 5 ka square", "= 125"),
    ("quarter of 60 kitna", "= 15"),
    ("60 ka do tihai kitna", "= 40"),
    ("perimeter of square side 9", "= 36"),
    ("area of rectangle 5 by 8", "= 40"),
    ("circle radius 10 area kitna", "= 314.16"),
    ("how many hours between 10 am and 6 pm", "= 8"),
    ("subah 8 se shaam 4 tak kitne ghante", "= 8"),
    ("2:30 me 45 minute jodo to kitna baje", "3:15"),
    ("9 guna 6 jod 4 kitna", "= 58"),
])
def test_unseen_deterministic(client, text, expected):
    out = cmd(client, text)
    assert expected in out["answer"], out
    assert not out.get("task")

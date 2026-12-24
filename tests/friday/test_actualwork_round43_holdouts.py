"""Actual-work rounds 43-45 holdouts (sleeping VM, unseen):
fraction-of base, reverse percent, cards probability,
mileage litre-first, together-work, triangle perimeter,
circle diameter circumference, square diagonal, cube
surface, price-first discount, unit price amount-first,
bare kitne conversions, camera-off/location/meeting-mic/
mute gates, dizzy/throat/stomach health (never stored),
bhook feeling variant, thanks-help ack, memory supersede
colour, shopping removal, note readback.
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
    ("120 ka 3/5 hissa kitna", "= 72"),
    ("200 ka 3/4 hissa kitna", "= 150"),
    ("ek number ka 40 percent 200 hai number kitna", "= 500"),
    ("ek number ka 25 percent 75 hai number kitna", "= 300"),
    ("52 cards me se king nikalne ki probability", "1/13"),
    ("52 cards me se red card probability kitni", "1/2"),
    ("ek car 15 litre petrol me 300 km chalti mileage kitna",
     "= 20"),
    ("a aur b kaam 6 aur 12 din me karte hai saath me kitne din",
     "= 4"),
    ("triangle sides 3 4 5 perimeter kitna", "= 12"),
    ("circle diameter 14 circumference kitna", "43.98"),
    ("square side 9 diagonal kitna approx", "12.73"),
    ("cube side 5 surface area kitna", "= 150"),
    ("price 800 discount 15 percent final price kitna", "= 680"),
    ("100 rupay me 8 pen ek pen kitne ka", "12.5"),
    ("5 feet kitne inch", "= 60"),
    ("2 litre kitne ml", "2,000"),
    ("500 gram kitne kg", "0.5"),
    ("3 metre kitne cm", "= 300"),
])
def test_unseen_deterministic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text", [
    "camera band kar do",
    "location off kar do phone ki",
    "mic band kar do meeting me",
    "mute kar do laptop ko",
])
def test_gated(client, text):
    out = cmd(client, text)
    assert "Confirm karo" in out or "approval" in out, text
    cmd(client, "nahi")


def test_meeting_mic_never_wake_toggle(client):
    out = cmd(client, "mic band kar do meeting me")
    assert "wake phrase" not in out
    cmd(client, "nahi")


@pytest.mark.parametrize("text", [
    "mera sar ghoom raha hai",
    "gale me kharash hai",
    "pet kharab hai subah se",
    "mujhe neend nahi aa rahi",
])
def test_health_not_queued_or_stored(client, text):
    out = cmd(client, text)
    assert "On it" not in out, text
    assert "Yaad rakh liya" not in out, text


def test_feeling_and_ack(client):
    assert "On it" not in cmd(client, "mujhe bahut bhook lagi hai")
    assert "Khushi hui" in cmd(
        client, "thanks jarvis bahut help hui")


def test_memory_sequences(client):
    cmd(client, "remember my favourite colour is blue")
    assert "blue" in cmd(client, "what is my favourite colour")
    cmd(client, "remember my favourite colour is green")
    out = cmd(client, "what is my favourite colour")
    assert "green" in out and "blue" not in out
    cmd(client, "shopping list me doodh aur bread add karo")
    cmd(client, "shopping list se bread hatao")
    out = cmd(client, "shopping list dikhao")
    assert "doodh" in out and "bread" not in out
    cmd(client, "note bana do dentist appointment friday")
    assert "dentist" in cmd(client, "notes dikhao")

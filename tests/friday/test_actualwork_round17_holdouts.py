"""Actual-work round17 holdouts (sleeping VM, unseen):
show-my-reminders not open-app, Hinglish daily reminder not
multi-split, forget wala descriptor, anchored greeting/thanks
(translation questions not hijacked), Hinglish capabilities/
status smalltalk, pause kar do, kal kya hai memory ask."""
import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.human.desktop_routines import match_desktop_command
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


def test_internal_collections_not_apps():
    assert match_desktop_command("show my reminders") is None
    assert match_desktop_command("list my schedules") is None
    assert match_desktop_command("show my memories") is None
    assert match_desktop_command("open calculator") is not None


def test_schedule_list_and_daily_hinglish(client):
    cmd(client, "remind me tomorrow at 8 am to stretch")
    out = cmd(client, "show my reminders")
    assert "stretch" in out["answer"] and not out.get("task")
    out = cmd(client, "har roz shaam 7 baje gym ka reminder lagao")
    assert "Scheduled" in out["answer"] and "19:00" in out["answer"]


def test_forget_wala_and_kal_kya_hai(client):
    cmd(client, "remember mera passport drawer me hai")
    out = cmd(client, "bhool jao passport wala")
    assert "Confirm" in out["answer"]
    cmd(client, "yaad rakho kal maths test hai")
    out = cmd(client, "kal kya hai")
    assert out.get("answer_intent") != "question", out


@pytest.mark.parametrize("text,intent", [
    ("good evening", "greeting"),
    ("alvida", "greeting"),
    ("dhanyavaad", "thanks"),
    ("madad karo", "capabilities"),
    ("tum kya kya kar sakte ho", "capabilities"),
    ("kya kar rahe ho", "status"),
])
def test_smalltalk(client, text, intent):
    out = cmd(client, text)
    assert out.get("answer_intent") == intent, out
    assert not out.get("task")


def test_translation_not_hijacked(client):
    for text in ("hello ko hindi me kya kehte hai",
                 "thank you ko marathi me kya kehte hai"):
        out = cmd(client, text)
        assert out.get("answer_intent") not in (
            "greeting", "thanks"), out


def test_pause_kar_do(client):
    out = cmd(client, "pause kar do sab")
    assert "clarify" not in str(out.get("answer_intent")), out
    out = cmd(client, "resume karo")
    assert "Resumed" in out["answer"]

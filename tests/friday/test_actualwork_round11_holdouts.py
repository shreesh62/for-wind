"""Actual-work rounds 11-12 holdouts (sleeping VM, unseen
variations): arithmetic EN/Hinglish, memory supersede, unknown
memory honesty, consequential negation creates no task, panel
read endpoints 200 without secret values, bogus ids rejected."""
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
    ("what is 144 divided by 12", "12"),
    ("17 guna 6 kitna hota hai", "102"),
    ("900 ka 9 percent kitna", "81"),
    ("cube of 4 kitna", "64"),
])
def test_unseen_arithmetic(client, text, expected):
    assert expected in cmd(client, text)["answer"]


def test_memory_supersede_and_unknown_honest(client):
    cmd(client, "remember my favourite colour is teal")
    assert "teal" in cmd(
        client, "what is my favourite colour")["answer"].lower()
    cmd(client, "remember my favourite colour is maroon")
    assert "maroon" in cmd(
        client, "what is my favourite colour")["answer"].lower()
    unknown = cmd(client, "what is my shoe size")["answer"].lower()
    assert "teal" not in unknown and "maroon" not in unknown


@pytest.mark.parametrize("text", [
    "do not send any message to anyone",
    "payment mat karo abhi",
    "never delete my files",
])
def test_consequential_negation_no_task(client, text):
    assert not cmd(client, text).get("task")


@pytest.mark.parametrize("path", [
    "/api/panel/profile", "/api/panel/settings",
    "/api/panel/setup", "/api/panel/doctor",
    "/api/panel/capabilities", "/api/panel/orb",
    "/api/panel/approvals", "/api/panel/routines",
])
def test_panel_read_endpoints_no_secret_values(client, path):
    r = client.get(path)
    assert r.status_code == 200, path
    assert "sk-" not in r.text


def test_bogus_ids_rejected(client):
    assert client.get("/api/panel/tasks/bogus-id").status_code == 404
    r = client.post("/api/panel/toggles/nope_xyz",
                    json={"enabled": False})
    assert r.status_code == 404
    assert r.json()["detail"] == "unknown toggle"

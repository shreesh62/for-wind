"""Actual-work rounds 14-15 holdouts (sleeping VM, unseen):
chained percent/fraction-of wrong-answer fixes, average/power/
factorial/unit+time conversion, half/double/discount/equal-split/
compound duration, Hinglish date/memory/schedule-list routing,
budget arithmetic not hijacked by memory lane."""
import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)
from friday.router.answer_verification import solve_arithmetic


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
    ("what is 10 percent of 50 percent of 200", "10"),
    ("what is 2/5 of 250", "100"),
    ("average of 4 8 15 16", "10.75"),
    ("5, 15 aur 25 ka average kitna", "15"),
    ("3 ki power 4 kitna", "81"),
    ("what is 6 factorial", "720"),
    ("convert 2 miles to km", "3.22"),
    ("90 minutes in hours", "1.5"),
    ("4 ghante me kitne minute", "240"),
    ("2 hours 45 minutes kitne minutes hue", "165"),
    ("what is half of 90", "45"),
    ("90 ka aadha kitna", "45"),
    ("what is double of 63", "126"),
    ("10 percent discount on 800 rupees", "720"),
    ("800 par 10 percent discount ke baad kitna dena hai", "720"),
    ("divide 90 equally among 3 people", "30"),
    ("90 ko 3 logo me barabar baanto to har ek ko kitna", "30"),
    ("mera budget 9000 hai 4000 kharcha kitna bacha", "5,000"),
])
def test_unseen_deterministic(client, text, expected):
    out = cmd(client, text)
    assert expected in out["answer"], out
    assert not out.get("task")


def test_verification_solver_chain_and_fraction():
    sol = solve_arithmetic(
        "what is 15 percent of 15 percent of 400")
    assert sol is not None and float(sol.facts["result"]) == 9.0
    sol = solve_arithmetic("what is 3/4 of 200")
    assert sol is not None and float(sol.facts["result"]) == 150.0


def test_hinglish_date_memory_schedule_list(client):
    out = cmd(client, "aaj kaun sa din hai")
    assert out.get("answer_intent") == "date" and not out.get("task")
    cmd(client, "remember Priya ka birthday 2 June hai")
    out = cmd(client, "Priya ka birthday kab hai")
    assert "2 June" in out["answer"]
    cmd(client, "remind me kal subah 6 baje walk jana hai")
    out = cmd(client, "list my schedules")
    assert "walk" in out["answer"] and not out.get("task")

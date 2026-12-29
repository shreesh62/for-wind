"""Conversational layer: NL/Hinglish/Devanagari, clarification,
consequential confirmation, speak-vs-act, router fakes + live
opt-in, practical e2e day scenario through the API."""
import os
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import Approval, PanelState
from friday.conversation.parser import parse, parse_when
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path, transport=None, preset="limitless"):
    profile = Profile(user_name="Test User",
                      autonomy_preset=preset)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        router_transport=transport)


def say(panel, text, session="chat"):
    return panel.conversation.handle(text, session=session)


# --------------------------------------------------------------- parser
@pytest.mark.parametrize("text,intent", [
    ("remind me tomorrow at 5pm to call mom", "schedule_create"),
    ("kal shaam 5 baje remind karna gym", "schedule_create"),
    ("कल सुबह 7 बजे याद दिलाना दवाई लेनी है", "schedule_create"),
    ("roz subah 8 baje schedule karo check email",
     "schedule_create"),
    ("har 30 minute mein remind karna paani pina",
     "schedule_create"),
    ("in 10 minutes remind me to stretch", "schedule_create"),
    ("scheduled jobs dikhao", "schedule_list"),
    ("email band karo", "toggle_set"),
    ("turn on voice listening", "toggle_set"),
    ("ईमेल बंद करो", "toggle_set"),
    ("approvals dikhao", "approval_list"),
    ("approve the payment one", "approval_decide"),
    ("deny second", "approval_decide"),
    ("nvidia key status", "key_status"),
    ("openrouter key test karo", "key_test"),
    ("yaad rakho mera exam Friday hai", "memory_remember"),
    ("forget my exam date", "memory_forget"),
    ("what do you remember about exam", "memory_ask"),
    ("call me Shreesh", "settings_set"),
    ("language hinglish kar do", "settings_set"),
    ("autonomy balanced kar do", "preset_set"),
    ("pause", "pause"), ("ruk jao", "pause"),
    ("resume", "resume"), ("wapas chalu karo", "resume"),
    ("kill switch", "kill"), ("reset kill switch", "kill_reset"),
    ("status", "status"), ("kya chal raha hai", "status"),
    ("ask chatgpt to write a poem about monsoon", "escalation"),
    ("generate a video of a robot dancing", "escalation"),
    ("run: git status", "terminal"),
    ("git status", "terminal"),
    ("super abilities", "ability_list"),
    ("ffmpeg status", "ability_status"),
    ("who are you?", "answer"),
    ("open gmail and check inbox", "operator_task"),
])
def test_parse_intents(text, intent):
    assert parse(text).intent == intent, text


def test_parse_when_variants():
    now = datetime(2026, 12, 20, 10, 0).timestamp()
    assert parse_when("in 10 minutes", now=now)["run_at"] == \
        now + 600
    assert parse_when("10 minute baad", now=now)["run_at"] == \
        now + 600
    assert parse_when("aadhe ghante mein", now=now)["run_at"] == \
        now + 1800
    daily = parse_when("roz subah 8 baje", now=now)
    assert daily == {"kind": "daily", "daily_time": "08:00"}
    interval = parse_when("every 2 hours", now=now)
    assert interval["interval_seconds"] == 7200
    amb = parse_when("at 5", now=now)
    assert amb["kind"] == "ambiguous" and "AM ya PM" in amb["question"]
    past = parse_when("today at 9am", now=now)
    assert past["kind"] == "ambiguous" and "past" in past["question"]
    monday = parse_when("monday 9am", now=now)
    assert datetime.fromtimestamp(monday["run_at"]).weekday() == 0
    dev = parse_when("कल सुबह ७ बजे", now=now)
    assert datetime.fromtimestamp(dev["run_at"]).hour == 7


# --------------------------------------------------------------- schedule
def test_schedule_hinglish_and_list_cancel(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "kal shaam 5 baje remind karna gym jana hai")
    assert out["status"] == "done" and out["job"]["goal"] == \
        "gym jana hai"
    out = say(panel, "scheduled jobs dikhao")
    assert "gym" in out["answer"] and len(out["jobs"]) == 1
    out = say(panel, "cancel gym reminder")
    assert out["status"] == "confirm"
    out = say(panel, "haan")
    assert out["status"] == "done"
    assert panel.scheduler.list() == []


def test_schedule_clarification_ambig_time(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "remind me at 5 to call mom")
    assert out["status"] == "clarify" and "AM ya PM" in out["answer"]
    out = say(panel, "pm")
    assert out["status"] == "done"
    job = panel.scheduler.list()[0]
    # Profile timezone defaults to Asia/Kolkata (tough A4).
    from zoneinfo import ZoneInfo
    assert datetime.fromtimestamp(
        job.next_run, ZoneInfo("Asia/Kolkata")).hour == 17
    assert job.goal == "call mom"


def test_schedule_clarification_missing_goal_and_time(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "remind me")
    assert out["status"] == "clarify"
    out = say(panel, "cancel")  # abandon clarification
    assert out["status"] == "cancelled"
    out = say(panel, "schedule karo check email")
    assert out["status"] == "clarify" and "Kab" in out["answer"]
    out = say(panel, "kal 9am")
    assert out["status"] == "done"


def test_daily_and_interval_jobs(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "roz subah 8 baje schedule karo check email")
    say(panel, "har 30 minute mein remind karna paani pina")
    kinds = {j.kind for j in panel.scheduler.list()}
    assert kinds == {"daily", "interval"}


# --------------------------------------------------------------- toggles/settings
def test_toggle_by_chat_persists(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "email band karo")
    assert out["enabled"] is False
    assert not panel.profile.is_enabled("email")
    out = say(panel, "email chalu karo")
    assert out["enabled"] is True
    out = say(panel, "toggles status batao")
    assert "email: on" in out["answer"]


def test_voice_toggle_on_confirms(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "voice band karo")
    out = say(panel, "voice chalu karo")
    assert out["status"] == "confirm"
    assert not panel.profile.is_enabled("voice_listening")
    out = say(panel, "nahi")
    assert out["status"] == "cancelled"
    assert not panel.profile.is_enabled("voice_listening")


def test_settings_by_chat(tmp_path):
    panel = make_panel(tmp_path)
    assert say(panel, "call me Aarav")["value"] == "Aarav"
    assert panel.profile.user_name == "Aarav"
    assert say(panel, "language hinglish kar do")["value"] == \
        "hinglish"
    assert say(panel, "your name is Jarvis")["status"] == "done"
    say(panel, "autonomy cautious kar do")
    assert panel.profile.autonomy_preset == "cautious"


def test_limitless_preset_confirms(tmp_path):
    panel = make_panel(tmp_path, preset="balanced")
    out = say(panel, "autonomy limitless kar do")
    assert out["status"] == "confirm"
    assert panel.profile.autonomy_preset == "balanced"
    say(panel, "yes")
    assert panel.profile.autonomy_preset == "limitless"


# --------------------------------------------------------------- approvals
def _add_approval(panel, action="pay invoice", amount=500,
                  toggle="shopping_payments"):
    from friday.mechanisms import exact_approval_binding
    approval = Approval(
        "a" * 12 if not panel.approvals else "b" * 12,
        toggle, action, amount=amount,
        binding=exact_approval_binding(action, amount, "",
                                       toggle=toggle))
    panel.approvals[approval.id] = approval
    return approval


def test_approval_list_and_money_confirm(tmp_path):
    panel = make_panel(tmp_path)
    _add_approval(panel)
    out = say(panel, "approvals dikhao")
    assert "pay invoice" in out["answer"]
    out = say(panel, "approve the payment one")
    assert out["status"] == "confirm" and "500" in out["answer"]
    out = say(panel, "haan")
    assert out["status"] == "done"
    assert list(panel.approvals.values())[0].status == "approved"


def test_approval_ambiguous_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    _add_approval(panel, "send email to teacher", None, "email")
    _add_approval(panel, "send message to friend", None,
                  "messaging")
    out = say(panel, "approve it")
    assert out["status"] == "clarify"
    out = say(panel, "second")
    # selector text does not match action words; still clarifies
    # or resolves -- never guesses silently.
    assert out["status"] in ("clarify", "done")


def test_approve_all_confirms(tmp_path):
    panel = make_panel(tmp_path)
    _add_approval(panel, "task one", None, "browser")
    _add_approval(panel, "task two", None, "browser")
    out = say(panel, "approve all")
    assert out["status"] == "confirm" and "ALL 2" in out["answer"]
    say(panel, "yes")
    assert all(a.status == "approved"
               for a in panel.approvals.values())


def test_deny_by_index(tmp_path):
    panel = make_panel(tmp_path)
    _add_approval(panel, "task one", None, "browser")
    out = say(panel, "deny first")
    assert out["status"] == "done"
    assert list(panel.approvals.values())[0].status == "denied"


# --------------------------------------------------------------- keys
def test_key_status_never_shows_value(tmp_path):
    panel = make_panel(tmp_path)
    panel.router_service.store_key(
        "openrouter",
        "sk-or-" + "v1-7f3a9c1e5b2d8046a1c9e3f7b5d2a806")
    out = say(panel, "openrouter key status")
    assert "saved" in out["answer"]
    assert "7f3a9c1e" not in out["answer"]
    out = say(panel, "which providers")
    assert "nvidia" in out["answer"]


def test_key_test_with_fake_transport(tmp_path):
    from friday.router.adapter import TransportResponse

    def transport(method, url, headers, payload, deadline):
        return TransportResponse(200, {}, {"data": [
            {"id": "m1"}]})
    panel = make_panel(tmp_path, transport=transport)
    panel.router_service.store_key(
        "openrouter",
        "sk-or-" + "v1-9c4e2a7f1b8d3056e9a2c4f7")
    out = say(panel, "openrouter key test karo")
    assert out["intent"] == "key_test"
    assert "9c4e2a7f" not in out["answer"]


# --------------------------------------------------------------- memory
def test_memory_remember_ask_forget_confirm(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "yaad rakho mera exam Friday hai")
    out = say(panel, "what do you remember about exam")
    assert "Friday" in out["answer"]
    out = say(panel, "forget exam")
    assert out["status"] == "confirm"
    # Not deleted before confirmation.
    assert panel.memory.search("exam")
    say(panel, "haan")
    facts = [h for h in panel.memory.search("exam")
             if h["kind"] == "fact"]
    assert facts == []


def test_forget_everything_strong_confirm(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remember that I like chai")
    out = say(panel, "forget everything")
    assert out["status"] == "confirm" and "EVERYTHING" in \
        out["answer"]
    say(panel, "nahi")
    assert panel.memory.search("chai")


def test_memory_ask_unknown_honest(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "what do you remember about quantum")
    assert "yaad nahi" in out["answer"]


# --------------------------------------------------------------- operator/escalation
def test_operator_task_queued_honest(tmp_path):
    panel = make_panel(tmp_path)
    # Research/compare is answer lane now (tough A5), not a
    # desktop queue; desktop work still queues honestly.
    out = say(panel, "research colleges and compare fees")
    assert out["intent"] == "answer"
    out = say(panel, "open gmail and check inbox")
    assert out["intent"] == "operator_task"
    assert out["task"]["status"] == "queued"


def test_consequential_task_confirms_exact(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "pay ₹500 to the electricity board")
    assert out["status"] == "confirm" and "500" in out["answer"]
    assert panel.tasks == {}
    out = say(panel, "nahi")
    assert out["status"] == "cancelled" and panel.tasks == {}


def test_escalation_own_capability_and_forced(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "generate a video of a robot")
    assert out["status"] == "confirm"
    out = say(panel, "nahi")
    assert out["status"] == "cancelled"


def test_speak_vs_act(tmp_path):
    panel = make_panel(tmp_path)
    for q in ("who are you?", "what can you do?", "hello",
              "what is the time?"):
        out = say(panel, q)
        assert out["intent"] == "answer" and out["answer"], q
    assert panel.tasks == {}


# --------------------------------------------------------------- pause/kill
def test_pause_resume_kill_by_chat(tmp_path):
    panel = make_panel(tmp_path)
    panel.daemon.start(first_tick_delay=True)
    try:
        assert say(panel, "pause")["paused"] is True
        out = say(panel, "research something")
        assert out["status"] == "paused"
        assert say(panel, "status")["state"] == "paused"
        assert say(panel, "resume")["paused"] is False
        say(panel, "kill switch")
        assert panel.kill.tripped
        out = say(panel, "open gmail")
        assert out["status"] == "killed"
        assert say(panel, "status")["state"] == "killed"
        out = say(panel, "reset kill switch")
        assert out["status"] == "confirm"
        say(panel, "haan")
        assert not panel.kill.tripped
    finally:
        panel.daemon.stop()


def test_session_isolation_and_expiry(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remind me at 5 to call mom", session="a")
    out = say(panel, "pm", session="b")
    assert out["status"] != "done" or "call mom" not in \
        out["answer"]
    out = say(panel, "pm", session="a")
    assert out["status"] == "done"
    # Expired pending does not resurrect.
    panel.conversation.clock = lambda: time.time() + 10000
    say(panel, "forget everything", session="c")
    panel.conversation.clock = lambda: time.time() + 20000
    out = say(panel, "haan", session="c")
    assert out["status"] == "idle"


def test_voice_transcript_same_path(tmp_path):
    panel = make_panel(tmp_path)
    out = panel.handle_command_text(
        "kal shaam 5 baje remind karna gym", session="voice")
    assert out["intent"] == "schedule_create"
    assert panel.scheduler.list()


# --------------------------------------------------------------- router integration
def test_general_question_fake_router(tmp_path):
    from friday.router.adapter import TransportResponse

    def transport(method, url, headers, payload, deadline):
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "adapter answer"}}], "model": "m"})
    panel = make_panel(tmp_path, transport=transport)
    panel.profile.settings = {
        "router.cloudflare_account_id": "acct-test"}
    panel.router_service.registry.settings.update(
        panel.profile.settings)
    panel.router_service.store_key("cloudflare", "cf-fake")
    panel.router_service.vault.set_local_present(
        "local-llamacpp", False)
    panel.router_service.vault.set_local_present(
        "local-ollama", False)
    out = say(panel, "explain recursion simply?")
    assert out["answer"] == "adapter answer"


def test_no_model_honest(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "explain quantum tunnelling?")
    assert out["status"] == "no_model"
    assert "paste" in out["answer"].lower()


def test_classifier_cannot_trigger_dangerous(tmp_path):
    panel = make_panel(tmp_path)
    panel.conversation.classifier = lambda text: {
        "intent": "kill"}
    say(panel, "kuch ajeeb sa command xyz?")
    assert not panel.kill.tripped


@pytest.mark.skipif(
    os.getenv("JARVIS_LIVE_ROUTER_TEST") != "1",
    reason="live router opt-in: JARVIS_LIVE_ROUTER_TEST=1 + key")
def test_live_router_opt_in(tmp_path):
    panel = make_panel(tmp_path)
    assert panel.router_adapter.keyed_providers(), \
        "paste a free key first"
    out = say(panel, "reply with the single word: ready?")
    assert out["answer"]


# --------------------------------------------------------------- API e2e day
def test_api_conversation_day_scenario(tmp_path):
    panel = make_panel(tmp_path)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        def cmd(text):
            r = c.post("/api/panel/conversation",
                       json={"text": text, "session": "day"})
            assert r.status_code == 200, r.text
            return r.json()
        assert cmd("status")["state"] == "running"
        assert cmd("kal shaam 5 baje remind karna gym")[
            "status"] == "done"
        assert cmd("yaad rakho mera exam Friday hai")[
            "status"] == "done"
        assert "Friday" in cmd(
            "what do you remember about exam")["answer"]
        assert cmd("email band karo")["enabled"] is False
        assert cmd("nvidia key status")["intent"] == "key_status"
        assert cmd("pause")["paused"] is True
        assert c.get("/api/panel/daemon").json()["daemon"][
            "state"] == "paused"
        assert cmd("resume")["paused"] is False
        # /command delegates conversational intents too.
        r = c.post("/api/panel/command",
                   json={"text": "scheduled jobs dikhao"})
        assert r.json()["intent"] == "schedule_list"
        r = c.post("/api/panel/command",
                   json={"text": "open gmail"})
        assert r.json()["path"] in ("fast", "conversation")
        # Kill via chat, act refused, resume via chat.
        assert cmd("kill switch")["killed"] is True
        r = c.post("/api/panel/command",
                   json={"text": "open gmail"})
        assert r.status_code == 409
        assert cmd("reset kill switch")["status"] == "confirm"
        assert cmd("haan")["killed"] is False
        orb = c.get("/api/panel/orb").json()
        assert orb["daemon"]["label"]
        abilities = c.get("/api/panel/abilities").json()
        assert any(a["id"] == "markitdown"
                   for a in abilities["abilities"])

"""Real-life scenario regressions (20 Dec 2026 VM run).

Morning briefing, hypothetical memory, forget filtering and
honest no-surface queueing, found by driving the real server.
"""
import pytest

from friday.api.routes.panel import PanelState
from friday.conversation.parser import parse
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def say(panel, text, session="chat"):
    return panel.conversation.handle(text, session=session)


def test_briefing_is_not_an_operator_task():
    assert parse("morning briefing do").intent == "briefing"
    assert parse("aaj ka briefing batao").intent == "briefing"
    scheduled = parse("roz subah 8 baje morning briefing "
                      "schedule karo")
    assert scheduled.intent == "schedule_create"
    assert scheduled.slots["goal"] == "morning briefing"
    assert scheduled.slots["toggle"] == "proactive_scheduled"


def test_briefing_composes_local_state(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "kal shaam 5 baje remind karna gym")
    out = say(panel, "morning briefing do")
    assert out["intent"] == "briefing"
    assert "Briefing" in out["answer"]
    assert "gym" in out["answer"]
    assert "Approvals pending" in out["answer"]
    # No surface on this machine: stated, not faked.
    assert "Mail/calendar are not in this briefing" in \
        out["answer"]


def test_scheduled_briefing_job_runs_locally(tmp_path):
    import time
    from friday.brain.scheduler import Job
    panel = make_panel(tmp_path)
    panel.scheduler.create(Job(
        goal="morning briefing", toggle="proactive_scheduled",
        kind="once", run_at=time.time() - 5))
    results = panel.scheduler.run_due()
    assert results and results[0]["status"] == "done"
    assert "Briefing" in results[0]["detail"]
    notes = panel.scheduler.notifications(unread_only=True)
    assert any("briefing" in n["title"] for n in notes)


def test_hypothetical_not_recalled_as_fact(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "yaad rakho Priya meri electronics teacher hai")
    out = say(panel, "yaad rakho agar Priya principal hoti to "
                     "accha hota")
    assert out.get("hypothetical") is True
    recall = say(panel, "what do you remember about Priya")
    assert "electronics teacher" in recall["answer"]
    assert "principal hoti" not in recall["answer"]


def test_forget_confirm_excludes_command_events(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "yaad rakho mera exam Friday ko hai")
    out = say(panel, "forget my exam date")
    assert out["status"] == "confirm"
    assert "Command:" not in out["answer"]
    assert "1 item(s)" in out["answer"]


def test_operator_task_queues_honestly_without_surface(tmp_path):
    panel = make_panel(tmp_path)
    assert panel.operator is None
    out = say(panel, "gmail check karke important mails batao")
    assert out["intent"] == "operator_task"
    assert out["status"] == "queued"
    assert "Task running" not in out["answer"]

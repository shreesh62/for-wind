"""Overnight memory20 chaos holdouts (2026-12-25).

New shapes: correction-with-replacement split into a stored
negation plus a queued fragment; bare negation stored as the
new value; other-person facts answering self recall; Hinglish
attribute synonyms lost in ask relevance; explicit re-remember
after forget tombstoned forever in the brain tier; yearly
leap-day recurrence unanswerable; UTC-offset timezone tokens
left in the goal. Plus guards: DST gap/ambiguous, month-end
clamp, dedupe, missed honesty, proactive gate silence,
profile isolation, neighbour-person ranking.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

NOW = 1798000000.0


@pytest.fixture()
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def _facts(panel):
    return [i["text"] for i in
            panel.memory.list_items("fact", limit=50)]


# -- correction / negation ------------------------------------

def test_correction_with_replacement_not_split(panel):
    panel.conversation.handle("remember that my city is Pune")
    out = panel.conversation.handle(
        "remember that my city is not Pune, it is Mumbai")
    assert not out.get("multi"), out
    assert out["intent"] == "memory_remember", out
    assert _facts(panel) == ["my city is Mumbai"]
    ask = panel.conversation.handle("what is my city?")
    assert "Mumbai" in ask["answer"]
    assert "not Pune" not in ask["answer"]


def test_correction_hinglish_not_split(panel):
    panel.conversation.handle(
        "yaad rakho mera favourite rang neela hai")
    out = panel.conversation.handle(
        "yaad rakho mera favourite rang neela nahi, hara hai")
    assert not out.get("multi"), out
    assert _facts(panel) == ["mera favourite rang hara hai"]
    ask = panel.conversation.handle(
        "mera favourite rang kya hai?")
    assert "hara" in ask["answer"]
    assert "nahi" not in ask["answer"]


def test_correction_but_shape(panel):
    panel.conversation.handle(
        "remember that my favourite colour is green")
    out = panel.conversation.handle(
        "remember that my favourite colour is not green "
        "but blue")
    assert not out.get("multi"), out
    assert _facts(panel) == ["my favourite colour is blue"]


def test_bare_negation_retracts_not_stores(panel):
    panel.conversation.handle(
        "remember that my favourite colour is green")
    out = panel.conversation.handle(
        "remember that my favourite colour is not green")
    assert out["intent"] == "memory_remember", out
    assert _facts(panel) == []
    ask = panel.conversation.handle(
        "what is my favourite colour?")
    assert "green" not in ask["answer"]


def test_negation_adjective_fact_still_stored(panel):
    # No matching positive fact: "is not married" is itself
    # the fact, not a retraction of nothing.
    out = panel.conversation.handle(
        "remember that my sister is not married")
    assert out["intent"] == "memory_remember", out
    assert _facts(panel) == ["my sister is not married"]


def test_memory_compound_new_lane_still_splits(panel):
    out = panel.conversation.handle(
        "remember that my code word is mango and remind me "
        "tomorrow 9am to drink water")
    assert out.get("multi") is True, out
    assert len(panel.scheduler.list()) == 1
    assert "mango" in " ".join(_facts(panel))


# -- owner-scoped + synonym recall -----------------------------

def test_other_person_fact_not_self_recall(panel):
    panel.conversation.handle("remember that my city is Delhi")
    panel.conversation.handle(
        "remember that my sister city is Nagpur")
    ask = panel.conversation.handle("what is my city?")
    assert "Delhi" in ask["answer"]
    assert "Nagpur" not in ask["answer"]
    ask2 = panel.conversation.handle(
        "what is my sister city?")
    assert "Nagpur" in ask2["answer"]
    assert "Delhi" not in ask2["answer"]


def test_hinglish_attribute_synonym_recall(panel):
    panel.conversation.handle(
        "yaad rakho mera favourite rang neela hai")
    ask = panel.conversation.handle(
        "what is my favourite colour?")
    assert "neela" in ask["answer"], ask


def test_updated_twice_only_latest(panel):
    for city in ("Pune", "Mumbai", "Delhi"):
        panel.conversation.handle(
            f"remember that my city is {city}")
    assert _facts(panel) == ["my city is Delhi"]


# -- forget / re-remember --------------------------------------

def test_re_remember_after_forget_all_tiers(panel):
    panel.conversation.handle(
        "remember that my code word is mango")
    panel.conversation.handle(
        "remember that my pet name is Bruno")
    out = panel.conversation.handle("forget my code word")
    assert out["status"] == "confirm", out
    panel.conversation.handle("yes")
    # Scoped forget: the other fact survives.
    assert "Bruno" in panel.conversation.handle(
        "what is my pet name?")["answer"]
    out = panel.conversation.handle(
        "remember that my code word is mango")
    assert out["brain"]["status"] != "tombstoned", out
    assert "mango" in panel.conversation.handle(
        "what is my code word?")["answer"]
    brain = panel.memory_brain.recall("code word mango")
    assert any("mango" in i["text"] for i in brain["items"])


def test_tombstone_still_blocks_non_user_resurrection(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    brain = MemoryBrain(tmp_path / "brain")
    brain.remember("my code word is mango", source="user")
    brain.forget(contains="mango")
    for source in ("consolidation", "import", "assistant",
                   "inferred", "user"):
        # Even source="user" alone is not an un-forget: it is
        # remember()'s default, whoever called it.
        out = brain.remember("my code word is mango",
                             source=source)
        assert out["status"] == "tombstoned", (source, out)
    out = brain.remember("my code word is mango", source="user",
                         explicit=True)
    assert out["status"] == "active", out
    brain.close()


def test_secret_and_hypothetical_guards(panel):
    out = panel.conversation.handle(
        "remember that my wifi password is hunter2xyz")
    assert out["status"] == "refused", out
    assert _facts(panel) == []
    panel.conversation.handle(
        "remember that my favourite colour is green")
    panel.conversation.handle(
        "remember that maybe my favourite colour is purple")
    ask = panel.conversation.handle(
        "what is my favourite colour?")
    assert "green" in ask["answer"]
    assert "purple" not in ask["answer"]


def test_profile_isolation(tmp_path):
    from friday.brain.memory import ProfileMemory
    from friday.memory_brain.core import MemoryBrain
    a = ProfileMemory(tmp_path / "a")
    b = ProfileMemory(tmp_path / "b")
    a.add_fact("my city is Pune")
    assert b.search("city Pune") == []
    a.close(); b.close()
    ba = MemoryBrain(tmp_path / "ba")
    bb = MemoryBrain(tmp_path / "bb")
    ba.remember("my city is Pune", source="user")
    assert bb.recall("city Pune")["items"] == []
    ba.close(); bb.close()


def test_assistant_fact_contested_not_superseding(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    brain = MemoryBrain(tmp_path / "brain")
    brain.remember("user city is Pune", subject="user",
                   predicate="city", source="user")
    out = brain.remember("user city is Mumbai", subject="user",
                         predicate="city", source="assistant")
    assert out["status"] == "contested", out
    items = brain.recall("user city")["items"]
    assert items[0]["text"] == "user city is Pune"
    brain.close()


def test_neighbour_person_exact_first(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    brain = MemoryBrain(tmp_path / "brain")
    brain.remember("Rahul Sharma likes cricket",
                   person_id="rahul-sharma", source="user")
    brain.remember("Rahul Verma likes football",
                   person_id="rahul-verma", source="user")
    items = brain.recall("Rahul Sharma likes")["items"]
    assert items[0]["text"] == "Rahul Sharma likes cricket"
    brain.close()


# -- scheduler --------------------------------------------------

class _Gate:
    def __init__(self, mode):
        self.mode = mode

    def check(self, toggle, action):
        if self.mode == "deny":
            return SimpleNamespace(
                allowed=False, needs_approval=False,
                reason="off")
        if self.mode == "ask":
            return SimpleNamespace(
                allowed=False, needs_approval=True,
                reason="ask")
        return SimpleNamespace(
            allowed=True, needs_approval=False, reason="")


def _scheduler(tmp_path, mode="allow", ran=None):
    from friday.brain.scheduler import Scheduler
    return Scheduler(
        Path(tmp_path), _Gate(mode),
        runner=lambda j: (ran.append(j.goal) if ran is not None
                          else None) or {"status": "done"},
        clock=lambda: NOW)


def test_dst_gap_and_ambiguous_daily():
    from friday.brain.scheduler import _next_daily
    ny = ZoneInfo("America/New_York")
    now = datetime(2027, 3, 13, 12, tzinfo=ny).timestamp()
    got = datetime.fromtimestamp(
        _next_daily("02:30", now, "America/New_York"), ny)
    assert (got.day, got.hour, got.minute) == (14, 3, 0)
    now = datetime(2027, 11, 6, 12, tzinfo=ny).timestamp()
    ts = _next_daily("01:30", now, "America/New_York")
    got = datetime.fromtimestamp(ts, ny)
    assert (got.day, got.hour, got.fold) == (7, 1, 0)
    nxt = datetime.fromtimestamp(
        _next_daily("01:30", ts, "America/New_York"), ny)
    assert nxt.day == 8  # never twice in the repeated hour


def test_monthly_31_clamps_and_returns():
    from friday.brain.scheduler import _next_monthly
    kol = ZoneInfo("Asia/Kolkata")
    now = datetime(2027, 1, 31, 10, tzinfo=kol).timestamp()
    ts = _next_monthly(31, "09:00", now, "Asia/Kolkata")
    assert datetime.fromtimestamp(ts, kol).strftime(
        "%Y-%m-%d") == "2027-02-28"
    ts = _next_monthly(31, "09:00", ts, "Asia/Kolkata")
    assert datetime.fromtimestamp(ts, kol).strftime(
        "%Y-%m-%d") == "2027-03-31"


def test_yearly_leap_day_scheduler(tmp_path):
    from friday.brain.scheduler import Job, _next_yearly
    kol = ZoneInfo("Asia/Kolkata")
    now = datetime(2027, 12, 25, 10, tzinfo=kol).timestamp()
    ts = _next_yearly(2, 29, "09:00", now, "Asia/Kolkata")
    assert datetime.fromtimestamp(ts, kol).strftime(
        "%Y-%m-%d") == "2028-02-29"
    ts = _next_yearly(2, 29, "09:00", ts, "Asia/Kolkata")
    # Non-leap years clamp to Feb 28, never skip or Mar 1.
    assert datetime.fromtimestamp(ts, kol).strftime(
        "%Y-%m-%d") == "2029-02-28"
    ran = []
    sched = _scheduler(tmp_path, ran=ran)
    job = sched.create(Job(
        goal="celebrate leap day", kind="yearly", month=2,
        month_day=29, daily_time="09:00",
        tz_name="Asia/Kolkata"))
    assert job.next_run is not None
    assert sched.get(job.id).kind == "yearly"
    assert sched.get(job.id).month == 2
    sched.close()


def test_yearly_leap_day_via_conversation(panel):
    out = panel.conversation.handle(
        "remind me every year on 29 february at 9am to "
        "celebrate leap day")
    assert out["intent"] == "schedule_create", out
    assert out["status"] == "done", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].kind == "yearly"
    assert (jobs[0].month, jobs[0].month_day) == (2, 29)
    assert "celebrate" in jobs[0].goal
    assert "february" not in jobs[0].goal.lower()


def test_yearly_clarify_then_date_answer(panel):
    out = panel.conversation.handle(
        "remind me every year at 9am to celebrate leap day")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle("29 february 9am")
    assert out["status"] == "done", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].kind == "yearly"
    assert (jobs[0].month, jobs[0].month_day) == (2, 29)


def test_utc_offset_timezone_token(panel):
    from friday.brain.scheduler import _next_daily
    # Scheduler accepts offset spellings as fixed offsets.
    ts = _next_daily("09:00", NOW, "+05:30")
    assert datetime.fromtimestamp(
        ts, ZoneInfo("UTC")).hour == 3
    ts = _next_daily("09:00", NOW, "UTC-05:00")
    assert datetime.fromtimestamp(
        ts, ZoneInfo("UTC")).hour == 14
    out = panel.conversation.handle(
        "remind me tomorrow 9am +05:30 to call mom")
    assert out["status"] == "done", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].goal == "call mom", jobs[0].goal
    assert jobs[0].tz_name == "UTC+05:30"


def test_duplicate_job_dedupe_variants(tmp_path):
    from friday.brain.scheduler import Job
    sched = _scheduler(tmp_path)
    a = sched.create(Job(goal="Call  Mom", kind="daily",
                         daily_time="9:00"))
    b = sched.create(Job(goal="call mom.", kind="daily",
                         daily_time="09:00"))
    assert b.id == a.id and getattr(b, "duplicate", False)
    assert len(sched.list()) == 1
    sched.close()


def test_missed_job_honesty(tmp_path):
    from friday.brain.scheduler import Job
    ran = []
    sched = _scheduler(tmp_path / "skip", ran=ran)
    sched.create(Job(goal="old", kind="once",
                     run_at=NOW - 3 * 86400,
                     missed_policy="skip"))
    out = sched.run_due(NOW)
    assert out[0]["status"] == "skipped_missed"
    assert ran == []
    sched.close()
    sched = _scheduler(tmp_path / "once", ran=ran)
    sched.create(Job(goal="old", kind="interval",
                     interval_seconds=3600,
                     run_at=NOW - 10 * 3600))
    sched.run_due(NOW)
    assert ran == ["old"]  # catch up once, never burst
    sched.close()


@pytest.mark.parametrize("mode,status", [
    ("deny", "denied"), ("ask", "needs_approval")])
def test_proactive_gate_off_silent_and_capped(
        tmp_path, mode, status):
    from friday.brain.scheduler import Job
    ran = []
    sched = _scheduler(tmp_path, mode=mode, ran=ran)
    sched.create(Job(goal="call mom", kind="once",
                     run_at=NOW - 10))
    out = sched.run_due(NOW)
    assert out[0]["status"] == status
    assert ran == []  # never executes / sends externally
    # Repeated ticks inside backoff: no nudge spam.
    sched.run_due(NOW + 30)
    sched.run_due(NOW + 60)
    assert len(sched.notifications()) == 1
    sched.close()

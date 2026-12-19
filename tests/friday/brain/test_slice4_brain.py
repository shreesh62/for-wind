"""Slice 4: planner, scheduler, memory, agents (fakes, offline)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_friday_api
from friday.api.routes.panel import PanelState
from friday.brain import (
    AgentRuntime, FakeProvider, GoalPlanner, Job, PrivacyClass,
    PrivacyRouter, ProfileMemory, QuotaExceeded, QuotaLedger,
    Scheduler, classify_privacy,
)
from friday.human import RoutineStep, RoutineStore
from friday.models.router import ModelRouter
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileGate,
    ProfileStore,
)


def make_router(tmp_path, profile=None, personal="ok", public="ok"):
    profile = profile or Profile(user_name="Test User")
    router = ModelRouter()
    fake_personal = FakeProvider("local", personal)
    fake_public = FakeProvider("gemini", public)
    router.register_provider(fake_personal)
    router.register_provider(fake_public)
    ledger = QuotaLedger(tmp_path)
    return (PrivacyRouter(router, profile, ledger), ledger,
            fake_personal, fake_public)


# -- privacy + quota -------------------------------------------------------

def test_privacy_classification_safe_default():
    assert classify_privacy("check my gmail inbox") is PrivacyClass.PERSONAL
    assert classify_privacy("research black holes") is PrivacyClass.PUBLIC
    assert classify_privacy("do the thing") is PrivacyClass.PERSONAL


def test_privacy_router_routes_and_counts_quota(tmp_path):
    privacy, ledger, fake_personal, fake_public = make_router(tmp_path)
    asyncio.run(privacy.complete("my email summary",
                                 privacy=PrivacyClass.PERSONAL))
    asyncio.run(privacy.complete("research topic",
                                 privacy=PrivacyClass.PUBLIC))
    assert len(fake_personal.calls) == 1
    assert len(fake_public.calls) == 1
    assert ledger.used_today("local") == 1
    assert ledger.used_today("gemini") == 1


def test_quota_exceeded_is_honest(tmp_path):
    profile = Profile(user_name="T",
                      settings={"brain.personal_daily_quota": 1})
    privacy, *_ = make_router(tmp_path, profile)
    privacy.complete_sync("one", privacy=PrivacyClass.PERSONAL)
    with pytest.raises(QuotaExceeded):
        privacy.complete_sync("two", privacy=PrivacyClass.PERSONAL)


def test_unconfigured_provider_is_honest(tmp_path):
    profile = Profile(user_name="T",
                      settings={"brain.personal_provider": "nope"})
    privacy, *_ = make_router(tmp_path, profile)
    with pytest.raises(RuntimeError, match="not configured"):
        privacy.complete_sync("hi", privacy=PrivacyClass.PERSONAL)


# -- planner -----------------------------------------------------------------

def test_planner_fastpath_first_no_model(tmp_path):
    privacy, _, fake_personal, _ = make_router(tmp_path)
    planner = GoalPlanner(privacy_router=privacy)
    plan = planner.plan_sync("open gmail")
    assert plan.source == "fastpath"
    assert plan.toggle == "email"
    assert plan.steps[0].target == "https://mail.google.com"
    assert fake_personal.calls == []          # model never touched


def test_planner_routine_before_model(tmp_path):
    routines = RoutineStore(tmp_path)
    routines.record("file my taxes", "browser",
                    [RoutineStep("open", "https://example.in")])
    planner = GoalPlanner(routines=routines)
    plan = planner.plan_sync("file my taxes")
    assert plan.source == "routine"
    assert plan.steps[0].target == "https://example.in"


def test_planner_model_decomposition_validated(tmp_path):
    reply = ('{"rationale": "human way", "steps": ['
             '{"action": "open", "target": "https://example.com",'
             ' "expect": "Example"},'
             '{"action": "teleport", "target": "mars"},'
             '{"action": "click", "target": "More information",'
             ' "expect": "IANA"}]}')
    privacy, _, fake_personal, _ = make_router(tmp_path, personal=reply)
    planner = GoalPlanner(privacy_router=privacy)
    plan = planner.plan_sync("find the example domain info page")
    assert plan.source == "model"
    assert [s.action for s in plan.steps] == ["open", "click"]
    assert len(fake_personal.calls) == 1


def test_planner_no_model_honest(tmp_path):
    planner = GoalPlanner()
    plan = planner.plan_sync("plan my whole wedding")
    assert plan.needs_model is True
    assert plan.steps == []


def test_planner_heuristic_site_visit():
    planner = GoalPlanner()
    plan = planner.plan_sync("visit example.com and check it")
    assert plan.source == "heuristic"
    assert plan.steps[0].target == "https://example.com"
    # Fast path also treats a bare domain as a site, not an app.
    plan = planner.plan_sync("open example.com")
    assert plan.steps[0].target == "https://example.com"


# -- memory --------------------------------------------------------------------

def test_memory_crud_search_and_dedupe(tmp_path):
    mem = ProfileMemory(tmp_path)
    assert mem.add_fact("User lives in Thane", source="user")
    assert mem.add_fact("User lives in Thane") is None   # dedupe
    mem.add_event("Command: open gmail", kind="command")
    mem.set_preference("reply_style", "short and direct")
    hits = mem.search("Thane")
    assert hits and hits[0]["kind"] == "fact"
    assert mem.search("gmail")[0]["kind"] == "event"
    assert mem.get_preference("reply_style") == "short and direct"
    fact_id = mem.list_items("fact")[0]["id"]
    assert mem.update("fact", fact_id, "User lives in Mumbai")
    assert mem.search("Mumbai")
    assert mem.delete("fact", fact_id)
    assert not mem.search("Mumbai")
    assert mem.counts()["event"] == 1


def test_memory_devanagari_search(tmp_path):
    mem = ProfileMemory(tmp_path)
    mem.add_fact("मेरा नाम श्रेयस है और मैं ठाणे में रहता हूँ")
    mem.add_fact("आईला मराठी आवडते")
    assert mem.search("ठाणे")
    assert mem.search("मराठी")
    assert mem.search("श्रेयस")


def test_memory_consolidation_heuristic_and_llm(tmp_path):
    mem = ProfileMemory(tmp_path)
    mem.add_event("remember that the wifi router is in the hall")
    mem.add_event("my favourite colour is blue")
    result = mem.consolidate()
    assert result == {"events": 2, "facts": 1, "preferences": 1}
    assert mem.search("wifi router")
    assert mem.get_preference("favourite_colour") == "blue"
    assert mem.consolidate()["events"] == 0      # never twice

    mem.add_event("booked flight to Delhi on Friday")
    calls = []
    result = mem.consolidate(
        llm=lambda p: calls.append(p) or
        "FACT: Flight to Delhi on Friday\nPREF: seat=window")
    assert len(calls) == 1                        # one batched call
    assert result["facts"] == 1 and result["preferences"] == 1
    assert mem.get_preference("seat") == "window"


# -- scheduler -------------------------------------------------------------------

def make_scheduler(tmp_path, profile=None, runner=None, clock=None):
    profile = profile or Profile(user_name="T",
                                 autonomy_preset="limitless")
    return Scheduler(tmp_path, ProfileGate(profile), runner=runner,
                     clock=clock or time.time)


def test_scheduler_once_recurring_daily(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    sched = make_scheduler(
        tmp_path, runner=lambda job: ran.append(job.goal) or
        {"status": "done"}, clock=lambda: now[0])
    sched.create(Job(goal="open gmail", toggle="email", kind="once",
                     run_at=now[0] + 60))
    sched.create(Job(goal="check news", kind="interval",
                     interval_seconds=3600, run_at=now[0] + 60))
    daily = sched.create(Job(goal="morning brief", kind="daily",
                             daily_time="08:30"))
    assert daily.next_run > now[0]
    assert sched.run_due(now[0]) == []            # nothing due yet
    results = sched.run_due(now[0] + 61)
    assert {r["status"] for r in results} == {"done"}
    assert sorted(ran) == ["check news", "open gmail"]
    jobs = {j.goal: j for j in sched.list(include_done=True)}
    assert jobs["open gmail"].status == "done"
    assert jobs["check news"].next_run > now[0] + 61
    assert sched.notifications()


def test_scheduler_missed_skip_and_catchup(tmp_path):
    now = [1_700_000_000.0]
    ran = []
    sched = make_scheduler(
        tmp_path, runner=lambda job: ran.append(job.goal) or
        {"status": "done"}, clock=lambda: now[0])
    sched.create(Job(goal="old skip", kind="once",
                     run_at=now[0] - 7200, missed_policy="skip"))
    sched.create(Job(goal="old catchup", kind="once",
                     run_at=now[0] - 7200, missed_policy="run_once"))
    results = {r["goal"]: r["status"] for r in sched.run_due(now[0])}
    assert results["old skip"] == "skipped_missed"
    assert results["old catchup"] == "done"
    assert ran == ["old catchup"]                 # exactly once


def test_scheduler_toggle_governance(tmp_path):
    profile = Profile(user_name="T", autonomy_preset="limitless")
    profile.set_enabled("proactive_scheduled", False)
    sched = make_scheduler(tmp_path, profile,
                           runner=lambda job: {"status": "done"})
    sched.create(Job(goal="open gmail", toggle="email", kind="once",
                     run_at=time.time() - 1))
    results = sched.run_due()
    assert results[0]["status"] == "denied"
    assert sched.notifications()                  # user told, not forced


def test_scheduler_watch_file(tmp_path):
    watched = tmp_path / "notes.txt"
    watched.write_text("v1", encoding="utf-8")
    ran = []
    sched = make_scheduler(
        tmp_path, runner=lambda job: ran.append(job.goal) or
        {"status": "done"})
    sched.create(Job(goal="summarise notes", toggle="files",
                     kind="watch_file", watch_path=str(watched)))
    assert sched.run_due() == []                  # no change yet
    watched.write_text("v2 changed", encoding="utf-8")
    results = sched.run_due()
    assert results[0]["status"] == "done"
    assert results[0]["trigger"] == "file changed"
    assert sched.run_due() == []                  # not again


def test_scheduler_cancel_and_validation(tmp_path):
    sched = make_scheduler(tmp_path)
    job = sched.create(Job(goal="later", kind="once",
                           run_at=time.time() + 3600))
    assert sched.cancel(job.id)
    assert not sched.cancel(job.id)
    with pytest.raises(ValueError):
        sched.create(Job(goal="x", toggle="nope", kind="once",
                         run_at=1))
    with pytest.raises(ValueError):
        sched.create(Job(goal="x", kind="interval",
                         interval_seconds=10))


# -- agents -----------------------------------------------------------------------

def test_agent_runtime_checkpoint_resume(tmp_path):
    calls = {"plan": 0, "execute": 0, "curate": 0}

    async def planner(goal):
        calls["plan"] += 1
        return {"goal": goal, "steps": [{"action": "open"}]}

    async def executor(plan):
        calls["execute"] += 1
        if calls["execute"] == 1:
            raise RuntimeError("laptop slept")
        return {"ok": True,
                "steps": [{"ok": True, "evidence": "seen"}]}

    def curator(goal, state):
        calls["curate"] += 1

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor, curator=curator)
    first = asyncio.run(runtime.run_goal("open gmail"))
    assert first["status"] == "error"
    # Resume: plan stage is checkpointed, planner not re-run.
    resumed = asyncio.run(runtime.resume_incomplete())
    assert resumed == []                          # error != running
    second = asyncio.run(runtime.run_goal("open gmail",
                                          task_id=first["id"]))
    assert second["status"] == "done"
    assert second["verified"] is True
    assert calls == {"plan": 1, "execute": 2, "curate": 1}


def test_agent_research_parallel_gui_serialised(tmp_path):
    order = []

    async def planner(goal):
        return {"steps": []}

    async def executor(plan):
        order.append("gui-start")
        await asyncio.sleep(0.01)
        order.append("gui-end")
        return {"ok": True, "steps": []}

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor)

    async def scenario():
        async def researcher(q):
            await asyncio.sleep(0.01)
            return q.upper()
        results = await runtime.research_parallel(
            ["a", "b", "c"], researcher)
        assert results == ["A", "B", "C"]
        await asyncio.gather(runtime.run_goal("one"),
                             runtime.run_goal("two"))

    asyncio.run(scenario())
    # GUI sections never interleave.
    assert order == ["gui-start", "gui-end", "gui-start", "gui-end"]


# -- panel API ----------------------------------------------------------------------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    broker = CredentialBroker(profile, InMemoryBackend())
    panel = PanelState(profile=profile, store=store, broker=broker)
    app = create_friday_api(api_key="", panel=panel)
    with TestClient(app) as c:
        c.panel = panel  # type: ignore[attr-defined]
        yield c


def test_panel_brain_plan_and_quota(client):
    r = client.post("/api/panel/brain/plan",
                    json={"text": "open gmail"})
    assert r.status_code == 200
    assert r.json()["plan"]["source"] == "fastpath"
    r = client.post("/api/panel/brain/plan",
                    json={"text": "plan my whole wedding"})
    assert r.json()["plan"]["needs_model"] is True
    quota = client.get("/api/panel/brain/quota").json()["quota"]
    assert quota["personal"]["provider"] == "local"
    assert quota["public"]["daily_quota"] == 500


def test_panel_jobs_lifecycle(client):
    r = client.post("/api/panel/jobs", json={
        "goal": "open gmail", "toggle": "email", "kind": "once",
        "run_at": time.time() - 1})
    assert r.status_code == 200
    job_id = r.json()["job"]["id"]
    results = client.post("/api/panel/jobs/run-due").json()["results"]
    assert results and results[0]["status"] in ("queued", "done")
    notes = client.get("/api/panel/notifications").json()
    assert notes["notifications"]
    ref = notes["notifications"][0]["id"]
    assert client.post(
        f"/api/panel/notifications/{ref}/read").status_code == 200
    r = client.post("/api/panel/jobs", json={
        "goal": "later", "kind": "daily", "daily_time": "08:30"})
    daily_id = r.json()["job"]["id"]
    assert client.delete(
        f"/api/panel/jobs/{daily_id}").status_code == 200
    assert client.post("/api/panel/jobs", json={
        "goal": "x", "toggle": "nope"}).status_code == 422
    assert job_id


def test_panel_memory_viewer_crud(client):
    r = client.post("/api/panel/memory", json={
        "kind": "fact", "text": "User lives in Thane"})
    fact_id = r.json()["id"]
    assert fact_id
    found = client.get("/api/panel/memory",
                       params={"q": "Thane"}).json()
    assert found["results"]
    r = client.put(f"/api/panel/memory/fact/{fact_id}",
                   json={"text": "User lives in Mumbai"})
    assert r.status_code == 200
    assert client.get("/api/panel/memory",
                      params={"q": "Mumbai"}).json()["results"]
    assert client.delete(
        f"/api/panel/memory/fact/{fact_id}").status_code == 200
    assert not client.get("/api/panel/memory",
                          params={"q": "Mumbai"}).json()["results"]
    # Commands are remembered as episodic events.
    client.post("/api/panel/command", json={"text": "open gmail"})
    events = client.get("/api/panel/memory",
                        params={"kind": "event"}).json()["items"]
    assert any("open gmail" in e["text"] for e in events)

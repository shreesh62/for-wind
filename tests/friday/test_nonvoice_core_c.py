"""Stream C non-voice core regressions.

Outcome matrix, not presence: parser language/script/follow-up/
negation/ambiguity, answer prompt + privacy classification,
router ANSWER role + NVIDIA-primary + stream classification/
quarantine, breaker persistence, scheduler claim exactly-once,
daemon stale-state sync + cloud claim, escalator refresh,
memory-brain embedder/consent, agent resume/replan/parallel.
Fake transports only; no keys, no network.
"""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from friday.conversation.answers import (
    build_answer_prompt, is_identity_claim, is_personal_question)
from friday.conversation.parser import detect_language, parse
from friday.profile import CredentialBroker, InMemoryBackend, Profile
from friday.router import RouterService, TransportResponse
from friday.router.adapter import StreamError
from friday.router.providers import Role, Sensitivity
from friday.router.quota import HealthStore
from friday.router.routing import RouteRequest
from friday.self_awareness import decide

FAKE_KEY = "fake-test-key-1234567890"


# --------------------------------------------------------------- parser
@pytest.mark.parametrize("text,intent,lang", [
    ("why is the sky blue", "answer", "en"),
    ("aasmaan neela kyun hota hai", "answer", "hinglish"),
    ("आकाश नीला क्यों होता है", "answer", "hi-devanagari"),
    ("आकाश निळं का असतं", "answer", "mr-devanagari"),
    ("aakash nila ka asta", "answer", "mr-roman"),
    ("Mala ek joke sang", "answer", "mr-roman"),
    ("मुझे एक चुटकुला सुनाओ", "answer", "hi-devanagari"),
    ("tell me more about that", "answer", "en"),
    ("aur batao", "answer", "hinglish"),
    ("आणि सांग", "answer", "mr-devanagari"),
    ("aata kiti vajle", "answer", "mr-roman"),
    ("tu kon aahes", "answer", "mr-roman"),
    ("can you open chrome", "operator_task", "en"),
    ("kya tum chrome khol sakte ho", "operator_task", "hinglish"),
    ("can you use chrome", "toggle_status", "en"),
    ("should I buy this laptop", "answer", "en"),
    ("ye laptop lun kya", "answer", "hinglish"),
    ("open chrome", "operator_task", "en"),
    ("chrome mat kholo", "answer", "hinglish"),
    ("show me my files", "operator_task", "en"),
])
def test_parser_matrix(text, intent, lang):
    p = parse(text)
    assert p.intent == intent, (text, p)
    assert p.language == lang, (text, p.language)


def test_followup_and_ambiguous_consequential():
    assert parse("aur batao").slots.get("followup") is True
    # Maybe/shayad frames are inert (later rounds): a
    # hypothetical delete is never queued or gated work.
    for text in ("maybe delete it", "shayad file delete kar do"):
        p = parse(text)
        assert p.intent == "answer"
        assert p.needs == ["referent"]
        assert p.consequential is False


def test_remember_anywhere_and_language():
    p = parse("mera naam yaad rakho, main Aarav hun")
    assert p.intent == "memory_remember"
    assert p.slots == {"text": "mera naam main Aarav hun hai"}
    assert detect_language("प्रकाशसंश्लेषण म्हणजे काय") == \
        "mr-devanagari"


def test_self_awareness_question_not_task():
    assert decide("why is the sky blue?").mode == "answer"
    assert decide("aasmaan neela kyun hota hai").mode == "answer"
    assert decide("open chrome").mode == "act"
    assert decide("tu kon aahes").intent == "identity"


# --------------------------------------------------------------- answers
@pytest.mark.parametrize("text,personal", [
    ("how do I prepare for my exam", False),
    ("how do I write an email to my professor", False),
    ("mujhe ek joke sunao", False),
    ("मुझे एक चुटकुला सुनाओ", False),
    ("mala ek joke sang", False),
    ("mera exam kab hai", True),
    ("what is my deadline", True),
    ("माझी परीक्षा केव्हा आहे", True),
    ("why is the sky blue", False),
])
def test_personal_classification(text, personal):
    assert is_personal_question(text) is personal


def test_answer_prompt_language_brevity_detail():
    prompt, sens = build_answer_prompt(
        "आकाश निळं का असतं", language="mr-devanagari")
    assert sens == "public"
    assert "Marathi in Devanagari" in prompt
    assert "At most three" in prompt
    assert "उत्तर फक्त मराठीत दे" in prompt
    prompt, _ = build_answer_prompt(
        "explain photosynthesis in detail", language="en")
    assert "thorough" in prompt
    assert is_identity_claim("I am Nemotron, trained by NVIDIA") is True
    assert is_identity_claim("The sky is blue because...") is False


# --------------------------------------------------------------- router
class FakeTransport:
    def __init__(self, handler=None):
        self.calls = []
        self.handler = handler or self._default

    def _default(self, method, url, headers, payload, timeout):
        if method == "GET":
            return TransportResponse(200, {}, {"data": [
                {"id": "nvidia/nemotron-3.5-lightning-30b-a3b"},
                {"id": "nvidia/nemotron-3.5-lightning:free"},
                {"id": "google/gemma-4-26b-a4b-it:free"}]})
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "short answer"}}],
            "usage": {"prompt_tokens": 10,
                      "completion_tokens": 3}})

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append({"url": url, "payload": payload})
        return self.handler(method, url, headers, payload, timeout)


def make_service(tmp_path, transport=None, keys=("nvidia",)):
    profile = Profile(user_name="Test User")
    svc = RouterService(
        profile, CredentialBroker(profile, InMemoryBackend()),
        tmp_path, transport=transport or FakeTransport())
    for pid in keys:
        svc.store_key(pid, FAKE_KEY)
    return svc


def test_answer_role_budget_and_nvidia_primary(tmp_path):
    svc = make_service(tmp_path, keys=("nvidia", "openrouter"))
    decision = svc.router.route(RouteRequest(
        role=Role.ANSWER, sensitivity=Sensitivity.PUBLIC))
    assert decision.primary.provider == "nvidia"
    assert decision.deadline_s == 15.0
    result = svc.router.execute(
        RouteRequest(role=Role.ANSWER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "why is the sky blue"}])
    assert result.ok is True and result.provider == "nvidia"
    payload = svc.transport.calls[-1]["payload"]
    # ANSWER budget is 512: reasoning tokens ate a 320
    # cap whole and content came back null (live-verified).
    assert payload["max_tokens"] == 512
    assert payload["chat_template_kwargs"] == {
        "enable_thinking": False}
    # OpenRouter never called while NVIDIA serves.
    assert all("openrouter" not in c["url"]
               for c in svc.transport.calls)


def test_openrouter_only_route_state_honest(tmp_path):
    svc = make_service(tmp_path, keys=("openrouter",))
    state = svc.route_state()
    assert "data_collection=deny" in state["notice"]
    assert "NVIDIA" in state["notice"]


def test_stream_privacy_404_quarantined_and_fallback(tmp_path):
    svc = make_service(tmp_path, keys=("nvidia", "openrouter"))
    # Force openrouter primary via pin to exercise stream path.
    svc.lifecycle.pin(Role.ANSWER, "openrouter",
                      "google/gemma-4-26b-a4b-it:free")
    adapters = {}
    real_adapter = svc.vault.adapter

    def fake_adapter(pid):
        adapter = real_adapter(pid)
        if pid == "openrouter":
            def boom(*a, **k):
                raise StreamError(
                    "No endpoints found matching your data policy",
                    status=404)
                yield  # pragma: no cover
            adapter.chat_stream = boom
        else:
            adapter.chat_stream = lambda *a, **k: iter(
                ["Blue ", "sky."])
        adapters[pid] = adapter
        return adapter

    svc.vault.adapter = fake_adapter
    out = "".join(svc.router.execute_stream(
        RouteRequest(role=Role.ANSWER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "why is the sky blue"}]))
    assert out == "Blue sky."
    breaker = svc.health.breaker(
        "openrouter", "google/gemma-4-26b-a4b-it:free")
    assert breaker.disabled_reason == "not_served"
    # Failed stream attempt was ledgered (quota honesty).
    spec = svc.registry.get("openrouter")
    assert svc.ledger.used_today(spec) == 1
    # Next route avoids the quarantined model as primary.
    svc.lifecycle.chains[Role.ANSWER] = [
        e for e in svc.lifecycle.chains[Role.ANSWER]
        if not e.pinned]
    decision = svc.router.route(RouteRequest(
        role=Role.ANSWER, sensitivity=Sensitivity.PUBLIC))
    assert decision.primary.provider == "nvidia"


def test_stream_empty_falls_back(tmp_path):
    svc = make_service(tmp_path, keys=("nvidia", "openrouter"))
    svc.lifecycle.pin(Role.ANSWER, "openrouter",
                      "google/gemma-4-26b-a4b-it:free")
    real_adapter = svc.vault.adapter

    def fake_adapter(pid):
        adapter = real_adapter(pid)
        adapter.chat_stream = (
            (lambda *a, **k: iter([])) if pid == "openrouter"
            else (lambda *a, **k: iter(["answer"])))
        return adapter

    svc.vault.adapter = fake_adapter
    out = "".join(svc.router.execute_stream(
        RouteRequest(role=Role.ANSWER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "q"}]))
    assert out == "answer"


def test_breaker_persistence_across_restart(tmp_path):
    path = tmp_path / "router-health.json"
    store = HealthStore(state_path=path)
    store.observe("openrouter", "m:free", ok=False, latency_s=0.5,
                  error_kind="privacy_policy_unavailable")
    fresh = HealthStore(state_path=path)
    allowed, why = fresh.breaker("openrouter", "m:free").peek()
    assert allowed is False and why == "not_served"
    # Corrupt state file never bricks routing.
    path.write_text("{nope", encoding="utf-8")
    assert HealthStore(state_path=path).breaker(
        "openrouter", "m:free").peek()[0]


def test_vault_test_privacy_detail_and_quota_skip(tmp_path):
    def handler(method, url, headers, payload, timeout):
        if method == "GET":
            return TransportResponse(200, {}, {"data": [
                {"id": "nvidia/nemotron-3.5-lightning:free"},
                {"id": "google/gemma-4-26b-a4b-it:free"}]})
        return TransportResponse(404, {}, {"error": {"message":
            "No endpoints found matching your data policy"}})

    svc = make_service(tmp_path, FakeTransport(handler),
                       keys=("openrouter",))
    status = svc.test_key("openrouter")
    assert status["state"] == "red"
    assert "data_collection=deny" in status["detail"]


# --------------------------------------------------------------- scheduler
def test_scheduler_claim_exactly_once_two_instances(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import ProfileGate
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    gate = ProfileGate(profile)
    runs = []
    lock = threading.Lock()

    def runner(job):
        with lock:
            runs.append(job.id)
        time.sleep(0.05)
        return {"status": "done"}

    a = Scheduler(tmp_path, gate, runner=runner)
    b = Scheduler(tmp_path, gate, runner=runner)
    job = a.create(Job(goal="ping", kind="once",
                       run_at=time.time() - 1))
    threads = [threading.Thread(target=s.run_due)
               for s in (a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert runs == [job.id]


def test_scheduler_killed_outcome_retries_not_advances(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import ProfileGate
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    sched = Scheduler(tmp_path, ProfileGate(profile),
                      runner=lambda job: {"status": "killed"})
    job = sched.create(Job(goal="ping", kind="once",
                           run_at=time.time() - 1))
    out = sched.run_due()
    assert out[0]["status"] == "killed"
    again = sched.get(job.id)
    assert again.status == "active"
    assert isinstance(again.retry_after, float)
    assert again.retry_after > 0


# --------------------------------------------------------------- daemon bits
def test_escalator_refresh_own():
    from friday.escalation import Escalator, OwnCapabilities
    state = {"keyed": False}
    esc = Escalator(
        adapter=None, own=OwnCapabilities(cloud_available=False),
        capabilities_provider=lambda: OwnCapabilities(
            reasoning_score=80 if state["keyed"] else 65,
            cloud_available=state["keyed"]))
    assert esc.refresh_own().cloud_available is False
    state["keyed"] = True
    assert esc.refresh_own().cloud_available is True
    assert esc.status_view()["own"]["cloud_available"] is True


def test_memory_brain_consent_sync_and_embedder_migration(tmp_path):
    from friday.memory_brain import MemoryBrain
    brain = MemoryBrain(tmp_path, consent={"instagram": False})
    changed = brain.sync_consent({"memory.domain_instagram": True})
    assert changed == ["instagram"]
    assert brain.consent["instagram"] is True

    class FakeEmbedder:
        name = "fake-local-embed"

        def embed(self, text):
            return [1.0, 0.0, 0.0]

    brain.remember("the cat sat", domain="personal")
    brain.attach_embedder(FakeEmbedder())
    # Old hashing vectors are not compared in the new space,
    # lexical recall still works, migration is bounded.
    assert len(brain.recall("cat")["items"]) == 1
    out = brain.reembed_batch(limit=10)
    assert out["reembedded"] == 1
    assert brain.status_view()["embedder"] == "fake-local-embed"


def test_agent_resume_stranded_and_replan(tmp_path):
    from friday.brain.agents import AgentRuntime

    async def planner(goal):
        return {"goal": goal, "steps": []}

    calls = {"n": 0}

    async def executor(plan):
        calls["n"] += 1
        return {"ok": calls["n"] > 1, "steps": []}

    async def replanner(goal, plan, result):
        return {"goal": goal, "steps": [], "replanned": True}

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor,
                           replanner=replanner)
    out = asyncio.run(runtime.run_goal("do thing"))
    assert out["status"] == "done" and calls["n"] == 2
    # Stranded: created but no stage checkpoint -> not re-run.
    ref = runtime.store.create("interrupted goal")
    results = asyncio.run(runtime.resume_incomplete())
    stranded = [r for r in results if r["id"] == ref]
    assert len(stranded) == 1
    assert stranded[0]["status"] == "stranded"


def test_research_parallel_bounded(tmp_path):
    from friday.brain.agents import AgentRuntime

    async def planner(goal):
        return {}

    async def executor(plan):
        return {"ok": True}

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor)
    active = {"now": 0, "peak": 0}

    async def researcher(q):
        active["now"] += 1
        active["peak"] = max(active["peak"], active["now"])
        await asyncio.sleep(0.02)
        active["now"] -= 1
        return q

    out = asyncio.run(runtime.research_parallel(
        [str(i) for i in range(10)], researcher, max_parallel=3))
    assert out == [str(i) for i in range(10)]
    assert active["peak"] == 3

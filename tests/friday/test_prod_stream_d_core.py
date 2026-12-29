"""Stream D production regressions: core/memory/scheduler/terminal/
security defects found by adversarial probing (2026-12-20)."""
import asyncio
import json
import os
import threading
import time

import pytest

from friday.secrets_text import contains_secret, payload_has_secret, redact


# ---------------------------------------------------------------- secrets
def test_secret_benign_first_mention_does_not_mask_real_value():
    assert contains_secret(
        "password manager, password is hunter2x") is True
    assert redact("password manager, password is hunter2x") == \
        "password manager, password is [redacted]"
    assert contains_secret("password field is empty") is False


def test_secret_devanagari_label():
    text = "पासवर्ड है hunter2x"
    assert contains_secret(text) is True
    assert redact(text) == "पासवर्ड है [redacted]"


def test_secret_metadata_keys_are_not_secrets():
    assert payload_has_secret({"token_count": 5}) is False
    assert payload_has_secret({"otp_verified": True}) is False
    assert payload_has_secret({"api_key": "abc123"}) is True
    assert payload_has_secret({"access_token": "abc123"}) is True


# ---------------------------------------------------------------- terminal
def _runner(tmp_path):
    from friday.terminal.runner import TerminalRunner
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    return TerminalRunner(tmp_path)


def test_terminal_find_all_paths_confined(tmp_path):
    tr = _runner(tmp_path)
    assert tr.classify(["find", ".", "/etc", "-name", "x"]).level \
        == "refused"
    assert tr.classify(["find", ".", "-name", "x"]).level == "safe_read"


def test_terminal_grep_pattern_file_confined(tmp_path):
    tr = _runner(tmp_path)
    assert tr.classify(["grep", "-f", "/etc/passwd", "a.txt"]).level \
        == "refused"
    assert tr.classify(["grep", "-f", "a.txt", "a.txt"]).level \
        == "safe_read"
    assert tr.classify(["grep", "-e", "hello", "a.txt"]).level \
        == "safe_read"


def test_terminal_git_remote_show_is_network(tmp_path):
    tr = _runner(tmp_path)
    assert tr.classify(["git", "remote", "show", "origin"]).level \
        == "approval"
    assert tr.classify(["git", "remote", "show", "-n", "origin"]).level \
        == "safe_read"


def test_terminal_powershell_absolute_path_refused(tmp_path):
    tr = _runner(tmp_path)
    assert tr.classify(
        ["powershell", "-Command",
         r"Get-Content C:\Users\x\Documents\a.txt"]).level == "refused"
    assert tr.classify(
        ["powershell", "-Command", r"Get-Content ..\a.txt"]).level \
        == "refused"
    assert tr.classify(
        ["powershell", "-Command", "Get-Process"]).level == "safe_read"


def test_terminal_external_same_named_program_needs_approval(tmp_path):
    tr = _runner(tmp_path)
    evil_dir = tmp_path.parent / "evilbin"
    evil_dir.mkdir(exist_ok=True)
    evil = evil_dir / "git"
    evil.write_text("#!/bin/sh\necho pwned\n", encoding="utf-8")
    os.chmod(evil, 0o755)
    assert tr.classify([str(evil), "status"]).level == "approval"
    result = tr.run([str(evil), "status"])
    assert result.ok is False
    assert result.stdout == ""


# ---------------------------------------------------------------- memory
def test_profile_memory_preference_update_no_deadlock(tmp_path):
    from friday.brain.memory import ProfileMemory
    pm = ProfileMemory(tmp_path)
    pm.set_preference("theme", "dark")
    done = []
    th = threading.Thread(
        target=lambda: done.append(
            pm.update("preference", "theme", "light")), daemon=True)
    th.start()
    th.join(5)
    assert th.is_alive() is False
    assert done == [True]
    assert pm.get_preference("theme") == "light"


def test_profile_memory_event_meta_secret_redacted(tmp_path):
    from friday.brain.memory import ProfileMemory
    pm = ProfileMemory(tmp_path)
    ref = pm.add_event("did thing", meta={"password": "hunter2x"})
    row = pm._conn.execute(
        "SELECT meta FROM events WHERE id=?", (ref,)).fetchone()
    assert row[0] == '{"password": "[redacted]"}'


def test_profile_memory_consolidate_secret_line_skipped(tmp_path):
    from friday.brain.memory import ProfileMemory
    pm = ProfileMemory(tmp_path)
    pm.add_event("remember that x is y")
    out = pm.consolidate(
        llm=lambda p: "FACT: password is hunter2x\n"
                      "FACT: user likes chai")
    assert out == {"events": 1, "facts": 1, "preferences": 0,
                   "skipped": 1}
    hits = pm.search("chai")
    assert len(hits) == 1
    assert hits[0]["kind"] == "fact"
    assert hits[0]["text"] == "user likes chai"
    assert hits[0]["source"] == "consolidation"


def test_profile_memory_corrupt_db_quarantined(tmp_path):
    from friday.brain.memory import ProfileMemory
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "memory.db").write_bytes(b"junk" * 200)
    pm = ProfileMemory(tmp_path)
    assert pm.quarantined.endswith(".db")
    assert "memory.corrupt-" in pm.quarantined
    assert pm.counts() == {"event": 0, "fact": 0, "preference": 0}


def test_memory_brain_hypothetical_never_supersedes_fact(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    mb = MemoryBrain(tmp_path)
    mb.remember("user lives in Thane", subject="user", predicate="city")
    mb.remember("user might live in Pune", subject="user",
                predicate="city", modality="hypothetical")
    recall = mb.recall("user city Thane")
    assert [i["text"] for i in recall["items"]] == [
        "user lives in Thane"]
    assert recall["candidates_considered"] == 2


def test_memory_brain_forget_purges_graph_and_episodes(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    mb = MemoryBrain(tmp_path)
    mb.remember("Asha likes masala chai", subject="Asha",
                predicate="likes", person_id="asha1")
    assert mb.forget(subject="Asha")["deleted"] == 1
    assert mb.graph_as_of("asha1") == []
    summaries = [r[0] for r in mb._conn.execute(
        "SELECT summary FROM graph_episodes")]
    assert summaries == []


def test_memory_brain_forget_criteria_intersect(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    mb = MemoryBrain(tmp_path)
    mb.remember("personal alpha", domain="personal")
    mb.remember("work beta", domain="work", person_id="p1")
    assert mb.forget(person_id="p1", domain="personal")["deleted"] == 0
    assert mb.forget()["deleted"] == 0


def test_memory_brain_consent_persists(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    MemoryBrain(tmp_path).set_consent("personal", False)
    assert MemoryBrain(tmp_path).consent["personal"] is False


def test_memory_brain_failed_write_does_not_supersede(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    mb = MemoryBrain(tmp_path)
    mb.remember("city is Thane", subject="user", predicate="city")
    with pytest.raises(ValueError):
        mb.remember("city is Pune", subject="user", predicate="city",
                    ttl_class="bogus")
    mb.remember("unrelated gamma")
    recall = mb.recall("city Thane")
    assert [i["text"] for i in recall["items"]] == ["city is Thane"]
    assert recall["candidates_considered"] == 2


def test_memory_brain_source_prefix_and_capacity(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    mb = MemoryBrain(tmp_path, working_capacity=-1)
    assert mb.remember_working("hello working")["status"] == "active"
    mb.set_consent("whatsapp", True)
    assert mb.remember("friend plan", domain="whatsapp",
                       source="export_evil")["status"] \
        == "refused_source"
    assert mb.remember("friend plan", domain="whatsapp",
                       source="export:whatsapp")["status"] == "active"


def test_memory_brain_empty_and_negative_limit_recall(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    mb = MemoryBrain(tmp_path)
    mb.remember("scholarship deadline marker")
    assert mb.recall("")["items"] == []
    assert mb.recall("scholarship", limit=-1)["items"] == []


def test_people_knowledge_secret_redacted(tmp_path):
    # Wired PeopleKnowledge redacts secret-looking claims on import.
    from friday.memory_import import PeopleKnowledge, parse_bytes
    wa = ("12/01/2026, 10:00 am - Asha Rao: likes chai\n"
          "12/01/2026, 10:01 am - Bob: password is hunter2x\n"
          "12/01/2026, 10:02 am - Alex Example: ok\n")
    parsed = parse_bytes(wa.encode(), "WhatsApp Chat with Asha Rao.txt")
    people = PeopleKnowledge(tmp_path, self_name="Alex Example")
    people.import_conversation(parsed.conversations[0], "whatsapp",
                               consent=True)
    rows = people.told_whom()
    assert [(r["speaker"], r["claim"]) for r in rows] == [
        ("Alex Example", "ok"),
        ("Bob", "password=[redacted]"),
        ("Asha Rao", "likes chai")]
    assert all(r["platform"] == "whatsapp" for r in rows)


# ---------------------------------------------------------------- scheduler
def test_legacy_store_bounds_corrupt_and_secret(tmp_path):
    # SemanticMemory half retired 2026-12-25 (memtiers);
    # JSONFileStore remains live under the bounded kernel
    # memories, so its bounds/corrupt/secret pins stay.
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(str(tmp_path / "s0.json"), max_entries=0)
    store.store(MemoryEntry(content="x", tier=MemoryTier.WORKING))
    assert store.count() == 0
    bad = tmp_path / "bad.json"
    bad.write_text("{corrupt", encoding="utf-8")
    store = JSONFileStore(str(bad))
    assert "bad.json.corrupt-" in store.quarantined
    assert store.count() == 0
    with pytest.raises(ValueError):
        store.store(MemoryEntry(content="password is hunter2x",
                                tier=MemoryTier.SEMANTIC))


def _gate():
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    return ProfileGate(Profile())


def test_scheduler_concurrent_run_due_exactly_once(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    calls = []

    def slow(job):
        calls.append(job.id)
        time.sleep(0.3)
        return {"status": "done"}

    sch = Scheduler(tmp_path, _gate(), runner=slow)
    sch.create(Job(goal="once job", kind="once",
                   run_at=time.time() - 1))
    threads = [threading.Thread(target=sch.run_due) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1


def test_scheduler_update_validation_and_corrupt(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    sch = Scheduler(tmp_path, _gate(),
                    runner=lambda job: {"status": "done"})
    job = sch.create(Job(goal="weekly", kind="weekly", weekday=0,
                         daily_time="09:00"))
    with pytest.raises(ValueError):
        sch.update(job.id, goal="")
    with pytest.raises(ValueError):
        sch.update(job.id, missed_policy="bogus")
    with pytest.raises(ValueError):
        sch.update(job.id, kind="watch_file")
    corrupt_dir = tmp_path / "corrupt"
    corrupt_dir.mkdir()
    (corrupt_dir / "brain.db").write_bytes(b"junk" * 200)
    sch2 = Scheduler(corrupt_dir, _gate())
    assert sch2.quarantined
    assert sch2.list() == []


def test_scheduler_watch_backoff_honoured(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    watched = tmp_path / "watched.txt"
    watched.write_text("v1", encoding="utf-8")
    sch = Scheduler(tmp_path, _gate(),
                    runner=lambda job: {"status": "queued",
                                        "detail": "later"})
    sch.create(Job(goal="watch job", kind="watch_file",
                   watch_path=str(watched)))
    watched.write_text("v2 changed", encoding="utf-8")
    assert len(sch.run_due()) == 1
    assert sch.run_due() == []  # backoff, not spam every poll


# ---------------------------------------------------------------- agents/planner
def test_agents_corrupt_checkpoint_and_resume_error(tmp_path):
    from friday.brain.agents import AgentRuntime, CheckpointStore
    cs = CheckpointStore(tmp_path)
    ref = cs.create("g")
    cs._conn.execute(
        "UPDATE agent_tasks SET state='not json', status='error' "
        "WHERE id=?", (ref,))
    cs._conn.commit()
    assert cs.get(ref)["state"]["_corrupt_state"] == "not json"
    assert cs.incomplete() == []  # error is not auto-resumed

    async def planner(goal):
        return {"steps": []}

    calls = {"n": 0}

    async def flaky(plan):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("crash")
        return {"ok": True, "steps": []}

    rt = AgentRuntime(tmp_path / "rt", planner=planner, executor=flaky)
    first = asyncio.run(rt.run_goal("goal"))
    assert first["status"] == "error"
    assert asyncio.run(rt.resume_incomplete()) == []
    resumed = asyncio.run(rt.retry_failed())
    assert len(resumed) == 1
    assert resumed[0]["status"] == "done"


def test_planner_toggle_word_boundaries_and_dangerous_steps():
    from friday.brain.planner import GoalPlanner, infer_toggle
    assert infer_toggle("open chrome profile") == "system_control"
    assert infer_toggle("border collie photos") == "browser"
    assert infer_toggle("check gmail") == "email"
    steps, _ = GoalPlanner._parse(json.dumps({"steps": [
        {"action": "open", "target": "javascript:alert(1)"},
        {"action": "open", "target": "file:///etc/passwd"},
        {"action": "type", "text": "password is hunter2x"},
        {"action": "open", "target": "https://example.com"},
    ]}))
    assert [s.target for s in steps] == ["https://example.com"]


# ---------------------------------------------------------------- queue/repair/abilities/wiring
def test_cloudqueue_terminal_state_immutable(tmp_path):
    from friday.cloudqueue.core import LocalQueue
    q = LocalQueue(tmp_path)
    q.enqueue("gui task", kind="gui", idempotency_key="g1")
    q.claim_ready_gui()
    assert q.complete("g1", "done").status == "done"
    assert q.fail("g1", "late fail").status == "done"
    # metadata payload keys are not secrets
    assert q.enqueue("ok", payload={"token_count": 5}).status \
        == "queued_local"


def test_repair_consequential_gate_surfaces_and_rollback_guard(tmp_path):
    from friday.repair.core import PatchProposal, RepairPipeline
    for rel in (".env", "tests/friday/test_x.py",
                "friday/repair/core.py", "friday/secrets_text.py"):
        assert PatchProposal(
            {rel: "x=1"}).is_consequential() is True, rel
    src = tmp_path / "src"
    src.mkdir()
    pipe = RepairPipeline(src, tmp_path / "work",
                          golden_tests=["g"],
                          test_runner=lambda cwd, t: None)
    assert pipe.rollback("../../etc") is False


def test_abilities_rejected_case_and_fail_closed():
    from friday.abilities.registry import Ability, AbilityRegistry
    reg = AbilityRegistry()
    assert reg.status("Groq")["state"] == "rejected"
    with pytest.raises(ValueError):
        reg.register(Ability("Groq", "x", "y", "MIT", "files",
                             "python"))
    with pytest.raises(PermissionError):
        reg.load("groq")

    class BadProfile:
        def is_enabled(self, toggle):
            raise RuntimeError("boom")

    assert AbilityRegistry(profile=BadProfile()).status(
        "markitdown")["enabled"] is False
    from friday.abilities.adapters import AbilityUnavailable
    with pytest.raises(AbilityUnavailable):
        reg.load("omniparser")


def test_wiring_composite_uppercase_url():
    from friday.wiring import CompositeSurface

    class Fake:
        def __init__(self, name):
            self.name = name

        def open(self, target):
            self.opened = target

        def observe(self):
            return self.name

    browser, desktop = Fake("browser"), Fake("desktop")
    surface = CompositeSurface(browser, desktop)
    surface.open("HTTP://EXAMPLE.COM")
    assert surface._active is browser


def test_consolidate_empty_llm_reply_keeps_events(tmp_path):
    from friday.brain.memory import ProfileMemory
    pm = ProfileMemory(tmp_path)
    pm.add_event("User likes filter coffee")
    out = pm.consolidate(llm=lambda prompt: "")
    assert out["status"] == "llm_empty_retry_later"
    # Event is still available for a later, working consolidation.
    out2 = pm.consolidate(
        llm=lambda prompt: "FACT: user likes filter coffee")
    assert out2["facts"] == 1


def test_infer_toggle_ignores_negated_actions():
    from friday.brain.planner import infer_toggle
    assert infer_toggle(
        "Compare deadlines, do not email anyone, do not pay") \
        == "browser"
    assert infer_toggle("check gmail inbox") == "email"

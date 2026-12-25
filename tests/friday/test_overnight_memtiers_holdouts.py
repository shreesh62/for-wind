"""Memory-tiers decision holdouts (2026-12-25 overnight).

Decision: the JSON tier stores (friday.memory.episodic /
semantic / procedural / working) duplicated production deep
memory -- ProfileMemory kinds (event/fact/preference) plus
MemoryBrain's own working/episodic/semantic/people/procedural
tiers with consent domains and scoped forget -- so they are
retired, and the tier *views* on SingularMemory are completed
over ProfileMemory instead: one store, forget-covered,
secret-screened, persistent under the profile dir.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = "password: hunter2supersecret"


def _singular(tmp_path, brain=None):
    from friday.api.singular import SingularMemory
    from friday.brain.memory import ProfileMemory
    panel = SimpleNamespace(
        memory=ProfileMemory(tmp_path), memory_brain=brain,
        tasks={})
    return panel, SingularMemory(panel)


def _seed(panel, sm):
    sm.remember_fact("the workshop kettle is copper")
    panel.memory.set_preference(
        "kettle_style", "copper kettle always")
    sm.record_episode({"goal": "fix kettle",
                       "summary": "copper kettle descaled"})


def test_dead_tier_modules_retired_not_claimed_live():
    for name in ("episodic", "semantic", "procedural",
                 "working"):
        assert not (ROOT / "friday" / "memory"
                    / f"{name}.py").exists(), name
    import friday.memory as memory_pkg
    for name in ("EpisodicMemory", "SemanticMemory",
                 "ProceduralMemory", "WorkingMemory"):
        assert not hasattr(memory_pkg, name), name
    from tests.friday.test_audit_dead_holdouts import (
        DEAD_MODULES)
    assert DEAD_MODULES == set()


def test_tier_views_recall_search_recent_over_profile_store(
        tmp_path):
    panel, sm = _singular(tmp_path)
    _seed(panel, sm)
    eps = sm.episodic.recall("copper kettle", top_k=5)
    assert eps and "descaled" in (
        eps[0].user_text + eps[0].assistant_response)
    assert eps[0].timestamp > 0
    facts = sm.semantic.search("copper kettle", top_k=5)
    assert [f.content for f in facts] == [
        "the workshop kettle is copper"]
    assert facts[0].timestamp > 0
    prefs = sm.procedural._store.retrieve(
        "copper kettle", top_k=5)
    assert prefs and "copper kettle always" in prefs[0].content
    recent = sm.episodic.recent(limit=5)
    assert recent and recent[0].timestamp > 0
    # Tier views are views: a second SingularMemory over the
    # same panel sees the same rows (no second store).
    from friday.api.singular import SingularMemory
    assert SingularMemory(panel).semantic.search(
        "copper", top_k=5)


def test_tier_view_writes_secret_screened_and_persistent(
        tmp_path):
    panel, sm = _singular(tmp_path)
    with pytest.raises(ValueError):
        sm.semantic.add_fact(SECRET)
    with pytest.raises(ValueError):
        sm.procedural.record_preference("wifi", SECRET)
    sm.episodic.record({"goal": "note", "summary": SECRET})
    assert SECRET not in " ".join(
        e.user_text + e.assistant_response
        for e in sm.episodic.recall("note", top_k=5))
    sm.semantic.add_fact("the ladder is aluminium")
    panel.memory.close()
    panel2, sm2 = _singular(tmp_path)
    assert [f.content for f in sm2.semantic.search(
        "ladder", top_k=5)] == ["the ladder is aluminium"]
    panel2.memory.close()


def test_scoped_forget_per_tier_and_forget_everything(
        tmp_path):
    panel, sm = _singular(tmp_path)
    _seed(panel, sm)
    assert sm.semantic.clear() >= 1
    assert sm.semantic.search("copper kettle", top_k=5) == []
    # Scoped: other tiers untouched.
    assert sm.episodic.recall("copper kettle", top_k=5)
    assert sm.procedural._store.retrieve(
        "copper kettle", top_k=5)
    sm.episodic.clear()
    sm.procedural.clear()
    assert sm.episodic.recall("copper kettle", top_k=5) == []
    assert sm.procedural._store.retrieve(
        "copper kettle", top_k=5) == []
    assert panel.memory.counts() == {
        "event": 0, "fact": 0, "preference": 0} or all(
        v == 0 for v in panel.memory.counts().values())


def test_compat_route_with_singular_memory_no_crash(tmp_path):
    from friday.api.routes.memory import _search_compat
    panel, sm = _singular(tmp_path)
    _seed(panel, sm)
    req = SimpleNamespace(query="copper kettle", tier=None,
                          top_k=10)
    results = _search_compat(SimpleNamespace(memory=sm), req)
    tiers = {r.tier for r in results}
    assert {"episodic", "semantic", "procedural"} <= tiers
    assert all(r.timestamp > 0 for r in results)


def test_compat_route_memory_without_tiers_is_503_not_crash():
    from fastapi import HTTPException
    from friday.api.routes.memory import _search_compat
    req = SimpleNamespace(query="kettle", tier=None, top_k=5)
    with pytest.raises(HTTPException) as exc:
        _search_compat(
            SimpleNamespace(memory=SimpleNamespace()), req)
    assert exc.value.status_code == 503


def test_retrieval_router_over_singular_tiers(tmp_path):
    from friday.memory.controller import build_retrieval_router
    panel, sm = _singular(tmp_path)
    _seed(panel, sm)
    router = build_retrieval_router(sm)
    assert router.source_count == 3
    items = router.route("copper kettle", top_k=10)
    assert {"episodic", "semantic", "procedural"} <= {
        i.tier for i in items}
    assert all(i.timestamp > 0 for i in items)


def test_working_view_goal_turns_reset(tmp_path):
    panel, sm = _singular(tmp_path)
    sm.set_active_goal("descale the kettle")
    assert sm.working.active_goal.text == "descale the kettle"
    sm.working.add_turn("hi", "hello")
    assert sm.working.recent_turns[-1].user == "hi"
    sm.working.reset()
    assert sm.working.active_goal is None
    assert sm.working.recent_turns == []


def test_brain_consent_gate_not_bypassed_by_tier_views(
        tmp_path):
    from friday.memory_brain.core import MemoryBrain
    brain = MemoryBrain(tmp_path / "brain")
    brain.set_consent("personal", False)
    out = brain.remember("the copper kettle is secret-free",
                         tier="semantic", domain="personal")
    assert out.get("status") == "consent_off"
    panel, sm = _singular(tmp_path / "profile", brain=brain)
    # Consent-off brain content never surfaces via recall or
    # the tier views (which read ProfileMemory only).
    assert "copper kettle" not in sm.get_context(
        "copper kettle").to_prompt_string()
    assert sm.semantic.search("copper kettle", top_k=5) == []
    brain.close()
    panel.memory.close()

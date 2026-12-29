"""Overnight memory round holdouts: relevance, staleness, people,
import consent/attribution, honest benchmarks, wiring."""
import json
from types import SimpleNamespace as NS

from friday.memory_brain.core import MemoryBrain
from friday.memory_import.parsers import (
    CanonicalConversation, CanonicalMessage, ParseResult,
    parse_instagram_json, parse_whatsapp_txt)
from friday.memory_import.store import MemoryImportStore
from friday.memory_import.knowledge import PeopleKnowledge


def _brain(tmp_path, now=1000.0):
    return MemoryBrain(tmp_path, clock=lambda: now)


def test_ttl_zero_expires_immediately_and_counts_use_clock(tmp_path):
    b = _brain(tmp_path)
    out = b.remember("zero ttl alpha fact", ttl_s=0)
    assert out["status"] == "active"
    assert b.recall("alpha")["items"] == []
    assert b.counts()["by_tier_domain"] == {}
    # counts must use the injected clock, not wall time: an item
    # expiring at t=2000 is live at clock t=1000.
    b.remember("clock beta fact", ttl_s=1000)
    assert b.counts()["by_tier_domain"].get("semantic/personal") == 1


def test_working_plan_not_factual_recall(tmp_path):
    b = _brain(tmp_path)
    b.remember("plan beta launch tomorrow", tier="working",
               modality="plan")
    assert b.recall("beta launch")["items"] == []
    got = b.recall("beta launch", include_hypothetical=True)["items"]
    assert got and got[0]["explain"]["modality"] == "plan"


def test_consolidate_never_merges_different_people(tmp_path):
    b = _brain(tmp_path)
    b.remember("delta likes tea daily", subject="person",
               predicate="likes", person_id="alice")
    b.remember("delta likes tea daily!", subject="person",
               predicate="likes", person_id="bob")
    assert b.consolidate()["merged_near_duplicates"] == 0
    people = {i["person_id"] for i in b.recall("delta tea")["items"]}
    assert people == {"alice", "bob"}


def test_disambiguate_ignores_expired_person(tmp_path):
    b = _brain(tmp_path)
    b.remember("Eve lives here", subject="Eve", predicate="lives",
               person_id="eve-old", ttl_s=1, ts=10)
    b.remember("Eve lives there", subject="Eve", predicate="lives",
               person_id="eve-new", ts=1000)
    out = b.disambiguate_person("Eve")
    assert out["status"] == "resolved"
    assert out["person_id"] == "eve-new"


def test_graph_orphan_edge_without_domain_not_recalled(tmp_path):
    b = _brain(tmp_path)
    b._conn.execute(
        "INSERT INTO graph_edges VALUES ('orphan','user','knows','',"
        "'orphan zeta fact',NULL,NULL,0,NULL,0,NULL,'fact')")
    b._conn.commit()
    assert b.graph_as_of("user") == []


def test_pack_token_estimate_counts_non_ascii(tmp_path):
    b = _brain(tmp_path)
    b.remember("क" * 160 + " unicodefact")
    pack = b.pack_context("unicodefact", token_budget=50)
    assert pack["packed"] == []
    assert pack["est_tokens"] == 0


def _import(store, text, *, role="other", sender="Alice",
            cid="c1", mid="m1"):
    parsed = ParseResult("whatsapp", "x", [CanonicalConversation(
        cid, "Alice",
        [CanonicalMessage(mid, role, text, sender=sender)], kind="dm")])
    return store.import_parsed(parsed)


def test_import_other_person_fact_not_attributed_to_user(tmp_path):
    s = MemoryImportStore(tmp_path)
    _import(s, "My name is Alice Example. I live in Pune.")
    cands = s.candidates()
    assert len(cands) >= 1
    assert all(c["subject"] == "Alice" for c in cands)
    assert all(c["subject"] != "user" for c in cands)


def test_import_negated_favourite_not_a_fact(tmp_path):
    s = MemoryImportStore(tmp_path)
    _import(s, "My favourite colour is not blue.", role="user",
            sender="")
    assert s.candidates() == []


def test_expanded_export_keeps_conversation_identity():
    def ig(msgs):
        return parse_instagram_json({
            "participants": [{"name": "Alice"}, {"name": "Me"}],
            "title": "Alice", "messages": msgs,
        }).conversations[0].provider_conv_id
    one = ig([{"sender_name": "Alice", "content": "hi",
               "timestamp_ms": 2000}])
    expanded = ig([
        {"sender_name": "Alice", "content": "hi",
         "timestamp_ms": 2000},
        {"sender_name": "Alice", "content": "older",
         "timestamp_ms": 1000}])
    assert one == expanded
    wa1 = parse_whatsapp_txt(
        "01/01/2026, 10:00 - Alice: hi\n").conversations[0]
    wa2 = parse_whatsapp_txt(
        "01/01/2026, 09:00 - Alice: older\n"
        "01/01/2026, 10:00 - Alice: hi\n").conversations[0]
    assert wa1.provider_conv_id == wa2.provider_conv_id


def test_people_dm_audience_recent_first_and_same_title(tmp_path):
    p = PeopleKnowledge(tmp_path, self_name="Me")
    msgs = [CanonicalMessage(str(i), "other", f"topic message {i}",
                             ts=float(i), sender="Alice")
            for i in range(5)]
    p.import_conversation(
        CanonicalConversation("c", "Alice", msgs, kind="dm"),
        "whatsapp", consent=True)
    told = p.told_whom(topic="topic", limit=2)
    assert [t["claim"] for t in told] == [
        "topic message 4", "topic message 3"]
    assert all(t["audience"] == "Me" for t in told)
    assert all(t["direction"] == "told_self" for t in told)
    # Same chat title, different provider conversations, same
    # provider message id: neither overwrites the other.
    for cid, sender, claim in (
            ("g1", "Alice", "first team topic"),
            ("g2", "Bob", "second team topic")):
        p.import_conversation(CanonicalConversation(
            cid, "Team",
            [CanonicalMessage("1", "other", claim, sender=sender)],
            kind="group"), "whatsapp", consent=True)
    claims = {t["claim"] for t in p.told_whom(topic="team")}
    assert claims == {"first team topic", "second team topic"}


def test_ratchet_corrupt_and_lower_overlay_do_not_weaken(tmp_path):
    from friday.benchmarks.capability.ratchet import CompetenceRatchet
    seed = tmp_path / "baseline.json"
    local = tmp_path / "baseline.local.json"
    seed.write_text(json.dumps(
        {"browser": {"score": 0.9, "measured": True}}), encoding="utf-8")
    # Duplicate keys: last-wins would silently lower the gate.
    local.write_text(
        '{"browser": {"score": 0.9, "measured": true},'
        ' "browser": {"score": 0.1, "measured": true}}', encoding="utf-8")
    r = CompetenceRatchet(str(seed))
    assert r.load()["browser"].score == 0.9
    assert r.last_overlay_error != ""
    # A lower measured local overlay never lowers the high-water mark.
    local.write_text(json.dumps(
        {"browser": {"score": 0.1, "measured": True}}), encoding="utf-8")
    assert CompetenceRatchet(str(seed)).load()["browser"].score == 0.9


def test_recovery_proposal_rate_capped_not_zero():
    from friday.benchmarks.recovery import RecoveryMetrics
    m = RecoveryMetrics(total_failures=2, proposals=5, actionable=2)
    assert m.proposal_rate == 1.0
    assert m.to_payload()["proposal_rate"] == 1.0


def test_speed_target_requires_successful_stage(monkeypatch):
    from friday.benchmarks import speed
    for name in ("bench_voice_frontend", "bench_parser_fastpath",
                 "bench_brain_stream", "bench_tts_first_audio",
                 "bench_operator_dm", "bench_snapshot",
                 "bench_terminal", "bench_memory"):
        monkeypatch.setattr(speed, name, lambda reps: {})
    monkeypatch.setattr(speed, "bench_stt_tiers", lambda: {})
    monkeypatch.setattr(speed, "bench_panel", lambda reps: {
        "panel_profile_api": {"p50_ms": 1.0, "p95_ms": 1.0,
                              "n": 5, "status": 500}})
    out = speed.run_benchmarks(reps=1)
    assert out["targets"]["panel_profile_api"]["ok"] is False
    monkeypatch.setattr(speed, "bench_panel", lambda reps: {
        "panel_profile_api": {"p50_ms": 1.0, "p95_ms": 1.0,
                              "n": 5, "status": 200}})
    out = speed.run_benchmarks(reps=1)
    assert out["targets"]["panel_profile_api"]["ok"] is True


def test_reflection_emits_learning_ready_payload():
    from friday.cognition.reflection import ReflectionEngine
    from friday.deliberation.candidate import PredictedOutcome
    eng = ReflectionEngine()
    emitted = []
    eng._kernel = NS(publish_event=lambda e: emitted.append(e),
                     health=lambda: {"tick": 1})
    record = eng.reflect(
        goal_id="g", scale="task",
        prediction=PredictedOutcome(("file saved",), 0.9, True),
        observed_beliefs=["file saved"], verified=True,
        capability="write_file", environment="desktop")
    eng._emit_reflection_completed(record)
    payload = emitted[-1].payload
    assert payload["outcome_signature"] == \
        "obs-c0614fd01244f47bdafc9c948327e319"
    assert payload["competence_delta"] == 0.05
    assert payload["prediction_error"] == 0.0
    assert payload["verified"] is True
    # Same observed outcome -> same signature (repetition key).
    record2 = eng.reflect(
        goal_id="g2", scale="task",
        prediction=PredictedOutcome(("file saved",), 0.9, True),
        observed_beliefs=["file saved"], verified=True,
        capability="write_file", environment="desktop")
    eng._emit_reflection_completed(record2)
    assert emitted[-1].payload["outcome_signature"] == \
        payload["outcome_signature"]


def test_skill_reflector_environment_and_latch():
    from friday.cognition.reflection_layers import (
        LongTermReflector, SkillReflector)
    from friday.events.event import make_event
    for cls, kwargs, payload, event_type in (
            (SkillReflector, {"min_samples": 2},
             {"capability": "coding", "environment": "desktop",
              "prediction_error": 0.1, "verified": True},
             "reflection.skill"),
            (LongTermReflector, {"min_samples": 2},
             {"capability": "coding", "environment": "desktop",
              "prediction_error": 0.9, "calibration": 0.9},
             "reflection.longterm")):
        layer = cls(**kwargs)
        emitted = []
        layer._kernel = NS(
            publish_event=lambda e: emitted.append(e),
            health=lambda: {"tick": 1})
        for i in range(5):
            layer._on_reflection(make_event(
                event_type="reflection.completed", source="t",
                logical_time=i + 1, payload=dict(payload),
                wall_time=0.0))
        proposals = [e for e in emitted if e.event_type == event_type]
        assert len(proposals) == 1, (cls, len(proposals))
        assert proposals[0].payload["environment"] == "desktop"


def test_competence_stale_evidence_does_not_permit():
    from friday.competence.model import CompetenceModel
    m = CompetenceModel(decay_half_life_ticks=10)
    for _ in range(20):
        m.record_outcome(("cap", "env"), success=True, tick=0)
    assert m.is_permitted(("cap", "env"), "irreversible") is True
    # Time advances (other evidence arrives much later): the old
    # evidence has decayed to the neutral prior.
    m.record_outcome(("other", "env"), success=True, tick=100000)
    assert m.is_permitted(("cap", "env"), "irreversible") is False
    assert m.is_permitted(("cap", "env"), "irreversible",
                          now_tick=100000) is False


def test_preference_resolver_uses_decision_candidates():
    import time as _time
    from friday.deliberation.decision_point import DecisionPoint
    from friday.deliberation.preference_resolver import (
        PreferenceResolver)
    dp = DecisionPoint(
        decision_id="d", options=("a", "b"), risk=0.1,
        reversible=True,
        candidates=({"value": "a", "confidence": 1.0,
                     "context_scope": "",
                     "last_verified": _time.time()},))
    out = PreferenceResolver().resolve_sync(dp)
    assert out["chosen_option"] == "a"
    assert out["autonomous"] is True


def test_doctor_download_checksum_and_loopback():
    from friday.hardening.doctor import _downloads_check, doctor_report
    done = _downloads_check({"status": "done", "percent": 100})
    assert "passed checksum" not in done["detail"]
    verified = _downloads_check(
        {"status": "done", "percent": 100,
         "checksum_verified": True})
    assert "passed checksum" in verified["detail"]
    report = doctor_report(
        bind_host="127.0.0.2", auth_enabled=False, toggles={},
        audit_path=None, abilities={"rejected": {"x": 1}},
        background=[{"feasible": False}],
        install={"kind": "source"})
    bind = [c for c in report["checks"] if c["name"] == "bind"][0]
    assert bind["status"] == "ok"


def test_observer_plan_unknown_action_not_allowed():
    from friday.memory_import.observer import ObservationPlan
    plan = ObservationPlan(
        True, "open_changed",
        steps=[{"action": "delete_everything"}])
    assert plan.to_dict()["allowed"] is False

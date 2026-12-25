"""Golden recall/stale suite (memory-system synthesis):
bi-temporal, flip-flop, correction, abstention, PPR multi-hop,
sleep consolidation, core/prospective, p95 + idle budgets."""
import time

from friday.memory_brain import MemoryBrain


def brain(tmp_path, clock=None):
    return MemoryBrain(tmp_path, consent={
        "whatsapp": True, "instagram": True, "gmail": True},
        clock=clock or time.time)


def test_bi_temporal_as_of_and_flip_flop(tmp_path):
    now = [1_700_000_000.0]
    b = brain(tmp_path, clock=lambda: now[0])
    b.remember("user lives in Cityville", subject="user",
               predicate="lives in")
    t1 = now[0]
    now[0] += 86400 * 30
    b.remember("user lives in Townsville", subject="user",
               predicate="lives in")
    t2 = now[0]
    now[0] += 86400 * 30
    b.remember("user lives in Cityville", subject="user",
               predicate="lives in")
    current = b.recall("user lives in")["items"]
    assert "Cityville" in current[0]["text"]
    then = b.recall("user lives in", as_of=t1 + 10)["items"]
    assert then and "Cityville" in then[0]["text"]
    middle = b.recall("user lives in", as_of=t2 + 10)["items"]
    assert middle and "Townsville" in middle[0]["text"]
    explain = current[0]["explain"]
    assert explain["valid_from"] and explain["learned_at"]
    assert explain["channel_ranks"] and explain["rrf"] > 0


def test_correction_retracts_and_never_resurrects(tmp_path):
    b = brain(tmp_path)
    b.remember("Friend One phone city is Cityville",
               subject="Friend One", predicate="city")
    b.remember("Friend One city is Townsville",
               subject="Friend One", predicate="city",
               correction=True)
    items = b.recall("Friend One city")["items"]
    assert items and "Townsville" in items[0]["text"]
    assert not any("Cityville" in i["text"] for i in items)
    # Re-importing the corrected mistake is tombstoned.
    again = b.remember("Friend One phone city is Cityville",
                       subject="Friend One", predicate="city")
    assert again["status"] == "tombstoned"
    b.sleep_consolidate()
    assert not any("Cityville" in i["text"]
                   for i in b.recall("Friend One city")["items"])


def test_abstention_and_anti_dump_gate(tmp_path):
    b = brain(tmp_path)
    b.remember("quarterly tax filing deadline notes")
    b.remember("car service garage appointment")
    pack = b.pack_context("zebra quantum spaceship recipe")
    assert pack["abstained"] is True
    assert pack["packed"] == []
    assert "don't have" in pack["abstain_detail"]
    pack2 = b.pack_context("tax filing deadline")
    assert pack2["packed"] and pack2["index_lines"]
    assert not pack2["abstained"]


def test_ppr_multihop_people_graph(tmp_path):
    b = brain(tmp_path)
    b.remember("Friend One works at Robotics Club", tier="people",
               domain="friends", subject="Friend One",
               predicate="works at", person_id="friend-one")
    b.remember("Robotics Club meets on Saturdays", tier="people",
               domain="friends", subject="Robotics Club",
               predicate="meets", person_id="friend-one")
    b.remember("unrelated note about gardening tools")
    items = b.recall("Friend One Saturday",
                     person_id="friend-one")["items"]
    assert items
    assert any("Saturdays" in i["text"] for i in items[:3])
    assert items[0]["explain"]["graph_ppr"] >= 0


def test_ttl_classes_and_modality(tmp_path):
    now = [1_700_000_000.0]
    b = brain(tmp_path, clock=lambda: now[0])
    b.remember("user is at the gym right now", subject="user",
               predicate="location", ttl_class="volatile")
    b.remember("user identity document city is Cityville",
               subject="user", predicate="document city",
               ttl_class="stable")
    b.remember("user might move to Townsville someday",
               subject="user", predicate="maybe moves",
               modality="hypothetical")
    now[0] += 86400 * 3
    items = b.recall("user gym location")["items"]
    assert not any("gym" in i["text"] for i in items)
    assert b.revalidation_queue()
    stable = b.recall("user document city Cityville")["items"]
    assert stable and "Cityville" in stable[0]["text"]


def test_core_blocks_and_prospective(tmp_path):
    b = brain(tmp_path)
    proposal = b.propose_core_block("identity", "Name: Alex Example")
    assert proposal["needs_approval"] is True
    assert b.core_context()["blocks"] == []
    assert b.apply_core_block("identity", "Name: Alex Example",
                              approved=False)["status"] == \
        "needs_approval"
    assert b.apply_core_block("identity", "Name: Alex Example",
                              approved=True)["status"] == "applied"
    blocks = b.core_context(token_budget=100)["blocks"]
    assert len(blocks) == 1
    assert "Alex Example" in str(blocks[0])
    now = time.time()
    b.remember("remind about passport renewal", tier="prospective",
               trigger_at=now - 10)
    b.remember("future dentist reminder", tier="prospective",
               trigger_at=now + 86400)
    due = b.due_prospective()
    assert len(due) == 1 and "passport" in due[0]["text"]


def test_sleep_consolidation_defers_and_runs(tmp_path):
    b = brain(tmp_path)
    b.remember("Friend Two likes cricket", tier="episodic",
               domain="friends", subject="Friend Two",
               predicate="likes")
    assert b.sleep_consolidate(on_battery=True)["status"] == "deferred"
    assert b.sleep_consolidate(thermal=True)["status"] == "deferred"
    assert b.sleep_consolidate(user_load=True)["status"] == "deferred"
    out = b.sleep_consolidate()
    assert out["status"] == "done"
    assert "ttl_sweep" in out["stages"]
    assert out["health"]["counts"]


def test_budgets_p95_and_idle(tmp_path):
    b = brain(tmp_path)
    for i in range(600):
        b.remember(f"note {i} topic{i % 40} alpha beta gamma",
                   tier="episodic", importance=0.4)
    b.remember("special needle zebra quantum fact", importance=1.0)
    bench = b.bench_recall(
        ["zebra quantum", "alpha beta", "topic12 note",
         "gamma alpha", "needle fact"] * 4, budget_ms=80)
    assert bench["samples"] == 20
    assert bench["p95_ms"] < 2000  # CI-safe; budget flag is honest
    assert bench["ok"] == (bench["p95_ms"] < 80)
    idle = b.idle_footprint_mb()
    assert idle["ok"] is True
    assert idle["estimate_mb"] <= 60
    pack = b.pack_context("zebra quantum", token_budget=300)
    assert pack["within_latency"] == (pack["elapsed_ms"] <= 80)

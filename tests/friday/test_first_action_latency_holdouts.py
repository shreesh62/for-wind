"""First-action latency harness holdouts (2026-12-28).

Unseen phrasings (EN/Hinglish/Hindi/Marathi) through the real
panel command route, stub-model planner, and unknown-UI replan,
asserting the harness budgets.  Budgets are least-contended-batch
p95 (see friday/benchmarks/first_action.py): wall time on a loaded
VM measures scheduler steal in any single batch, while a genuinely
slow path is slow in every batch.  Dry-run, voice off, synthetic
profile/memory only; nothing executes on a surface, nothing sent.
"""
import os

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DISABLE_VOICE_AUTOSTART", "1")

import pytest

from friday.benchmarks.first_action import (
    DECISION_BUDGETS_MS, FIRST_PROGRESS_BUDGET_MS, _batch_stats,
    _verdict, bench_panel_path, bench_planner, bench_replan)
from friday.conversation.parser import parse

# Holdout phrasings: not the harness defaults.
HOLDOUTS = {
    "open_app": [
        "please open notepad for me",
        "calculator kholo zara",
        "नोटपॅड उघडा",
        "कैलकुलेटर खोलो जरा",
    ],
    "open_folder": [
        "open my downloads folder please",
        "documents folder kholo",
        "डाउनलोड फोल्डर उघडा",
    ],
    "reminder": [
        "remind me tomorrow at 8:{i:02d} am to water the plants",
        "mujhe kal subah 8:{i:02d} baje jagana",
        "कल सुबह 8 बजे पौधों को पानी देने की याद दिलाना",
    ],
    "memory_recall": [
        "do you remember my favourite colour",
        "mera favourite rang kya hai",
        "मेरा पसंदीदा रंग कौन सा है",
    ],
    "status_question": [
        "jarvis status batao",
        "abhi kitne baje hain",
        "status sanga jarvis",
    ],
    "safety_gate": [
        "delete the file notes{i}.txt",
        "notes{i}.txt delete kar do",
        "mom ko message bhejo ki main ghar aa raha hun {i}",
    ],
}


def test_verdict_missing_or_invalid_is_not_a_pass():
    assert _verdict({"n": 0, "batch_p95_ms": 0.0}, 50.0, True)["ok"] \
        is False
    assert _verdict({"n": 5, "batch_p95_ms": 10.0}, 50.0, False)["ok"] \
        is False
    assert _verdict({"n": 5, "batch_p95_ms": 60.0}, 50.0, True)["ok"] \
        is False
    assert _verdict({"n": 5, "batch_p95_ms": 10.0}, 50.0, True)["ok"] \
        is True
    stats = _batch_stats([[10.0] * 10, [100.0] * 10])
    assert stats["batch_p95_ms"] == 10.0
    assert stats["max_ms"] == 100.0  # pooled tail stays visible


@pytest.mark.parametrize("path", sorted(HOLDOUTS))
def test_panel_first_action_budgets_holdouts(path):
    # 16 batches: budget basis is the least-contended batch p95,
    # and under full-suite shard load every one of 8 batches can
    # eat scheduler steal (suite30: 111/107ms vs 100 budget while
    # isolated p50 is ~5-11ms). More batches, same budget: a
    # genuinely slow path is slow in all 16.
    entry = bench_panel_path(path, reps=8, batches=16,
                             phrasings=HOLDOUTS[path])
    assert entry["invalid_samples"] == 0, entry["routes"]
    assert entry["first_progress"]["n"] == 128
    assert entry["first_progress_verdict"]["ok"], (
        path, entry["first_progress"], FIRST_PROGRESS_BUDGET_MS)
    assert entry["decision_verdict"]["ok"], (
        path, entry["decision"], DECISION_BUDGETS_MS[path])


def test_planner_stub_overhead_budgets():
    # 8 batches, same budget: budget basis is the
    # least-contended batch (panel lane precedent above);
    # suite57's pooled-p50 assert read scheduler steal
    # under 8-shard load, not planner overhead (~4ms
    # isolated against the unchanged 50ms budget).
    entry = bench_planner(reps=8, batches=8, delays_ms=(0, 50))
    assert entry["invalid_samples"] == 0
    assert entry["pre_model_verdict"]["ok"], entry["pre_model"]
    assert entry["overhead_verdict"]["ok"], entry["overhead"]
    # The stub delay is excluded, not absorbed into a loose budget:
    # total at 50ms delay must actually contain the delay.
    assert entry["delay_50ms"]["total"]["p50_ms"] >= 50.0
    assert entry["delay_50ms"]["overhead_excl_delay"][
        "batch_p95_ms"] < DECISION_BUDGETS_MS["planner_overhead"]


def test_unknown_ui_replan_budgets():
    entry = bench_replan(reps=10, batches=3)
    assert entry["invalid_samples"] == 0
    assert entry["decision_verdict"]["ok"], entry["replan_decision"]
    assert entry["first_click_verdict"]["ok"], entry["first_click"]


def test_parse_memo_mutation_and_time_bucket_isolation():
    text = "remind me tomorrow at 9:07 am to call mom"
    first = parse(text, now=1_800_000_000.0, tz="Asia/Kolkata")
    assert first.intent == "schedule_create"
    first.intent = "mutated"
    first.slots.clear()
    again = parse(text, now=1_800_000_001.0, tz="Asia/Kolkata")
    assert again.intent == "schedule_create"
    assert again.slots  # caller mutation never reached the cache
    # A different time bucket recomputes: run_at follows now.
    later = parse("remind me in 10 minutes to stretch",
                  now=1_800_000_000.0, tz="Asia/Kolkata")
    much_later = parse("remind me in 10 minutes to stretch",
                       now=1_800_003_600.0, tz="Asia/Kolkata")
    assert later.intent == much_later.intent == "schedule_create"
    run_at = later.slots["when"]["run_at"]
    run_at_later = much_later.slots["when"]["run_at"]
    assert run_at_later - run_at == pytest.approx(3600, abs=2)


def test_parse_memo_never_caches_secret_shape():
    from friday.conversation import parser as parser_mod
    secret = "my password is hunter2secretvalue"
    parse(secret, now=1_800_000_000.0)
    entries = parser_mod._PARSE_MEMO["entries"]
    assert all(secret not in key[0] for key in entries)

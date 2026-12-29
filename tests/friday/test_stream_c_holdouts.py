"""Stream C holdouts: negation scope, Marathi scheduling/toggles,
spoken form, persistence concurrency, scheduler validation.

Unseen variations of the general mechanisms fixed 2026-12-22;
no test-specific behaviour in production code.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from friday.conversation.parser import parse
from friday.voice.interfaces import verbalize_for_speech


# --- trailing negation never inverts into the action --------------
@pytest.mark.parametrize("text", [
    "voice chalu karo mat",
    "browser band karo mat",
    "dost ko photo bhejo mat",
    "spotify kholo mat",
    "file delete karo mat",
    "ha photo pathvu nako",
    "browser chalu karu nako",
    "मेसेज पाठवू नको",
    "व्हॉइस बंद करू नको",
])
def test_trailing_negation_is_noop(text):
    p = parse(text)
    assert p.intent == "answer"
    assert p.slots.get("answer_intent") == "negated_noop"
    assert p.consequential is False


def test_constraint_clause_still_allows_positive_task():
    p = parse("draft karo, bhejo mat")
    assert p.intent == "answer"
    assert p.slots.get("answer_intent") == "question"
    assert p.slots.get("constraints") == ["bhejo mat"]


# --- Marathi scheduling -------------------------------------------
@pytest.mark.parametrize("text,goal", [
    ("udya sakali 8 vajta gym athvan kar", "gym"),
    ("parva sandhyakali 6 vajta call athvan kar", "call"),
    ("das minitaat paani athvan kar", "paani"),
    ("2 tasani meeting athvan kar", "meeting"),
    ("उद्या सकाळी ८ वाजता जिम आठवण कर", None),
])
def test_marathi_schedule_create(text, goal):
    p = parse(text)
    assert p.intent == "schedule_create", p.to_dict()
    assert p.slots["when"]["kind"] == "once"
    if goal:
        assert goal in p.slots["goal"]


def test_marathi_relative_time_is_future():
    now = time.time()
    p = parse("das minitaat athvan kar", now=now)
    assert p.slots["when"]["run_at"] == pytest.approx(now + 600, abs=2)


# --- Devanagari / enable-first toggles -----------------------------
@pytest.mark.parametrize("text,toggle,enabled", [
    ("आवाज बंद करो", "voice_listening", False),
    ("व्हॉइस चालू कर", "voice_listening", True),
    ("ब्राउझर बंद कर", "browser", False),
    ("enable messaging", "messaging", True),
    ("disable files", "files", False),
    ("turn off email", "email", False),
])
def test_toggle_forms(text, toggle, enabled):
    p = parse(text)
    assert p.intent == "toggle_set", p.to_dict()
    assert p.slots["toggle"] == toggle
    assert p.slots["enabled"] is enabled


# --- Q&A routing: typos, arithmetic, memory ------------------------
@pytest.mark.parametrize("text,intent", [
    ("wht is teh capital of japan", "answer"),
    ("whats 20% of 150", "answer"),
    ("square root of 81", "answer"),
    ("mazi exam kevha aahe", "memory_ask"),
    ("माझी परीक्षा केव्हा आहे", "memory_ask"),
    ("notepad kholo aur list likho", "operator_task"),
])
def test_question_routing(text, intent):
    assert parse(text).intent == intent


def test_arithmetic_values():
    assert parse("whats 20% of 150").slots["result"] == 30.0
    assert parse("square root of 81").slots["result"] == 9.0


def test_gibberish_token_not_queued():
    p = parse("x" * 200)
    assert p.intent == "answer"
    assert p.slots.get("answer_intent") == "clarify_unknown"


# --- spoken vs written ---------------------------------------------
@pytest.mark.parametrize("written,spoken_part,absent", [
    (r"Saved C:\Users\a\notes.txt done", "saved", "notes"),
    ("Temp 40°C today", "degrees celsius", "°"),
    ("Speed 60 km/h now", "kilometres per hour", "km/h"),
    ("Due 2027-01-15 ok", "15 01 2027", "2027-01-15"),
    ("Cost is ₹2,500 total", "2500", "2,500"),
    ("Ask Dr. Rao please", "doctor Rao", "doctor."),
    ("The first cost matters", "cost", "cosaint"),
])
def test_spoken_form(written, spoken_part, absent):
    out = verbalize_for_speech(written)
    assert spoken_part.lower() in out.lower()
    assert absent.lower() not in out.lower()


# --- persistence concurrency ---------------------------------------
def test_atomic_write_concurrent(tmp_path):
    from friday.atomic_io import write_text_atomic
    target = tmp_path / "state.txt"
    errors = []

    def writer(n):
        try:
            for i in range(50):
                write_text_atomic(target, f"writer {n} round {i}")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,))
               for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert target.read_text(encoding="utf-8") in {
        f"writer {n} round 49" for n in range(8)}


def test_profile_save_concurrent(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Concurrent")
    store.create(profile)
    errors = []

    def saver():
        try:
            for _ in range(30):
                store.save(profile)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=saver) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert store.load("Concurrent").user_name == "Concurrent"


def test_memory_store_concurrent_no_loss(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(tmp_path / "mem.json")
    errors = []

    def put(n):
        try:
            for i in range(25):
                store.store(MemoryEntry(
                    content=f"fact {n} {i} violet",
                    tier=MemoryTier.SEMANTIC))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=put, args=(n,))
               for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert store.count() == 200
    assert JSONFileStore(tmp_path / "mem.json").count() == 200


def test_memory_entry_size_cap(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(tmp_path / "mem.json")
    with pytest.raises(ValueError):
        store.store(MemoryEntry(content="x" * 20001,
                                tier=MemoryTier.SEMANTIC))


# --- scheduler validation ------------------------------------------
def test_scheduler_rejects_nonfinite_and_huge(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    sched = Scheduler(tmp_path, ProfileGate(Profile(user_name="T")))
    for kwargs in (dict(goal="nan", kind="once",
                        run_at=float("nan")),
                   dict(goal="inf", kind="once",
                        run_at=float("inf")),
                   dict(goal="x" * 2001, kind="once",
                        run_at=time.time() + 60),
                   dict(goal="bad weekday", kind="weekly",
                        weekday=7, daily_time="09:00")):
        with pytest.raises(ValueError):
            sched.create(Job(**kwargs))
    ok = sched.create(Job(goal="fine", kind="once",
                          run_at=time.time() + 3600))
    assert ok.goal == "fine"
    with pytest.raises(ValueError):
        sched.update(ok.id, run_at=float("nan"))


# --- panel UI once-job carries run_at -------------------------------
def test_panel_job_create_sends_run_at():
    html = (Path(__file__).resolve().parents[2]
            / "friday/ui/panel.html").read_text(encoding="utf-8")
    assert "run_at:" in html
    assert "jobInMinutes" in html
    assert "Job not created" in html


def test_quality_gate_non_answer():
    from friday.conversation.answers import check_answer_quality
    assert check_answer_quality(
        "पाऊस पडतो. (Rain falls.)", "mr-devanagari",
        question="पाऊस का पडतो?") == [
        "wrong_script", "non_answer"]
    assert check_answer_quality(
        "Paris.", "en",
        question="What is the capital of France?") == []
    assert check_answer_quality(
        "Water vapour condenses into droplets heavy enough "
        "to fall as rain.", "en",
        question="Why does it rain?") == []

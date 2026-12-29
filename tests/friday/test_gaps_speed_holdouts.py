"""Gaps-speed holdouts (stream D, 2026-12-27).

Remaining sinks from the speed audit, fixed by removing
repeated work only: sole-window list-windows micro-cache +
parallel snapshot spawns, warmup coverage, favourite
supersession partial index, version-keyed memory search
cache, scheduler dedupe without per-candidate Job
construction, progress snapshot serialisation cache,
compact jsonstore writes, perf-bench cap crash.  Semantics
(verification, ambiguity/stale refusal, ordering, results)
must be unchanged; these tests pin that.
"""
from __future__ import annotations

import json
import threading
import time

import pytest


# ---------------------------------------------------------- observe
class _Fallback:
    name = "desktop"

    def __init__(self):
        self.observed = 0

    def observe(self):
        self.observed += 1
        from friday.human.perception import Element, Observation
        return Observation(
            surface="desktop", title="fallback",
            elements=(Element(ref="e1", role="button",
                              name="OK"),))

    def status(self):
        return "pywinauto"


def _surface(windows, snaps, *, clock=None, delay=0.0,
             fail_windows=()):
    from friday.human.agent_desktop import (
        AgentDesktopClient, AgentDesktopSurface, PINNED_VERSION)
    calls = []
    lock = threading.Lock()
    state = {"windows": windows, "snaps": snaps,
             "intervals": []}

    def runner(argv, stdin_text=None):
        with lock:
            calls.append(argv[1])
        if delay:
            started = time.perf_counter()
            time.sleep(delay)
            with lock:
                state["intervals"].append(
                    (argv[1], started,
                     time.perf_counter()))
        cmd = argv[1]
        if cmd == "version":
            data = {"version": PINNED_VERSION}
        elif cmd == "list-windows":
            data = state["windows"]
        elif cmd == "snapshot":
            wid = argv[argv.index("--window-id") + 1]
            if wid in fail_windows:
                return 1, json.dumps({
                    "ok": False,
                    "error": {"code": "WINDOW_NOT_FOUND",
                              "message": "gone",
                              "disposition":
                                  {"retry": "safe"}}}), ""
            data = state["snaps"][wid]
        else:
            data = {}
        return 0, json.dumps({"ok": True, "data": data}), ""

    client = AgentDesktopClient(binary="agent-desktop",
                                runner=runner)
    kwargs = {"env": {}}
    if clock is not None:
        kwargs["clock"] = clock
    return (AgentDesktopSurface(_Fallback(), client=client,
                                **kwargs),
            calls, state)


def _snap(wid, name):
    return {"window_id": wid, "tree": {"children": [
        {"ref_id": f"@{wid}:e1", "role": "button",
         "name": name, "enabled": True}]}}


_ONE = [{"id": "w1", "title": "Notes", "app_name": "editor",
         "is_focused": True, "accessible": True}]


def test_observe_sole_window_list_cached_snapshot_fresh():
    now = [100.0]
    surf, calls, state = _surface(
        _ONE, {"w1": _snap("w1", "Save")},
        clock=lambda: now[0])
    obs = surf.observe()
    assert obs.title == "Notes"
    assert calls.count("list-windows") == 1
    # Default observe always lists fresh (substrate failure
    # / unexpected screen detection is never delayed).
    surf.observe()
    assert calls.count("list-windows") == 2
    # Verify-poll burst inside the TTL: no list spawn, but
    # the snapshot is a fresh spawn every poll -- a changed
    # element is seen immediately, never served stale.
    state["snaps"] = {"w1": _snap("w1", "Saved")}
    for _ in range(4):
        obs = surf.observe(poll=True)
    assert calls.count("list-windows") == 2
    assert calls.count("snapshot") == 6
    assert obs.elements[0].name == "Saved"
    # TTL expiry lists fresh again (no sliding extension:
    # the burst above must not have pushed the deadline).
    now[0] += 0.16
    surf.observe(poll=True)
    assert calls.count("list-windows") == 3


def test_observe_mutation_invalidates_window_cache():
    now = [100.0]
    surf, calls, _state = _surface(
        _ONE, {"w1": _snap("w1", "Save")},
        clock=lambda: now[0])
    obs = surf.observe()
    surf.click(obs.elements[0])
    surf.observe(poll=True)
    # Even a poll observe after our own action lists fresh:
    # the click may have opened/closed/focused a window.
    assert calls.count("list-windows") == 2
    assert calls.count("click") == 1


def test_observe_multi_window_never_cached_ambiguity_kept():
    wins = [
        {"id": "w1", "title": "A", "app_name": "a",
         "is_focused": False, "accessible": True},
        {"id": "w2", "title": "B", "app_name": "b",
         "is_focused": False, "accessible": True},
    ]
    surf, calls, _state = _surface(
        wins, {"w1": _snap("w1", "One"),
               "w2": _snap("w2", "Two")})
    for _ in range(3):
        obs = surf.observe()
        # No uniquely focused window: never guess foreground.
        assert obs.title == ""
        assert {e.name for e in obs.elements} == {"One", "Two"}
    assert calls.count("list-windows") == 3


def test_observe_parallel_snapshots_order_and_failure():
    wins = [{"id": f"w{i}", "title": f"T{i}", "app_name": "a",
             "is_focused": i == 1, "accessible": True}
            for i in (1, 2, 3)]
    snaps = {f"w{i}": _snap(f"w{i}", f"Btn{i}")
             for i in (1, 2, 3)}
    surf, calls, state = _surface(
        wins, snaps, delay=0.05, fail_windows={"w2"})
    obs = surf.observe()
    # Parallelism is proven by overlapping snapshot
    # intervals, not an absolute wall budget: under suite
    # load every sleep overshoots and a fixed 170ms cap
    # fails a genuinely parallel scan (suite10).
    snaps_iv = [(s, e) for cmd, s, e in state["intervals"]
                if cmd == "snapshot"]
    assert len(snaps_iv) == 3
    overlaps = any(
        s1 < e2 and s2 < e1
        for i, (s1, e1) in enumerate(snaps_iv)
        for s2, e2 in snaps_iv[i + 1:])
    assert overlaps
    # Dead window truncates honestly, others still observed,
    # in focused-first window order.
    assert obs.truncated is True
    assert [e.name for e in obs.elements] == ["Btn1", "Btn3"]
    assert obs.title == "T1"


def test_observe_stale_ref_still_refused_after_cache():
    from friday.human.agent_desktop import AgentDesktopError
    now = [100.0]
    surf, _calls, state = _surface(
        _ONE, {"w1": _snap("w1", "Save")},
        clock=lambda: now[0])
    obs = surf.observe()
    state["snaps"] = {"w1": {"window_id": "w1", "tree": {
        "children": [{"ref_id": "@w1:e9", "role": "button",
                      "name": "Other", "enabled": True}]}}}
    surf.observe()
    with pytest.raises(AgentDesktopError) as exc:
        surf.click(obs.elements[0])
    assert exc.value.code == "STALE_REF"


# ---------------------------------------------------------- warmup
def test_warmup_covers_file_email_timer_lanes():
    from friday import warmup
    for shape in ("delete the file report.txt",
                  "send email to bob about the meeting",
                  "set a timer for 10 minutes"):
        assert shape in warmup._PARSE_SHAPES
        assert shape in warmup._PLANNER_SHAPES


def test_warmup_readiness_honest(monkeypatch):
    from friday import warmup
    prior = warmup._reset_for_tests()
    try:
        assert warmup.warmup_status() == {
            "state": "not_started"}
        monkeypatch.setattr(
            warmup, "warm_deterministic_lanes",
            lambda: {"state": "done", "warmed": 1,
                     "failed": [], "elapsed_ms": 1.0})
        assert warmup.start_warmup_once() is True
        # One-shot: a second panel never respawns it.
        assert warmup.start_warmup_once() is False
        deadline = time.time() + 5
        while warmup.warmup_status().get("state") == "running" \
                and time.time() < deadline:
            time.sleep(0.01)
        assert warmup.warmup_status()["state"] == "done"
    finally:
        warmup._reset_for_tests()
        with warmup._lock:
            warmup._started, result = prior
            warmup._result.clear()
            warmup._result.update(result)


# ---------------------------------------------------------- memory
def _memory(tmp_path):
    from friday.brain.memory import ProfileMemory
    return ProfileMemory(tmp_path / "prof")


def test_favourite_supersession_unchanged(tmp_path):
    mem = _memory(tmp_path)
    try:
        mem.add_fact("my favourite colour is blue")
        mem.add_fact("sister ka favourite colour is pink")
        mem.add_fact("my favourite colour is green")
        texts = [r["text"] for r in
                 mem.search("favourite colour", limit=10)]
        assert any("green" in t for t in texts)
        assert not any("blue" in t for t in texts)
        # Sister's favourite is a different owner's fact and
        # survives supersession (search's owner filter hides
        # it from this query, so check the store directly).
        stored = [r[0] for r in mem._conn.execute(
            "SELECT text FROM facts")]
        assert any("pink" in t for t in stored)
        # Cross-language favourite (pasandeeda/rang) still
        # supersedes the same owner+attribute.
        mem.add_fact("mera pasandeeda rang neela hai")
        stored = [r[0] for r in mem._conn.execute(
            "SELECT text FROM facts")]
        assert any("neela" in t for t in stored)
        assert not any("green" in t for t in stored)
        # Subject-rule scan lane (no favourite) unchanged.
        mem.add_fact("my city is Pune")
        mem.add_fact("mera sheher Mumbai hai")
        texts = [r["text"] for r in
                 mem.search("city sheher", limit=10)]
        assert any("Mumbai" in t for t in texts)
        assert not any("Pune" in t for t in texts)
        # Relation supersession unchanged.
        mem.add_fact("Rahul mera dost hai")
        mem.add_fact("Rahul mera bhai hai")
        texts = [r["text"] for r in
                 mem.search("Rahul", limit=10)]
        assert any("bhai" in t for t in texts)
        assert not any("dost" in t for t in texts)
    finally:
        mem.close()


def test_favourite_candidate_query_uses_partial_index(tmp_path):
    mem = _memory(tmp_path)
    try:
        plan = mem._conn.execute(
            "EXPLAIN QUERY PLAN SELECT id,text FROM facts "
            "WHERE id!=? AND (norm IS NULL OR norm='' OR "
            "norm LIKE '%favourite%' OR norm LIKE "
            "'%favorite%' OR norm LIKE '%pasandeeda%' OR "
            "norm LIKE '%pasandida%' OR norm LIKE "
            "'%pasandeda%') LIMIT 1000", ("x",)).fetchall()
        assert any("idx_facts_fav_hint_v1" in str(tuple(r))
                   for r in plan)
    finally:
        mem.close()


def _seed_facts(mem, n=5000):
    rows, fts = [], []
    for i in range(n):
        text = (f"chrome browser note {i} about topic{i % 97} "
                f"and project alpha{i % 31}")
        rows.append((f"f{i:05d}", 1700000000 + i, text,
                     "user", 1.0, text.lower()))
        fts.append(("fact", f"f{i:05d}", text))
    mem._conn.executemany(
        "INSERT INTO facts VALUES(?,?,?,?,?,?)", rows)
    mem._conn.executemany(
        "INSERT INTO memory_fts(kind,ref_id,text) "
        "VALUES(?,?,?)", fts)
    mem._conn.commit()


def test_memory_search_cache_exact_and_invalidated(tmp_path):
    mem = _memory(tmp_path)
    try:
        _seed_facts(mem)
        first = mem.search("chrome browser")
        assert first
        started = time.perf_counter()
        for _ in range(20):
            again = mem.search("chrome browser")
        elapsed = time.perf_counter() - started
        assert again == first
        # 20 uncached common-term searches at 5k facts cost
        # ~110ms of FTS rank; cached repeats are ~free.
        # Loose budget: sanity, not a flaky perf gate.
        assert elapsed < 0.05
        # Caller mutation must not poison the cache.
        again[0]["text"] = "poisoned"
        assert mem.search("chrome browser")[0]["text"] != \
            "poisoned"
        # Own write invalidates.
        mem.add_fact("chrome browser zebra unique")
        texts = [r["text"] for r in
                 mem.search("chrome browser zebra")]
        assert any("zebra" in t for t in texts)
        mem.search("chrome browser another")
        mem.add_fact("chrome browser another note")
        texts = [r["text"] for r in
                 mem.search("chrome browser another")]
        assert any("another note" in t for t in texts)
        # External connection write invalidates via
        # data_version.
        import sqlite3
        other = sqlite3.connect(str(mem.path))
        other.execute(
            "INSERT INTO facts VALUES(?,?,?,?,?,?)",
            ("ext1", 1700009999, "chrome browser external",
             "user", 1.0, "chrome browser external"))
        other.execute(
            "INSERT INTO memory_fts(kind,ref_id,text) "
            "VALUES('fact','ext1','chrome browser external')")
        other.commit()
        other.close()
        texts = [r["text"] for r in
                 mem.search("chrome browser external")]
        assert any("external" in t for t in texts)
    finally:
        mem.close()


def test_add_fact_favourite_at_5k_facts(tmp_path):
    mem = _memory(tmp_path)
    try:
        _seed_facts(mem)
        mem.add_fact("my favourite colour is blue")
        started = time.perf_counter()
        for i in range(10):
            mem.add_fact(f"my favourite colour is shade{i}")
        elapsed = time.perf_counter() - started
        texts = [r["text"] for r in
                 mem.search("favourite colour", limit=10)]
        assert any("shade9" in t for t in texts)
        assert not any("blue" in t for t in texts)
        # Loose sanity budget (was ~4.3ms/add at 5k).
        assert elapsed < 1.0
    finally:
        mem.close()


# ---------------------------------------------------------- scheduler
def _scheduler(tmp_path):
    from friday.brain.scheduler import Scheduler
    from friday.profile import Profile, ProfileGate
    return Scheduler(tmp_path / "sched",
                     ProfileGate(Profile(user_name="B")))


def test_scheduler_dedupe_identity_unchanged(tmp_path):
    from friday.brain.scheduler import Job
    sched = _scheduler(tmp_path)
    first = sched.create(Job(
        goal="Remind me about rent", kind="interval",
        interval_seconds=3600))
    # Case/spacing/trailing-punct variant is the same job.
    dupe = sched.create(Job(
        goal="remind  me about rent.", kind="interval",
        interval_seconds=3600))
    assert dupe.id == first.id
    assert getattr(dupe, "duplicate", False) is True
    # Different cadence is a different job.
    other = sched.create(Job(
        goal="Remind me about rent", kind="interval",
        interval_seconds=7200))
    assert other.id != first.id
    # Daily time normalisation: 9:5 == 09:05.
    daily = sched.create(Job(
        goal="standup", kind="daily", daily_time="9:5"))
    daily_dupe = sched.create(Job(
        goal="standup", kind="daily", daily_time="09:05"))
    assert daily_dupe.id == daily.id
    # Bounded recurrence is not the unbounded one.
    bounded = sched.create(Job(
        goal="Remind me about rent", kind="interval",
        interval_seconds=3600,
        ends_at=time.time() + 86400))
    assert bounded.id != first.id
    plan = sched._conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' "
        "AND name='idx_jobs_dedupe'").fetchone()
    assert plan is not None


# ---------------------------------------------------------- progress
def test_progress_snapshot_cache_identical_and_fresh():
    from friday.overlay.progress import ProgressTracker
    now = [1000.0]
    tracker = ProgressTracker(clock=lambda: now[0])
    ids = [tracker.create_task(f"task {i}")
           for i in range(5)]
    for tid in ids:
        tracker.plan_ready(tid, [
            {"action": "click", "target": f"b{j}"}
            for j in range(4)])
    tracker.task_started(ids[0])
    tracker.step_started(ids[0], 0)
    snap1 = tracker.snapshot()
    # Byte-identical to a fresh serialisation at same now.
    fresh = [tracker._tasks[tid].to_dict(now[0])
             for tid in ids]
    assert snap1["tasks"] == fresh
    # Elapsed advances with the clock on a cache hit.
    now[0] += 10
    snap2 = tracker.snapshot()
    assert snap2["tasks"][0]["elapsed_s"] == \
        pytest.approx(snap1["tasks"][0]["elapsed_s"] + 10)
    assert snap2["tasks"][0]["steps"][0]["elapsed_s"] == \
        pytest.approx(
            snap1["tasks"][0]["steps"][0]["elapsed_s"] + 10)
    # A change is never served stale.
    tracker.note(ids[1], "working on it")
    snap3 = tracker.snapshot()
    assert snap3["tasks"][1]["detail"] == "working on it"
    # Direct field mutation (no emit) also misses the cache.
    tracker._tasks[ids[2]].detail = "direct edit"
    snap4 = tracker.snapshot()
    assert snap4["tasks"][2]["detail"] == "direct edit"
    # Caller mutation does not poison later snapshots.
    snap4["tasks"][2]["detail"] = "poisoned"
    snap4["tasks"][2]["steps"][0]["label"] = "poisoned"
    snap5 = tracker.snapshot()
    assert snap5["tasks"][2]["detail"] == "direct edit"
    assert snap5["tasks"][2]["steps"][0]["label"] != "poisoned"


def test_privacy_empty_fast_path_exact():
    from friday.overlay.privacy import (
        _safe_text_compute, evidence_label, safe_text)
    assert safe_text("") == _safe_text_compute("", 240) == ""
    assert safe_text("", limit=32) == ""
    assert evidence_label("") == ""
    assert evidence_label(None) == ""


# ---------------------------------------------------------- jsonstore
def test_jsonstore_compact_roundtrip(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "store.json"
    store = JSONFileStore(str(path), max_entries=5000)
    store.store(MemoryEntry(content="chrome browser note",
                            tier=MemoryTier.WORKING))
    store.store(MemoryEntry(content="second note",
                            tier=MemoryTier.WORKING))
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert [row["content"] for row in data] == [
        "chrome browser note", "second note"]
    # Compact: no pretty-print indentation to rewrite.
    assert "\n  " not in raw
    reopened = JSONFileStore(str(path), max_entries=5000)
    assert reopened.retrieve("chrome browser")


def test_conditional_json_native_and_fallback():
    from decimal import Decimal

    from friday.api.routes.panel import _conditional_json

    class _Request:
        def __init__(self, headers=None):
            self.headers = headers or {}

    payload = {"tasks": [{"id": "t1", "elapsed_s": 1.5}],
               "active": 1}
    response = _conditional_json(_Request(), payload)
    assert json.loads(response.body) == payload
    etag = response.headers["etag"]
    # Revalidation: unchanged body still 304s, changed
    # payload never serves the stale etag.
    again = _conditional_json(
        _Request({"if-none-match": etag}), payload)
    assert again.status_code == 304
    changed = _conditional_json(
        _Request({"if-none-match": etag}),
        {"tasks": [], "active": 0})
    assert changed.status_code == 200
    # Non-native values take the encoder path exactly.
    encoded = _conditional_json(
        _Request(), {"amount": Decimal("1.5"),
                     "tags": {"a"}})
    body = json.loads(encoded.body)
    assert body["amount"] == 1.5
    assert body["tags"] == ["a"]


def test_perf_bench_scheduler_section_no_cap_crash(tmp_path):
    import importlib.util
    from pathlib import Path
    bench_path = (Path(__file__).resolve().parents[2]
                  / "scripts" / "perf_hotpath_bench.py")
    spec = importlib.util.spec_from_file_location(
        "perf_hotpath_bench", bench_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Seeding at the 1000 active-job cap used to crash the
    # create bench; the whole section must run clean.
    module.scheduler_benches(tmp_path)
    names = {row["name"] for row in module.RESULTS}
    assert "scheduler.create (dedupe scan)" in names

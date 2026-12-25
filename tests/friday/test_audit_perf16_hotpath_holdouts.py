"""Perf16 hot-path holdouts: semantics preserved under the
batching / prefilter / caching changes. Unseen variations, not
the benchmark shapes."""
from __future__ import annotations

import fnmatch
import time

from friday.brain.memory import ProfileMemory
from friday.brain.scheduler import Job, Scheduler
from friday.events.bus import EventBus
from friday.events.event import Event
from friday.memory.interfaces import MemoryEntry, MemoryTier
from friday.memory.stores import JSONFileStore
from friday.overlay.progress import ProgressTracker
from friday.profile import Profile, ProfileGate


def _mem(tmp_path):
    return ProfileMemory(tmp_path / "prof")


def test_favourite_supersession_owners_and_synonyms(tmp_path):
    m = _mem(tmp_path)
    for i in range(50):
        m.add_fact(f"unrelated observation {i} about trains")
    m.add_fact("mera favourite khana biryani hai")
    m.add_fact("sister ka favourite khana pizza hai")
    m.add_fact("mera favourite food pasta hai")  # synonym attr
    texts = [r["text"] for r in m.list_items("fact", limit=100)]
    assert "mera favourite khana biryani hai" not in texts
    assert "sister ka favourite khana pizza hai" in texts
    assert "mera favourite food pasta hai" in texts


def test_subject_supersession_with_like_wildcards(tmp_path):
    m = _mem(tmp_path)
    m.add_fact("my 100%_sure bike is red")
    m.add_fact("my 100X sure bike is blue")
    m.add_fact("my 100%_sure bike is now green")
    texts = [r["text"] for r in m.list_items("fact", limit=100)]
    assert "my 100%_sure bike is red" not in texts
    assert "my 100X sure bike is blue" in texts
    assert "my 100%_sure bike is now green" in texts


def test_search_batch_detail_kinds_and_missing_rows(tmp_path):
    m = _mem(tmp_path)
    m.add_fact("chrome is the main browser")
    m.add_event("opened chrome for research")
    m.set_preference("browser", "chrome")
    # FTS row whose backing row is gone (deleted fact): must NOT
    # resurrect from the orphan FTS entry (audit membrain25).
    m._conn.execute(
        "INSERT INTO memory_fts(kind,ref_id,text) VALUES(?,?,?)",
        ("fact", "ghostref", "chrome ghost entry"))
    m._conn.commit()
    results = m.search("chrome", limit=20)
    assert [(r["kind"], r["text"], r["source"])
            for r in results] == [
        ("preference", "browser: chrome", "user"),
        ("event", "opened chrome for research", "jarvis"),
        ("fact", "chrome is the main browser", "user")]


def test_search_favourite_filter_still_applies(tmp_path):
    m = _mem(tmp_path)
    m.add_fact("mera favourite khana biryani hai")
    m.add_fact("mera favourite rang neela hai")
    results = m.search("mera favourite khana")
    assert [r["text"] for r in results] == [
        "mera favourite khana biryani hai"]


def _sched(tmp_path):
    return Scheduler(tmp_path / "s", ProfileGate(Profile(user_name="T")))


def test_scheduler_dedupe_variants(tmp_path):
    s = _sched(tmp_path)
    now = time.time()
    a = s.create(Job(goal="Remind me", kind="daily",
                     daily_time="9:5"))
    b = s.create(Job(goal="remind  me.", kind="daily",
                     daily_time="09:05"))
    assert b.id == a.id and getattr(b, "duplicate", False)
    c = s.create(Job(goal="Remind me", kind="daily",
                     daily_time="10:05"))
    assert c.id != a.id
    d = s.create(Job(goal="once thing", kind="once",
                     run_at=now + 5000))
    e = s.create(Job(goal="once thing", kind="once",
                     run_at=now + 6000))
    assert e.id != d.id
    f = s.create(Job(goal="once thing", kind="once",
                     run_at=now + 5000))
    assert f.id == d.id
    g = s.create(Job(goal="weekly thing", kind="weekly",
                     weekday=2, daily_time="08:00"))
    h = s.create(Job(goal="weekly thing", kind="weekly",
                     weekday=3, daily_time="08:00"))
    assert h.id != g.id


def test_scheduler_due_and_watchers(tmp_path):
    s = _sched(tmp_path)
    now = time.time()
    assert not s.has_watchers()
    s.create(Job(goal="future", kind="once", run_at=now + 9999))
    s.create(Job(goal="past", kind="once", run_at=now - 10))
    watched = tmp_path / "w.txt"
    watched.write_text("x", encoding="utf-8")
    s.create(Job(goal="watch", kind="watch_file",
                 watch_path=str(watched)))
    assert s.has_watchers()
    assert [j.goal for j in s.due(now)] == ["past"]
    # run_due sees the watcher (unchanged: no result) and the
    # due job, never the future job.
    results = s.run_due(now)
    assert [r["goal"] for r in results] == ["past"]


def test_scheduler_list_roundtrip_fields(tmp_path):
    s = _sched(tmp_path)
    job = s.create(Job(goal="monthly thing", kind="monthly",
                       month_day=31, daily_time="07:30"))
    got = s.get(job.id)
    assert got.month_day == 31 and got.daily_time == "07:30"
    assert got.retry_count == 0 and got.retry_after is None
    assert [j.id for j in s.list()] == [job.id]


def test_jsonstore_cache_invalidation_on_edit(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"))
    entry = MemoryEntry(content="alpha beta", tier=MemoryTier.WORKING,
                        timestamp=time.time())
    store.store(entry)
    assert store.retrieve("alpha")
    # Copy-on-store (audit memstores25): mutating the caller's
    # object must not rewrite stored history unsaved.
    entry.content = "gamma delta"
    assert store.retrieve("alpha")
    assert not store.retrieve("gamma")
    # The supported edit path is update(): one atomic save.
    assert store.update(entry) is True
    assert not store.retrieve("alpha")
    assert store.retrieve("gamma")


def test_jsonstore_expiry_and_order(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"))
    now = time.time()
    store.store(MemoryEntry(content="chrome old",
                            tier=MemoryTier.WORKING,
                            timestamp=now - 100,
                            expires_at=now - 1))
    store.store(MemoryEntry(content="chrome new",
                            tier=MemoryTier.WORKING,
                            timestamp=now))
    assert [e.content for e in store.retrieve("chrome")] == \
        ["chrome new"]
    assert [e.content for e in store.list_recent(10)] == \
        ["chrome new"]


def test_eventbus_patterns_match_fnmatch():
    cases = [("goal.*", "goal.created"), ("goal.*", "goal"),
             ("a[bc]", "ab"), ("a[!b]", "ac"), ("?.x", "q.x"),
             ("GOAL.*", "goal.created"), ("*", "anything.here")]
    for pattern, name in cases:
        bus = EventBus()
        bus.subscribe(pattern, lambda e: None)
        ev = Event(id="1", logical_time=1, wall_time=0.0,
                   event_type=name, source="t")
        assert bool(bus.route(ev)) == fnmatch.fnmatch(name, pattern), \
            (pattern, name)


def test_progress_to_dict_shapes():
    t = ProgressTracker()
    tid = t.create_task("do a thing")
    t.plan_ready(tid, [{"action": "click", "target": f"b{i}"}
                       for i in range(4)])
    t.step_started(tid, 1)
    t.step_done(tid, 0, evidence="seen")
    snap = t.snapshot()["tasks"][0]
    assert snap["steps_done"] == 1
    assert snap["fraction"] == 0.25
    assert snap["current_step"]["index"] == 1
    assert snap["next_step"]["index"] == 2
    assert [s["index"] for s in snap["completed_steps"]] == [0]
    t.task_done(tid)
    snap = t.snapshot()["tasks"][0]
    assert snap["fraction"] == 1.0 and snap["steps_done"] == 4


def test_progress_events_since_gap_and_tail():
    t = ProgressTracker(max_events=100)
    tid = t.create_task("x")
    for i in range(150):
        t.note(tid, f"n{i}")
    tail = t.events_since(10 ** 9)
    # Cursor ahead of latest is a gap (panel19 seq-reset: a
    # pre-restart cursor must resnapshot, not starve); the
    # original perf16 expectation predated that fix.
    assert tail["events"] == [] and tail["gap"] is True
    assert t.events_since(tail["latest_seq"])["gap"] is False
    assert t.events_since(1)["gap"] is True
    batch = t.events_since(tail["latest_seq"] - 3)
    assert [e["seq"] for e in batch["events"]] == \
        [tail["latest_seq"] - 2, tail["latest_seq"] - 1,
         tail["latest_seq"]]
    assert batch["gap"] is False

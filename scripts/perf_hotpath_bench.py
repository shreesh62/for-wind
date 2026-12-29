"""VM hot-path benchmarks: import, panel routes, memory, scheduler,
profile, progress/event dispatch. Synthetic temp data only; no PC,
no network, voice untouched.

Usage: python scripts/perf_hotpath_bench.py [--panel] [--json]
Cold = fresh subprocess import; warm = repeated calls in-process.
Reports p50/p95 ms. Sizes are printed so runs are comparable.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Forced, not setdefault: this bench is synthetic-only, so a
# caller-exported FRIDAY_DRY_RUN=0 (or a real JARVIS_ENV_FILE)
# must not turn it into a live run against real state/keys.
os.environ["FRIDAY_DRY_RUN"] = "1"
os.environ["JARVIS_DRY_RUN"] = "1"
os.environ["JARVIS_DISABLE_VOICE_AUTOSTART"] = "1"
os.environ["JARVIS_ENV_FILE"] = "/nonexistent/jarvis-bench.env"

RESULTS = []


def bench(name, fn, *, n=50, warmup=3, size=""):
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError("n must be a positive int")
    if isinstance(warmup, bool) or not isinstance(warmup, int) \
            or warmup < 0:
        raise ValueError("warmup must be a non-negative int")
    for _ in range(warmup):
        fn()
    times = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    p50 = statistics.median(times)
    p95 = times[min(n - 1, int(n * 0.95))]
    RESULTS.append({"name": name, "size": size, "n": n,
                    "p50_ms": round(p50, 3), "p95_ms": round(p95, 3)})
    print(f"{name:44s} {size:22s} n={n:<4d} "
          f"p50={p50:9.3f}ms p95={p95:9.3f}ms")


def cold_imports():
    for mod in ("friday.secrets_text", "friday.brain.memory",
                "friday.brain.scheduler", "friday.overlay.progress",
                "friday.api.routes.panel", "friday.api.app"):
        times = []
        for _ in range(5):
            code = (f"import time; t=time.perf_counter();"
                    f"import {mod};"
                    f"print((time.perf_counter()-t)*1000)")
            out = subprocess.run(
                [sys.executable, "-c", code], cwd=ROOT,
                capture_output=True, text=True, check=True,
                timeout=60, encoding="utf-8")
            times.append(float(out.stdout.strip()))
        times.sort()
        RESULTS.append({"name": f"cold import {mod}", "size": "subprocess",
                        "n": 5, "p50_ms": round(times[2], 3),
                        "p95_ms": round(times[-1], 3)})
        print(f"{'cold import ' + mod:44s} {'subprocess':22s} n=5    "
              f"p50={times[2]:9.3f}ms max={times[-1]:9.3f}ms")


def memory_benches(tmp: Path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp / "prof")
    # Bulk-seed directly so seeding cost does not contaminate search;
    # add_fact/add_event are measured separately below.
    rows, fts = [], []
    for i in range(5000):
        text = (f"chrome browser note {i} about topic{i % 97} "
                f"and project alpha{i % 31}")
        rows.append((f"f{i:05d}", 1700000000 + i, text, "user", 1.0,
                     text.lower()))
        fts.append(("fact", f"f{i:05d}", text))
    for i in range(2000):
        text = f"opened chrome tab {i} for research topic{i % 53}"
        rows_e = (f"e{i:05d}", 1700000000 + i, "task", text,
                  "jarvis", "{}", 0)
        mem._conn.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)",
                          rows_e)
        fts.append(("event", f"e{i:05d}", text))
    mem._conn.executemany("INSERT INTO facts VALUES(?,?,?,?,?,?)", rows)
    mem._conn.executemany(
        "INSERT INTO memory_fts(kind,ref_id,text) VALUES(?,?,?)", fts)
    mem._conn.commit()
    bench("memory.search common", lambda: mem.search("chrome browser"),
          n=50, size="5000f+2000e limit20")
    bench("memory.search limit100",
          lambda: mem.search("chrome browser", limit=100),
          n=30, size="5000f+2000e limit100")
    bench("memory.search rare", lambda: mem.search("topic96 alpha30"),
          n=50, size="5000f+2000e")
    bench("memory.search miss substring",
          lambda: mem.search("zzqq nonexistent phrase"),
          n=30, size="5000f+2000e")
    bench("memory.list_items", lambda: mem.list_items("fact", limit=100),
          n=50, size="5000f")
    bench("memory.counts", mem.counts, n=50, size="7000 rows")
    counter = [0]

    def add_fact():
        counter[0] += 1
        mem.add_fact(f"my favourite colour is shade{counter[0]}")
    bench("memory.add_fact favourite", add_fact, n=30,
          size="~5000 facts")
    counter2 = [0]

    def add_fact_plain():
        counter2[0] += 1
        mem.add_fact(f"plain observation number {counter2[0]} xyz")
    bench("memory.add_fact plain", add_fact_plain, n=30,
          size="~5000 facts")
    bench("memory.add_event",
          lambda: mem.add_event("opened a new chrome tab"),
          n=30, size="~2000 events")


def json_store_benches(tmp: Path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    path = tmp / "store.json"
    data = [{"content": f"chrome browser note {i} topic{i % 97}",
             "tier": "working", "timestamp": 1700000000 + i,
             "relevance_score": 0, "tags": [], "metadata": {},
             "entry_id": f"id{i:05d}", "expires_at": None}
            for i in range(5000)]
    path.write_text(json.dumps(data), encoding="utf-8")
    store = JSONFileStore(str(path), max_entries=5000)
    bench("jsonstore.retrieve", lambda: store.retrieve("chrome browser"),
          n=50, size="5000 entries")
    bench("jsonstore.list_recent", lambda: store.list_recent(10),
          n=50, size="5000 entries")
    bench("jsonstore.get_by_id last",
          lambda: store.get_by_id("id04999"), n=50, size="5000")
    c = [0]

    def store_one():
        c[0] += 1
        store.store(MemoryEntry(content=f"new note {c[0]}",
                                tier=MemoryTier.WORKING))
    bench("jsonstore.store (full rewrite)", store_one, n=20,
          size="5000 entries")


def scheduler_benches(tmp: Path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import Profile, ProfileGate
    sched = Scheduler(tmp / "sched", ProfileGate(Profile(user_name="B")))
    now = time.time()
    sched._conn.executemany(
        "INSERT INTO jobs (id,goal,toggle,kind,run_at,interval_seconds,"
        "daily_time,watch_path,missed_policy,next_run,last_run,"
        "last_status,status,watch_state,created_at,weekday,month_day,"
        "retry_count,retry_after) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(f"j{i:05d}", f"remind me about thing {i}", "browser",
          "interval", None, 3600, "", "", "run_once", now + 3600 + i,
          None, "", "active", "", now, None, None, 0, None)
         # 960, not 1000: create() below adds warmup+30 jobs
         # plus a watcher, and the active-job cap is 1000 --
         # seeding at the cap made the create bench crash
         # instead of measuring dedupe.
         for i in range(960)])
    sched._conn.executemany(
        "INSERT INTO notifications VALUES(?,?,?,?,1)",
        [(f"n{i:05d}", now + i, "title", "body") for i in range(5000)])
    sched._conn.commit()
    bench("scheduler.list", sched.list, n=50, size="960 jobs")
    bench("scheduler.due (none due)", lambda: sched.due(now), n=50,
          size="960 jobs")
    bench("scheduler.notifications", sched.notifications, n=50,
          size="5000 read")
    c = [0]

    def create():
        c[0] += 1
        sched.create(Job(goal=f"unique new job {c[0]}", kind="interval",
                         interval_seconds=3600))
    bench("scheduler.create (dedupe scan)", create, n=30,
          size="960 jobs")
    bench("scheduler.add_notification",
          lambda: sched.add_notification("t", "b"), n=30,
          size="5000 read")
    watch = tmp / "watched.bin"
    watch.write_bytes(b"x" * 200_000)
    sched.create(Job(goal="watch it", kind="watch_file",
                     watch_path=str(watch)))
    bench("scheduler.run_due watcher unchanged",
          lambda: sched.run_due(now), n=20,
          size="~994 jobs+1 watch 200KB")


def profile_benches(tmp: Path):
    from friday.profile import Profile, ProfileStore
    store = ProfileStore(tmp / "profiles")
    profile = Profile(user_name="Bench User")
    profile.settings = {f"key.{i}": f"value {i}" for i in range(200)}
    store.create(profile)
    bench("profile.load", lambda: store.load("Bench User"), n=50,
          size="200 settings")
    bench("profile.save", lambda: store.save(profile), n=30,
          size="200 settings")
    bench("profile.list", store.list_profiles, n=50, size="1 profile")


def progress_benches():
    from friday.events.bus import EventBus
    from friday.events.event import Event
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    heard = []
    tracker.add_listener(lambda e: heard.append(e.seq))
    ids = [tracker.create_task(f"task number {i}") for i in range(200)]
    for tid in ids[:50]:
        tracker.plan_ready(tid, [{"action": "click",
                                  "target": f"button {j}"}
                                 for j in range(40)])
    bench("progress.snapshot", tracker.snapshot, n=50,
          size="200 tasks 50x40 steps")
    bench("progress.events_since tail",
          lambda: tracker.events_since(10**9), n=50, size="ring")
    bench("progress.events_since 0",
          lambda: tracker.events_since(0, limit=500), n=50, size="ring")
    c = [0]

    def note():
        c[0] += 1
        tracker.note(ids[c[0] % 200], f"working {c[0]}")
    bench("progress.note emit+dispatch", note, n=200, size="1 listener")
    bus = EventBus()
    for i in range(100):
        bus.subscribe(f"goal.{i % 10}.*", lambda e: None)
    bus.subscribe("goal.created", lambda e: None)
    ev = Event(id="e1", logical_time=1, wall_time=0.0,
               event_type="goal.created", source="bench")
    bench("eventbus.publish", lambda: bus.publish(ev), n=500,
          size="101 subs")


def panel_benches(tmp: Path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Bench User")
    store = ProfileStore(tmp / "panel-profiles")
    store.create(profile)
    t0 = time.perf_counter()
    panel = PanelState(profile=profile, store=store,
                       broker=CredentialBroker(profile,
                                               InMemoryBackend()))
    print(f"PanelState construct: {(time.perf_counter()-t0)*1000:.0f}ms")
    for i in range(200):
        panel.memory.add_fact(f"chrome browser fact {i} topic{i % 31}")
    for i in range(100):
        tid = panel.progress.create_task(f"panel task {i}")
        panel.progress.plan_ready(
            tid, [{"action": "click", "target": f"b{j}"}
                  for j in range(20)])
    import secrets as _secrets
    _bench_key = _secrets.token_urlsafe(32)
    app = create_jarvis_api(api_key=_bench_key, panel=panel)
    client = TestClient(app, raise_server_exceptions=False)
    _hdr = {"X-API-Key": _bench_key}
    for name, path in (("GET /api/panel/progress", "/api/panel/progress"),
                       ("GET /api/panel/profile", "/api/panel/profile"),
                       ("GET /api/panel/settings", "/api/panel/settings"),
                       ("GET /api/panel/jobs", "/api/panel/jobs"),
                       ("GET /api/panel/memory", "/api/panel/memory"),
                       ("GET /api/panel/notifications",
                        "/api/panel/notifications"),
                       ("GET /api/panel/approvals",
                        "/api/panel/approvals")):
        r = client.get(path, headers=_hdr)
        if r.status_code != 200:
            raise RuntimeError(
                f"{name} returned {r.status_code}; refusing to "
                "benchmark an error response as a panel route")
        bench(name, lambda p=path: client.get(p, headers=_hdr), n=30,
              size=f"status={r.status_code} bytes={len(r.content)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    cold_imports()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        memory_benches(tmp)
        json_store_benches(tmp)
        scheduler_benches(tmp)
        profile_benches(tmp)
        progress_benches()
        if args.panel:
            panel_benches(tmp)
    if args.json:
        print(json.dumps(RESULTS, indent=1))


if __name__ == "__main__":
    main()

"""prod6-a holdouts: production final-output audit lane A
(boot/state), base a6d1e58b.

Reproduced first on the base, final end states only:
(1) Scheduler lease: editing (or pause/resume/snooze/skip)
    a job while it ran nulled its claim token, which stopped
    claim-lease heartbeat renewal. A run outliving the lease
    was then double-fired CONCURRENTLY by another instance
    (original + edited goal executing at once). The heartbeat
    now renews the preserved lease, and a superseded outcome
    releases exactly its own lease so the edited job is not
    blocked until lease expiry after a seconds-long run.
(2) Cross-process state cycles: memory-store refresh+save,
    panel inbox merge-on-persist, profile merge+save and
    conversation pending merge-on-save were serialised only
    in-process. Two JARVIS processes on one profile (owner +
    degraded second instance) merged from the same snapshot
    and the later whole-file write silently erased the
    other's work: 41 of 60 concurrent memory stores lost
    (all returned success ids), and a denied approval
    resurrected to pending. A bounded inter-process lock now
    serialises each read-merge-write cycle.

Plus neighbours: lock timeout/symlink/nesting, cancel and
pause during a run stay terminal/paused, edited job fires
exactly once after the superseded run.

Synthetic tmp data only; voice off, no surface, no PC, no
sends, no real secrets, free only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _child_env(tmp_path, **overrides):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("JARVIS_", "FRIDAY_"))
           and not any(tag in k.upper() for tag in (
               "API_KEY", "TOKEN", "SECRET", "GROQ",
               "NVIDIA", "OPENROUTER"))}
    env.update(
        HOME=str(tmp_path / "home"),
        JARVIS_PROFILES_ROOT=str(tmp_path / "profiles"),
        JARVIS_DRY_RUN="1", FRIDAY_DRY_RUN="1",
        JARVIS_NO_SURFACE="1",
        JARVIS_DISABLE_VOICE_AUTOSTART="1",
        JARVIS_ENV_FILE=str(tmp_path / "nonexistent.env"),
        PYTHONDONTWRITEBYTECODE="1",
        FRIDAY_STATE_DIR=str(tmp_path / "state"),
        FRIDAY_REQUIRE_REAL_CHROME="0",
        ROOT=str(ROOT))
    env.update(overrides)
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    return env


# ---------------------------------------------------------- scheduler
def _scheduler(path, runner, lease=1.0):
    from friday.brain.scheduler import Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    sched = Scheduler(
        Path(path), ProfileGate(Profile(user_name="t")),
        runner=runner)
    sched.claim_lease = lease
    return sched


def test_edit_during_long_run_never_double_fires(tmp_path):
    from friday.brain.scheduler import Job
    started = threading.Event()
    release = threading.Event()
    runs = []
    lock = threading.Lock()

    def runner(job):
        with lock:
            runs.append(job.goal)
        started.set()
        release.wait(15)
        return {"status": "done"}

    first = _scheduler(tmp_path, runner)
    second = _scheduler(tmp_path, runner)
    try:
        job = first.create(Job(
            goal="original goal", toggle="files", kind="once",
            run_at=time.time() - 5))
        thread = threading.Thread(target=first.run_due)
        thread.start()
        assert started.wait(10)
        # Edit mid-run: token nulled, lease preserved. The
        # run outlives the 1s lease; no second execution may
        # start beside it.
        second.update(job.id, goal="edited goal")
        time.sleep(1.8)
        assert second.run_due()[0]["status"] == \
            "claimed_elsewhere"
        assert runs == ["original goal"]
        release.set()
        thread.join(timeout=15)
        assert not thread.is_alive()
        # Superseded run released its own lease: the edited
        # job fires promptly, exactly once, not after the
        # full lease and never twice.
        assert second.run_due()[0]["status"] == "done"
        assert runs == ["original goal", "edited goal"]
        assert second.get(job.id).status == "done"
        assert second.run_due() == []
    finally:
        release.set()
        first.close()
        second.close()


@pytest.mark.parametrize("action", ["cancel", "pause"])
def test_cancel_pause_during_long_run_no_refire(
        tmp_path, action):
    from friday.brain.scheduler import Job
    started = threading.Event()
    release = threading.Event()
    runs = []

    def runner(job):
        runs.append(job.id)
        started.set()
        release.wait(15)
        return {"status": "done"}

    first = _scheduler(tmp_path, runner)
    second = _scheduler(tmp_path, runner)
    try:
        job = first.create(Job(
            goal="recurring", toggle="files", kind="interval",
            interval_seconds=60, run_at=time.time() - 5))
        thread = threading.Thread(target=first.run_due)
        thread.start()
        assert started.wait(10)
        if action == "cancel":
            assert second.cancel(job.id) is True
        else:
            assert second.pause(job.id) is not None
            # Resume while the run is still in flight must
            # not make it claimable beside itself.
            assert second.resume(job.id) is not None
            time.sleep(1.8)  # past the original lease
            results = second.run_due()
            assert all(r["status"] != "done" for r in results)
            assert runs == [job.id]
            assert second.pause(job.id) is not None
        release.set()
        thread.join(timeout=15)
        assert not thread.is_alive()
        end = second.get(job.id)
        assert end.status == (
            "cancelled" if action == "cancel" else "paused")
        assert end.runs_done == 1  # the run that happened
        assert second.run_due() == []
        assert runs == [job.id]
    finally:
        release.set()
        first.close()
        second.close()


# ---------------------------------------------------------- memory
_MEMORY_CHILD = r"""
import os, sys
sys.path.insert(0, os.environ["ROOT"])
from friday.memory.interfaces import MemoryEntry, MemoryTier
from friday.memory.stores import JSONFileStore
store = JSONFileStore(sys.argv[1])
tag = sys.argv[2]
for i in range(30):
    store.store(MemoryEntry(
        tier=MemoryTier.WORKING,
        content=f"{tag}-{i} unique memory text padding"))
print("done", tag)
"""


def test_memory_stores_cross_process_all_land(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    seed = JSONFileStore(str(path))
    seed.store_many([
        MemoryEntry(tier=MemoryTier.WORKING,
                    content=f"seed {i} " + "x" * 200)
        for i in range(300)])
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _MEMORY_CHILD,
             str(path), tag],
            cwd=str(ROOT), env=_child_env(tmp_path),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace")
        for tag in ("alpha", "beta")]
    for proc in procs:
        out, _ = proc.communicate(timeout=120)
        assert proc.returncode == 0, out
    contents = [e.content for e in
                JSONFileStore(str(path)).list_recent(1000)]
    assert len(contents) == 360
    assert sum(c.startswith("alpha-") for c in contents) == 30
    assert sum(c.startswith("beta-") for c in contents) == 30


# ---------------------------------------------------------- lock unit
def test_interprocess_lock_neighbours(tmp_path):
    from friday.atomic_io import interprocess_lock
    target = tmp_path / "state.json"
    # Nested same-thread acquire must not self-deadlock, and
    # the sidecar is never unlinked (unlink splits flock
    # arbitration across inodes).
    with interprocess_lock(target):
        with interprocess_lock(target):
            pass
    assert (tmp_path / "state.json.lock").is_file()
    # Release on exception: the next acquire succeeds.
    with pytest.raises(RuntimeError):
        with interprocess_lock(target):
            raise RuntimeError("boom")
    with interprocess_lock(target, timeout_s=2):
        pass
    # Held by another process: bounded timeout, honest error,
    # never a stale-snapshot write.
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import os, sys, time;"
         "sys.path.insert(0, os.environ['ROOT']);"
         "from friday.atomic_io import interprocess_lock;"
         "ctx = interprocess_lock(sys.argv[1]);"
         "ctx.__enter__(); print('held', flush=True);"
         "time.sleep(30)",
         str(target)],
        cwd=str(ROOT), env=_child_env(tmp_path),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    try:
        assert "held" in holder.stdout.readline()
        started = time.time()
        with pytest.raises(TimeoutError):
            with interprocess_lock(target, timeout_s=1):
                pass
        assert time.time() - started < 10
    finally:
        holder.kill()
        holder.wait(timeout=30)
    # Symlinked lock sidecar is refused, never followed.
    other = tmp_path / "other.json"
    (tmp_path / "other.json.lock").symlink_to(
        tmp_path / "state.json.lock")
    with pytest.raises(OSError):
        with interprocess_lock(other, timeout_s=1):
            pass


# ---------------------------------------------------------- panel inbox
_PANEL_CHILD = r"""
import os, sys, time
sys.path.insert(0, os.environ["ROOT"])
from friday.api.routes.panel import PanelState
panel = PanelState()
mode = sys.argv[1]
if mode == "seed":
    from friday.api.routes.panel import Approval
    panel._add_approval(Approval(
        id="appr1", toggle="files", action="delete a file"))
    print("seed", panel.persist_inbox(), flush=True)
elif mode == "stale":
    import friday.atomic_io as aio
    orig = aio.write_text_atomic
    def slow(path, text, **kw):
        if "approvals-tasks" in str(path):
            print("stale-in-write", flush=True)
            time.sleep(20)
        return orig(path, text, **kw)
    aio.write_text_atomic = slow
    print("stale", panel.persist_inbox(), flush=True)
    panel.save()
    print("stale-save", flush=True)
elif mode == "deny":
    panel.approvals["appr1"].status = "denied"
    print("deny", panel.persist_inbox(), flush=True)
    panel.profile.toggle_levels["files"] = 0
    panel.save()
    print("deny-save", flush=True)
"""


def test_denied_approval_never_resurrects_cross_process(
        tmp_path):
    env = _child_env(tmp_path)

    def spawn(mode):
        return subprocess.Popen(
            [sys.executable, "-c", _PANEL_CHILD, mode],
            cwd=str(ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace")

    seed = spawn("seed")
    out, _ = seed.communicate(timeout=180)
    assert seed.returncode == 0, out
    stale = spawn("stale")
    try:
        # Wait until the stale instance has merged (pending)
        # and is inside its write, then deny from a second
        # process. Without cross-process serialisation the
        # stale write lands last and resurrects pending.
        deadline = time.time() + 120
        seen = ""
        while "stale-in-write" not in seen:
            assert time.time() < deadline, seen
            line = stale.stdout.readline()
            assert line, seen
            seen += line
        deny = spawn("deny")
        out, _ = deny.communicate(timeout=180)
        assert deny.returncode == 0, out
    finally:
        out, _ = stale.communicate(timeout=180)
    assert stale.returncode == 0, out
    inbox = next(tmp_path.rglob("approvals-tasks.json"))
    approvals = json.loads(inbox.read_text(encoding="utf-8"))["approvals"]
    assert [(a["id"], a["status"]) for a in approvals] == [
        ("appr1", "denied")]
    # The second process's profile change also survives the
    # stale instance's later save.
    profile = next(tmp_path.rglob("profile.toml")).read_text(encoding="utf-8")
    assert "files = 0" in profile

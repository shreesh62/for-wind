"""prod8-a holdouts: production final-output audit lane A
(boot/state), base bf452b59.

Reproduced first on the base, final end states only. The
owner + degraded second instance share one profile, and
earlier lanes serialised inbox/profile/conversation/memory/
routines/credentials/router; the remaining profile state
stores still saved their boot snapshot over the other
instance or appended without a cross-process lock:

(1) Deferred toasts: a stale lane deferring erased the
    owner's held toast, and deferring after a flush
    resurrected the flushed toast. Mutations now refresh
    under the interprocess lock; flush claims the current
    queue, requeue merges.
(2) Unknown-UI cache: stale saves erased learned screens,
    the write was non-atomic, and a corrupt cache was
    silently overwritten by the next save. Saves now merge
    (newer wins) + atomic write; corrupt bytes are
    quarantine-copied first; lookups refresh.
(3) Task ledger + repair audit trail: concurrent processes
    read the same prev hash and forked both hash chains
    (verify() False forever). Append cycles now serialise
    across processes; reads do not see torn appends.
(4) Cleanup ledger: load-once snapshot erased the other
    instance's ownership proof and resurrected deleted
    entries; ids collided across processes; a corrupt
    ledger was overwritten without a preserved copy.
(5) Browser config: concurrent profile / user-data-dir
    setters erased each other's key.
(6) Kernel event log: production wiring used the global
    ~/.friday default, so profiles shared one event log /
    checkpoint set. It is profile-scoped now, and event
    appends serialise across processes.

Plus a real subprocess boot: owner health ok, second
instance degraded, restart ok, kernel events under the
profile (never the global home path). Synthetic tmp data
only; voice off, no surface, no PC, no sends, no secrets.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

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


def _spawn(tmp_path, code, *args):
    return subprocess.Popen(
        [sys.executable, "-c", code, *args],
        cwd=str(ROOT), env=_child_env(tmp_path),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")


def _finish(proc, timeout=180):
    out, _ = proc.communicate(timeout=timeout)
    assert proc.returncode == 0, out
    return out


# ---------------------------------------------------------- toasts
def _toast_lane(queue, sent, paused):
    from friday.toast import ToastLane

    def backend(title, body, app_id):
        sent.append((title, body))
        return True, "submitted ok"
    return ToastLane(paused_fn=lambda: paused,
                     queue_path=queue, backend=backend,
                     platform="linux")


def test_stale_toast_lane_never_erases_or_resurrects(tmp_path):
    queue = tmp_path / "deferred-toasts.json"
    sent = []
    owner = _toast_lane(queue, sent, paused=True)
    stale = _toast_lane(queue, sent, paused=True)
    assert owner.send("A", "one").status == "deferred"
    result = stale.send("B", "two")
    assert result.status == "deferred"
    assert "2 held" in result.detail
    fresh = _toast_lane(queue, sent, paused=False)
    assert fresh.deferred_count == 2
    results = fresh.flush_deferred()
    assert [r.status for r in results] == ["submitted"] * 2
    assert sent == [("A", "one"), ("B", "two")]
    # Stale lane deferring after the flush must not
    # resurrect A/B; only its own new toast is held.
    assert stale.send("C", "three").status == "deferred"
    data = json.loads(queue.read_text(encoding="utf-8"))
    assert data["entries"] == [["C", "three"]]
    assert owner.deferred_count == 1


def test_toast_concurrent_processes_all_land(tmp_path):
    queue = tmp_path / "deferred-toasts.json"
    code = """
import sys
from friday.toast import ToastLane
lane = ToastLane(paused_fn=lambda: True,
                 queue_path=sys.argv[1], platform="linux")
for i in range(15):
    result = lane.send(f"{sys.argv[2]}-{i}", "held")
    assert result.status == "deferred", result
"""
    procs = [_spawn(tmp_path, code, str(queue), tag)
             for tag in ("a", "b")]
    for proc in procs:
        _finish(proc)
    sent = []
    fresh = _toast_lane(queue, sent, paused=True)
    # Bounded queue: 20 entries + 10 coalesced overflow.
    assert fresh.deferred_count == 30
    data = json.loads(queue.read_text(encoding="utf-8"))
    assert len(data["entries"]) == 20
    assert data["overflow"] == 10


# ------------------------------------------------------ unknown UI
def _hook(cache, candidate):
    from friday.human.unknown_ui import UnknownUiHook
    return UnknownUiHook(
        lambda query: (f"Click {candidate}",
                       ("https://example.com/docs",)),
        cache_path=cache)


def _lookup(hook, layout, target, labels):
    return hook.lookup(
        title="App", process="app.exe", layout_hash=layout,
        action="click", target=target, labels_seen=labels)


def test_unknown_ui_stale_save_merges_and_refreshes(tmp_path):
    cache = tmp_path / "unknown-ui-cache.json"
    first = _hook(cache, "Save")
    stale = _hook(cache, "Open")
    _lookup(first, "L1", "save", ["Save", "Cancel"])
    _lookup(stale, "L2", "open", ["Open", "Cancel"])
    assert len(json.loads(cache.read_text(encoding="utf-8"))) == 2
    # The stale instance now hits the other's learned
    # screen from cache instead of researching again.
    def forbidden(query):
        raise AssertionError("researched a cached screen")
    stale._researcher = forbidden
    result = _lookup(stale, "L1", "save", ["Save", "Cancel"])
    assert result.from_cache is True


def test_unknown_ui_corrupt_cache_quarantined(tmp_path):
    cache = tmp_path / "unknown-ui-cache.json"
    cache.write_text("{corrupt", encoding="utf-8")
    hook = _hook(cache, "Save")
    assert hook.last_load_error
    quarantined = list(tmp_path.glob(
        "unknown-ui-cache.json.corrupt-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "{corrupt"
    _lookup(hook, "L9", "save", ["Save"])
    # Save replaced the cache only after preserving it.
    assert len(json.loads(cache.read_text(encoding="utf-8"))) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "{corrupt"


# --------------------------------------------------------- ledgers
def test_task_ledger_concurrent_processes_chain_intact(
        tmp_path):
    path = tmp_path / "task-ledger.jsonl"
    code = """
import sys
from friday.mechanisms import TaskLedger
ledger = TaskLedger(sys.argv[1])
for i in range(30):
    ledger.record(f"{sys.argv[2]}-{i}", "done")
"""
    procs = [_spawn(tmp_path, code, str(path), tag)
             for tag in ("a", "b")]
    for proc in procs:
        _finish(proc)
    from friday.mechanisms import TaskLedger
    ledger = TaskLedger(path)
    assert len(ledger.entries(1000)) == 60
    assert ledger.verify() is True


def test_audit_trail_concurrent_processes_chain_intact(
        tmp_path):
    path = tmp_path / "repair-audit.jsonl"
    code = """
import sys
from pathlib import Path
from friday.repair.core import AuditTrail
trail = AuditTrail(Path(sys.argv[1]))
for i in range(30):
    trail.record("evt", tag=f"{sys.argv[2]}-{i}")
"""
    procs = [_spawn(tmp_path, code, str(path), tag)
             for tag in ("a", "b")]
    for proc in procs:
        _finish(proc)
    from friday.repair.core import AuditTrail
    trail = AuditTrail(path)
    assert len(trail.entries(1000)) == 60
    assert trail.verify() is True


def test_cleanup_ledger_stale_never_erases_or_resurrects(
        tmp_path):
    from friday.human.desktop_awareness import CleanupLedger
    path = str(tmp_path / "ledger.json")
    owner = CleanupLedger(path)
    stale = CleanupLedger(path)
    owner.record_file("C:/tmp/one.txt")
    stale.record_file("C:/tmp/two.txt")
    fresh = CleanupLedger(path)
    fresh.load()
    assert sorted(e["path"] for e in fresh.entries) == [
        "C:/tmp/one.txt", "C:/tmp/two.txt"]
    owner.mark_file_state("C:/tmp/one.txt", "deleted")
    stale.record_file("C:/tmp/three.txt")
    fresh = CleanupLedger(path)
    fresh.load()
    states = {e["path"]: e["state"] for e in fresh.entries}
    assert states == {"C:/tmp/one.txt": "deleted",
                      "C:/tmp/two.txt": "open",
                      "C:/tmp/three.txt": "open"}
    assert stale.file_entry("C:/tmp/one.txt")["state"] \
        == "deleted"
    ids = [e["id"] for e in fresh.entries]
    assert len(set(ids)) == len(ids)


def test_cleanup_ledger_corrupt_quarantined(tmp_path):
    from friday.human.desktop_awareness import CleanupLedger
    path = tmp_path / "ledger.json"
    path.write_text("{corrupt", encoding="utf-8")
    ledger = CleanupLedger(str(path))
    ledger.load()
    assert ledger.corrupt is True
    quarantined = list(tmp_path.glob("ledger.json.corrupt-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "{corrupt"
    ledger.record_file("C:/tmp/four.txt")
    fresh = CleanupLedger(str(path))
    fresh.load()
    assert [e["path"] for e in fresh.entries] == [
        "C:/tmp/four.txt"]
    assert quarantined[0].read_text(encoding="utf-8") == "{corrupt"


# ---------------------------------------------------- browser cfg
def test_browser_config_concurrent_setters_keep_both_keys(
        tmp_path):
    code = """
import sys
from friday.config.browser_config import (
    set_configured_profile, set_configured_user_data_dir)
for i in range(30):
    if sys.argv[2] == "a":
        set_configured_profile(f"Profile {i}",
                               config_dir=sys.argv[1])
    else:
        set_configured_user_data_dir(f"C:/Users/x/{i}",
                                     config_dir=sys.argv[1])
"""
    procs = [_spawn(tmp_path, code, str(tmp_path), tag)
             for tag in ("a", "b")]
    for proc in procs:
        _finish(proc)
    data = json.loads(
        (tmp_path / "config.json").read_text(encoding="utf-8"))
    assert data["chrome_profile"] == "Profile 29"
    assert data["chrome_user_data_dir"] == "C:/Users/x/29"


# ---------------------------------------------------------- kernel
def test_kernel_event_log_is_profile_scoped(tmp_path,
                                            monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    from types import SimpleNamespace
    from friday.api.server import _build_kernel
    panel = SimpleNamespace(
        profile_dir=tmp_path / "profile",
        router_adapter=SimpleNamespace(
            llm_callable=lambda: (lambda *a, **k: "")),
        profile=SimpleNamespace(settings={}))

    class FakeMemory:
        def store(self, *a, **k):
            return "x"

        def retrieve(self, *a, **k):
            return []

    kernel = _build_kernel(panel, FakeMemory())
    try:
        assert Path(kernel._store.path) == (
            tmp_path / "profile" / "kernel-memory"
            / "events.jsonl")
        assert not (home / ".friday").exists()
    finally:
        kernel.shutdown()


def test_event_store_concurrent_appends_all_replay(tmp_path):
    path = tmp_path / "events.jsonl"
    code = """
import sys
from friday.events.store import EventStore
from friday.events.event import make_event
store = EventStore(sys.argv[1])
for i in range(25):
    store.append(make_event(
        "test.tick", "prod8-a", i + 1,
        payload={"tag": f"{sys.argv[2]}-{i}"}))
"""
    procs = [_spawn(tmp_path, code, str(path), tag)
             for tag in ("a", "b")]
    for proc in procs:
        _finish(proc)
    from friday.events.store import EventStore
    store = EventStore(str(path))
    events = list(store.replay())
    assert len(events) == 50
    assert store.last_replay_skipped == 0
    assert {e.payload["tag"] for e in events} == {
        f"{tag}-{i}" for tag in ("a", "b") for i in range(25)}


# ------------------------------------------------------------ boot
def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _boot(tmp_path, port):
    proc = subprocess.Popen(
        [sys.executable, "start_jarvis.py"], cwd=str(ROOT),
        env=_child_env(tmp_path, JARVIS_PORT=str(port),
                       JARVIS_HOST="127.0.0.1"),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    deadline = time.time() + 180
    last = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/health",
                    timeout=2) as resp:
                return proc, json.loads(resp.read())
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
            time.sleep(0.5)
    proc.kill()
    out, _ = proc.communicate(timeout=30)
    raise AssertionError(
        f"boot failed port={port} last={last}\n{out[-3000:]}")


def _stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=30)


def test_real_boot_second_instance_and_restart(tmp_path):
    port1, port2 = _free_port(), _free_port()
    owner, health = _boot(tmp_path, port1)
    try:
        assert health["status"] == "ok"
        assert health["degraded"] is False
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port1}/panel",
                timeout=10) as resp:
            assert resp.status == 200
            assert len(resp.read()) > 10000
        # Kernel events live under the profile, never the
        # global home path shared across profiles.
        profile = tmp_path / "profiles" / "default"
        assert (profile / "kernel-memory"
                / "events.jsonl").is_file()
        assert not (tmp_path / "home" / ".friday").exists()
        second, health2 = _boot(tmp_path, port2)
        try:
            assert health2["degraded"] is True
        finally:
            _stop(second)
    finally:
        _stop(owner)
    again, health3 = _boot(tmp_path, port1)
    try:
        assert health3["status"] == "ok"
        assert (tmp_path / "profiles" / "default"
                / "profile.toml").is_file()
    finally:
        _stop(again)

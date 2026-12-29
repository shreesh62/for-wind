"""daemon33 holdouts: residual strict-bool / fabricated-success /
bounds / redaction / terminal-state defects in daemon+cloudqueue.

VM/fakes only. Each test fails on base f77bad5.
"""
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SECRET = "sk-or-" + "v1-0123456789abcdef0123456789abcdef"


def _queue(tmp_path, clock=None):
    from friday.cloudqueue.core import LocalQueue
    return LocalQueue(tmp_path, clock=clock or time.time)


def _signer():
    from friday.cloudqueue.core import RequestSigner
    return RequestSigner("dev1", lambda: "queue-secret-value")


# ------------------------------------------------------------ cloudqueue
def test_fail_does_not_overwrite_conflict_terminal(tmp_path):
    q = _queue(tmp_path)
    q.enqueue("g", kind="gui", idempotency_key="k1")
    q._set("k1", status="conflict")
    out = q.fail("k1", "late failure")
    assert out.status == "conflict" and out.duplicate is True
    assert q.get("k1").status == "conflict"


def test_expire_corrupt_expiry_and_future_claim(tmp_path):
    now = [1_700_000_000.0]
    q = _queue(tmp_path, clock=lambda: now[0])
    q.enqueue("a", kind="gui", idempotency_key="a")
    q.enqueue("b", kind="gui", idempotency_key="b")
    # Corrupt (text) expiry: SQLite type ordering made it immortal.
    q._conn.execute(
        "UPDATE tasks SET status='executing', expires_at='never',"
        " claimed_at=? WHERE key='a'", (now[0],))
    # Future claimed_at: lease never reclaimed.
    q._conn.execute(
        "UPDATE tasks SET status='executing', claimed_at=? "
        "WHERE key='b'", (now[0] + 10 ** 7,))
    q._conn.commit()
    q.expire_due()
    assert q.get("a").status == "expired"
    assert q.get("b").status == "ready_gui"


def test_status_view_corrupt_row_bounded_and_sanitised(tmp_path):
    q = _queue(tmp_path)
    q.enqueue("g", kind="gui", idempotency_key="k1")
    q._conn.execute(
        "UPDATE tasks SET goal=?, status=? WHERE key='k1'",
        ("x" * 100_000, f"weird-{SECRET}"))
    q._conn.commit()
    view = q.status_view()
    assert SECRET not in json.dumps(view)
    # Corrupt status normalises to failed (deep-gaps2 B):
    # counted honestly, retention-bounded, secret unleaked.
    assert view["counts"] == {"failed": 1}
    assert [(len(t["goal"]), t["status"]) for t in view["tasks"]] == [
        (2000, "failed")]


def test_payload_hash_surrogate_and_huge_goal_raise_queue_error():
    from friday.cloudqueue.core import QueueError, payload_hash
    with pytest.raises(QueueError, match="surrogate|encod|goal"):
        payload_hash("goal \ud800", "gui", {})
    with pytest.raises(QueueError, match="too|large|goal|chars"):
        payload_hash("x" * 1_000_000, "gui", {})
    with pytest.raises(QueueError, match="surrogate|encod|payload"):
        payload_hash("g", "gui", {"k": "v \ud800"})


def test_enqueue_surrogate_goal_raises_queue_error(tmp_path):
    from friday.cloudqueue.core import QueueError
    q = _queue(tmp_path)
    with pytest.raises(QueueError):
        q.enqueue("goal \ud800", kind="gui", idempotency_key="k")


def test_sync_push_non_dict_response_not_fabricated(tmp_path):
    from friday.cloudqueue.core import CloudQueueClient
    q = _queue(tmp_path)
    q.enqueue("g", kind="gui", idempotency_key="k1")

    def transport(method, path, body, headers):
        if method == "POST":
            return 200, "ok"
        return 200, {"tasks": []}
    out = CloudQueueClient(q, _signer(), transport).sync()
    assert out["status"] == "error" and out["pushed"] == 0
    assert q.get("k1").status == "queued_local"


def test_sync_repeating_cursor_is_truncated_error(tmp_path):
    from friday.cloudqueue.core import CloudQueueClient
    q = _queue(tmp_path)
    calls = []

    def transport(method, path, body, headers):
        calls.append(path)
        return 200, {"tasks": [], "next_cursor": "same"}
    out = CloudQueueClient(q, _signer(), transport).sync()
    assert out == {
        "status": "error", "pushed": 0, "pulled": 0,
        "truncated": True,
        "detail": "cloud pull truncated; local state untouched"}
    assert calls == ["/v1/tasks?device=dev1",
                     "/v1/tasks?device=dev1&cursor=same"]


def test_sync_equal_version_does_not_regress_or_erase(tmp_path):
    from friday.cloudqueue.core import CloudQueueClient, payload_hash
    q = _queue(tmp_path)
    task = q.enqueue("research x", kind="research",
                     idempotency_key="k1")
    q._set("k1", status="prepared", prepared_result="kept result",
           version=3)
    remote = {"idempotency_key": "k1", "goal": "research x",
              "kind": "research", "payload": {},
              "payload_hash": payload_hash("research x", "research",
                                           {}),
              "status": "queued_cloud", "version": 3,
              "prepared_result": "",
              "expires_at": time.time() + 3600}

    def transport(method, path, body, headers):
        return 200, {"tasks": [remote]}
    CloudQueueClient(q, _signer(), transport).sync()
    after = q.get("k1")
    assert after.status == "prepared"
    assert after.prepared_result == "kept result"
    assert task.idempotency_key == "k1"


def test_complete_hostile_result_object_does_not_crash(tmp_path):
    q = _queue(tmp_path)
    q.enqueue("g", kind="gui", idempotency_key="k1")
    q._set("k1", status="executing")

    class Hostile:
        def __str__(self):
            raise RuntimeError(SECRET)
    out = q.complete("k1", Hostile())
    assert out.status == "done"
    assert out.result == "[withheld: result could not be rendered]"
    q.enqueue("g2", kind="gui", idempotency_key="k2")
    q._set("k2", status="executing")
    out = q.complete("k2", 10 ** 5000)
    assert out.result == "[withheld: result could not be rendered]"


def test_queue_bad_key_types(tmp_path):
    from friday.cloudqueue.core import QueueError
    q = _queue(tmp_path)
    assert q.get(None) is None
    assert q.get(123) is None
    assert q.get({"a": 1}) is None
    assert q.list(status={"a": 1}) == []
    with pytest.raises(QueueError):
        q.complete({"a": 1}, "x")
    with pytest.raises(QueueError):
        q.fail(b"k", "x")


# ------------------------------------------------------------ daemon CLI
def test_heartbeat_unknown_or_huge_ts_never_exit_zero(tmp_path):
    from friday.daemon.__main__ import _heartbeat_assessment
    (tmp_path / "heartbeat.json").write_text(json.dumps(
        {"state": "stopped", "heartbeat_at": "banana"}), encoding="utf-8")
    _payload, code, freshness = _heartbeat_assessment(tmp_path)
    assert code == 1 and freshness == "unknown"
    (tmp_path / "heartbeat.json").write_text(json.dumps(
        {"state": "running", "heartbeat_at": 10 ** 400}), encoding="utf-8")
    _payload, code, freshness = _heartbeat_assessment(tmp_path)
    assert code == 1 and freshness == "unknown"


def test_resolve_state_dir_future_heartbeat_not_chosen(tmp_path,
                                                        monkeypatch):
    from friday.daemon.__main__ import _resolve_state_dir
    for name, age in (("fresh", 0), ("future", -10 ** 7)):
        d = tmp_path / name / "daemon"
        d.mkdir(parents=True)
        hb = d / "heartbeat.json"
        hb.write_text("{}", encoding="utf-8")
        stamp = time.time() - age
        os.utime(hb, (stamp, stamp))
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(tmp_path))
    chosen, error = _resolve_state_dir("")
    assert error == ""
    assert chosen == tmp_path / "fresh" / "daemon"


# ------------------------------------------------------------ autostart
def test_autostart_status_empty_output_is_unknown():
    from friday.daemon.autostart import AutostartManager
    mgr = AutostartManager(runner=lambda argv: (0, ""),
                           platform_name="win32")
    out = mgr.status()
    assert out["installed"] is False and out.get("unknown") is True


def test_autostart_spec_huge_strings_rejected():
    from friday.daemon.autostart import AutostartSpec, task_xml
    with pytest.raises(ValueError, match="command|too|long"):
        task_xml(AutostartSpec(command="x" * 100_000))
    with pytest.raises(ValueError, match="argument|too|long"):
        task_xml(AutostartSpec(command="pythonw.exe",
                               arguments="a" * 100_000))


# ------------------------------------------------------------ lock
def test_lock_huge_beat_and_huge_pid_do_not_crash():
    from friday.daemon.lock import AlreadyRunning, _holder_beat
    assert _holder_beat({"heartbeat": 10 ** 400}) is None
    assert _holder_beat({"heartbeat": True}) is None
    text = str(AlreadyRunning({"pid": 10 ** 5000,
                               "started": "x" * 100}))
    assert text == (
        "JARVIS daemon already running (pid unknown, since "
        + "x" * 40 + ")")


# ------------------------------------------------------------ logs
def test_redact_huge_int_and_hostile_object():
    from friday.daemon.logs import redact
    assert redact(10 ** 5000) == "<int withheld>"

    class Hostile:
        def __str__(self):
            raise RuntimeError(SECRET)
    assert redact(Hostile()) == "<Hostile withheld>"


def test_setup_logging_does_not_follow_daemon_log_symlink(tmp_path):
    from friday.daemon.logs import setup_daemon_logging
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    target = tmp_path / "victim.txt"
    target.write_text("keep me", encoding="utf-8")
    try:
        (log_dir / "daemon.log").symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    logger = setup_daemon_logging(log_dir)
    logger.info("hello daemon")
    for handler in logger.handlers:
        handler.flush()
    assert target.read_text(encoding="utf-8") == "keep me"
    assert not (log_dir / "daemon.log").is_symlink()


# ------------------------------------------------------------ supervisor


def test_loop_status_mutated_secret_and_nan_sanitised():
    from friday.daemon.supervisor import LoopSupervisor
    sup = LoopSupervisor()
    loop = sup.add("x", lambda: None, 60.0)
    loop.last_error = f"boom {SECRET}"
    loop.interval_s = float("nan")
    loop.name = "n" * 5000
    status = sup.status()["x"]
    assert SECRET not in json.dumps(status, allow_nan=False)
    assert status["name"] == "n" * 200
    assert status["interval_s"] is None


# ------------------------------------------------------------ daemon core
def _daemon(tmp_path):
    from friday.daemon.core import JarvisDaemon
    d = object.__new__(JarvisDaemon)
    d.panel = SimpleNamespace(
        paused=False, kill=SimpleNamespace(tripped=False),
        scheduler=SimpleNamespace(
            active_summary=lambda: {"count": 0, "next_run": None,
                                    "watchers": 0}),
        tasks={}, approvals={},
        orb_state=SimpleNamespace(value="idle"), progress=None,
        heartbeat=SimpleNamespace(beat=lambda: None))
    d.state_dir = Path(tmp_path)
    d.clock = time.time
    d.paused = False
    d.started_at = None
    d.events, d.errors = [], []
    d.maintenance_state = {}
    d._state_lock = threading.RLock()
    d._lifecycle_lock = threading.RLock()
    d._tick_errors = {}
    d._log_error = ""
    d._stop = threading.Event()
    d._started = d._ever_started = False
    d._stopped_clean = d._stop_failed = False
    d._heartbeat_owned = False
    d._stop_requested = d._stopper_started = False
    d.supervisor = SimpleNamespace(
        running=False, status=lambda: {},
        stop=lambda timeout=5.0: True,
        start=lambda first_tick_delay=True: None,
        reset_tripped=lambda: [])
    d.lock = SimpleNamespace(held=False, lost=False, last_error="",
                             heartbeat=lambda: True,
                             release=lambda: True)
    d.logger = SimpleNamespace(info=lambda *a: None,
                               warning=lambda *a: None)
    d.presence_probe = None
    d._control_seen = 0.0
    d._control_seen_id = ""
    d._control_seen_ids = []
    return d


def test_status_orb_and_log_error_sanitised(tmp_path):
    d = _daemon(tmp_path)
    d.panel.orb_state = SimpleNamespace(
        value=f"idle {SECRET} " + "x" * 5000)
    d._log_error = f"failed {SECRET} " + "y" * 5000
    status = d.status()
    dumped = json.dumps(status)
    assert SECRET not in dumped
    # Corrupt raw orb state is unknown, never passed through
    # (sanitised) as if it were a real state (crazy128).
    assert status["orb"] == "unknown"
    assert len(status["log_error"]) == 512


def test_safe_value_hostile_key_and_huge_containers():
    from friday.daemon.core import _safe_value

    class HostileKey:
        def __str__(self):
            raise RuntimeError(SECRET)
        __hash__ = object.__hash__
    out = _safe_value({HostileKey(): 1, "ok": 2})
    assert SECRET not in json.dumps(out)
    out = _safe_value(list(range(100000)))
    assert out == list(range(19)) + ["[truncated]"]
    out = _safe_value({f"k{i}": i for i in range(100000)})
    assert len(out) == 30


def test_control_baseline_future_ts_does_not_poison(tmp_path):
    d = _daemon(tmp_path)
    (tmp_path / "control.json").write_text(json.dumps(
        {"action": "pause", "source": "cli",
         "ts": time.time() + 10 ** 7, "id": "old"}), encoding="utf-8")
    d._baseline_control(delete=False)
    # A fresh legitimate command after the poisoned baseline.
    (tmp_path / "control.json").write_text(json.dumps(
        {"action": "pause", "source": "cli",
         "ts": time.time(), "id": "fresh1"}), encoding="utf-8")
    d._control_tick()
    assert d.paused is True


def test_note_error_future_ts_not_deduped_forever(tmp_path):
    d = _daemon(tmp_path)
    d.errors = [{"error": "x failed: RuntimeError: boom",
                 "ts": time.time() + 10 ** 7, "count": "banana"}]
    note = d._note_error("x", RuntimeError("boom"))
    assert note == "x failed: RuntimeError: boom"
    # Corrupt/future entry must not crash or swallow the new error
    # into an immortal dedupe bucket.
    assert len(d.errors) == 2
    assert d.errors[0]["count"] == 1
    assert "count" not in d.errors[1]
